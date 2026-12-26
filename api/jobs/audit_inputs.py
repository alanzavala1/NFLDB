"""Verify historical captured inputs against their current published versions."""
import argparse
from pathlib import Path

from pipeline.historical_audit import audit_inputs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('core-inputs', 'previous-release', 'output', 'rscript', 'r-library'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--skip', type=int, nargs='*', default=[])
    args = parser.parse_args(argv)
    audit_inputs(args.core_inputs, args.previous_release, args.output, rscript=args.rscript,
                 library=args.r_library, skip=args.skip)


if __name__ == '__main__':
    main()
