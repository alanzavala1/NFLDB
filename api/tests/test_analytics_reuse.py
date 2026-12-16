"""Incremental builds must match full builds and reject incomplete reuse evidence."""

import duckdb
import pytest

from pipeline import analytics_reuse as reuse
from tests.test_snapshot_validation import prepared


class Inputs:
    def __init__(self):
        self.revisions = {2023: 'earlier capture', 2024: 'newer capture'}

    def season_revision(self, season):
        return self.revisions[season]


@pytest.fixture
def catalog():
    with duckdb.connect(':memory:') as conn:
        for table in (*reuse.SOURCE_TABLES, *reuse.OUTPUT_TABLES):
            conn.execute(f'''CREATE TABLE {table} AS SELECT * FROM
                (VALUES (2023, 1), (2023, 1), (2023, NULL), (2024, 2)) t(season,value)''')
        core, passing = Inputs(), Inputs()
        yield conn, core, passing


def plan(case, **options):
    return reuse.plan_analytics(*case[:1], [2023, 2024], *case[1:], log=lambda _: None, **options)


def seed(case):
    initial = plan(case)
    assert initial.rebuild == [2023, 2024] and initial.reused == []
    reuse.record_analytics(case[0], initial)


def test_first_build_records_all_seasons_then_reuses_unchanged_outputs(catalog):
    seed(catalog)
    assert plan(catalog).reused == [2023, 2024]
    assert plan(catalog, forced=[2024]).rebuild == [2024]


@pytest.mark.parametrize('change', ['core', 'passing', 'schedule', 'charting', 'output', 'duplicate', 'missing_rows', 'metadata'])
def test_changed_season_invalidates_only_itself(catalog, change):
    seed(catalog)
    conn, core, passing = catalog
    if change in ('core', 'passing'):
        (core if change == 'core' else passing).revisions[2024] = 'corrected capture'
    elif change == 'schedule':
        conn.execute('UPDATE schedules SET value=3 WHERE season=2024')
    elif change == 'charting':
        conn.execute('UPDATE ftn_charting SET value=3 WHERE season=2024')
    elif change == 'output':
        conn.execute('UPDATE team_power_rankings SET value=3 WHERE season=2024')
    elif change == 'duplicate':
        conn.execute('INSERT INTO player_splits SELECT * FROM player_splits WHERE season=2024')
    elif change == 'missing_rows':
        conn.execute('DELETE FROM team_splits WHERE season=2024')
    else:
        conn.execute('UPDATE receiving_build_preparation SET value=3 WHERE season=2024')
    result = plan(catalog)
    assert result.rebuild == [2024] and result.reused == [2023]


@pytest.mark.parametrize('change', ['code', 'source_schema', 'missing_table', 'state_schema', 'unknown_version'])
def test_missing_evidence_or_changed_definitions_rebuilds_history(catalog, monkeypatch, change):
    seed(catalog)
    conn, _, _ = catalog
    if change == 'code':
        monkeypatch.setattr(reuse, 'calculation_revision', lambda: 'changed calculation code')
    elif change == 'source_schema':
        conn.execute('ALTER TABLE plays ADD COLUMN new_field VARCHAR')
    elif change == 'missing_table':
        conn.execute('DROP TABLE defense_splits')
    elif change == 'state_schema':
        conn.execute(f'ALTER TABLE {reuse.STATE_TABLE} DROP COLUMN output_sha256')
    else:
        conn.execute(f'UPDATE {reuse.STATE_TABLE} SET format_version=99')
    assert plan(catalog).rebuild == [2023, 2024]


def test_row_order_does_not_invalidate_outputs_and_bad_state_can_be_replaced(catalog):
    seed(catalog)
    conn, _, _ = catalog
    conn.execute('CREATE OR REPLACE TABLE player_splits AS SELECT * FROM player_splits ORDER BY value DESC NULLS FIRST')
    assert plan(catalog).reused == [2023, 2024]
    conn.execute(f'ALTER TABLE {reuse.STATE_TABLE} DROP COLUMN output_sha256')
    reuse.record_analytics(conn, plan(catalog))
    assert plan(catalog).reused == [2023, 2024]


