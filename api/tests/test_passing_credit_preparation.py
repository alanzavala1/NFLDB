"""Shared credits preserve exact replay and every view's independent checks."""
import pandas as pd
import pytest

from pipeline import passing_metrics as metrics
from pipeline.passing_down import adapt_passing_down
from pipeline.receiving_validation import _json
from pipeline.source_results import SourceError
from tests.passing_cases import metric_case
from tests.test_passing_partitions import full_export, prepare


def test_complete_replay_prepares_once_and_matches_raw_credit_replay(full_export, monkeypatch):
    _, exports, path, core = full_export
    prepare(full_export)
    original, calls = metrics._credit_counts, []
    def counted(*args):
        calls.append(args[2])
        return original(*args)
    monkeypatch.setattr(metrics, '_credit_counts', counted)
    shared = exports.load_passing_season(path/'output', core, 2024)
    assert calls == [2024]
    calls.clear()
    # Execute the original raw-credit path for all 17 views and the summary.
    with monkeypatch.context() as raw:
        raw.setattr(exports, 'PreparedPassingCredits', lambda credits, *_: credits)
        independent = exports.load_passing_season(path/'output', core, 2024)
    assert calls == [2024] * 18
    assert _json(shared.report) == _json(independent.report)
    for name in shared.rows:
        pd.testing.assert_frame_equal(shared.rows[name], independent.rows[name], check_exact=True)


@pytest.mark.parametrize('change', ['season', 'play', 'missing', 'duplicate', 'order'])
def test_prepared_counts_cannot_be_used_for_a_different_population(change):
    data = metric_case()
    context = data['context'].copy(deep=True)
    prepared = metrics.PreparedPassingCredits(data['credits'], context, 2024)
    year = 2024
    if change == 'season':
        year = 2025
    elif change == 'play':
        context.loc[0, 'play_id'] = 999
    elif change == 'missing':
        context = context.iloc[1:]
    elif change == 'duplicate':
        context = pd.concat([context, context.iloc[:1]])
    else:
        context = context.iloc[::-1]
    with pytest.raises(SourceError, match='different season or play population'):
        prepared.counts_for(context, year)


def test_returned_counts_cannot_change_the_next_view_and_duplicates_are_preserved():
    data = metric_case()
    credits = pd.concat([data['credits'], data['credits'].iloc[:1]], ignore_index=True)
    before = credits.copy(deep=True)
    prepared = metrics.PreparedPassingCredits(credits, data['context'], 2024)
    counts = prepared.counts_for(data['context'], 2024)
    first = counts.loc[counts.play_id.eq(0)].iloc[0]
    assert first.attempts == 2 and first.completions == 2 and first.passing_yards == 120
    counts.loc[:, 'passing_yards'] = 999
    assert prepared.counts_for(data['context'], 2024).loc[lambda f: f.play_id.eq(0), 'passing_yards'].item() == 120
    pd.testing.assert_frame_equal(credits, before)


@pytest.mark.parametrize('field,value', [('play_id', True), ('stat_id', 'invalid'),
    ('yards', float('inf')), ('yards', 1.5), ('game_id', ' '), ('gsis_player_id', ' backup ')])
def test_preparation_still_rejects_malformed_low_volume_credits(field, value):
    data = metric_case()
    data['credits'][field] = data['credits'][field].astype(object)
    data['credits'].loc[50, field] = value
    with pytest.raises((SourceError, ValueError)):
        metrics.PreparedPassingCredits(data['credits'], data['context'], 2024)


@pytest.mark.parametrize('fault', ['redistributed_counts', 'native_epa', 'changed_pbp'])
def test_shared_credits_do_not_bypass_each_views_count_or_model_comparison(fault):
    data = metric_case()
    rows, _ = adapt_passing_down(**{key:value for key,value in data.items() if key != 'credits'})
    prepared = metrics.PreparedPassingCredits(data['credits'], data['context'], 2024)
    if fault == 'redistributed_counts':
        # Whole-season yards are conserved; the independently checked buckets are wrong.
        data['down'].loc[0, 'passing_yards'] += 1
        data['down'].loc[1, 'passing_yards'] -= 1
    elif fault == 'native_epa':
        data['down'].loc[0, 'passing_epa'] += 1
    else:
        data['context'].loc[0, 'qb_epa'] += 1
    with pytest.raises(SourceError, match='projection differs|differs from PBP model population'):
        metrics.apply_passing_metrics(rows, data['down'], data['context'], prepared, 2024)


def test_standalone_metric_calls_continue_to_validate_the_raw_credits_each_time(monkeypatch):
    data = metric_case()
    rows, _ = adapt_passing_down(**{key:value for key,value in data.items() if key != 'credits'})
    original, calls = metrics._credit_counts, []
    def counted(*args):
        calls.append(args[2])
        return original(*args)
    monkeypatch.setattr(metrics, '_credit_counts', counted)
    metrics.apply_passing_metrics(rows, data['down'], data['context'], data['credits'], 2024)
    data['credits'].loc[0, 'yards'] += 1
    with pytest.raises(SourceError, match='projection differs'):
        metrics.apply_passing_metrics(rows, data['down'], data['context'], data['credits'], 2024)
    assert calls == [2024, 2024]


@pytest.mark.parametrize('year', [2004, 2024])
@pytest.mark.parametrize('fault', ['none', 'attribution', 'missing_epa'])
def test_prepared_credits_preserve_historical_and_per_play_metric_masks(year, fault):
    data = metric_case(year)
    rows, _ = adapt_passing_down(**{key:value for key,value in data.items() if key != 'credits'})
    if fault == 'attribution':
        # The total stays correct, but individual play contributions disagree.
        data['credits'].loc[[0, 1], 'yards'] = [10, 60]
    elif fault == 'missing_epa':
        data['context'].loc[0, 'qb_epa'] = float('nan')
        data['down'].loc[0, 'passing_epa'] -= .5
    raw_rows, raw_report = metrics.apply_passing_metrics(
        rows, data['down'], data['context'], data['credits'], year)
    prepared = metrics.PreparedPassingCredits(data['credits'], data['context'], year)
    shared_rows, shared_report = metrics.apply_passing_metrics(
        rows, data['down'], data['context'], prepared, year)
    pd.testing.assert_frame_equal(shared_rows, raw_rows, check_exact=True)
    assert _json(shared_report) == _json(raw_report)
    if fault == 'attribution':
        assert shared_rows.iloc[0].epa is None or pd.isna(shared_rows.iloc[0].epa)
        assert shared_rows.iloc[0].yards == 250
        assert shared_report['attribution_mismatch_player_buckets']
