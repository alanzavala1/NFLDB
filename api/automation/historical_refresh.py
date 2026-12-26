"""Prepare only corrected historical leaves; preserve unchanged captured history."""
from automation.timing import stage_timer


def refresh_historical(workspace, seasons, fresh_core, passing, runtime, run, log=print):
    if seasons != sorted(set(seasons)) or any(type(year) is not int or year < 1999 for year in seasons):
        raise ValueError('Historical refresh seasons must be sorted unique years')
    bundles, exports = [fresh_core], [passing]
    for year in seasons:
        target = workspace/'historical-refresh'/str(year)
        target.mkdir(parents=True)
        with stage_timer(f'Refresh corrected historical season {year}', log=log):
            run('jobs.capture_core', '--season', year, '--output', target/'fresh', *runtime)
            run('jobs.passing_preview', '--core-inputs', target/'fresh/core', '--season', year,
                '--exports', target/'passing', *runtime)
        bundles.append(target/'fresh/core')
        exports.append(target/'passing')
    if seasons:
        fresh_core = workspace/'fresh-core-index'
        run('jobs.receiving_core_inputs', '--bundles', *bundles, '--output', fresh_core)
    return fresh_core, exports
