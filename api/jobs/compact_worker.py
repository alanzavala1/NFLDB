"""Internal copy process; the preparation parent owns replacement and cleanup."""
import argparse
from pathlib import Path

from pipeline.compaction import _copy_database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    args = parser.parse_args()
    _copy_database(args.source, args.destination)


if __name__ == '__main__':
    main()
