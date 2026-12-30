import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import date
from backend.store import Store, DomainError
from backend.calendar_lists import CalendarLists
from backend.verify_uruk_migration import snapshot

ACTOR = {"id": 1, "username": "mati", "display_name": "Matias"}


class HierarchyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "fixture.sqlite3"

    def assert_migration(self, version):
        before_version, tables, columns, before = snapshot(self.db)
        self.assertEqual(before_version, version)
        store = Store(self.db)
        self.assertEqual(snapshot(store.migration_backup, tables, columns), (version,tables,columns,before))
        after_version, _, _, after = snapshot(self.db, tables, columns)
        self.assertEqual(after_version, 9)
        ids = {r[0] for r in before["boards"]}
        after["boards"] = [r for r in after["boards"] if r[0] in ids]
        self.assertEqual(after, before)
        self.assertIsNone(Store(self.db).migration_backup)
        return store

    def test_v4_to_v5_migrates_real_data(self):
        with patch('backend.migrations.migrate_board_hierarchy'), patch('backend.migrations.migrate_beta'), patch('backend.migrations.migrate_room_owners'), patch('backend.migrations.migrate_item_quantities'), patch('backend.migrations.migrate_item_management'):
            store = Store(self.db)
        room = store.create_room("Sala")
        # v4 old rows are created directly because current methods require v5 markers.
        with store.connect() as db:
            db.execute("INSERT INTO boards(room_id,name,kind) VALUES (?,?,?)", (room["id"], "Compras", "simple"))
            db.execute("INSERT INTO scheduled_events(room_id,title,recurrence,start_date,created_at) VALUES (?,?,?,?,?)", (room["id"], "Anterior", "once", "2028-02-02", "old"))
            db.execute("INSERT INTO calendar_lists(id,room_id,name,created_at,created_by,created_by_id) VALUES (42,?,?,?,?,?)", (room["id"], "Kine", "old", "Matias (@mati)", 1))
            db.execute("INSERT INTO calendar_events(id,list_id,title,start_date,recurrence,weekdays,created_at,created_by,created_by_id) VALUES (51,42,'Kine','2028-02-02','weekly','[0,2]','old','Matias (@mati)',1)")
            db.execute("INSERT INTO calendar_responses VALUES (51,'2028-02-02','accepted','old','Matias (@mati)',1)")
            db.execute("INSERT INTO calendar_history VALUES (61,51,'2028-02-02','accepted','old','Matias (@mati)',1)")
        upgraded = self.assert_migration(4)
        boards = upgraded.boards(room["id"])
        migrated = next(b for b in boards if b["name"] == "Kine")
        self.assertEqual(migrated["kind"], "calendarized")
        self.assertIs(next(b for b in boards if b["name"] == "Eventos anteriores")["has_legacy_events"], True)
        calendar = CalendarLists(upgraded)
        self.assertEqual(calendar.list(room["id"], migrated["id"])[0]["id"], 42)
        result = calendar.month(room["id"],42,2028,2)
        self.assertEqual(result["counts"]["accepted"],1)
        self.assertEqual(result["events"][0]["id"],51)
        self.assertEqual(calendar.history(room["id"],51,"2028-02-02")[0]["actor_id"],1)

    def test_v3_to_v5_and_fresh(self):
        with patch('backend.migrations.migrate_uruk'), patch('backend.migrations.migrate_board_hierarchy'), patch('backend.migrations.migrate_beta'), patch('backend.migrations.migrate_room_owners'), patch('backend.migrations.migrate_item_quantities'), patch('backend.migrations.migrate_item_management'):
            store = Store(self.db)
        room = store.create_room("Sala")
        with store.connect() as db:
            db.execute("INSERT INTO scheduled_events(room_id,title,recurrence,start_date,created_at) VALUES (?,?,?,?,?)", (room["id"],"Antes","once","2028-02-02","old"))
        upgraded = self.assert_migration(3)
        self.assertTrue(upgraded.boards(room["id"])[0]["has_legacy_events"])
        fresh = Store(Path(self.temp.name)/"fresh.sqlite3")
        one, two = fresh.create_room("one"), fresh.create_room("two")
        board = fresh.create_board(one["id"], "Rutina", "calendarized")
        self.assertEqual(board["kind"],"calendarized")
        self.assertFalse(board["has_legacy_events"])
        normal = fresh.create_board(one["id"],"normal","multiple")
        cal = CalendarLists(fresh)
        first = cal.create_list(one["id"],"Kine", ACTOR,board["id"])
        second = cal.create_list(one["id"],"Compras", ACTOR,board["id"])
        compat = cal.create_list(one["id"],"Viejo", ACTOR)
        self.assertEqual([c["id"] for c in cal.list(one["id"],board["id"])],[first["id"],second["id"]])
        self.assertNotEqual(compat["board_id"],board["id"])
        for fn in [
            lambda: cal.list(two["id"],board["id"]),
            lambda: cal.create_list(two["id"],"bad",ACTOR,board["id"]),
            lambda: cal.create_list(one["id"],"bad",ACTOR,normal["id"]),
            lambda: fresh.create_list(one["id"],board["id"],"not allowed"),
        ]:
            with self.assertRaises(DomainError):
                fn()


if __name__ == "__main__":
    unittest.main()
