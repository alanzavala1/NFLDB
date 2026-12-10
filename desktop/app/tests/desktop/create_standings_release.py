"""Create a small native-release fixture for the offline desktop test."""

import hashlib
import json
import os
from pathlib import Path
import sys

import duckdb

# Keep the test snapshot's numeric stat columns aligned with the shared service.
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "api"))
from sql_helpers import STAT_COLS


def create_release(directory):
    os.environ["NFL_TEST_MODE"] = "1"
    from comparables_builder import _COMPARABLES_DDL, _SUMMARY_DDL
    from power_rankings_builder import ensure_table as ensure_power_rankings
    from splits_builder import ensure_table as ensure_player_splits
    from team_analytics_builder import ensure_table as ensure_team_analytics
    from team_splits_builder import ensure_table as ensure_team_splits

    directory.mkdir()
    database = directory / "nfl.duckdb"
    stats = ", ".join(f"{column} DOUBLE DEFAULT 0" for column in STAT_COLS)
    with duckdb.connect(str(database)) as connection:
        connection.execute(_SUMMARY_DDL)
        connection.execute(_COMPARABLES_DDL)
        ensure_player_splits(connection)
        ensure_power_rankings(connection)
        ensure_team_analytics(connection)
        ensure_team_splits(connection)
        connection.execute(f"""
            CREATE TABLE plays (
                season INTEGER, game_id VARCHAR, qtr INTEGER, "time" VARCHAR,
                game_seconds_remaining INTEGER, total_away_score INTEGER, total_home_score INTEGER,
                home_wp DOUBLE, touchdown INTEGER, interception INTEGER, fumble_lost INTEGER,
                posteam VARCHAR, defteam VARCHAR, "desc" VARCHAR, play_type VARCHAR,
                first_down INTEGER, third_down_converted INTEGER, third_down_failed INTEGER,
                fourth_down_converted INTEGER, fourth_down_failed INTEGER, epa DOUBLE,
                success INTEGER, penalty INTEGER, penalty_team VARCHAR, penalty_yards INTEGER,
                td_team VARCHAR, safety INTEGER, field_goal_result VARCHAR, sp INTEGER,
                extra_point_result VARCHAR, two_point_conv_result VARCHAR, play_id INTEGER,
                td_player_id VARCHAR, kicker_player_id VARCHAR, kicker_player_name VARCHAR, kick_distance INTEGER,
                passer_player_id VARCHAR, receiver_player_id VARCHAR, rusher_player_id VARCHAR,
                run_location VARCHAR, run_gap VARCHAR, pass_location VARCHAR, air_yards DOUBLE,
                rushing_yards DOUBLE, receiving_yards DOUBLE, passing_yards DOUBLE, complete_pass INTEGER,
                season_type VARCHAR, passer_player_name VARCHAR, rusher_player_name VARCHAR,
                receiver_player_name VARCHAR, pass_attempt INTEGER, rush_attempt INTEGER,
                air_wpa DOUBLE, yac_wpa DOUBLE, wpa DOUBLE
            );
            CREATE TABLE rosters (
                player_id VARCHAR, season INTEGER, week INTEGER, team VARCHAR, position VARCHAR,
                jersey_number INTEGER, headshot_url VARCHAR, player_name VARCHAR, football_name VARCHAR, pfr_id VARCHAR,
                height VARCHAR, weight INTEGER, age DOUBLE, college VARCHAR, years_exp INTEGER,
                entry_year INTEGER, rookie_year INTEGER, draft_club VARCHAR, draft_number INTEGER
            );
            CREATE TABLE snap_counts (
                game_id VARCHAR, season INTEGER, team VARCHAR, player VARCHAR,
                pfr_player_id VARCHAR, position VARCHAR, offense_snaps INTEGER, offense_pct DOUBLE,
                defense_snaps INTEGER, defense_pct DOUBLE, st_snaps INTEGER, st_pct DOUBLE
            );
            CREATE TABLE id_map (
                pfr_id VARCHAR, gsis_id VARCHAR, name VARCHAR, position VARCHAR, team VARCHAR, db_season INTEGER
            );
            CREATE TABLE player_game_ratings (
                game_id VARCHAR, player_id VARCHAR, season INTEGER, team VARCHAR, position_group VARCHAR,
                rating DOUBLE, raw_score DOUBLE, plays_counted INTEGER, epa_total DOUBLE, turnovers DOUBLE,
                def_events_score DOUBLE, fg_points DOUBLE
            );
            CREATE TABLE team_game_ol_grades (
                game_id VARCHAR, team VARCHAR, grade DOUBLE
            );
            CREATE TABLE depth_charts (
                dt VARCHAR, team VARCHAR, player_name VARCHAR, gsis_id VARCHAR,
                pos_grp VARCHAR, pos_abb VARCHAR, pos_slot INTEGER, pos_rank INTEGER
            );
            CREATE TABLE injuries (
                season INTEGER, week INTEGER, team VARCHAR, report_primary_injury VARCHAR,
                report_secondary_injury VARCHAR, report_status VARCHAR, practice_primary_injury VARCHAR,
                practice_status VARCHAR, full_name VARCHAR, position VARCHAR, gsis_id VARCHAR
            );
            CREATE TABLE player_game_stats (
                game_id VARCHAR, player_id VARCHAR, player_name VARCHAR, season INTEGER,
                week INTEGER, team VARCHAR, {stats}
            );
            CREATE TABLE schedules (
                game_id VARCHAR, season INTEGER, game_type VARCHAR, week INTEGER,
                gameday VARCHAR, gametime VARCHAR, away_team VARCHAR, home_team VARCHAR,
                away_score INTEGER, home_score INTEGER, away_qb_name VARCHAR,
                home_qb_name VARCHAR, spread_line DOUBLE, total_line DOUBLE,
                roof VARCHAR, surface VARCHAR, temp INTEGER, wind INTEGER,
                stadium VARCHAR, overtime INTEGER, div_game INTEGER,
                away_coach VARCHAR, home_coach VARCHAR
            );
            INSERT INTO schedules
                (game_id, season, game_type, week, gameday, away_team, home_team, away_score, home_score)
            VALUES
                ('2023_01_NE_NYJ', 2023, 'REG', 1, '2023-09-10', 'NE', 'NYJ', 15, 10),
                ('2023_02_BUF_MIA', 2023, 'REG', 2, '2023-09-17', 'BUF', 'MIA', NULL, NULL),
                ('2024_02_BUF_MIA', 2024, 'REG', 2, '2024-09-15', 'BUF', 'MIA', 31, 10),
                ('2024_19_DEN_BUF', 2024, 'WC', 19, '2025-01-12', 'DEN', 'BUF', 7, 31),
                ('2024_20_BUF_BAL', 2024, 'DIV', 20, '2025-01-19', 'BUF', 'BAL', NULL, NULL);

            INSERT INTO rosters
                (player_id, season, week, team, position, jersey_number, headshot_url, player_name, pfr_id)
            VALUES ('fixture-qb', 2024, 2, 'BUF', 'QB', 17,
                    'https://static.www.nfl.com/fixture-qb.png', 'Fixture Quarterback', 'FixtQB00');
            INSERT INTO snap_counts
            VALUES ('2024_02_BUF_MIA', 2024, 'BUF', 'Fixture Quarterback', 'FixtQB00', 'QB', 58, 1, 0, 0, 0, 0);
            INSERT INTO player_game_ratings
            VALUES ('2024_02_BUF_MIA', 'fixture-qb', 2024, 'BUF', 'QB', 8.2, 2, 28, 6, 0, NULL, NULL);
            INSERT INTO team_game_ol_grades VALUES ('2024_02_BUF_MIA', 'BUF', 6.5);
            INSERT INTO depth_charts VALUES
                ('2024-09-16', 'BUF', 'Fixture Quarterback', 'fixture-qb', '11 Personnel', 'QB', 1, 1);
            INSERT INTO injuries VALUES
                (2024, 1, 'BUF', 'Back', NULL, 'Questionable', 'Back', 'Limited', 'Earlier Player', 'WR', 'earlier'),
                (2024, 2, 'BUF', 'Knee', NULL, 'Out', 'Knee', 'Did Not Participate', 'Fixture Injury', 'WR', 'injury');
            INSERT INTO team_season_analytics
                (season, team, games, wins, losses, ties, pf_total, pa_total,
                 off_turnovers_total, def_takeaways_total, ppg, papg)
            VALUES (2024, 'BUF', 1, 1, 0, 0, 31, 10, 0, 1, 31, 10);
            INSERT INTO team_splits
                (team, season, side, split_dim, split_value, sort_order, plays, epa_play)
            VALUES ('BUF', 2024, 'offense', 'game_script', 'trailing', 1, 21, 0.12);
            INSERT INTO player_splits
                (player_id, season, category, split_dim, split_value, sort_order, att, cmp, yards)
            VALUES ('fixture-qb', 2024, 'passing', 'down', '1', 1, 12, 8, 100),
                   ('fixture-qb', 2024, 'rushing', 'down', '1', 1, 4, NULL, 23);
            INSERT INTO player_career_summary
                (player_id, player_name, position, team, pos_group, games, first_season, last_season, pass_yards)
            VALUES ('fixture-comparable', 'Fixture Comparable', 'QB', 'MIA', 'QB', 46, 2018, 2021, 12000);
            INSERT INTO player_comparables VALUES ('fixture-qb', 1, 'fixture-comparable', 0.92);
            INSERT INTO team_power_rankings (season, week, team, rank, net_epa_play)
            VALUES (2024, 2, 'BUF', 1, 0.15);
            INSERT INTO player_game_stats
                (game_id, player_id, player_name, season, week, team, attempts, completions, pass_yards)
            VALUES ('2024_02_BUF_MIA', 'fixture-qb', 'Fixture Quarterback', 2024, 2, 'BUF', 28, 20, 220);
            INSERT INTO plays
                (season, game_id, qtr, game_seconds_remaining, total_away_score, total_home_score,
                 home_wp, posteam, "desc", play_type, play_id, passer_player_id,
                 pass_location, air_yards, passing_yards, complete_pass)
            VALUES (2023, '2023_01_NE_NYJ', 4, 0, 15, 10, 0, 'NE', 'Final play', 'run',
                    1, NULL, NULL, NULL, NULL, NULL),
                   (2024, '2024_02_BUF_MIA', 4, 0, 31, 10, 0, 'BUF', 'Fixture pass', 'pass',
                    2, 'fixture-qb', 'middle', 15, 20, 1);
        """)
    (directory / "release.json").write_text(json.dumps({
        "format_version": 1,
        "kind": "native_nfl_release",
        "created_at": "2025-01-16T15:00:00+00:00",
        "files": {"nfl.duckdb": {
            "bytes": database.stat().st_size,
            "sha256": hashlib.sha256(database.read_bytes()).hexdigest(),
        }},
    }), encoding="utf-8")


if __name__ == "__main__":
    create_release(Path(sys.argv[1]))
