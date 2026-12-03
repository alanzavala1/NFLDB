"""Preview or apply metadata-only storage retention; record verified deployments."""
import argparse
import json
import os
from pathlib import Path

from retention.cloud import Cloud, scope
from retention.plans import build_plan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--bucket', required=True)
    parser.add_argument('--region', default='us-central1')
    commands = parser.add_subparsers(dest='command', required=True)
    preview = commands.add_parser('preview')
    preview.add_argument('--output', type=Path, required=True)
    preview.add_argument('--keep-count', type=int, default=3)
    preview.add_argument('--minimum-age-days', type=int, default=7)
    preview.add_argument('--deployment-evidence', type=Path, action='append', default=[])
    apply = commands.add_parser('apply')
    apply.add_argument('--plan', type=Path, required=True)
    record = commands.add_parser('record-deployment')
    record.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'apply' and (os.environ.get('GITHUB_ACTIONS') != 'true'
                                    or os.environ.get('NFL_RETENTION_LOCKED') != '1'):
        raise ValueError('Apply cleanup through the coordinated GitHub retention workflow')
    cloud = Cloud(scope(args.project, args.bucket, args.region))
    if args.command == 'preview':
        result = build_plan(cloud.inventory(evidence=args.deployment_evidence),
                            keep_count=args.keep_count, minimum_age_days=args.minimum_age_days)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(result, stream, sort_keys=True, indent=2, allow_nan=False)
            stream.write('\n')
        print(json.dumps(dict(output=str(args.output), summary=result['summary'], blockers=result['blockers'])))
    elif args.command == 'apply':
        print(json.dumps(cloud.apply(json.loads(args.plan.read_bytes()))))
    else:
        print(json.dumps(cloud.record_deployment(args.evidence)))


if __name__ == '__main__':
    main()
