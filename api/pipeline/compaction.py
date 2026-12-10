"""Rebuild an owned, closed preparation candidate before release validation."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import duckdb


COPY_TIMEOUT_SECONDS = 300
logger = logging.getLogger(__name__)


def _literal(value: Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _copy_database(source: Path, destination: Path) -> None:
    if destination.exists() or destination.is_symlink() or Path(f'{destination}.wal').exists():
        raise FileExistsError('Compaction output must be a new database')
    config = {
        'memory_limit': os.environ.get('DUCKDB_MEMORY_LIMIT', '1GB'),
        # DuckDB 1.5.6 can insert child rows before referenced rows when this
        # whole-database copy runs in parallel. Keep constraint checks ordered.
        'threads': 1,
        'temp_directory': str(destination.parent / 'spill'),
    }
    with duckdb.connect(':memory:', config=config) as connection:
        connection.execute(f'ATTACH {_literal(source)} AS original (READ_ONLY)')
        if Path(f'{source}.wal').exists():
            raise RuntimeError('Candidate has pending writes; close its writer before compaction')
        connection.execute(f'ATTACH {_literal(destination)} AS compact (READ_WRITE)')
        # DuckDB copies tables, constraints, indexes, sequences, macros and data.
        connection.execute('COPY FROM DATABASE original TO compact')
        connection.execute('CHECKPOINT compact')


def _run_copy(source: Path, destination: Path, timeout_seconds: float) -> None:
    command = [sys.executable, '-m', 'jobs.compact_worker', '--source', str(source),
               '--destination', str(destination)]
    process = subprocess.Popen(command, cwd=Path(__file__).resolve().parents[1])
    try:
        code = process.wait(timeout=timeout_seconds)
    except BaseException:
        # Release every child-owned file handle before removing staging files.
        process.kill()
        process.wait()
        raise
    if code:
        raise subprocess.CalledProcessError(code, command)


def compact_candidate(candidate: Path, *, timeout_seconds: float = COPY_TIMEOUT_SECONDS) -> dict:
    """Replace only this offline candidate, retaining it if rebuilding is larger.

    The caller must own the candidate and have stopped its writer. Any copy or
    replacement failure leaves the candidate intact. Staging cleanup failures
    are reported separately and do not change the copy/replacement outcome.
    Full source/statistical/API validation must run after this step.
    """
    if timeout_seconds <= 0:
        raise ValueError('Compaction timeout must be positive')
    candidate = Path(candidate).absolute()
    if candidate.is_symlink() or not candidate.is_file():
        raise ValueError('Compaction requires a regular candidate database')
    candidate = candidate.resolve()
    if Path(f'{candidate}.wal').exists():
        raise RuntimeError('Candidate has pending writes; close its writer before compaction')
    before = candidate.stat().st_size
    # Same filesystem permits an atomic replacement after DuckDB releases its
    # handles. The published source is never passed to this function by the worker.
    temporary = TemporaryDirectory(prefix='.nfldb-compact-', dir=candidate.parent)
    staging = Path(temporary.name).resolve()
    try:
        if staging.parent != candidate.parent:
            raise RuntimeError('Compaction staging escaped the candidate directory')
        compact = staging / 'candidate.duckdb'
        _run_copy(candidate, compact, timeout_seconds)
        if Path(f'{compact}.wal').exists():
            raise RuntimeError('Compacted candidate still has pending writes')
        after = compact.stat().st_size
        replaced = after < before
        if replaced:
            with compact.open('r+b') as stream:
                os.fsync(stream.fileno())
            os.replace(compact, candidate)
    finally:
        try:
            temporary.cleanup()
        except OSError as error:
            logger.warning('Compaction staging cleanup failed at %s: %s. '
                           'Temporary files may remain; normal candidate validation is still required.',
                           staging, error)
    return {'before_bytes': before, 'after_bytes': min(before, after),
            'saved_bytes': max(0, before - after), 'replaced': replaced}
