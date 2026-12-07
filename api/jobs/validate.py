"""Read-only validation of a specified prepared database; never repairs or publishes."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

from automation.timing import stage_timer

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--core-inputs', type=Path,
                        help='Run full receiving checks against bound captures; native release also requires --passing-inputs')
    parser.add_argument('--passing-inputs', type=Path,
                        help='Run source-bound native passing replay; requires --core-inputs')
    parser.add_argument('--record-evidence', action='store_true',
                        help='Record exact seasonal evidence after all validation succeeds')
    parser.add_argument('--previous-release', type=Path,
                        help='Verified prior release whose unchanged seasonal evidence may be reused')
    parser.add_argument('--force-replay', type=int, nargs='+', default=[],
                        help='Seasons that require fresh source replay even if evidence matches')
    parser.add_argument('--full-replay', action='store_true',
                        help='Audit every season; ignore prior successful replay evidence')
    args = parser.parse_args(argv)
    if args.passing_inputs is not None and args.core_inputs is None:
        raise ValueError('Passing exports require captured core inputs')
    evidence_requested = args.record_evidence or args.previous_release is not None or args.force_replay or args.full_replay
    if evidence_requested and (args.core_inputs is None or args.passing_inputs is None):
        raise ValueError('Seasonal evidence requires both captured core and passing inputs')
    path = args.database.resolve()
    if not path.is_file() or Path(f'{path}.wal').exists():
        raise RuntimeError('Validation requires an existing database with no pending WAL')
    os.environ['NFL_DB_PATH'] = str(path)
    os.environ['NFL_DB_READ_ONLY'] = '1'
    import database
    if Path(database.DB_PATH).resolve() != path or database._conn is not None:
        raise RuntimeError('Run validation in a fresh process configured for the candidate')
    try:
        from pipeline.validation import validate_snapshot
        from pipeline.api_checks import check_api
        conn = database.get_connection()
        options = {}
        if args.core_inputs is not None:
            from pipeline.receiving_core_collection import open_core_inputs
            options = {'receiving_inputs': open_core_inputs(args.core_inputs),
                       'log': lambda message: print(message, file=sys.stderr)}
        if args.passing_inputs is not None:
            from pipeline.passing_inputs import PassingInputs
            options['passing_inputs'] = PassingInputs(args.passing_inputs)
        diagnostic = lambda message: print(message, file=sys.stderr)
        reuse = None
        if evidence_requested:
            from pipeline.validation_reuse import ValidationReuse
            reuse = ValidationReuse(conn, options['receiving_inputs'], options['passing_inputs'],
                previous_release=args.previous_release, forced=args.force_replay,
                audit=args.full_replay, log=diagnostic)
            options['reuse'] = reuse
        with stage_timer('Validate snapshot statistics', log=diagnostic):
            report = validate_snapshot(conn, **options)
        with stage_timer('Validate API responses', log=diagnostic):
            report['api_requests'] = asyncio.run(check_api(conn, report['played_seasons']))
        if reuse is not None:
            with stage_timer('Seal seasonal validation evidence', log=diagnostic):
                report['validation_evidence'] = reuse.seal(report['played_seasons'])
        print(json.dumps(report, sort_keys=True))
    finally:
        database.close_connection()


if __name__ == '__main__':
    main()
