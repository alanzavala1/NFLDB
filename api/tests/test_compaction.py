"""Compaction preserves query behavior and the original file on failed swaps."""
import hashlib
from pathlib import Path
import subprocess
import sys

import duckdb
import pytest

from pipeline import compaction


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def candidate(tmp_path):
    path = tmp_path / "prepared player’s 'stats'.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute('CREATE SCHEMA analytics')
        conn.execute('CREATE SEQUENCE analytics.record_id START 7')
        conn.execute('CREATE TABLE analytics.players (id INTEGER PRIMARY KEY, name VARCHAR UNIQUE)')
        conn.execute("INSERT INTO analytics.players VALUES (1, 'Receiver A')")
        conn.execute('''CREATE TABLE analytics.stats (
            id BIGINT DEFAULT nextval('analytics.record_id'),
            player INTEGER REFERENCES analytics.players(id),
            yards DOUBLE CHECK (yards >= 0), context JSON, marks INTEGER[]
        )''')
        conn.execute("INSERT INTO analytics.stats (player,yards,context,marks) VALUES (1,40,'{\"down\":3}',[1,NULL,3]),(1,NULL,NULL,NULL)")
        conn.execute('CREATE INDEX yards_lookup ON analytics.stats(yards)')
        conn.execute('CREATE VIEW analytics.totals AS SELECT player, SUM(yards) AS yards FROM analytics.stats GROUP BY player')
        conn.execute('CREATE MACRO analytics.double_yards(yards) AS yards * 2')
        conn.execute('CREATE TABLE duplicates AS SELECT * FROM (VALUES (1), (1), (NULL)) t(value)')
        conn.execute("CREATE TABLE old_refreshes AS SELECT i, md5(i::VARCHAR) AS payload FROM range(100000) t(i)")
        conn.execute('CHECKPOINT')
        conn.execute('DELETE FROM old_refreshes WHERE i % 1000 <> 0')
        conn.execute('CHECKPOINT')
    return path


def test_compaction_preserves_values_schema_constraints_indexes_and_sequence(candidate, monkeypatch):
    monkeypatch.setenv('DUCKDB_THREADS', '4')
    before = candidate.stat().st_size
    result = compaction.compact_candidate(candidate)
    assert result['replaced'] and 0 < result['after_bytes'] < before
    assert result['saved_bytes'] == before - candidate.stat().st_size
    with duckdb.connect(str(candidate)) as conn:
        assert conn.execute('SELECT * FROM analytics.stats ORDER BY id').fetchall() == [
            (7, 1, 40, '{"down":3}', [1, None, 3]), (8, 1, None, None, None),
        ]
        assert conn.execute('SELECT * FROM duplicates ORDER BY value NULLS LAST').fetchall() == [(1,), (1,), (None,)]
        assert conn.execute('SELECT count(*) FROM old_refreshes').fetchone() == (100,)
        assert conn.execute('SELECT * FROM analytics.totals').fetchall() == [(1, 40)]
        assert conn.execute('SELECT analytics.double_yards(20)').fetchone() == (40,)
        assert conn.execute("SELECT nextval('analytics.record_id')").fetchone() == (9,)
        assert conn.execute("SELECT index_name FROM duckdb_indexes() WHERE NOT is_primary AND NOT is_unique").fetchall() == [('yards_lookup',)]
        for sql in ["INSERT INTO analytics.players VALUES (1,'Other')",
                    "INSERT INTO analytics.stats (player,yards) VALUES (99,1)",
                    "INSERT INTO analytics.stats (player,yards) VALUES (1,-1)"]:
            with pytest.raises(duckdb.ConstraintException):
                conn.execute(sql)
    assert not list(candidate.parent.glob('.nfldb-compact-*'))


@pytest.mark.parametrize('stage', ['copy', 'replace'])
def test_failure_keeps_candidate_bytes_and_cleans_staging(candidate, monkeypatch, stage):
    before = digest(candidate)
    if stage == 'copy':
        def fail(source, destination, timeout_seconds):
            destination.write_bytes(b'partial copy')
            raise OSError('disk full')
        monkeypatch.setattr(compaction, '_run_copy', fail)
    else:
        def fail(*args):
            raise OSError('replacement failed')
        monkeypatch.setattr(compaction.os, 'replace', fail)
    with pytest.raises(OSError, match='disk full' if stage == 'copy' else 'replacement failed'):
        compaction.compact_candidate(candidate)
    assert digest(candidate) == before
    assert not list(candidate.parent.glob('.nfldb-compact-*'))


