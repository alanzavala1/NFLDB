"""Reuse routing preserves strict defaults, full fallbacks and final HTTP gating."""
import json

import duckdb
import pytest

from pipeline import passing_validation, receiving_validation
from pipeline.validation import SnapshotValidationError
from tests.test_passing_build import candidate, build
from tests.test_receiving_validation import receiving_case, build_case, fake_export
from tests.test_passing_partitions import full_export


class ReplayControl:
    def __init__(self, saved=None):
        self.saved, self.lookups, self.records = saved, [], []

    def lookup(self, category, season):
        self.lookups.append((category, season))
        return self.saved

    def record(self, category, season, result):
        self.records.append((category, season, result))


def test_passing_default_replays_and_verified_hit_only_skips_the_season_body(candidate, monkeypatch):
    conn, core, passing, _ = candidate
    build(conn, core, passing)
    conn.execute('DELETE FROM player_splits WHERE season=1998')
    original = passing_validation.prepare_passing
    calls = []
    def replay(*args):
        calls.append(args[1])
        return original(*args)
    monkeypatch.setattr(passing_validation, 'prepare_passing', replay)
    strict = passing_validation.validate_passing(conn, core, passing)
    assert calls == [2024]
    calls.clear()
    reuse = ReplayControl(strict['seasons'][2024])
    assert passing_validation.validate_passing(conn, core, passing, reuse=reuse) == strict
    assert calls == [] and reuse.lookups == [('passing', 2024)]
    conn.execute('DELETE FROM passing_build_preparation')
    with pytest.raises(SnapshotValidationError, match='cover every loaded REG season'):
        passing_validation.validate_passing(conn, core, passing, reuse=reuse)
    assert reuse.lookups == [('passing', 2024)]  # Catalog checks precede reuse.


def test_passing_miss_runs_real_replay_and_cannot_accept_corrupt_results(candidate):
    conn, core, passing, _ = candidate
    build(conn, core, passing)
    conn.execute('DELETE FROM player_splits WHERE season=1998')
    reuse = ReplayControl()
    passing_validation.validate_passing(conn, core, passing, reuse=reuse)
    assert reuse.records[0][:2] == ('passing', 2024)
    conn.execute("UPDATE player_splits SET yards=yards+1 WHERE category='passing'")
    reuse = ReplayControl()
    with pytest.raises(SnapshotValidationError, match='rows differ'):
        passing_validation.validate_passing(conn, core, passing, reuse=reuse)
    assert not reuse.records


def test_receiving_hit_preserves_report_and_miss_rechecks_real_rows(receiving_case, monkeypatch):
    conn, inputs = receiving_case()
    strict = receiving_validation.validate_receiving(conn, inputs)
    original = receiving_validation.prepare_receiving
    calls = []
    def replay(*args):
        calls.append(args[1])
        return original(*args)
    monkeypatch.setattr(receiving_validation, 'prepare_receiving', replay)
    assert receiving_validation.validate_receiving(conn, inputs,
        reuse=ReplayControl(strict['seasons'][2024])) == strict
    assert not calls
    conn.execute("UPDATE player_splits SET yards=yards+1 WHERE category='receiving'")
    reuse = ReplayControl()
    with pytest.raises(SnapshotValidationError, match='differs from bound source replay'):
        receiving_validation.validate_receiving(conn, inputs, reuse=reuse)
    assert calls == [2024] and not reuse.records


@pytest.mark.parametrize('http_failure', [False, True])
def test_evidence_is_sealed_only_after_all_http_checks(tmp_path, monkeypatch, capsys, http_failure):
    import database
    from jobs import validate
    from pipeline import api_checks, validation, validation_reuse, receiving_core_collection, passing_inputs

    path = tmp_path/'candidate.duckdb'
    path.write_bytes(b'path must exist; test connection is supplied below')
    events = []
    conn = duckdb.connect(':memory:')
    monkeypatch.setattr(database, 'DB_PATH', str(path))
    monkeypatch.setattr(database, '_conn', None)
    monkeypatch.setattr(database, 'get_connection', lambda: conn)
    monkeypatch.setattr(database, 'close_connection', lambda: events.append('close'))
    monkeypatch.setattr(receiving_core_collection, 'open_core_inputs', lambda _: object())
    monkeypatch.setattr(passing_inputs, 'PassingInputs', lambda _: object())
    class Ledger:
        def __init__(self, *args, **kwargs):
            assert kwargs['forced'] == [2024] and kwargs['audit'] is True
        def seal(self, seasons):
            assert seasons == [2024]
            events.append('seal')
            return {'test': 'sealed after HTTP'}
    monkeypatch.setattr(validation_reuse, 'ValidationReuse', Ledger)
    def snapshot(*args, **kwargs):
        assert isinstance(kwargs['reuse'], Ledger)
        events.append('snapshot')
        return dict(played_seasons=[2024])
    monkeypatch.setattr(validation, 'validate_snapshot', snapshot)
    async def http(*args):
        events.append('http')
        if http_failure:
            raise SnapshotValidationError('HTTP failure')
        return ['/api/seasons']
    monkeypatch.setattr(api_checks, 'check_api', http)
    arguments = ['--database', str(path), '--core-inputs', str(tmp_path/'core'),
                 '--passing-inputs', str(tmp_path/'passing'), '--record-evidence',
                 '--force-replay', '2024', '--full-replay']
    try:
        if http_failure:
            with pytest.raises(SnapshotValidationError, match='HTTP failure'):
                validate.main(arguments)
            assert events == ['snapshot', 'http', 'close']
            assert not capsys.readouterr().out
        else:
            validate.main(arguments)
            assert events == ['snapshot', 'http', 'seal', 'close']
            assert json.loads(capsys.readouterr().out)['validation_evidence']['test']
    finally:
        conn.close()
