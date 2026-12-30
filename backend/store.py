"""Domain layer independent of HTTP. Calendar dates are ISO dates; timestamps UTC."""
from math import isfinite
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from backend.migrations import migrate


class DomainError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS rooms (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                    code TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS boards (
                    id INTEGER PRIMARY KEY, room_id INTEGER NOT NULL REFERENCES rooms(id), name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS lists (
                    id INTEGER PRIMARY KEY, board_id INTEGER NOT NULL REFERENCES boards(id), name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY, list_id INTEGER NOT NULL REFERENCES lists(id), title TEXT NOT NULL,
                    recurrence TEXT NOT NULL CHECK(recurrence IN ('once','daily','weekly')),
                    start_date TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS completions (
                    task_id INTEGER NOT NULL REFERENCES tasks(id), occurrence_date TEXT NOT NULL,
                    completed_at TEXT, PRIMARY KEY(task_id, occurrence_date));
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
                    occurrence_date TEXT NOT NULL, completed INTEGER NOT NULL, changed_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS boards_room ON boards(room_id);
                CREATE INDEX IF NOT EXISTS lists_board ON lists(board_id);
                CREATE INDEX IF NOT EXISTS tasks_list ON tasks(list_id);
                CREATE INDEX IF NOT EXISTS events_task ON events(task_id, occurrence_date);
            """)

        with self.connect() as db:
            self.migration_backup = migrate(db, self.path)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_room(self, name):
        with self.connect() as db:
            return self._create_room(db, name)

    def _create_room(self, db, name):
        for _ in range(5):
            code = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(10))
            try:
                cursor = db.execute('INSERT INTO rooms(name,code,created_at) VALUES (?,?,?)', (name, code, now()))
                return dict(db.execute('SELECT * FROM rooms WHERE id=?', (cursor.lastrowid,)).fetchone())
            except sqlite3.IntegrityError:
                continue
        raise DomainError('No se pudo generar el código. Intentá nuevamente.', 503)

    def room(self, code):
        with self.connect() as db:
            row = db.execute('SELECT * FROM rooms WHERE code=?', (code.strip().upper(),)).fetchone()
            if not row:
                raise DomainError('Código de sala inválido.', 401)
            return dict(row)

    def owned(self, db, kind, item_id, room_id):
        queries = {
            'boards': "SELECT b.id,b.room_id,b.name,CASE WHEN cb.board_id IS NOT NULL THEN 'calendarized' ELSE b.kind END AS kind, CASE WHEN b.kind='simple' AND cb.board_id IS NULL THEN (SELECT id FROM lists WHERE board_id=b.id ORDER BY id LIMIT 1) END AS list_id, COALESCE(cb.has_legacy_events,0) AS has_legacy_events FROM boards b LEFT JOIN calendar_boards cb ON cb.board_id=b.id WHERE b.id=? AND b.room_id=?",
            'lists': 'SELECT l.* FROM lists l JOIN boards b ON b.id=l.board_id WHERE l.id=? AND b.room_id=?',
            'tasks': 'SELECT t.*, t.source_list_id AS list_id FROM scheduled_events t WHERE t.id=? AND t.room_id=?',
            'items': 'SELECT i.* FROM items i JOIN lists l ON l.id=i.list_id JOIN boards b ON b.id=l.board_id WHERE i.id=? AND b.room_id=?',
        }
        row = db.execute(queries[kind], (item_id, room_id)).fetchone()
        if not row:
            raise DomainError('Recurso no encontrado en esta sala.', 404)
        result = dict(row)
        if kind == 'boards':
            result['has_legacy_events'] = bool(result['has_legacy_events'])
        return result

    def boards(self, room_id):
        with self.connect() as db:
            return [self.owned(db, 'boards', r['id'], room_id) for r in db.execute('SELECT id FROM boards WHERE room_id=? ORDER BY id', (room_id,))]

    def create_board(self, room_id, name, kind='multiple'):
        if kind not in ('simple', 'multiple', 'calendarized'):
            raise DomainError('Tipo de tablero inválido.')
        with self.connect() as db:
            if kind == 'calendarized':
                from backend.calendar_lists import create_calendar_board
                board_id = create_calendar_board(db, room_id, name)
                return self.owned(db, 'boards', board_id, room_id)
            c = db.execute('INSERT INTO boards(room_id,name,kind) VALUES (?,?,?)', (room_id, name, kind))
            board_id = c.lastrowid
            if kind == 'simple':
                db.execute('INSERT INTO lists(board_id,name) VALUES (?,?)', (board_id, name))
            return self.owned(db, 'boards', board_id, room_id)

    def lists(self, room_id, board_id):
        with self.connect() as db:
            self.owned(db, 'boards', board_id, room_id)
            return [dict(r) for r in db.execute('SELECT * FROM lists WHERE board_id=? ORDER BY id', (board_id,))]

    def create_list(self, room_id, board_id, name):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            board = self.owned(db, 'boards', board_id, room_id)
            if board['kind'] == 'calendarized':
                raise DomainError('Este tablero solo admite listas calendarizadas.', 409)
            if board['kind'] == 'simple':
                raise DomainError('Un tablero simple ya tiene su única lista.', 409)
            c = db.execute('INSERT INTO lists(board_id,name) VALUES (?,?)', (board_id, name))
            return self.owned(db, 'lists', c.lastrowid, room_id)

    def create_task(self, room_id, list_id, title, recurrence, start_date, actor=None, actor_id=None):
        # Compatibility for v1 clients. Dated tasks now live in Events.
        return self.create_event(room_id, title, recurrence, start_date, list_id, actor, actor_id)

    @staticmethod
    def valid_occurrence(task, day):
        delta = (day - date.fromisoformat(task['start_date'])).days
        return delta >= 0 and (task['recurrence'] == 'daily' or
                              task['recurrence'] == 'weekly' and delta % 7 == 0 or
                              task['recurrence'] == 'once' and delta == 0)

    def tasks(self, room_id, list_id, start, end):
        return self._scheduled(room_id, start, end, list_id)

    def complete(self, room_id, task_id, day, completed, actor=None, actor_id=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self.owned(db, 'tasks', task_id, room_id)
            if not self.valid_occurrence(task, day):
                raise DomainError('La fecha no corresponde a una ocurrencia de esta tarea.')
            key = (task_id, day.isoformat())
            row = db.execute('SELECT completed_at,completed_by,completed_by_id FROM scheduled_completions WHERE task_id=? AND occurrence_date=?', key).fetchone()
            stamp = row['completed_at'] if row else None
            author = row['completed_by'] if row else None
            author_id = row['completed_by_id'] if row else None
            if bool(stamp) != completed:
                changed = now()
                stamp = changed if completed else None
                author = actor if completed else None
                author_id = actor_id if completed else None
                db.execute('INSERT INTO scheduled_completions(task_id,occurrence_date,completed_at,completed_by,completed_by_id) VALUES (?,?,?,?,?) ON CONFLICT(task_id,occurrence_date) DO UPDATE SET completed_at=excluded.completed_at,completed_by=excluded.completed_by,completed_by_id=excluded.completed_by_id', (*key, stamp, author, author_id))
                db.execute('INSERT INTO scheduled_history(task_id,occurrence_date,completed,changed_at,actor,actor_id) VALUES (?,?,?,?,?,?)', (*key, int(completed), changed, actor, actor_id))
            return {'date': day.isoformat(), 'completed': bool(stamp), 'completed_at': stamp, 'completed_by': author, 'completed_by_id': author_id}

    def history(self, room_id, task_id):
        with self.connect() as db:
            self.owned(db, 'tasks', task_id, room_id)
            return [dict(r) for r in db.execute('SELECT occurrence_date,completed,changed_at,actor,actor_id FROM scheduled_history WHERE task_id=? ORDER BY id DESC', (task_id,))]


    def create_event(self, room_id, title, recurrence, start_date, source_list_id=None, actor=None, actor_id=None):
        with self.connect() as db:
            if source_list_id is not None:
                self.owned(db, 'lists', source_list_id, room_id)
            c = db.execute(
                'INSERT INTO scheduled_events(room_id,source_list_id,title,recurrence,start_date,created_at,created_by,created_by_id) VALUES (?,?,?,?,?,?,?,?)',
                (room_id, source_list_id, title, recurrence, start_date.isoformat(), now(), actor, actor_id))
            from backend.calendar_lists import ensure_legacy_board
            ensure_legacy_board(db, room_id)
            return self.owned(db, 'tasks', c.lastrowid, room_id)

    def room_events(self, room_id, start, end):
        return self._scheduled(room_id, start, end)

    def _scheduled(self, room_id, start, end, list_id=None):
        if end < start or (end - start).days > 365:
            raise DomainError('El intervalo debe tener entre 1 y 366 días.')
        with self.connect() as db:
            if list_id is not None:
                self.owned(db, 'lists', list_id, room_id)
            sql = """SELECT t.*, t.source_list_id AS list_id, l.name AS source_list_name,
                b.name AS source_board_name FROM scheduled_events t
                LEFT JOIN lists l ON l.id=t.source_list_id LEFT JOIN boards b ON b.id=l.board_id
                WHERE t.room_id=?"""
            args = [room_id]
            if list_id is not None:
                sql += ' AND t.source_list_id=?'
                args.append(list_id)
            result = []
            for row in db.execute(sql + ' ORDER BY t.id', args):
                task = dict(row)
                marks = {r['occurrence_date']: (r['completed_at'], r['completed_by'], r['completed_by_id']) for r in db.execute(
                    'SELECT * FROM scheduled_completions WHERE task_id=?', (task['id'],))}
                days = [date.fromisoformat(task['start_date'])] if task['recurrence'] == 'once' else [
                    start + timedelta(days=i) for i in range((end-start).days+1)]
                task['occurrences'] = [{'date': d.isoformat(), 'completed_at': marks.get(d.isoformat(), (None, None, None))[0],
                                        'completed_by': marks.get(d.isoformat(), (None, None, None))[1],
                                        'completed_by_id': marks.get(d.isoformat(), (None, None, None))[2],
                                        'completed': marks.get(d.isoformat(), (None, None, None))[0] is not None}
                                       for d in days if self.valid_occurrence(task, d)]
                result.append(task)
            return result

    @staticmethod
    def item_dict(row):
        item = dict(row)
        item['completed'] = item['completed_at'] is not None
        return item

    def items(self, room_id, list_id):
        with self.connect() as db:
            self.owned(db, 'lists', list_id, room_id)
            return [self.item_dict(r) for r in db.execute(
                'SELECT * FROM items WHERE list_id=? AND deleted_at IS NULL ORDER BY completed_at IS NOT NULL, id', (list_id,))]

    @staticmethod
    def validate_item_quantity(quantity, unit):
        if unit not in ('Un', 'Kg', 'Gr'):
            raise DomainError('Unidad inválida.', 422)
        if (isinstance(quantity, bool) or not isinstance(quantity, (int, float))
                or not isfinite(quantity) or quantity <= 0):
            raise DomainError('La cantidad debe ser un número positivo y finito.', 422)
        if unit == 'Un' and quantity % 1 != 0:
            raise DomainError('La cantidad en unidades debe ser un número entero.', 422)

    @staticmethod
    def record_item_event(db, item_id, completed, changed, actor, actor_id, quantity, unit, event_type, title):
        db.execute(
            'INSERT INTO item_history(item_id,completed,changed_at,actor,actor_id,quantity,unit,event_type,title)'
            ' VALUES (?,?,?,?,?,?,?,?,?)',
            (item_id, int(completed), changed, actor, actor_id, quantity, unit, event_type, title))

    def create_item(self, room_id, list_id, title, actor=None, actor_id=None, *,
                    quantity=1, unit='Un', record_creation=False):
        self.validate_item_quantity(quantity, unit)
        with self.connect() as db:
            self.owned(db, 'lists', list_id, room_id)
            created = now()
            c = db.execute(
                'INSERT INTO items(list_id,title,created_at,created_by,created_by_id,quantity,unit) VALUES (?,?,?,?,?,?,?)',
                (list_id, title, created, actor, actor_id, quantity, unit))
            if record_creation:
                self.record_item_event(db, c.lastrowid, False, created, actor, actor_id, quantity, unit, 'created', title)
            return self.item_dict(self.owned(db, 'items', c.lastrowid, room_id))

    def update_item(self, room_id, item_id, changes, actor=None, actor_id=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            item = self.owned(db, 'items', item_id, room_id)
            if item['deleted_at']:
                raise DomainError('La tarea fue eliminada.', 404)
            title = changes.get('title', item['title'])
            quantity, unit = changes.get('quantity', item['quantity']), changes.get('unit', item['unit'])
            self.validate_item_quantity(quantity, unit)
            if not isinstance(title, str) or not title.strip() or len(title) > 200:
                raise DomainError('Nombre de tarea inválido.', 422)
            title = title.strip()
            if (title, quantity, unit) != (item['title'], item['quantity'], item['unit']):
                db.execute('UPDATE items SET title=?, quantity=?, unit=? WHERE id=?', (title, quantity, unit, item_id))
                self.record_item_event(db, item_id, bool(item['completed_at']), now(), actor, actor_id,
                                       quantity, unit, 'updated', title)
                item = self.owned(db, 'items', item_id, room_id)
            return self.item_dict(item)

    def delete_item(self, room_id, item_id, actor=None, actor_id=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            item = self.owned(db, 'items', item_id, room_id)
            if not item['deleted_at']:
                db.execute('UPDATE items SET deleted_at=?, deleted_by=?, deleted_by_id=? WHERE id=?',
                           (now(), actor, actor_id, item_id))
            return {'ok': True}

    def complete_item(self, room_id, item_id, completed, actor=None, actor_id=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            item = self.owned(db, 'items', item_id, room_id)
            if item['deleted_at']:
                raise DomainError('La tarea fue eliminada.', 404)
            if bool(item['completed_at']) != completed:
                changed = now()
                item['completed_at'] = changed if completed else None
                item['completed_by'] = actor if completed else None
                item['completed_by_id'] = actor_id if completed else None
                db.execute('UPDATE items SET completed_at=?,completed_by=?,completed_by_id=? WHERE id=?', (item['completed_at'], item['completed_by'], item['completed_by_id'], item_id))
                self.record_item_event(db, item_id, completed, changed, actor, actor_id,
                                       item['quantity'], item['unit'], 'completion', item['title'])
            return self.item_dict(item)

    def item_history(self, room_id, item_id):
        with self.connect() as db:
            item = self.owned(db, 'items', item_id, room_id)
            events = [dict(r) for r in db.execute(
                'SELECT completed,changed_at,actor,actor_id,quantity,unit,event_type,title FROM item_history WHERE item_id=? ORDER BY id DESC', (item_id,))]
            if item['deleted_at']:
                events.insert(0, {'event_type': 'deleted', 'title': item['title'],
                                  'changed_at': item['deleted_at'], 'actor': item['deleted_by'],
                                  'actor_id': item['deleted_by_id'], 'completed': int(bool(item['completed_at'])),
                                  'quantity': item['quantity'], 'unit': item['unit']})
            return events
