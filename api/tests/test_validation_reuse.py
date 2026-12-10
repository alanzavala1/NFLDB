"""Only intact prior release evidence can reuse a seasonal source replay."""
import pytest

from pipeline import validation_evidence as evidence, validation_reuse as reuse
from pipeline.releases import ReleaseError
from pipeline.validation import SnapshotValidationError
from tests.test_releases import release_case, build
from tests.test_validation_evidence import candidate


@pytest.fixture
def state(candidate, release_case, monkeypatch):
    source = ['source0']
    policy = ['policy0']
    monkeypatch.setattr(evidence, 'source_identity', lambda core, passing, year: f'{source[0]}:{year}')
    monkeypatch.setattr(evidence, 'policy_identity', lambda: policy[0])
    ledger = reuse.ValidationReuse(candidate, None, None)
    for name in reuse.CATEGORIES:
        assert ledger.lookup(name, 2024) is None
        ledger.record(name, 2024, dict(rows=2, name=name))
    release_case[2]['validation_evidence'] = ledger.seal([2024])
    previous = build(release_case)
    return candidate, previous, source, policy


def reader(state, **options):
    conn, previous, _, _ = state
    return reuse.ValidationReuse(conn, None, None, previous_release=previous, **options)


def test_exact_unchanged_evidence_reuses_both_categories_and_seals(state):
    ledger = reader(state)
    for name in reuse.CATEGORIES:
        assert ledger.lookup(name, 2024) == dict(rows=2, name=name)
    report = ledger.seal([2024])
    assert report['reused_seasons'] == dict(receiving=[2024], passing=[2024])
    assert report['replayed_seasons'] == dict(receiving=[], passing=[])


@pytest.mark.parametrize('table', evidence.TABLES)
def test_changed_actual_database_values_require_source_replay(state, table):
    conn, _, _, _ = state
    conn.execute(f'UPDATE "{table}" SET value=999 WHERE season=2024')
    ledger = reader(state)
    assert all(ledger.lookup(name, 2024) is None for name in reuse.CATEGORIES)


@pytest.mark.parametrize('reason', ['source', 'policy', 'forced', 'audit'])
def test_source_policy_or_explicit_full_mode_prevents_reuse(state, reason):
    _, _, source, policy = state
    options = {}
    if reason == 'source': source[0] = 'changed'
    elif reason == 'policy': policy[0] = 'changed'
    elif reason == 'forced': options['forced'] = [2024]
    else: options['audit'] = True
    ledger = reader(state, **options)
    assert all(ledger.lookup(name, 2024) is None for name in reuse.CATEGORIES)


def test_receipts_are_not_granted_by_builder_state_or_partial_validation(state):
    conn, _, _, _ = state
    conn.execute('CREATE TABLE seasonal_analytics_preparation AS SELECT 2024 AS season, TRUE AS passed')
    ledger = reuse.ValidationReuse(conn, None, None)
    assert ledger.lookup('receiving', 2024) is None
    ledger.record('receiving', 2024, dict(rows=2))
    with pytest.raises(SnapshotValidationError, match='Incomplete'):
        ledger.seal([2024])


def test_changed_inputs_after_reuse_cannot_complete_evidence(state):
    ledger = reader(state)
    for name in reuse.CATEGORIES:
        assert ledger.lookup(name, 2024)
    state[0].execute('UPDATE schedules SET value=123 WHERE season=2024')
    with pytest.raises(SnapshotValidationError, match='changed for 2024'):
        ledger.seal([2024])


def test_policy_change_during_checks_cannot_complete_evidence(state):
    ledger = reader(state)
    for name in reuse.CATEGORIES:
        ledger.lookup(name, 2024)
    state[3][0] = 'changed during validation'
    with pytest.raises(SnapshotValidationError, match='changed seasonal'):
        ledger.seal([2024])


def test_other_season_change_does_not_discard_valid_unchanged_evidence(state):
    state[0].execute('UPDATE plays SET value=123 WHERE season=2025')
    ledger = reader(state)
    assert ledger.lookup('passing', 2024)
    assert ledger.lookup('passing', 2025) is None


def test_a_caller_cannot_modify_the_saved_result_for_another_check(state):
    ledger = reader(state)
    result = ledger.lookup('receiving', 2024)
    result['rows'] = 999
    assert ledger.results[2024]['receiving']['rows'] == 2


def test_corrupt_previous_release_is_rejected_instead_of_trusting_receipts(state):
    (state[1]/'validation.json').write_text('tampered')
    with pytest.raises(ReleaseError):
        reader(state)


def test_prior_release_without_evidence_requires_full_replay(candidate, release_case):
    previous = build(release_case)
    assert reuse.previous_receipts(previous) == {}
