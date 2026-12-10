"""Read prepared player comparisons and apply receiving coverage rules."""

import comparables_builder
import splits_builder
from services.receiving_coverage import mask_receiving_fields, targets_unavailable


def read_player_comparables(player_id: str, n: int = 8) -> list[dict]:
    rows = comparables_builder.read(player_id, n)
    # A career range touching a gap cannot claim a complete career target total.
    return [
        dict(row, targets=None)
        if targets_unavailable(range(row["first_season"], row["last_season"] + 1))
        else row
        for row in rows
    ]


def read_player_splits(player_id: str) -> list[dict]:
    return [
        mask_receiving_fields(row, row["season"], split=True)
        if row["category"] == "receiving" else row
        for row in splits_builder.read(player_id)
    ]
