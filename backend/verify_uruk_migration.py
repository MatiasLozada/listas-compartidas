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
    assert version==3, 'Expected a v3 database'
    backup(original,candidate)
    store=Store(candidate)
    assert snapshot(candidate,tables,cols)==(4,tables,cols,before)
    assert store.migration_backup and snapshot(store.migration_backup,tables,cols)==(3,tables,cols,before)
    with store.connect() as db:
        for table,column in [('items','created_by_id'),('items','completed_by_id'),('item_history','actor_id'),('scheduled_events','created_by_id'),('scheduled_completions','completed_by_id'),('scheduled_history','actor_id')]:
            assert not db.execute(f'SELECT 1 FROM {table} WHERE {column} IS NOT NULL').fetchone()
        for table in ('users','auth_sessions','room_memberships','calendar_lists','calendar_events','calendar_responses','calendar_history'):
            assert db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]==0
    assert Store(candidate).migration_backup is None
    return {'source_version':3,'candidate_version':4,'all_previous_rows_preserved':True,
            'counts':{t:len(rows) for t,rows in before.items()},
            'integrity_check':'ok','foreign_key_errors':0,'legacy_actor_ids_unknown':True,'tested_copy_only':True}

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',required=True)
    args=parser.parse_args()
    print(json.dumps(verify(args.source),ensure_ascii=False,indent=2))
