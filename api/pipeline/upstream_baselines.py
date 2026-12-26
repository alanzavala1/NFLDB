"""Published core-input versions verified against immutable captured RDS values."""
import json
from pathlib import Path

from pipeline.receiving_preview import file_sha256
from pipeline.receiving_splits import read_export_bytes
from pipeline.upstream_assets import CORE_ASSETS, asset_version, validate_asset
from pipeline.upstream_proof import read_upstream_versions


SCOPE = 'native_core_upstream_input_versions'
VERIFIERS = {'native_capture': 'verify_upstream_inputs.R', 'audit_compare': 'audit_upstream_inputs.R'}


def verifier_hash(method):
    return file_sha256(Path(__file__).resolve().parents[1]/'r'/VERIFIERS[method])


def valid_baseline(record, manifest_sha, season):
    try:
        if (not isinstance(record, dict) or type(record.get('season')) is not int
                or record['season'] != season or record.get('source_run_sha256') != manifest_sha
                or set(record.get('assets', {})) != set(CORE_ASSETS)
                or set(record.get('versions', {})) != set(CORE_ASSETS)
                or set(record.get('comparisons', {})) != set(CORE_ASSETS)
                or record.get('verifier_sha256') != verifier_hash(record['method'])):
            return False
        for key in CORE_ASSETS:
            asset = validate_asset(key, season, record['assets'][key], require_digest=record['method'] == 'native_capture')
            check = record['comparisons'][key]
            if (record['versions'][key] != asset_version(asset) or check.get('status') != 'equal'
                    or type(check.get('rows')) is not int or check['rows'] <= 0
                    or not isinstance(check.get('download_sha256'), str) or len(check['download_sha256']) != 64
                    or (asset.get('digest') is not None and check['download_sha256'] != asset['digest'][7:])
                    or not isinstance(check.get('consumed_sha256'), str)
                    or len(check['consumed_sha256']) != 64):
                return False
        return True
    except (KeyError, TypeError, ValueError):
        return False


def previous_baselines(directory):
    from pipeline.releases import verified_report
    if directory is None:
        return {}
    saved = verified_report(directory).get('upstream_baselines', {})
    if (not isinstance(saved, dict) or type(saved.get('format_version')) is not int
            or saved['format_version'] != 1 or saved.get('scope') != SCOPE
            or not isinstance(saved.get('seasons'), dict)):
        return {}
    return saved['seasons']


def native_baseline(core, season):
    directory, manifest, sha = core.receiving_run(season)
    versions = read_upstream_versions(directory, manifest, season)
    if not versions:
        return None
    proof = json.loads(read_export_bytes(directory, manifest, 'upstream-proof.json', season=season))
    comparisons = json.loads(read_export_bytes(directory, manifest, 'upstream-result.json', season=season))
    return dict(season=season, source_run_sha256=sha, versions=versions,
                assets={key: item['metadata'] for key, item in proof['assets'].items()},
                comparisons=comparisons, method='native_capture', verifier_sha256=verifier_hash('native_capture'))


def collect_baselines(core, saved, *, require_complete=False):
    """Keep certificates only while they bind the same consumed source bytes."""
    result, missing = {}, []
    for season in core.seasons:
        directory, manifest, sha = core.receiving_run(season)
        record = saved.get(str(season))
        if not valid_baseline(record, sha, season):
            record = native_baseline(core, season)
        if record is None or not valid_baseline(record, sha, season):
            missing.append(season)
            continue
        for key, (_, _, _, prefix) in CORE_ASSETS.items():
            name = f'{prefix}-{season}.rds'
            if manifest['files'].get(name) != record['comparisons'][key]['consumed_sha256']:
                raise ValueError(f'Upstream baseline uses different consumed bytes for {season}')
            read_export_bytes(directory, manifest, name, season=season)
        result[str(season)] = record
    if require_complete and missing:
        raise ValueError(f'Upstream input versions remain unverified for seasons {missing}')
    return dict(format_version=1, scope=SCOPE, seasons=result, unverified_seasons=missing)


def read_audit(path):
    record = json.loads(Path(path).read_bytes())
    checked, changed = record.get('checked_seasons'), record.get('changed_seasons')
    if (type(record.get('format_version')) is not int or record['format_version'] != 1
            or record.get('kind') != 'historical_upstream_audit' or record.get('publication_ready') is not False
            or not isinstance(record.get('baselines'), dict) or not isinstance(checked, list)
            or not isinstance(changed, list) or any(type(year) is not int or year < 1999 for year in checked)
            or any(type(year) is not int for year in changed)
            or checked != sorted(set(checked)) or changed != sorted(set(changed))
            or not set(changed) <= set(checked)):
        raise ValueError('Invalid historical upstream audit')
    return record
