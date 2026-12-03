"""Receiving failures identify count differences without weakening admission."""
import pandas as pd
import pytest

from pipeline.receiving_partition_validation import COUNT_FIELDS
from pipeline.receiving_preview_validation import _match, validate_whole_receiving
from pipeline.snapshots import CandidateError


def test_aligned_equal_counts_still_pass():
    _match(pd.Series({"a": 3, "b": 0}), pd.Series({"a": 3}), "counts")


def test_diagnostic_includes_missing_players_and_signed_differences():
    with pytest.raises(CandidateError) as error:
        _match(pd.Series({"a": 8}), pd.Series({"b": 3}), "counts")
    message = str(error.value)
    assert "2 player(s) differ" in message
    assert "'a': actual=8, expected=0, delta=+8" in message
    assert "'b': actual=0, expected=3, delta=-3" in message


def test_large_failure_reports_total_but_bounds_examples():
    players = [f"player-{i:02}" for i in range(25)]
    with pytest.raises(CandidateError) as error:
        _match(pd.Series(1, index=players), pd.Series(0, index=players), "counts")
    message = str(error.value)
    assert "25 player(s) differ; first 10:" in message
    assert message.count("actual=") == 10
    assert "player-24" not in message


def test_diagnostic_preserves_full_integer_counts():
    with pytest.raises(CandidateError) as error:
        _match(pd.Series({"a": 1234567}), pd.Series({"a": 1234568}), "counts")
    assert "actual=1234567, expected=1234568, delta=-1" in str(error.value)


def test_whole_season_yac_failure_names_season_player_and_values():
    overall = pd.DataFrame([dict.fromkeys(COUNT_FIELDS, 0)]).assign(
        player_id="receiver", season=2026, season_type="REG",
        targets=1, receptions=1, receiving_yards=10, receiving_yards_after_catch=7,
    )
    weekly = overall.assign(week=1, receiving_yards_after_catch=4)
    with pytest.raises(CandidateError) as error:
        validate_whole_receiving(overall, weekly, 2026, ["receiver"])
    message = str(error.value)
    assert "receiving_yards_after_catch versus weekly (season 2026)" in message
    assert "'receiver': actual=7, expected=4, delta=+3" in message
