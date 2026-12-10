"""Serve desktop snapshot queries over Electron's private child-process pipes."""

from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys

import duckdb


# These routes use an optional week in addition to team and season.
TEAM_WEEK_ROUTES = ("team_depth_chart", "team_injuries")
TEAM_ROUTES = ("team", "team_roster", "team_splits", *TEAM_WEEK_ROUTES)
PLAYER_ROUTES = ("player", "player_comparables", "player_splits", "defensive_splits",
                 "receiving_splits", "passing_splits")


class SnapshotError(Exception):
    pass


def open_snapshot(directory):
    database_path = directory / "nfl.duckdb"
    marker = directory / "release.json"
    if not directory.exists():
        raise SnapshotError("snapshot_missing")
    try:
        manifest = json.loads(marker.read_bytes())
        if (type(manifest["format_version"]) is not int or manifest["format_version"] != 1
                or manifest["kind"] != "native_nfl_release"):
            raise ValueError("Unsupported release manifest")
        record = manifest["files"][database_path.name]
        if (marker.is_symlink() or database_path.is_symlink() or type(record["bytes"]) is not int
                or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"])
                or database_path.stat().st_size != record["bytes"]):
            raise ValueError("Invalid release identity")
        wal = database_path.with_suffix(".duckdb.wal")
        if wal.exists():
            raise ValueError("Pending database writes")

        os.environ.update(NFL_DB_PATH=str(database_path), NFL_DB_READ_ONLY="1")
        os.environ.pop("NFL_TEST_MODE", None)
        from database import get_connection

        # Hold the read-only database lock during verification and for every query.
        connection = get_connection()
        connection.execute("SET enable_external_access = false")
        with database_path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if wal.exists() or actual != record["sha256"]:
            raise ValueError("Database differs from the published release")
        connection.execute("SELECT season FROM plays LIMIT 0")
    except (OSError, KeyError, TypeError, ValueError, duckdb.Error) as error:
        raise SnapshotError("snapshot_invalid") from error
    return manifest


def load_queries(manifest):
    from pydantic import AwareDatetime, BaseModel, TypeAdapter

    from config import CURRENT_SEASON, FIRST_SEASON
    from database import query_to_dict
    from def_splits_builder import read as read_defensive_splits
    from schemas.analytics import TeamAnalyticsResponse, TeamSplit
    from schemas.leaders import LeagueLeader, PlayerComparable, WpaLeaders
    from schemas.lineup import GameLineup, PlayerChart
    from schemas.meta import SeasonStatus
    from schemas.passing import PlayerPassingSplits
    from schemas.players import DefensiveSplit, PlayerProfile, PlayerSplit
    from schemas.ratings import GamePlayerRating, PowerRankingRow
    from schemas.receiving import PlayerReceivingSplits
    from schemas.schedule import GameDetail, ScheduleWeek, SearchResult
    from schemas.standings import DivisionStandings
    from schemas.supplemental import DepthChartEntry, InjuryStatus
    from schemas.teams import RosterPlayer, TeamProfile
    from services.game_detail import get_game_detail
    from services.game_lineup import get_game_lineup
    from services.game_player_chart import get_game_player_chart
    from services.game_ratings import get_game_ratings
    from services.leaders import get_leaders
    from services.passing_splits import read_player_passing
    from services.player_comparisons import read_player_comparables, read_player_splits
    from services.player_profile import get_player_profile
    from services.power_rankings import get_power_rankings
    from services.receiving_splits import read_player_receiving
    from services.schedule import get_schedule
    from services.search import search
    from services.seasons import get_season_coverage
    from services.standings import get_standings
    from services.team_depth_chart import get_team_depth_chart
    from services.team_injuries import get_team_injuries
    from services.team_profile import get_team_profile
    from services.team_roster import get_team_roster
    from services.wpa_leaders import get_wpa_leaders
    from team_analytics_builder import read as read_team_analytics
    from team_splits_builder import read as read_team_splits

    class SnapshotInfo(BaseModel):
        prepared_at: AwareDatetime | None
        results_through: date | None

    try:
        prepared_at = datetime.fromisoformat(manifest.get("created_at", ""))
        if prepared_at.tzinfo is None:
            prepared_at = None
    except (TypeError, ValueError):
        prepared_at = None

    def snapshot_info(season):
        row, = query_to_dict("""
            SELECT MAX(TRY_CAST(gameday AS DATE)) AS results_through
            FROM schedules
            WHERE season = ? AND away_score IS NOT NULL AND home_score IS NOT NULL
                  AND game_type IN ('REG', 'WC', 'DIV', 'CON', 'SB')
        """, [season])
        return {"prepared_at": prepared_at, "results_through": row["results_through"]}

    def seasons(_season):
        played, scheduled = get_season_coverage()
        return [
            {"season": year, "status": "loaded" if year in played else
             "scheduled" if year in scheduled else "available"}
            for year in range(CURRENT_SEASON, FIRST_SEASON - 1, -1)
        ]

    def team_analytics(season):
        season = CURRENT_SEASON if season is None else season
        return {"season": season, "league": read_team_analytics(season)}

    return {
        "seasons": (seasons, TypeAdapter(list[SeasonStatus])),
        "standings": (get_standings, TypeAdapter(list[DivisionStandings])),
        "schedule": (lambda season: get_schedule(CURRENT_SEASON if season is None else season),
                     TypeAdapter(list[ScheduleWeek])),
        "snapshot": (snapshot_info, TypeAdapter(SnapshotInfo)),
        "game": (get_game_detail, TypeAdapter(GameDetail)),
        "lineup": (get_game_lineup, TypeAdapter(GameLineup)),
        "ratings": (get_game_ratings, TypeAdapter(list[GamePlayerRating])),
        "player_chart": (get_game_player_chart, TypeAdapter(PlayerChart)),
        "team": (get_team_profile, TypeAdapter(TeamProfile)),
        "team_roster": (get_team_roster, TypeAdapter(list[RosterPlayer])),
        "team_depth_chart": (get_team_depth_chart, TypeAdapter(list[DepthChartEntry])),
        "team_injuries": (get_team_injuries, TypeAdapter(list[InjuryStatus])),
        "team_splits": (read_team_splits, TypeAdapter(list[TeamSplit])),
        "team_analytics": (team_analytics, TypeAdapter(TeamAnalyticsResponse)),
        "player": (get_player_profile, TypeAdapter(PlayerProfile)),
        "player_comparables": (read_player_comparables, TypeAdapter(list[PlayerComparable])),
        "player_splits": (read_player_splits, TypeAdapter(list[PlayerSplit])),
        "defensive_splits": (read_defensive_splits, TypeAdapter(list[DefensiveSplit])),
        "receiving_splits": (read_player_receiving, TypeAdapter(PlayerReceivingSplits)),
        "passing_splits": (read_player_passing, TypeAdapter(PlayerPassingSplits)),
        "leaders": (get_leaders, TypeAdapter(list[LeagueLeader])),
        "wpa_leaders": (get_wpa_leaders, TypeAdapter(WpaLeaders)),
        "power_rankings": (get_power_rankings, TypeAdapter(list[PowerRankingRow])),
        "search": (search, TypeAdapter(list[SearchResult])),
    }


