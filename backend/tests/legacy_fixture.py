"""Frozen v1 schema and data, independent of the current migration."""
import sqlite3
from contextlib import closing

SCHEMA = """
CREATE TABLE rooms (id INTEGER PRIMARY KEY, name TEXT NOT NULL, code TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
CREATE TABLE boards (id INTEGER PRIMARY KEY, room_id INTEGER NOT NULL REFERENCES rooms(id), name TEXT NOT NULL);
CREATE TABLE lists (id INTEGER PRIMARY KEY, board_id INTEGER NOT NULL REFERENCES boards(id), name TEXT NOT NULL);
CREATE TABLE tasks (id INTEGER PRIMARY KEY, list_id INTEGER NOT NULL REFERENCES lists(id), title TEXT NOT NULL,
 recurrence TEXT NOT NULL CHECK(recurrence IN ('once','daily','weekly')), start_date TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE completions (task_id INTEGER NOT NULL REFERENCES tasks(id), occurrence_date TEXT NOT NULL, completed_at TEXT,
 PRIMARY KEY(task_id, occurrence_date));
CREATE TABLE events (id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id), occurrence_date TEXT NOT NULL,
 completed INTEGER NOT NULL, changed_at TEXT NOT NULL);
"""


def create_legacy(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.executemany('INSERT INTO rooms VALUES (?,?,?,?)', [(1,'Casa','LEGACYCODE','2026-12-20T12:00:00+00:00'), (2,'Otra','OTHERCODE2','2026-12-20T12:00:00+00:00')])
        db.executemany('INSERT INTO boards VALUES (?,?,?)', [(3,1,'Compras'), (4,2,'Privado')])
        db.executemany('INSERT INTO lists VALUES (?,?,?)', [(5,3,'Pendientes'), (6,4,'Otra lista')])
        db.executemany('INSERT INTO tasks VALUES (?,?,?,?,?,?)', [
            (7,5,'Puntual anterior','once','2026-12-24','2026-12-20T12:00:00+00:00'),
            (8,5,'Diaria anterior','daily','2026-12-24','2026-12-20T12:00:00+00:00'),
            (9,5,'Semanal anterior','weekly','2026-12-24','2026-12-20T12:00:00+00:00'),
            (10,6,'De otra sala','once','2026-12-24','2026-12-20T12:00:00+00:00')])
        db.executemany('INSERT INTO completions VALUES (?,?,?)', [
            (7,'2026-12-24','2026-12-24T12:01:00+00:00'),
            (8,'2026-12-24','2026-12-24T12:02:00+00:00'), (8,'2026-12-25',None),
            (9,'2026-12-31','2026-12-24T12:05:00+00:00')])
        db.executemany('INSERT INTO events VALUES (?,?,?,?,?)', [
            (11,7,'2026-12-24',1,'2026-12-24T12:01:00+00:00'),
            (12,8,'2026-12-24',1,'2026-12-24T12:02:00+00:00'),
            (13,8,'2026-12-25',1,'2026-12-24T12:03:00+00:00'),
            (14,8,'2026-12-25',0,'2026-12-24T12:04:00+00:00'),
            (15,9,'2026-12-31',1,'2026-12-24T12:05:00+00:00')])
