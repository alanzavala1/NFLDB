"""Offline refresh: isolated candidate, stable observed marks, immutable bundle."""
from pathlib import Path

import duckdb

from automation.timing import stage_timer
from pipeline.refresh_tracking import acknowledged_watermarks
from pipeline.releases import create_release
from pipeline.snapshots import prepare_candidate, check_preparation
from pipeline.source_results import SourceOutcome
from pipeline.receiving_core_collection import open_core_inputs
from pipeline.upstream_proof import read_upstream_versions


def capture_versions(core_inputs, seasons):
    inputs = open_core_inputs(Path(core_inputs))
    return {year: read_upstream_versions(*inputs.receiving_run(year)[:2], year) for year in seasons}


def prepare_refresh_release(source, candidate, output, seasons, *, core_inputs, passing_inputs,
                            previous_watermarks, observe, log=print, mode=None, previous_release=None):
    """No publication or mutation of previous marks. Select the bundle separately.

    Reuse only seasonal outputs whose inputs, code and saved rows still match.
    Global analytics, database checks and API checks always run.
    """
    seasons = sorted(set(seasons))
    if mode not in (None, 'routine', 'audit', 'rebuild'):
        raise ValueError('Choose routine, audit or rebuild refresh mode')
    before = {year: observe(year) for year in seasons}
    with stage_timer('Prepare release candidate', log=log):
        analytics = {'rebuild_all_analytics': True} if mode == 'rebuild' else {'incremental_analytics': True}
        prepared = prepare_candidate(Path(source), Path(candidate), seasons, log=log,
                                     core_inputs=Path(core_inputs), passing_inputs=Path(passing_inputs),
                                     validate=False, **analytics)
    with duckdb.connect(str(prepared), read_only=True) as conn:
        record = check_preparation(conn, seasons)
    outcomes = [SourceOutcome(**value) for value in record['source_outcomes']]
    versions = capture_versions(core_inputs, seasons)
    marks = dict(previous_watermarks)
    for year in seasons:
        after = observe(year)
        marks = acknowledged_watermarks(marks, year, before[year], after, outcomes,
                                       captured_core=True, core_versions=versions[year])
    with stage_timer('Validate and package release', log=log):
        options = {}
        if mode is not None:
            options = dict(record_evidence=True, previous_release=previous_release,
                           forced=seasons, full_replay=mode in ('audit', 'rebuild'))
        manifest = create_release(prepared, output, core_inputs=core_inputs, passing_inputs=passing_inputs,
                                  watermarks=marks, **options)
    log(f'Validated release bundle: {output}; current release selection is unchanged')
    return manifest