def test_larger_copy_keeps_the_existing_file(candidate, monkeypatch):
    before = digest(candidate)
    def larger(source, destination, timeout_seconds):
        destination.write_bytes(source.read_bytes() + b'larger')
    monkeypatch.setattr(compaction, '_run_copy', larger)
    result = compaction.compact_candidate(candidate)
    assert not result['replaced'] and result['saved_bytes'] == 0
    assert result['before_bytes'] == result['after_bytes'] == candidate.stat().st_size
    assert digest(candidate) == before
    assert not list(candidate.parent.glob('.nfldb-compact-*'))


def test_timeout_kills_real_copy_child_and_preserves_candidate(candidate, monkeypatch, tmp_path):
    original = compaction.subprocess.Popen
    children = []
    marker = tmp_path / 'child-started'
    def delayed(command, **options):
        # Exercise the actual timeout/kill/wait path with a real sleeping child.
        script = 'from pathlib import Path; import sys,time; Path(sys.argv[1]).touch(); time.sleep(30)'
        child = original([sys.executable, '-c', script, str(marker)], **options)
        children.append(child)
        # Wait for a concrete startup signal before beginning the short deadline.
        import time
        deadline = time.monotonic() + 5
        while not marker.exists():
            if child.poll() is not None or time.monotonic() >= deadline:
                child.kill(); child.wait()
                pytest.fail('Copy-test child did not start')
            time.sleep(0.01)
        return child
    monkeypatch.setattr(compaction.subprocess, 'Popen', delayed)
    before = digest(candidate)
    with pytest.raises(subprocess.TimeoutExpired):
        compaction.compact_candidate(candidate, timeout_seconds=0.1)
    assert len(children) == 1 and children[0].poll() is not None
    assert digest(candidate) == before
    assert not list(candidate.parent.glob('.nfldb-compact-*'))


def test_pending_writes_are_refused_without_touching_files(candidate):
    before = digest(candidate)
    wal = Path(f'{candidate}.wal')
    wal.write_bytes(b'pending writer')
    with pytest.raises(RuntimeError, match='pending writes'):
        compaction.compact_candidate(candidate)
    assert digest(candidate) == before and wal.read_bytes() == b'pending writer'
    assert not list(candidate.parent.glob('.nfldb-compact-*'))


@pytest.mark.parametrize('copy_fails', [False, True])
def test_cleanup_warning_preserves_the_copy_outcome(candidate, monkeypatch, caplog, copy_fails):
    original = compaction.TemporaryDirectory
    folders = []

    class CleanupFailure(original):
        def cleanup(self):
            folders.append(self)
            raise PermissionError('temporary file is locked')

    monkeypatch.setattr(compaction, 'TemporaryDirectory', CleanupFailure)
    before = digest(candidate)
    if copy_fails:
        def fail(source, destination, timeout_seconds):
            destination.write_bytes(b'partial copy')
            raise OSError('copy failed')
        monkeypatch.setattr(compaction, '_run_copy', fail)
    try:
        if copy_fails:
            with pytest.raises(OSError, match='copy failed'):
                compaction.compact_candidate(candidate)
            assert digest(candidate) == before
        else:
            result = compaction.compact_candidate(candidate)
            assert result['replaced'] and result['after_bytes'] == candidate.stat().st_size
            with duckdb.connect(str(candidate), read_only=True) as conn:
                assert conn.execute('SELECT count(*) FROM old_refreshes').fetchone() == (100,)
        assert len(folders) == 1 and Path(folders[0].name).is_dir()
        assert 'Compaction staging cleanup failed' in caplog.text
        assert folders[0].name in caplog.text
    finally:
        for folder in folders:
            original.cleanup(folder)
    assert not list(candidate.parent.glob('.nfldb-compact-*'))
