"""Validation identity detects changed stored/source values, not builder stamps."""
import hashlib
import json
from types import SimpleNamespace

import duckdb
import pytest

from pipeline import validation_evidence as evidence
from pipeline.source_results import SourceError


@pytest.fixture
def candidate():
    with duckdb.connect(':memory:') as conn:
        for table in evidence.TABLES:
            conn.execute(f'CREATE TABLE "{table}" (season INTEGER, value DOUBLE, label VARCHAR)')
            conn.execute(f'INSERT INTO "{table}" VALUES (2024, 1, ?), (2024, NULL, ?), (2025, 2, ?)',
                         ['first', 'second', 'other season'])
        yield conn


@pytest.mark.parametrize('table', evidence.TABLES)
def test_every_consumed_stored_table_invalidates_the_season(candidate, table):
    before = evidence.database_identity(candidate, 2024)
    candidate.execute(f'UPDATE "{table}" SET value=99 WHERE season=2024 AND value=1')
    assert evidence.database_identity(candidate, 2024) != before


def test_row_order_does_not_change_identity_but_duplicates_do(candidate):
    before = evidence.database_identity(candidate, 2024)
    rows = candidate.execute('SELECT * FROM plays ORDER BY label DESC').fetchall()
    candidate.execute('DELETE FROM plays')
    candidate.executemany('INSERT INTO plays VALUES (?,?,?)', rows)
    assert evidence.database_identity(candidate, 2024) == before
    candidate.execute('INSERT INTO plays SELECT * FROM plays WHERE season=2024 LIMIT 1')
    assert evidence.database_identity(candidate, 2024) != before


def test_other_season_changes_do_not_invalidate_unchanged_season(candidate):
    before = evidence.database_identity(candidate, 2024)
    for table in evidence.TABLES:
        candidate.execute(f'UPDATE "{table}" SET value=999 WHERE season=2025')
    assert evidence.database_identity(candidate, 2024) == before


def test_schema_null_and_type_changes_invalidate(candidate):
    before = evidence.database_identity(candidate, 2024)
    candidate.execute('ALTER TABLE plays ALTER value TYPE BIGINT')
    assert evidence.database_identity(candidate, 2024) != before
    before = evidence.database_identity(candidate, 2024)
    candidate.execute('UPDATE plays SET value=0 WHERE season=2024 AND value IS NULL')
    assert evidence.database_identity(candidate, 2024) != before


def test_missing_required_table_fails_and_optional_absence_has_its_own_identity(candidate):
    before = evidence.database_identity(candidate, 2024)
    candidate.execute('DROP TABLE ftn_charting')
    assert evidence.database_identity(candidate, 2024) != before
    candidate.execute('DROP TABLE weekly_player_stats')
    with pytest.raises(ValueError, match='Missing seasonal validation tables'):
        evidence.database_identity(candidate, 2024)


@pytest.mark.parametrize('version', [1, 2])
def test_legacy_metadata_keeps_its_collection_binding(candidate, version):
    for table in ('receiving_build_preparation', 'passing_build_preparation'):
        candidate.execute(f'DROP TABLE "{table}"')
        candidate.execute(f'CREATE TABLE "{table}" (season INTEGER, record JSON)')
        candidate.execute(f'INSERT INTO "{table}" VALUES (2024,?)', [json.dumps(dict(format_version=version))])
    core = SimpleNamespace(revision=lambda: 'core collection')
    passing = SimpleNamespace(revision=lambda: 'passing collection')
    result = evidence.legacy_bindings(candidate, core, passing, 2024)
    assert result == (dict(core='core collection', passing='passing collection') if version == 1 else {})


def capture(tmp_path):
    raw = b'player,season,yards\nqb,2024,100\n'
    (tmp_path/'counts.csv').write_bytes(raw)
    manifest = dict(season=2024, files={'counts.csv': hashlib.sha256(raw).hexdigest()})
    (tmp_path/'run.json').write_text(json.dumps(manifest))
    return manifest


@pytest.mark.parametrize('fault', ['bytes', 'missing', 'marker', 'path', 'boolean'])
def test_capture_identity_rejects_changed_unbound_or_unsafe_files(tmp_path, fault):
    manifest = capture(tmp_path)
    evidence.capture_identity(tmp_path, manifest, 2024)
    if fault == 'bytes':
        (tmp_path/'counts.csv').write_bytes(b'changed without rebinding')
    elif fault == 'missing':
        (tmp_path/'counts.csv').unlink()
    elif fault == 'marker':
        (tmp_path/'run.json').write_text(json.dumps({**manifest, 'season': 2025}))
    elif fault == 'path':
        manifest['files']['../outside'] = '0'*64
        (tmp_path/'run.json').write_text(json.dumps(manifest))
    else:
        manifest['count'] = False
        (tmp_path/'run.json').write_text(json.dumps({**manifest, 'count': 0}))
    with pytest.raises((SourceError, ValueError, OSError)):
        evidence.capture_identity(tmp_path, manifest, 2024)


def test_rebound_source_change_has_a_different_identity(tmp_path):
    manifest = capture(tmp_path)
    before = evidence.capture_identity(tmp_path, manifest, 2024)
    raw = b'player,season,yards\nqb,2024,101\n'
    (tmp_path/'counts.csv').write_bytes(raw)
    manifest['files']['counts.csv'] = hashlib.sha256(raw).hexdigest()
    (tmp_path/'run.json').write_text(json.dumps(manifest))
    assert evidence.capture_identity(tmp_path, manifest, 2024) != before


def test_runtime_configuration_and_actual_package_versions_invalidate(monkeypatch):
    before = evidence.policy_identity()
    monkeypatch.setenv('DUCKDB_THREADS', 'different')
    assert evidence.policy_identity() != before
    before = evidence.policy_identity()
    original = evidence.metadata.version
    monkeypatch.setattr(evidence.metadata, 'version', lambda name: 'different' if name == 'duckdb' else original(name))
    assert evidence.policy_identity() != before
