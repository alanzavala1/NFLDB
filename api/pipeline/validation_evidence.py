"""Exact identities for the inputs and outputs of seasonal split validation."""
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import sys

from pipeline.receiving_splits import read_export_bytes
from pipeline.receiving_preview import file_sha256


# Global ratings and career comparisons are checked independently on every run.
TABLES = (
    'plays', 'weekly_player_stats', 'player_game_stats', 'schedules', 'ftn_charting',
    'player_splits', 'receiving_build_preparation', 'receiving_whole_reference',
    'receiving_season_totals', 'passing_build_preparation',
)
OPTIONAL_TABLES = frozenset({'ftn_charting'})


def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                                    separators=(',', ':')).encode()).hexdigest()


def installed_version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None  # Optional engines being absent is also part of the identity.


def policy_identity():
    """Use actual code and installed runtime, independently of release aliases."""
    api = Path(__file__).resolve().parents[1]
    paths = [*api.glob('*.py'), api/'uv.lock', api/'.python-version']
    for folder in ('pipeline', 'schemas', 'services', 'routers', 'automation', 'publication'):
        paths.extend((api/folder).glob('*.py'))
    paths.extend([api/'jobs/validate.py', api/'r/renv.lock', api/'r/.R-version'])
    paths.extend((api/'r').glob('*.R'))
    paths.extend((api/'experiments').glob('*.R'))
    code = hashlib.sha256()
    for path in sorted(set(paths)):
        code.update(path.relative_to(api).as_posix().encode()+b'\0')
        code.update(path.read_bytes().replace(b'\r\n', b'\n')+b'\0')
    return identity(dict(code=code.hexdigest(), python=sys.version,
        system=platform.system(), architecture=platform.machine(),
        packages={name: installed_version(name) for name in ('duckdb', 'pandas', 'numpy', 'pyarrow')},
        configuration={name: os.environ.get(name) for name in
            ('DUCKDB_THREADS', 'DUCKDB_MEMORY_LIMIT', 'OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS')}))


def table_identity(conn, table, season):
    """Hash complete typed rows, including multiplicity, independently of layout."""
    if table not in TABLES:
        raise ValueError('Unsupported seasonal validation table')
    schema = conn.execute(f'DESCRIBE "{table}"').fetchall()
    if not any(row[0] == 'season' for row in schema):
        raise ValueError(f'{table}: missing season column')
    digest = hashlib.sha256(json.dumps(schema, separators=(',', ':')).encode())
    rows = conn.execute(f'SELECT to_json(t) FROM "{table}" t WHERE season=? ORDER BY ALL', [season])
    while batch := rows.fetchmany(1024):
        for (row,) in batch:
            digest.update(row.encode()+b'\n')
    return digest.hexdigest()


def database_identity(conn, season):
    """Bind every stored value read by receiving/passing source replay."""
    if type(season) is not int or season < 1999:
        raise ValueError('Invalid validation season')
    existing = {row[0] for row in conn.execute('SHOW TABLES').fetchall()}
    missing = set(TABLES)-OPTIONAL_TABLES-existing
    if missing:
        raise ValueError(f'Missing seasonal validation tables: {sorted(missing)}')
    return identity({name: table_identity(conn, name, season) if name in existing else None
                     for name in TABLES})


def legacy_bindings(conn, core, passing, season):
    """Legacy metadata binds complete collections, not just seasonal leaves."""
    result = {}
    for table in ('receiving_build_preparation', 'passing_build_preparation'):
        # Validators unconditionally check the metadata schema before any reuse.
        columns = {row[0] for row in conn.execute(f'DESCRIBE "{table}"').fetchall()}
        if 'record' not in columns:
            continue
        rows = conn.execute(f'SELECT record FROM "{table}" WHERE season=?', [season]).fetchall()
        for (raw,) in rows:
            value = json.loads(raw)
            if type(value.get('format_version')) is int and value['format_version'] == 1:
                result['core'] = core.revision()
                if table == 'passing_build_preparation':
                    result['passing'] = passing.revision()
    return result


def capture_identity(directory, manifest, season):
    """Verify actual capture bytes rather than trusting declared file checksums."""
    directory = Path(directory)
    marker = directory/'run.json'
    if marker.is_symlink() or not isinstance(manifest.get('files'), dict) or not manifest['files']:
        raise ValueError('Capture requires a regular completion marker and file inventory')
    before = file_sha256(marker)
    if identity(json.loads(marker.read_bytes())) != identity(manifest):
        raise ValueError('Capture completion differs from the supplied manifest')
    for name in manifest['files']:
        if Path(name).name != name or (directory/name).is_symlink():
            raise ValueError('Capture inventory requires regular local files')
        read_export_bytes(directory, manifest, name, season=season)
    if file_sha256(marker) != before:
        raise ValueError('Capture completion changed during verification')
    return before


def source_identity(core, passing, season):
    """Bind current bytes of the core conversion, receiving and passing captures."""
    core_revision = core.season_revision(season)
    passing_revision = passing.season_revision(season)
    owner = core.owners[season] if hasattr(core, 'owners') else core
    receiving_directory, receiving_manifest, receiving_sha = core.receiving_run(season)
    passing_directory, passing_sha = passing.exports[season]
    passing_manifest = json.loads((passing_directory/'run.json').read_bytes())
    markers = dict(core=capture_identity(owner.directory, owner.manifest, season),
        receiving=capture_identity(receiving_directory, receiving_manifest, season),
        passing=capture_identity(passing_directory, passing_manifest, season))
    if markers['receiving'] != receiving_sha or markers['passing'] != passing_sha:
        raise ValueError('Captured completion changed during validation binding')
    return identity(dict(core=core_revision, passing=passing_revision, markers=markers))
