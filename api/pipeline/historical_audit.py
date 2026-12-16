"""Compare historical consumed inputs once, then observe their published versions."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from pipeline.receiving_core_collection import open_core_inputs
from pipeline.receiving_preview import file_sha256
from pipeline.receiving_splits import read_export_bytes
from pipeline.r_runtime import run_r_export
from pipeline.upstream_assets import CORE_ASSETS, asset_version, download_asset, observe_core_assets, validate_asset
from pipeline.upstream_baselines import native_baseline, previous_baselines, valid_baseline, verifier_hash


def _compare(directory, manifest, sha, year, assets, output, rscript, library, download, execute):
    output.mkdir()
    temporary, requested = [], {}
    try:
        for name in ('environment.R', 'renv.lock'):
            (output/name).write_bytes(read_export_bytes(directory, manifest, name, season=year))
        for key, (_, _, _, prefix) in CORE_ASSETS.items():
            consumed = f'{prefix}-{year}.rds'
            published = f'published-{key}-{year}.rds'
            target = output/consumed
            target.write_bytes(read_export_bytes(directory, manifest, consumed, season=year))
            temporary.extend((target, output/published))
            download(assets[key], output/published)
            requested[key] = dict(metadata=assets[key], download_file=published,
                download_sha256=file_sha256(output/published), consumed_file=consumed,
                consumed_sha256=manifest['files'][consumed])
        (output/'upstream-request.json').write_text(json.dumps(dict(season=year, assets=requested)), encoding='utf-8')
        api = Path(__file__).resolve().parents[1]
        execute([str(rscript), '--vanilla', str(api/'r/audit_upstream_inputs.R'), str(output), str(library)],
                cwd=api, env=dict(os.environ, R_LIBS_USER=str(library),
                    NFL_RECEIVING_LIBRARY=str(library), LC_ALL='C'), logfile=output/'audit.log')
        result = json.loads((output/'upstream-result.json').read_bytes())
        if set(result) != set(CORE_ASSETS):
            raise ValueError('Incomplete historical upstream comparison')
        for key, comparison in result.items():
            if (comparison.get('status') not in ('equal', 'different')
                    or type(comparison.get('rows')) is not int or comparison['rows'] <= 0
                    or comparison.get('download_sha256') != requested[key]['download_sha256']
                    or comparison.get('consumed_sha256') != requested[key]['consumed_sha256']):
                raise ValueError('Unbound historical upstream comparison')
        if file_sha256(directory/'run.json') != sha:
            raise ValueError('Historical capture changed during comparison')
        return result
    finally:
        # Delete only the named copies in this call's exclusively created directory.
        # Request/result JSON and logs remain available as diagnostics.
        for path in temporary:
            path.unlink(missing_ok=True)


def audit_inputs(core_inputs, previous_release, output, *, rscript, library, skip=(),
                 observe=None, download=None, execute=None, log=print):
    rscript, library = Path(rscript).resolve(), Path(library).resolve()
    if not rscript.is_file() or not library.is_dir():
        raise ValueError('Provide an existing Rscript and locked R library')
    core = open_core_inputs(Path(core_inputs))
    revision = core.revision()
    output = Path(output).absolute()
    output.mkdir()
    # Older GitHub assets may lack a published digest. Compare their actual
    # downloaded values over HTTPS, binding stable asset ID/size/version instead.
    observe = observe or (lambda year: observe_core_assets(year, require_digest=False))
    download = download or (lambda asset, path: download_asset(asset, path, require_digest=False))
    execute = execute or run_r_export
    saved = previous_baselines(previous_release)
    verifier_revision = verifier_hash('audit_compare')
    checked, changed, versions = [], [], {}
    for year in sorted(set(core.seasons)-set(skip)):
        directory, manifest, sha = core.receiving_run(year)
        assets = observe(year)
        for key, asset in assets.items():
            validate_asset(key, year, asset, require_digest=False)
        current = {key: asset_version(value) for key, value in assets.items()}
        if set(current) != set(CORE_ASSETS):
            raise ValueError('Incomplete historical upstream observation')
        record = saved.get(str(year))
        if not valid_baseline(record, sha, year):
            record = native_baseline(core, year)
        if valid_baseline(record, sha, year) and record['versions'] == current:
            saved[str(year)] = record
            log(f'Upstream[{year}]: previously verified consumed inputs match published versions')
        else:
            log(f'Upstream[{year}]: comparing captured and published RDS values')
            comparisons = _compare(directory, manifest, sha, year, assets, output/str(year),
                                   rscript, library, download, execute)
            if verifier_hash('audit_compare') != verifier_revision:
                raise ValueError('Historical comparison policy changed during audit')
            after = {key: asset_version(value) for key, value in observe(year).items()}
            if after != current:
                raise ValueError(f'Upstream inputs changed during historical comparison for {year}')
            if any(value['status'] == 'different' for value in comparisons.values()):
                changed.append(year)
                saved.pop(str(year), None)
                log(f'Upstream[{year}]: consumed values differ; refresh required')
            else:
                saved[str(year)] = dict(season=year, source_run_sha256=sha, assets=assets,
                    versions=current, comparisons=comparisons, method='audit_compare',
                    verifier_sha256=verifier_revision,
                    checked_at=datetime.now(timezone.utc).isoformat())
                if not valid_baseline(saved[str(year)], sha, year):
                    raise ValueError('Invalid historical baseline certificate')
                log(f'Upstream[{year}]: consumed values match published inputs')
        checked.append(year)
        versions[str(year)] = current
    if core.revision() != revision:
        raise ValueError('Core collection changed during historical audit')
    report = dict(format_version=1, kind='historical_upstream_audit', core_revision=revision,
        checked_seasons=checked, changed_seasons=changed, observed_versions=versions,
        baselines=saved, publication_ready=False)
    (output/'audit.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    return report
