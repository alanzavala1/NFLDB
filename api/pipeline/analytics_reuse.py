"""Reuse closed-release seasonal outputs; full release validation remains mandatory."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path


STATE_TABLE = 'seasonal_analytics_preparation'
OUTPUT_TABLES = (
    'team_season_analytics', 'team_power_rankings', 'player_splits', 'defense_splits', 'team_splits',
    'receiving_build_preparation', 'receiving_whole_reference', 'receiving_season_totals',
    'passing_build_preparation',
)
SOURCE_TABLES = ('plays', 'weekly_player_stats', 'schedules', 'ftn_charting')
_STATE_SCHEMA = [('season', 'INTEGER'), ('format_version', 'INTEGER'),
                 ('input_sha256', 'VARCHAR'), ('output_sha256', 'VARCHAR')]


@dataclass
class AnalyticsPlan:
    rebuild: list[int]
    reused: list[int]
    inputs: dict[int, str]


def calculation_revision():
    """Invalidate on calculation/dependency changes, independently of release aliases."""
    api = Path(__file__).resolve().parents[1]
    paths = [*api.glob('*.py'), api / 'uv.lock']
    for directory in ('pipeline', 'schemas', 'services', 'routers'):
        paths.extend((api / directory).glob('*.py'))
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(api).as_posix().encode() + b'\0')
        digest.update(path.read_bytes().replace(b'\r\n', b'\n') + b'\0')
    return digest.hexdigest()


def _schemas(conn):
    tables = {row[0] for row in conn.execute('SHOW TABLES').fetchall()}
    return {name: [(row[0], row[1]) for row in conn.execute(f'DESCRIBE "{name}"').fetchall()]
            for name in (*SOURCE_TABLES, *OUTPUT_TABLES, STATE_TABLE) if name in tables}


def _table_digest(conn, table, season, schema):
    # Native JSON preserves typed values and duplicate rows. Sorted row strings
    # make the digest independent of insertion order and compaction's layout.
    digest = hashlib.sha256(json.dumps(schema, separators=(',', ':')).encode())
    cursor = conn.execute(f'SELECT to_json(t) FROM "{table}" t WHERE season=? ORDER BY ALL', [season])
    while batch := cursor.fetchmany(1024):
        for (row,) in batch:
            digest.update(row.encode() + b'\n')
    return digest.hexdigest()


def _output_digest(conn, season, schemas):
    if any(table not in schemas for table in OUTPUT_TABLES):
        return None
    return hashlib.sha256(json.dumps({
        table: _table_digest(conn, table, season, schemas[table]) for table in OUTPUT_TABLES
    }, sort_keys=True).encode()).hexdigest()


def plan_analytics(conn, seasons, core_inputs, passing_inputs, *, forced=(), log=print):
    """Only source-bound native seasons with intact saved outputs can be reused.

    Core/weekly values are bound by captured leaf manifests and still compared
    to the candidate during every full validation. Schedules and the full
    charting feed have independent fields, so hash their actual seasonal rows.
    """
    schemas = _schemas(conn)
    records = {}
    if schemas.get(STATE_TABLE) == _STATE_SCHEMA:
        records = {year: (version, inputs, outputs) for year, version, inputs, outputs in
                   conn.execute(f'SELECT * FROM {STATE_TABLE}').fetchall()}
    code = calculation_revision()
    source_schemas = {table: schemas.get(table) for table in SOURCE_TABLES}
    rebuild, reused, inputs = [], [], {}
    for season in sorted(set(seasons)):
        independent = {table: _table_digest(conn, table, season, schemas[table]) if table in schemas else None
                       for table in ('schedules', 'ftn_charting')}
        record = dict(code=code, core=core_inputs.season_revision(season),
                      passing=passing_inputs.season_revision(season), schemas=source_schemas,
                      independent=independent)
        inputs[season] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
        saved = records.get(season)
        if (season not in forced and saved is not None and saved[:2] == (1, inputs[season])
                and isinstance(saved[2], str)
                and saved[2] == _output_digest(conn, season, schemas)):
            reused.append(season)
        else:
            rebuild.append(season)
    log(f'Seasonal analytics: rebuild {rebuild}; reuse {reused}; global analytics still rebuild')
    return AnalyticsPlan(rebuild, reused, inputs)


def record_analytics(conn, plan):
    """Write reuse records only after all builders and indexes finish successfully."""
    if not plan.rebuild:
        return
    schemas = _schemas(conn)
    records = [(year, 1, plan.inputs[year], _output_digest(conn, year, schemas)) for year in plan.rebuild]
    if any(record[3] is None for record in records):
        raise RuntimeError('Cannot record seasonal analytics with missing prepared tables')
    conn.execute('BEGIN TRANSACTION')
    try:
        if STATE_TABLE in schemas and schemas[STATE_TABLE] != _STATE_SCHEMA:
            conn.execute(f'DROP TABLE {STATE_TABLE}')
        conn.execute(f'''CREATE TABLE IF NOT EXISTS {STATE_TABLE} (
            season INTEGER PRIMARY KEY, format_version INTEGER NOT NULL,
            input_sha256 VARCHAR NOT NULL, output_sha256 VARCHAR NOT NULL
        )''')
        for record in records:
            conn.execute(f'DELETE FROM {STATE_TABLE} WHERE season=?', [record[0]])
            conn.execute(f'INSERT INTO {STATE_TABLE} VALUES (?,?,?,?)', record)
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
