"""Calendar tests use a synthetic database, never a deployed room."""
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from backend.calendar_lists import CalendarLists, migrate_calendar, migrate_calendar_boards
from backend.store import DomainError


MATIAS = {"id": 11, "username": "mati", "display_name": "Matias"}
OTHER = {"id": 12, "username": "mati2", "display_name": "Matias"}


class SyntheticStore:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()


class CalendarListsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SyntheticStore(Path(self.temp.name) / "test.sqlite3")
        with self.store.connect() as db:
            db.execute("CREATE TABLE rooms(id INTEGER PRIMARY KEY)")
            db.executemany("INSERT INTO rooms VALUES (?)", [(1,), (2,)])
            db.execute("CREATE TABLE boards(id INTEGER PRIMARY KEY, room_id INTEGER REFERENCES rooms(id), name TEXT, kind TEXT)")
            migrate_calendar(db)
            migrate_calendar(db)
            migrate_calendar_boards(db)
        self.calendar = CalendarLists(self.store)
        self.list_id = self.calendar.create_list(1, "Kine", MATIAS)["id"]

    def create(self, title="Kine", start="2028-02-01", end=None,
               recurrence="weekly", weekdays=None, room=1, list_id=None):
        return self.calendar.create_event(
            room, self.list_id if list_id is None else list_id, title,
            start, end, recurrence, weekdays, MATIAS,
        )

    def test_weekdays_leap_month_and_bounds(self):
        event = self.create(start="2028-02-02", end="2028-02-23", weekdays=[2, 0, 2])
        self.assertEqual(event["weekdays"], [0, 2])
        view = self.calendar.month(1, self.list_id, 2028, 2)
        self.assertEqual([o["date"] for o in view["occurrences"]], [
            "2028-02-02", "2028-02-07", "2028-02-09", "2028-02-14",
            "2028-02-16", "2028-02-21", "2028-02-23",
        ])
        self.assertEqual(view["counts"], {"planned": 7, "accepted": 0, "rejected": 0, "pending": 7})
        self.assertEqual(view["events"][0]["title"], "Kine")
        self.assertEqual(self.calendar.month(1, self.list_id, 2028, 3)["occurrences"], [])

    def test_one_time_and_daily_across_month_boundary(self):
        self.create("Daily", "2028-02-28", "2028-03-02", "daily")
        self.create("One", "2028-02-29", recurrence="once")
        self.create("Old", "2028-01-01", recurrence="once")
        feb = self.calendar.month(1, self.list_id, 2028, 2)
        self.assertEqual(feb["counts"]["planned"], 3)
        mar = self.calendar.month(1, self.list_id, 2028, 3)
        self.assertEqual(mar["counts"]["planned"], 2)
        self.assertEqual([v["date"] for v in mar["occurrences"]], ["2028-03-01", "2028-03-02"])

    def test_open_ended_and_default_weekday(self):
        event = self.create(start="2028-02-29")
        self.assertEqual(event["weekdays"], [1])
        view = self.calendar.month(1, self.list_id, 2030, 1)
        self.assertEqual(view["counts"]["planned"], 5)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calendar_responses").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0], 1)

    def test_response_counts_and_attribution(self):
        event_id = self.create(start="2028-02-01", recurrence="daily")["id"]
        initial = self.calendar.set_response(1, event_id, "2028-02-01", "pending", MATIAS)
        self.assertIsNone(initial["changed_by_id"])
        self.assertEqual(self.calendar.history(1, event_id, "2028-02-01"), [])
        response = self.calendar.set_response(1, event_id, "2028-02-01", "accepted", MATIAS)
        self.assertEqual(response["changed_by"], "Matias (@mati)")
        self.assertEqual(response["changed_by_id"], 11)
        self.assertEqual(self.calendar.set_response(1, event_id, "2028-02-01", "accepted", OTHER), response)
        self.calendar.set_response(1, event_id, "2028-02-02", "rejected", OTHER)
        self.assertEqual(self.calendar.month(1, self.list_id, 2028, 2)["counts"],
                         {"planned": 29, "accepted": 1, "rejected": 1, "pending": 27})
        self.calendar.set_response(1, event_id, "2028-02-01", "rejected", OTHER)
        self.calendar.set_response(1, event_id, "2028-02-01", "pending", MATIAS)
        history = self.calendar.history(1, event_id, "2028-02-01")
        self.assertEqual([h["status"] for h in history], ["pending", "rejected", "accepted"])
        self.assertEqual([h["actor_id"] for h in history], [11, 12, 11])
        self.assertEqual([h["actor"] for h in history], ["Matias (@mati)", "Matias (@mati2)", "Matias (@mati)"])
        reopened = CalendarLists(SyntheticStore(self.store.path))
        self.assertEqual(reopened.month(1, self.list_id, 2028, 2)["counts"],
                         {"planned": 29, "accepted": 0, "rejected": 1, "pending": 28})

    def test_cross_room_scope(self):
        event_id = self.create(weekdays=[0])["id"]
        self.assertEqual(self.calendar.list(2), [])
        for action in [
            lambda: self.calendar.create_list(99, "Bad", MATIAS),
            lambda: self.create(room=2),
            lambda: self.calendar.month(2, self.list_id, 2028, 2),
            lambda: self.calendar.set_response(2, event_id, "2028-02-07", "accepted", OTHER),
            lambda: self.calendar.history(2, event_id, "2028-02-07"),
        ]:
            with self.assertRaises(DomainError):
                action()

    def test_validation(self):
        invalid = [
            lambda: self.calendar.create_list(1, " ", MATIAS),
            lambda: self.calendar.create_list(1, "Not logged in", {}),
            lambda: self.create(title=" "),
            lambda: self.create(start="2028-02-30"),
            lambda: self.create(start="20280201"),
            lambda: self.create(end="2028-01-01"),
            lambda: self.create(recurrence="monthly"),
            lambda: self.create(weekdays=[7]),
            lambda: self.create(weekdays=[True]),
            lambda: self.create(recurrence="daily", weekdays=[0]),
            lambda: self.calendar.month(1, self.list_id, 2028, 13),
        ]
        event_id = self.create(weekdays=[0])["id"]
        invalid.extend([
            lambda: self.calendar.set_response(1, event_id, "2028-02-08", "accepted", MATIAS),
            lambda: self.calendar.set_response(1, event_id, "2028-02-07", "done", MATIAS),
            lambda: self.calendar.history(1, event_id, "2028-02-08"),
        ])
        for action in invalid:
            with self.assertRaises(DomainError):
                action()


if __name__ == "__main__":
    unittest.main()