def test_failed_recording_does_not_mark_partial_outputs_reusable(catalog, monkeypatch):
    conn, _, _ = catalog
    initial = plan(catalog)
    conn.execute('DROP TABLE team_splits')
    with pytest.raises(RuntimeError, match='missing prepared tables'):
        reuse.record_analytics(conn, initial)
    assert reuse.STATE_TABLE not in {row[0] for row in conn.execute('SHOW TABLES').fetchall()}


def test_null_saved_digest_cannot_make_missing_outputs_reusable(catalog):
    seed(catalog)
    conn, _, _ = catalog
    conn.execute(f'CREATE OR REPLACE TABLE {reuse.STATE_TABLE} AS SELECT * REPLACE (NULL::VARCHAR AS output_sha256) FROM {reuse.STATE_TABLE}')
    conn.execute('DROP TABLE team_splits')
    assert plan(catalog).rebuild == [2023, 2024]


@pytest.mark.parametrize('fails', [False, True])
def test_ingest_reuses_history_but_preserves_global_work_and_vendor_scope(catalog, monkeypatch, fails):
    import ingest
    import pandas as pd
    from pipeline.source_results import RawLoad, SourceOutcome

    conn, core, passing = catalog
    conn.execute("ALTER TABLE plays ADD COLUMN season_type VARCHAR DEFAULT 'REG'")
    seed(catalog)
    before = conn.execute(f'SELECT input_sha256 FROM {reuse.STATE_TABLE} WHERE season=2024').fetchone()
    core.revisions[2024] = 'updated current capture'
    monkeypatch.setattr(ingest, 'get_connection', lambda: conn)
    monkeypatch.setattr(ingest, 'load_and_store_raw', lambda *a, **k: RawLoad(pd.DataFrame({'season': [2024]}),
        [SourceOutcome('weekly_player_stats', 2024, 'loaded', 1)]))
    monkeypatch.setattr(ingest, 'build_player_game_stats', lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(ingest, 'captured_ftn_sources', lambda owner, years: {})
    monkeypatch.setattr(ingest, 'load_advanced_stats', lambda c, years, **k: calls.append(('advanced', years)) or [])
    monkeypatch.setattr(ingest, 'load_supplemental_data', lambda c, years, **k: calls.append(('supplemental', years)) or [])
    monkeypatch.setattr(ingest, 'verify_stored_ftn', lambda c, owner, years: calls.append(('charting', years)))
    # prepare_analytics always runs its global builders, even with no seasonal work.
    def analytics(years, **options):
        calls.append(('analytics', years))
        if fails:
            raise RuntimeError('global ratings failed after seasonal work')
    monkeypatch.setattr(ingest, 'prepare_analytics', analytics)
    if fails:
        with pytest.raises(RuntimeError, match='global ratings failed'):
            ingest.run_ingest([2024], core_inputs=core, passing_inputs=passing, incremental_analytics=True, log=lambda _: None)
        assert conn.execute(f'SELECT input_sha256 FROM {reuse.STATE_TABLE} WHERE season=2024').fetchone() == before
    else:
        ingest.run_ingest([2024], core_inputs=core, passing_inputs=passing, incremental_analytics=True, log=lambda _: None)
        assert conn.execute(f'SELECT input_sha256 FROM {reuse.STATE_TABLE} WHERE season=2024').fetchone() != before
    assert calls == [('advanced', [2023, 2024]), ('supplemental', [2024]),
                     ('charting', [2023, 2024]), ('analytics', [2024])]


@pytest.mark.parametrize('core,passing,full', [(None, object(), False), (object(), None, False), (object(), object(), True)])
def test_unsafe_incremental_options_are_rejected_before_copying(tmp_path, core, passing, full):
    from pipeline.snapshots import prepare_candidate
    candidate = tmp_path / 'candidate.duckdb'
    with pytest.raises(ValueError, match='Incremental analytics'):
        prepare_candidate(tmp_path / 'source.duckdb', candidate, [2024], core_inputs=core,
                          passing_inputs=passing, incremental_analytics=True, rebuild_all_analytics=full)
    assert not candidate.exists()


def test_incremental_and_full_real_builds_produce_identical_statistics(prepared, tmp_path, monkeypatch):
    import database
    import importlib
    from pipeline.analytics import prepare_analytics

    conn, path = prepared
    # Exercise the real SQL builders with the ordinary mini-league. Native
    # metadata/value binding has separate exact receiving/passing replay tests.
    monkeypatch.setattr(reuse, 'OUTPUT_TABLES', reuse.OUTPUT_TABLES[:5])
    for table in ('plays', 'schedules', 'weekly_player_stats', 'player_game_stats', 'rosters'):
        replacements = '2023 AS season'
        if table != 'rosters':
            replacements += ", REPLACE(game_id, '2024_', '2023_') AS game_id"
        conn.execute(f'INSERT INTO {table} BY NAME SELECT * REPLACE ({replacements}) FROM {table}')
    prepare_analytics([2023, 2024], log=lambda _: None)
    core, passing = Inputs(), Inputs()
    initial = reuse.plan_analytics(conn, [2023, 2024], core, passing, log=lambda _: None)
    reuse.record_analytics(conn, initial)
    conn.execute('UPDATE plays SET epa=epa+0.1 WHERE season=2024')
    conn.execute('UPDATE player_game_stats SET pass_epa=pass_epa+1 WHERE season=2024')
    core.revisions[2024] = 'updated current season'
    conn.execute('CHECKPOINT')
    reference_path = tmp_path / 'full.duckdb'
    destination = str(reference_path).replace("'", "''")
    database_name = conn.execute('SELECT current_database()').fetchone()[0].replace('"', '""')
    conn.execute(f"ATTACH '{destination}' AS reference")
    try:
        conn.execute(f'COPY FROM DATABASE "{database_name}" TO reference')
    finally:
        conn.execute('DETACH reference')
    selected = reuse.plan_analytics(conn, [2023, 2024], core, passing, forced=[2024], log=lambda _: None)
    assert selected.rebuild == [2024] and selected.reused == [2023]
    calls = []
    owners = ('team_analytics_builder', 'power_rankings_builder', 'splits_builder',
              'def_splits_builder', 'team_splits_builder', 'game_ratings_builder',
              'ol_grades_builder', 'comparables_builder')
    for name in owners:
        module = importlib.import_module(name)
        original = module.materialize
        def build(*args, name=name, original=original, **kwargs):
            calls.append((name, args))
            return original(*args, **kwargs)
        monkeypatch.setattr(module, 'materialize', build)
    prepare_analytics(selected.rebuild, log=lambda _: None)
    reuse.record_analytics(conn, selected)
    assert all(args == (2024,) for name, args in calls if name in owners[:5])
    assert all(calls.count((name, ())) == 1 for name in owners[5:])
    with duckdb.connect(str(reference_path)) as reference:
        monkeypatch.setattr(database, '_conn', reference)
        prepare_analytics([2023, 2024], log=lambda _: None)
        for table in (*reuse.OUTPUT_TABLES, 'player_game_ratings', 'team_game_ol_grades',
                      'player_career_summary', 'player_comparables'):
            expected = reference.execute(f'SELECT * FROM {table} ORDER BY ALL').fetchall()
            assert conn.execute(f'SELECT * FROM {table} ORDER BY ALL').fetchall() == expected, table
    monkeypatch.setattr(database, '_conn', conn)
    assert reuse.plan_analytics(conn, [2023, 2024], core, passing, log=lambda _: None).reused == [2023, 2024]
    # Storage compaction must not invalidate logical reuse records.
    conn.execute('CREATE TABLE retired_refresh AS SELECT i, md5(i::VARCHAR) AS payload FROM range(100000) t(i)')
    conn.execute('CHECKPOINT')
    conn.execute('DROP TABLE retired_refresh')
    conn.close()
    from pipeline.compaction import compact_candidate
    assert compact_candidate(path)['replaced']
    with duckdb.connect(str(path), read_only=True) as compacted:
        assert reuse.plan_analytics(compacted, [2023, 2024], core, passing, log=lambda _: None).reused == [2023, 2024]
