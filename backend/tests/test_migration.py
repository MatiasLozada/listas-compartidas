import sqlite3
from contextlib import closing
import tempfile
import unittest
from unittest.mock import patch
from datetime import date
from pathlib import Path

from backend.store import Store
from backend.tests.legacy_fixture import create_legacy


def snapshot(path):
    with closing(sqlite3.connect(path)) as db, db:
        return {table: db.execute('SELECT ' + columns + ' FROM ' + table + ' ORDER BY rowid').fetchall()
                for table, columns in [('rooms','*'), ('boards','id,room_id,name'), ('lists','*'),
                                       ('tasks','*'), ('completions','*'), ('events','*')]}


class MigrationTest(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2] / '.test-data'
        root.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'legacy.sqlite3'
        create_legacy(self.path)
        self.before = snapshot(self.path)

    def assert_legacy_preserved(self):
        current = snapshot(self.path)
        old_board_ids = {row[0] for row in self.before['boards']}
        current['boards'] = [row for row in current['boards'] if row[0] in old_board_ids]
        self.assertEqual(current, self.before)

    def test_additive_migration_preserves_every_legacy_row(self):
        store = Store(self.path)
        self.assert_legacy_preserved()
        self.assertEqual(snapshot(store.migration_backup), self.before)
        self.assertEqual(store.boards(1)[0]['kind'], 'multiple')
        self.assertEqual([b['name'] for b in store.boards(1) if b['has_legacy_events']], ['Eventos anteriores'])
        rows = store.room_events(1, date(2026,12,24), date(2026,12,31))
        self.assertEqual([r['id'] for r in rows], [7,8,9])
        self.assertEqual(rows[0]['source_list_id'], 5)
        self.assertEqual(rows[0]['source_board_name'], 'Compras')
        self.assertTrue(rows[0]['occurrences'][0]['completed'])
        self.assertEqual(rows[1]['occurrences'][0]['completed_at'], '2026-12-24T12:02:00+00:00')
        self.assertFalse(rows[1]['occurrences'][1]['completed'])
        self.assertEqual([e['completed'] for e in store.history(1,8)], [0,1,1])
        self.assertEqual(store.items(1,5), [])
        self.assertEqual([r['id'] for r in store.room_events(2,date(2026,12,24),date(2026,12,24))], [10])
        with store.connect() as db:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
            self.assertEqual(len(db.execute('SELECT * FROM scheduled_history ORDER BY id').fetchall()), 5)

    def test_reopen_is_idempotent_and_new_state_persists(self):
        store = Store(self.path)
        store.complete(1,8,date(2026,12,25),True)
        item = store.create_item(1,5,'Nuevo elemento')
        mark = store.complete_item(1,item['id'],True)
        new = store.create_event(1,'Nuevo evento','daily',date(2026,12,24))
        self.assertGreater(new['id'],10)
        reopened = Store(self.path)
        self.assertIsNone(reopened.migration_backup)
        self.assertEqual(len(list((self.path.parent/'backups').glob('*.sqlite3'))),1)
        self.assertEqual(len(reopened.history(1,8)),4)
        self.assertEqual(reopened.items(1,5)[0]['completed_at'],mark['completed_at'])
        self.assert_legacy_preserved()

    def test_failure_at_final_step_rolls_back_schema_and_copies(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
                CREATE TRIGGER reject_version BEFORE INSERT ON schema_migrations
                BEGIN SELECT RAISE(ABORT,'injected failure'); END;""")
        with self.assertRaisesRegex(sqlite3.IntegrityError,'injected failure'):
            Store(self.path)
        self.assert_legacy_preserved()
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual([r[1] for r in db.execute('PRAGMA table_info(boards)')],['id','room_id','name'])
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE name='scheduled_events'").fetchall(),[])
            self.assertEqual(db.execute('SELECT * FROM schema_migrations').fetchall(),[])
            db.execute('DROP TRIGGER reject_version')
        store = Store(self.path)
        self.assertEqual(len(store.history(1,8)),3)

    def test_backup_can_be_restored_to_an_isolated_v1_database(self):
        store = Store(self.path)
        restored = self.path.parent/'restored-v1.sqlite3'
        source = sqlite3.connect(store.migration_backup)
        target = sqlite3.connect(restored)
        try:
            source.backup(target)
        finally:
            source.close()
            target.close()
        self.assertEqual(snapshot(restored),self.before)
        with closing(sqlite3.connect(restored)) as db, db:
            self.assertEqual([r[1] for r in db.execute('PRAGMA table_info(boards)')],['id','room_id','name'])
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE name='scheduled_events'").fetchall(),[])
        # The same restored database can be migrated again without losing history.
        self.assertEqual(len(Store(restored).history(1,8)),3)

    def test_v2_to_v3_preserves_existing_items_and_events(self):
        # Produce actual v2 schema (same migration path, skipping only v3).
        with patch('backend.migrations.migrate_authorship'), patch('backend.migrations.migrate_uruk'), patch('backend.migrations.migrate_board_hierarchy'), patch('backend.migrations.migrate_beta'), patch('backend.migrations.migrate_room_owners'), patch('backend.migrations.migrate_item_quantities'), patch('backend.migrations.migrate_item_management'):
            Store(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO items(id,list_id,title,created_at,completed_at) VALUES(1,5,'Pan','2026-12-24T10:00:00+00:00','2026-12-24T11:00:00+00:00')")
            db.execute("INSERT INTO item_history(item_id,completed,changed_at) VALUES(1,1,'2026-12-24T11:00:00+00:00')")
            before = {t: db.execute('SELECT * FROM '+t+' ORDER BY rowid').fetchall() for t in
                      ('items','item_history','scheduled_events','scheduled_completions','scheduled_history')}
        store = Store(self.path)
        with store.connect() as db:
            for table, rows in before.items():
                self.assertEqual([tuple(r)[:len(rows[0])] for r in db.execute('SELECT * FROM '+table+' ORDER BY rowid')], rows)
            self.assertEqual(db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0], 9)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.assertIsNone(store.items(1,5)[0]['created_by'])
        self.assertIsNone(store.items(1,5)[0]['completed_by'])
        self.assertIsNone(store.item_history(1,1)[0]['actor'])
        self.assertTrue(store.migration_backup.is_file())
        with closing(sqlite3.connect(store.migration_backup)) as db:
            self.assertEqual(db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0], 2)
        self.assertIsNone(Store(self.path).migration_backup)

    def test_v7_quantity_defaults_preserve_old_item_and_history(self):
        with patch('backend.migrations.migrate_item_quantities'), patch('backend.migrations.migrate_item_management'):
            Store(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0], 7)
            db.execute("INSERT INTO items(id,list_id,title,created_at,completed_at,created_by) VALUES(1,5,'Pan','start','end','Ana')")
            db.execute("INSERT INTO item_history(item_id,completed,changed_at,actor) VALUES(1,1,'end','Ana')")
        store = Store(self.path)
        item, history = store.items(1,5)[0], store.item_history(1,1)[0]
        self.assertEqual((item['title'], item['created_by'], item['completed'], item['quantity'], item['unit']),
                         ('Pan', 'Ana', True, 1, 'Un'))
        self.assertEqual((history['actor'], history['changed_at'], history['event_type'], history['quantity'], history['unit']),
                         ('Ana', 'end', 'completion', 1, 'Un'))
        with closing(sqlite3.connect(store.migration_backup)) as db:
            self.assertEqual(db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0], 7)
        self.assertIsNone(Store(self.path).migration_backup)

    def test_v8_item_management_upgrade_preserves_quantities_and_history(self):
        with patch('backend.migrations.migrate_item_management'):
            Store(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0], 8)
            db.execute("INSERT INTO items(id,list_id,title,created_at,completed_at,created_by,quantity,unit) VALUES(1,5,'Cafe','start','end','Ana',0.5,'Kg')")
            db.execute("INSERT INTO item_history(item_id,completed,changed_at,actor,quantity,unit,event_type) VALUES(1,1,'end','Ana',0.5,'Kg','completion')")
        upgraded = Store(self.path)
        item = upgraded.items(1,5)[0]
        history = upgraded.item_history(1,1)[0]
        self.assertEqual((item['title'], item['completed'], item['quantity'], item['unit'], item['deleted_at']), ('Cafe', True, 0.5, 'Kg', None))
        self.assertEqual((history['actor'], history['title'], history['quantity'], history['event_type']), ('Ana', None, 0.5, 'completion'))
        self.assertIn('.pre-v9-', upgraded.migration_backup.name)
        with closing(sqlite3.connect(upgraded.migration_backup)) as db:
            self.assertEqual(db.execute('SELECT MAX(version) FROM schema_migrations').fetchone()[0], 8)
        self.assertIsNone(Store(self.path).migration_backup)

    def test_old_task_writers_are_blocked_after_migration(self):
        Store(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            with self.assertRaisesRegex(sqlite3.IntegrityError,'archived'):
                db.execute("UPDATE tasks SET title='Old writer' WHERE id=7")
        self.assert_legacy_preserved()
