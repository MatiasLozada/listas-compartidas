"""Controlled local upgrade. Run only after stopping all older backends."""
import argparse
import json
import socket
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from backend.check_migration import backup, read_rows
from backend.store import Store


def require_stopped(port):
    with socket.socket() as client:
        client.settimeout(1)
        if client.connect_ex(('127.0.0.1', port)) == 0:
            raise RuntimeError('El puerto del backend sigue ocupado. No se migra.')


def upgrade(path, port=8000):
    path = Path(path).resolve()
    if not path.is_file():
        raise RuntimeError('La base indicada no existe. No se creará una base vacía.')
    require_stopped(port)
    with closing(sqlite3.connect(path, timeout=2)) as guard:
        guard.execute('BEGIN IMMEDIATE')
        try:
            if guard.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Integridad de origen inválida. Se detuvo la operación.')
            has_version = guard.execute("SELECT name FROM sqlite_master WHERE name='schema_migrations'").fetchone()
            if has_version and guard.execute('SELECT COALESCE(MAX(version),0) FROM schema_migrations').fetchone()[0] >= 2:
                raise RuntimeError('La base ya está migrada. Se detuvo para revisión.')
            before = read_rows(path)
            directory = path.parent/'backups'
            directory.mkdir(exist_ok=True)
            name = 'controlled-pre-v2-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid4().hex
            snapshot = directory/(name + '.sqlite3')
            backup(path, snapshot)
            assert read_rows(snapshot) == before, 'El respaldo no coincide con el origen'
            with closing(sqlite3.connect(snapshot.as_uri() + '?mode=ro', uri=True)) as db:
                assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
                assert not db.execute('PRAGMA foreign_key_check').fetchall()
        finally:
            guard.rollback()
    require_stopped(port)
    store = Store(path)
    after = read_rows(path)
    for table in before:
        rows = after[table]
        if table == 'boards':
            ids = {r['id'] for r in before[table]}
            rows = [r for r in rows if r['id'] in ids]
        assert len(before[table]) == len(rows), table + ': cantidad alterada'
        assert [{key: row[key] for key in ref} for row, ref in zip(rows, before[table])] == before[table], table + ': datos alterados'
    with store.connect() as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        assert db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0] == 6
        expected = db.execute("""SELECT t.id,b.room_id,t.list_id,t.title,t.recurrence,t.start_date,t.created_at
            FROM tasks t JOIN lists l ON l.id=t.list_id JOIN boards b ON b.id=l.board_id ORDER BY t.id""").fetchall()
        actual = db.execute("""SELECT id,room_id,source_list_id,title,recurrence,start_date,created_at
            FROM scheduled_events ORDER BY id""").fetchall()
        assert [tuple(r) for r in actual] == [tuple(r) for r in expected]
        for old, new, order in [('completions','scheduled_completions','task_id,occurrence_date'), ('events','scheduled_history','id')]:
            assert [tuple(r) for r in db.execute('SELECT * FROM ' + old + ' ORDER BY ' + order)] == [
                tuple(r) for r in db.execute('SELECT ' + ','.join(c[1] for c in db.execute('PRAGMA table_info(' + old + ')')) + ' FROM ' + new + ' ORDER BY ' + order)]
    assert read_rows(store.migration_backup) == before
    report = {'backup_matches_source': True, 'migration_backup_matches_source': True,
              'counts_preserved': {key: len(rows) for key, rows in before.items()},
              'schema_version_matches_expected': True, 'integrity_check': 'ok', 'foreign_key_errors': 0,
              'legacy_rows_unchanged': True, 'event_data_and_history_equal': True}
    report_path = directory/(name + '.json')
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    upgrade(args.db, args.port)
