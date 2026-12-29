"""Verify migration on consistent isolated copies; source is opened read-only."""
import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from backend.store import Store

TABLES = ('rooms', 'boards', 'lists', 'tasks', 'completions', 'events')


def backup(source, destination):
    with closing(sqlite3.connect(Path(source).resolve().as_uri() + '?mode=ro', uri=True)) as src:
        with closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)


def read_rows(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        return {table: [dict(row) for row in db.execute('SELECT * FROM ' + table + ' ORDER BY rowid')] for table in TABLES}


def verify(source, output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    original = output / 'original-consistent.sqlite3'
    candidate = output / 'migrated.sqlite3'
    rollback = output / 'rollback-check.sqlite3'
    backup(source, original)
    before = read_rows(original)
    backup(original, candidate)
    backup(original, rollback)
    store = Store(candidate)
    after = read_rows(candidate)
    for table in TABLES:
        rows = after[table]
        if table == 'boards':
            ids = {r['id'] for r in before[table]}
            rows = [r for r in rows if r['id'] in ids]
        comparable = [{key: row[key] for key in reference} for row, reference in zip(rows, before[table])]
        assert len(rows) == len(before[table]) and comparable == before[table], table + ': changed legacy data'
    with store.connect() as db:
        expected_events = db.execute("""SELECT t.id,b.room_id,t.list_id,t.title,t.recurrence,t.start_date,t.created_at
            FROM tasks t JOIN lists l ON l.id=t.list_id JOIN boards b ON b.id=l.board_id ORDER BY t.id""").fetchall()
        actual_events = db.execute("""SELECT id,room_id,source_list_id,title,recurrence,start_date,created_at
            FROM scheduled_events ORDER BY id""").fetchall()
        assert [tuple(r) for r in expected_events] == [tuple(r) for r in actual_events]
        for old, new, order in [('completions','scheduled_completions','task_id,occurrence_date'), ('events','scheduled_history','id')]:
            a = db.execute('SELECT * FROM ' + old + ' ORDER BY ' + order).fetchall()
            columns = ','.join(r[1] for r in db.execute('PRAGMA table_info(' + old + ')'))
            b = db.execute('SELECT ' + columns + ' FROM ' + new + ' ORDER BY ' + order).fetchall()
            assert [tuple(r) for r in a] == [tuple(r) for r in b], new
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        assert all(row[0] == 'multiple' for row in db.execute('SELECT kind FROM boards'))
    assert read_rows(store.migration_backup) == before
    reopened = Store(candidate)
    assert reopened.migration_backup is None
    assert read_rows(candidate) == after

    # Inject a failure after all schema and data copy operations, before commit.
    with closing(sqlite3.connect(rollback)) as db, db:
        db.executescript("""CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
            CREATE TRIGGER reject_version BEFORE INSERT ON schema_migrations
            BEGIN SELECT RAISE(ABORT,'injected rollback verification'); END;""")
    failed = False
    try:
        Store(rollback)
    except sqlite3.IntegrityError as error:
        assert 'injected rollback verification' in str(error)
        failed = True
    assert failed
    assert read_rows(rollback) == before
    with closing(sqlite3.connect(rollback)) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='scheduled_events'").fetchall() == []
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'

    restored = output / 'restored-v1.sqlite3'
    backup(store.migration_backup, restored)
    assert read_rows(restored) == before
    report = {
        'counts_compared': {table: len(rows) for table, rows in before.items()},
        'legacy_rows_unchanged': True, 'event_fields_and_ids_equal': True,
        'completion_rows_equal': True, 'history_rows_equal': True,
        'integrity_check': 'ok', 'foreign_key_errors': 0,
        'reopen_idempotent': True, 'rollback_after_injected_failure': True,
        'backup_restored_in_separate_copy': True,
        'backup_matches_source': True,
    }
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True)
    parser.add_argument('--output', default=str(Path(__file__).resolve().parents[1] / '.test-data' / ('migration-real-' + uuid4().hex)))
    args = parser.parse_args()
    print(json.dumps(verify(args.source, args.output), ensure_ascii=False, indent=2))
