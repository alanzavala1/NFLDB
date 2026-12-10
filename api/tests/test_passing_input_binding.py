"""Integrity-only assembly must never replace the final statistical release gate."""
import json

import duckdb
import pandas as pd
import pytest

from pipeline import passing_inputs, releases
from pipeline.passing_validation import validate_passing
from pipeline.receiving_preview import file_sha256
from pipeline.source_results import SourceError
from pipeline.validation import SnapshotValidationError
from tests.test_passing_partitions import full_export, prepare
from tests.test_passing_build import candidate, build


def rewrite(directory, name, change):
    frame = pd.read_csv(directory / name)
    change(frame)
    frame.to_csv(directory / name, index=False)
    marker = directory / 'run.json'
    manifest = json.loads(marker.read_bytes())
    manifest['files'][name] = file_sha256(directory / name)
    marker.write_text(json.dumps(manifest))


def test_binding_preserves_the_index_without_replaying_statistics(full_export, monkeypatch):
    _, _, path, core = full_export
    prepare(full_export)
    strict = passing_inputs.assemble_passing_inputs([path/'output'], path/'strict', core, log=lambda _: None)
    def forbidden(*args, **kwargs):
        pytest.fail('Binding attempted statistical replay or parsed the full core feeds')
    with monkeypatch.context() as binding:
        binding.setattr(passing_inputs, 'load_passing_season', forbidden)
        binding.setattr(core, 'feeds', forbidden)
        fast = passing_inputs.bind_passing_inputs([path/'output'], path/'bound', core, log=lambda _: None)
    assert fast.manifest == strict.manifest and fast.revision() == strict.revision()
    assert fast.load(2024, core).report == strict.load(2024, core).report


@pytest.mark.parametrize('fault', ['bytes', 'missing_file', 'missing_member', 'policy', 'request',
                                  'source', 'dimensions', 'package', 'version', 'unsafe_path'])
def test_binding_rejects_incomplete_changed_or_unbound_files(full_export, fault):
    _, _, path, core = full_export
    prepare(full_export)
    directory = path/'output'
    marker = directory/'run.json'
    manifest = json.loads(marker.read_bytes())
    if fault == 'bytes':
        with (directory/'quarter.csv').open('ab') as stream:
            stream.write(b'changed')
    elif fault == 'missing_file':
        (directory/'quarter.csv').unlink()
    elif fault == 'missing_member':
        del manifest['files']['quarter.csv']
    elif fault == 'policy':
        (directory/'producer.R').write_text('changed calculator')
        manifest['files']['producer.R'] = file_sha256(directory/'producer.R')
    elif fault == 'request':
        request = json.loads((directory/'request.json').read_bytes())
        request['source_run_sha256'] = 'b'*64
        (directory/'request.json').write_text(json.dumps(request))
        manifest['files']['request.json'] = file_sha256(directory/'request.json')
    elif fault == 'source':
        manifest['source_run_sha256'] = 'b'*64
    elif fault == 'dimensions':
        manifest['dimensions'] = ['quarter']
    elif fault == 'package':
        manifest['nflfastR'] = 'different'
    elif fault == 'version':
        manifest['format_version'] = 999
    else:
        manifest['files']['../outside'] = '0'*64
    marker.write_text(json.dumps(manifest))
    with pytest.raises((SourceError, OSError, ValueError)):
        passing_inputs.bind_passing_inputs([directory], path/'rejected', core, log=lambda _: None)
    assert not (path/'rejected').exists()


def test_subset_exports_cannot_be_bound_as_complete_inputs(full_export):
    _, _, path, core = full_export
    prepare(full_export, dimensions=['quarter'])
    with pytest.raises(SourceError, match='every passing dimension'):
        passing_inputs.bind_passing_inputs([path/'output'], path/'rejected', core, log=lambda _: None)


def test_completion_change_during_binding_cannot_complete_an_index(full_export, monkeypatch):
    _, _, path, core = full_export
    prepare(full_export)
    original = passing_inputs.bind_passing_export
    def changed(directory, *args):
        original(directory, *args)
        marker = directory/'run.json'
        marker.write_bytes(marker.read_bytes() + b' ')
    monkeypatch.setattr(passing_inputs, 'bind_passing_export', changed)
    with pytest.raises(SourceError, match='completion changed'):
        passing_inputs.bind_passing_inputs([path/'output'], path/'rejected', core, log=lambda _: None)
    assert not (path/'rejected').exists()


@pytest.mark.parametrize('fault', ['counts', 'membership', 'metrics'])
def test_intact_but_wrong_statistics_cannot_be_published(candidate, tmp_path, monkeypatch, fault):
    conn, core, original, path = candidate
    build(conn, core, original)
    conn.execute('DELETE FROM player_splits WHERE season=1998')
    name, column = {'counts': ('quarter.csv', 'passing_yards'),
                    'membership': ('membership-quarter.csv', 'split_value'),
                    'metrics': ('quarter.csv', 'passing_epa')}[fault]
    rewrite(path/'output', name, lambda frame: frame.loc.__setitem__((0, column), 999))
    bound = passing_inputs.bind_passing_inputs([path/'output'], path/'bound', core, log=lambda _: None)
    # Standalone indexing retains its earlier fail-fast, full replay behavior.
    with pytest.raises(SourceError):
        passing_inputs.assemble_passing_inputs([path/'output'], path/'strict', core, log=lambda _: None)
    database = tmp_path/'candidate.duckdb'
    destination = str(database).replace("'", "''")
    conn.execute(f"ATTACH '{destination}' AS disk")
    try:
        conn.execute('COPY FROM DATABASE memory TO disk')
    finally:
        conn.execute('DETACH disk')
    before = file_sha256(database)
    def full_gate(candidate_path, *_):
        with duckdb.connect(str(candidate_path), read_only=True) as readonly:
            return validate_passing(readonly, core, bound)
    monkeypatch.setattr(releases, '_validate', full_gate)
    output = tmp_path/'release'
    with pytest.raises(SnapshotValidationError) as error:
        releases.create_release(database, output, core_inputs=path/'core', passing_inputs=path/'bound')
    assert isinstance(error.value.__cause__, SourceError)
    assert not output.exists() and file_sha256(database) == before
