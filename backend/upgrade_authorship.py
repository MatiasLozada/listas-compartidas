"""Verify v5 on an isolated backup, optionally upgrade a stopped local v2 database."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4
from backend.check_migration import backup
from backend.store import Store
from backend.upgrade_local import require_stopped

TABLES = ('rooms','boards','lists','tasks','completions','events','items','item_history',
          'scheduled_events','scheduled_completions','scheduled_history')

def snapshot(path, columns=None):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        version=db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0]
        cols=columns or {t:[r[1] for r in db.execute('PRAGMA table_info('+t+')')] for t in TABLES}
        rows={t:db.execute('SELECT '+','.join(cols[t])+' FROM '+t+' ORDER BY rowid').fetchall() for t in TABLES}
        return version,cols,rows

def assert_upgraded(path, cols, before):
    version, _, rows = snapshot(path, cols)
    assert version == 5
    ids = {r[0] for r in before['boards']}
    rows['boards'] = [r for r in rows['boards'] if r[0] in ids]
    assert rows == before


def verify_then_upgrade(path, apply=False, port=8000):
    path=Path(path).resolve()
    if not path.is_file():
        raise RuntimeError('Source database does not exist.')
    if apply: require_stopped(port)
    folder=path.parent/'backups' if apply else Path(__file__).resolve().parents[1]/'.test-data'
    folder.mkdir(exist_ok=True)
    original=folder/('verified-pre-v5-'+uuid4().hex+'.sqlite3')
    candidate=folder/('candidate-v5-'+uuid4().hex+'.sqlite3') if not apply else Path(__file__).resolve().parents[1]/'.test-data'/('candidate-v5-'+uuid4().hex+'.sqlite3')
    backup(path,original)
    version,cols,before=snapshot(original)
    if version != 2: raise RuntimeError('Only a v2 source may be upgraded here.')
    backup(original,candidate)
    store=Store(candidate)
    assert_upgraded(candidate,cols,before)
    with store.connect() as db:
        for table, column in [('items','created_by'),('items','completed_by'),('item_history','actor'),
                              ('scheduled_events','created_by'),('scheduled_completions','completed_by'),('scheduled_history','actor')]:
            assert not db.execute(f'SELECT 1 FROM {table} WHERE {column} IS NOT NULL').fetchone()
    if apply:
        require_stopped(port)
        assert snapshot(path,cols)==(2,cols,before), 'Source changed during verification; stop and retry.'
        actual=Store(path)
        assert_upgraded(path,cols,before)
        assert actual.migration_backup and snapshot(actual.migration_backup,cols)==(2,cols,before)
    return {'source_version':version,'verified_version':5,'live_upgraded':apply,
            'counts_preserved':{t:len(rows) for t,rows in before.items()},
            'integrity_check':'ok','foreign_key_errors':0,'old_authors_unknown':True,
            'backup':str(original),'candidate':str(candidate)}

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--db',required=True)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--port',type=int,default=8000)
    args=parser.parse_args()
    report=verify_then_upgrade(args.db,args.apply,args.port)
    print(json.dumps(report,ensure_ascii=False,indent=2))