def send(value):
    # ASCII escapes preserve the Unicode response on Windows pipes.
    print(json.dumps(value, allow_nan=False), flush=True)


def main():
    try:
        queries = load_queries(open_snapshot(Path(sys.argv[1]).resolve()))
    except SnapshotError as error:
        send({"error": str(error)})
        return 1
    except duckdb.Error:
        send({"error": "snapshot_invalid"})
        return 1

    from config import CURRENT_SEASON
    from data_errors import is_missing_data_error
    from services.game_player_chart import GameNotFoundError, PlayerNotFoundError
    from services.passing_splits import PassingDataError
    from services.receiving_splits import ReceivingDataError

    for line in sys.stdin:
        try:
            message = json.loads(line)
            request_id, endpoint = message["id"], message["endpoint"]
            if type(request_id) is not int:
                raise ValueError("Invalid request")
            query, schema = queries[endpoint]
            if endpoint in ("game", "lineup", "ratings", "player_chart"):
                arguments = (message["game_id"],)
                if endpoint == "player_chart":
                    arguments += (message["player_id"],)
                if not all(isinstance(identifier, str) for identifier in arguments):
                    raise ValueError("Invalid game or player ID")
            elif endpoint in PLAYER_ROUTES:
                player_id = message["player_id"]
                if not isinstance(player_id, str):
                    raise ValueError("Invalid player ID")
                arguments = (player_id,)
                if endpoint == "player_comparables":
                    n = message["n"]
                    if type(n) is not int or not 1 <= n <= 20:
                        raise ValueError("Invalid comparables limit")
                    arguments += (n,)
            elif endpoint == "search":
                term = message["term"]
                if not isinstance(term, str) or not term:
                    raise ValueError("Invalid search term")
                arguments = (term,)
            else:
                season = message["season"]
                if season is not None and type(season) is not int:
                    raise ValueError("Invalid season")
                arguments = (season,)
                if endpoint in TEAM_ROUTES:
                    team = message["team"]
                    if not isinstance(team, str):
                        raise ValueError("Invalid team")
                    season = CURRENT_SEASON if season is None else season
                    arguments = (team, season)
                if endpoint == "power_rankings":
                    arguments = (CURRENT_SEASON if season is None else season,)
                if endpoint in (*TEAM_WEEK_ROUTES, "power_rankings"):
                    week = message["week"]
                    if week is not None and type(week) is not int:
                        raise ValueError("Invalid week")
                    arguments += (week,)
        except (KeyError, TypeError, ValueError):
            return 2

        try:
            data = query(*arguments)
            if (endpoint == "team" and data is None) or (endpoint == "team_roster" and not data):
                missing = "games" if endpoint == "team" else "roster"
                team, season = arguments
                send({"id": request_id, "error": "team_data_not_found",
                      "detail": f"No {missing} found for {team} in {season}"})
            elif data is None:
                send({"id": request_id, "error": "player_not_found" if endpoint == "player" else "game_not_found"})
            else:
                validated = schema.validate_python(data)
                send({"id": request_id, "data": schema.dump_python(validated, mode="json")})
        except GameNotFoundError:
            send({"id": request_id, "error": "game_not_found"})
        except PlayerNotFoundError:
            send({"id": request_id, "error": "player_not_found"})
        except (PassingDataError, ReceivingDataError) as error:
            kind = "passing" if isinstance(error, PassingDataError) else "receiving"
            send({"id": request_id, "error": "data_unavailable", "detail": f"Prepared {kind} data is unavailable"})
        except duckdb.Error as error:
            code = "data_unavailable" if is_missing_data_error(error) else "runtime_failed"
            send({"id": request_id, "error": code})
        except ValueError:
            send({"id": request_id, "error": "runtime_failed"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

