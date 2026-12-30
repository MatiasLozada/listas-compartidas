"""Read-only source verification. Upgrade a consistent copy, compare all old rows."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4
from backend.check_migration import backup
from backend.store import Store

def snapshot(path, tables=None, columns=None):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        version=db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0]
        tables=tables or [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name!='schema_migrations' ORDER BY name")]
        columns=columns or {t:[r[1] for r in db.execute('PRAGMA table_info('+t+')')] for t in tables}
        rows={t:db.execute('SELECT '+','.join(columns[t])+' FROM '+t+' ORDER BY rowid').fetchall() for t in tables}
        return version,tables,columns,rows

def verify(path):
    path=Path(path).resolve()
    if not path.is_file(): raise RuntimeError('Source database does not exist.')
    folder=Path(__file__).resolve().parents[1]/'.test-data'/('uruk-migration-'+uuid4().hex)
    folder.mkdir(parents=True)
    original=folder/'original.sqlite3'
    candidate=folder/'candidate.sqlite3'
    backup(path,original)
    version,tables,cols,before=snapshot(original)
    assert version in (3,4,5,6), 'Expected v3–v6 database'
    backup(original,candidate)
    store=Store(candidate)
    after_version,_,_,after=snapshot(candidate,tables,cols)
    assert after_version==8
    old_board_ids={r[0] for r in before['boards']}
    after['boards']=[r for r in after['boards'] if r[0] in old_board_ids]
    assert after==before
    assert store.migration_backup and snapshot(store.migration_backup,tables,cols)==(version,tables,cols,before)
    with store.connect() as db:
        if version < 7:
            assert db.execute('SELECT COUNT(*) FROM room_owners').fetchone()[0] == 0
        if version==3:
            for table,column in [('items','created_by_id'),('items','completed_by_id'),('item_history','actor_id'),('scheduled_events','created_by_id'),('scheduled_completions','completed_by_id'),('scheduled_history','actor_id')]:
                assert not db.execute(f'SELECT 1 FROM {table} WHERE {column} IS NOT NULL').fetchone()
            for table in ('users','auth_sessions','room_memberships','calendar_lists','calendar_events','calendar_responses','calendar_history'):
                assert db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]==0
        assert not db.execute('''SELECT 1 FROM calendar_lists l LEFT JOIN boards b ON b.id=l.board_id
            LEFT JOIN calendar_boards cb ON cb.board_id=b.id
            WHERE cb.board_id IS NULL OR b.room_id!=l.room_id OR (? < 5 AND b.name!=l.name)''', (version,)).fetchone()
        assert not db.execute('''SELECT 1 FROM scheduled_events e WHERE NOT EXISTS(
            SELECT 1 FROM boards b JOIN calendar_boards cb ON cb.board_id=b.id
            WHERE b.room_id=e.room_id AND cb.has_legacy_events=1)''').fetchone()
    assert Store(candidate).migration_backup is None
    return {'source_version':version,'candidate_version':8,'all_previous_rows_preserved':True,
            'counts':{t:len(rows) for t,rows in before.items()},
            'integrity_check':'ok','foreign_key_errors':0,'legacy_actor_ids_preserved':True,'tested_copy_only':True}

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',required=True)
    args=parser.parse_args()
    print(json.dumps(verify(args.source),ensure_ascii=False,indent=2))
