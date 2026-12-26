"""Historical version stamps require consumed-value comparisons, not timestamps."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipeline import historical_audit as audit, upstream_baselines as baselines
from pipeline.receiving_preview import file_sha256
from pipeline.upstream_assets import CORE_ASSETS
from tests.test_upstream_proof import published


@pytest.fixture
def case(tmp_path, monkeypatch):
    year = 2003
    source = tmp_path/'source'; source.mkdir()
    for name in ('environment.R', 'renv.lock', *(f'{prefix}-{year}.rds' for *_, prefix in CORE_ASSETS.values())):
        (source/name).write_bytes(('captured '+name).encode())
    manifest = dict(seasons=[year], files={p.name:file_sha256(p) for p in source.iterdir()})
    (source/'run.json').write_text(json.dumps(manifest))
    sha = file_sha256(source/'run.json')
    core = SimpleNamespace(seasons=[year], revision=lambda:'core',
                           receiving_run=lambda _: (source, manifest, sha))
    monkeypatch.setattr(audit, 'open_core_inputs', lambda _: core)
    monkeypatch.setattr(audit, 'previous_baselines', lambda _: {})
    executable = tmp_path/'Rscript'; executable.write_bytes(b'fixture')
    library = tmp_path/'library'; library.mkdir()
    assets = {key:published(key, year) for key in CORE_ASSETS}
    calls, status = [], ['equal']
    def download(asset, path):
        calls.append('download')
        path.write_bytes(next(key.encode() for key in CORE_ASSETS if assets[key]['name'] == asset['name']))
    def execute(command, **kwargs):
        calls.append('compare')
        out = Path(command[3])
        request = json.loads((out/'upstream-request.json').read_bytes())
        result = {key:dict(status=status[0], rows=4, download_sha256=item['download_sha256'],
                           consumed_sha256=item['consumed_sha256']) for key,item in request['assets'].items()}
        (out/'upstream-result.json').write_text(json.dumps(result))
    options = dict(rscript=executable, library=library, observe=lambda _:deepcopy(assets),
                   download=download, execute=execute, log=lambda _:None)
    return tmp_path, core, assets, calls, status, options


def run(case, name='audit', **override):
    root, _, _, _, _, options = case
    return audit.audit_inputs(root/'core', None, root/name, **{**options, **override})


def test_first_comparison_issues_bound_versions_and_keeps_source_bytes(case):
    root, core, _, calls, _, _ = case
    source, manifest, sha = core.receiving_run(2003)
    result = run(case)
    assert calls == ['download']*3+['compare']
    assert result['changed_seasons'] == [] and result['checked_seasons'] == [2003]
    record = result['baselines']['2003']
    assert baselines.valid_baseline(record, sha, 2003)
    assert not result['publication_ready']
    assert not list((root/'audit/2003').glob('*.rds'))
    assert file_sha256(source/'run.json') == sha
    assert all(file_sha256(source/name) == digest for name,digest in manifest['files'].items())
    assert baselines.collect_baselines(core, result['baselines'], require_complete=True)['unverified_seasons'] == []


def test_unchanged_verified_versions_need_no_download_or_r(case, monkeypatch):
    result = run(case)
    case[3].clear()
    monkeypatch.setattr(audit, 'previous_baselines', lambda _:result['baselines'])
    next_result = run(case, 'next')
    assert not case[3]
    assert next_result['baselines'] == result['baselines']


def test_different_consumed_values_request_targeted_refresh_not_a_freshness_stamp(case):
    case[4][0] = 'different'
    result = run(case)
    assert result['changed_seasons'] == [2003] and result['baselines'] == {}


def test_version_change_during_comparison_cannot_complete_audit(case):
    count = []
    def observe(_):
        result = deepcopy(case[2])
        if count: result['pbp_rds']['updated_at'] = 'changed during comparison'
        count.append(True)
        return result
    with pytest.raises(ValueError, match='changed during historical comparison'):
        run(case, observe=observe)
    assert not (case[0]/'audit/audit.json').exists()


def test_bad_comparison_or_runtime_failure_cannot_acknowledge_history(case):
    def fail(*args, **kwargs): raise RuntimeError('R runtime failed')
    with pytest.raises(RuntimeError, match='R runtime failed'):
        run(case, execute=fail)
    assert not (case[0]/'audit/audit.json').exists()
    assert not list((case[0]/'audit/2003').glob('*.rds'))


def test_changed_source_marker_cannot_complete_audit(case):
    original = case[5]['execute']
    def changed(*args, **kwargs):
        original(*args, **kwargs)
        marker = case[1].receiving_run(2003)[0]/'run.json'
        marker.write_bytes(marker.read_bytes()+b' ')
    with pytest.raises(ValueError, match='Historical capture changed'):
        run(case, execute=changed)


def test_freshly_recaptured_current_season_can_be_skipped(case):
    result = run(case, skip=[2003])
    assert result['checked_seasons'] == [] and not case[3]


def test_unverified_history_is_reported_and_cannot_be_called_complete(case):
    result = baselines.collect_baselines(case[1], {})
    assert result['unverified_seasons'] == [2003]
    with pytest.raises(ValueError, match='remain unverified'):
        baselines.collect_baselines(case[1], {}, require_complete=True)


def test_legacy_asset_without_published_digest_is_compared_without_fabricating_a_digest(case):
    case[2]['pbp_rds']['digest'] = None
    result = run(case)
    record = result['baselines']['2003']
    assert record['assets']['pbp_rds']['digest'] is None
    assert len(record['comparisons']['pbp_rds']['download_sha256']) == 64
    assert baselines.valid_baseline(record, case[1].receiving_run(2003)[2], 2003)
    # Ordinary native captures retain their stricter published-checksum policy.
    record['method'] = 'native_capture'
    record['verifier_sha256'] = baselines.verifier_hash('native_capture')
    assert not baselines.valid_baseline(record, case[1].receiving_run(2003)[2], 2003)
