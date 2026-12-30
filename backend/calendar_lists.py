"""Room-scoped calendar lists, recurring occurrences, and response history.

One event defines a series. Occurrences are derived for the requested month;
only explicit responses and history are persisted. Dates are local calendar
dates (ISO YYYY-MM-DD), while changes carry UTC timestamps.
"""
import calendar
import json
from datetime import date, datetime

from backend.store import DomainError, now


CALENDAR_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS calendar_lists (
        id INTEGER PRIMARY KEY, room_id INTEGER NOT NULL REFERENCES rooms(id),
        name TEXT NOT NULL, created_at TEXT NOT NULL,
        created_by TEXT NOT NULL, created_by_id INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS calendar_events (
        id INTEGER PRIMARY KEY, list_id INTEGER NOT NULL REFERENCES calendar_lists(id),
        title TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT,
        recurrence TEXT NOT NULL CHECK(recurrence IN ('once','daily','weekly')),
        weekdays TEXT NOT NULL, created_at TEXT NOT NULL,
        created_by TEXT NOT NULL, created_by_id INTEGER NOT NULL,
        CHECK(end_date IS NULL OR end_date >= start_date)
    )""",
    """CREATE TABLE IF NOT EXISTS calendar_responses (
        event_id INTEGER NOT NULL REFERENCES calendar_events(id),
        occurrence_date TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        changed_at TEXT NOT NULL, changed_by TEXT NOT NULL, changed_by_id INTEGER NOT NULL,
        PRIMARY KEY(event_id, occurrence_date)
    )""",
    """CREATE TABLE IF NOT EXISTS calendar_history (
        id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES calendar_events(id),
        occurrence_date TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        changed_at TEXT NOT NULL, actor TEXT NOT NULL, actor_id INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS calendar_lists_room ON calendar_lists(room_id)",
    "CREATE INDEX IF NOT EXISTS calendar_events_list ON calendar_events(list_id, start_date, end_date)",
    "CREATE INDEX IF NOT EXISTS calendar_history_occurrence ON calendar_history(event_id, occurrence_date, id)",
)

_STATUSES = ('pending', 'accepted', 'rejected')
_RECURRENCES = ('once', 'daily', 'weekly')


def migrate_calendar(db):
    """Add tables inside the caller's migration transaction."""
    for statement in CALENDAR_STATEMENTS:
        db.execute(statement)


def create_calendar_board(db, room_id, name, *, legacy=False):
    """Insert a real board plus the additive calendar kind marker."""
    cursor = db.execute("INSERT INTO boards(room_id,name,kind) VALUES (?,?,'multiple')", (room_id, name))
    board_id = cursor.lastrowid
    db.execute("INSERT INTO calendar_boards(board_id,has_legacy_events) VALUES (?,?)", (board_id, int(legacy)))
    return board_id


def ensure_legacy_board(db, room_id):
    row = db.execute("""SELECT b.id FROM boards b JOIN calendar_boards cb ON cb.board_id=b.id
        WHERE b.room_id=? AND cb.has_legacy_events=1""", (room_id,)).fetchone()
    return row[0] if row else create_calendar_board(db, room_id, 'Eventos anteriores', legacy=True)


def migrate_calendar_boards(db):
    """Preserve all v4 IDs/history; attach standalone calendars to real boards."""
    db.execute("""CREATE TABLE calendar_boards (
        board_id INTEGER PRIMARY KEY REFERENCES boards(id),
        has_legacy_events INTEGER NOT NULL DEFAULT 0 CHECK(has_legacy_events IN (0,1))
    )""")
    db.execute("ALTER TABLE calendar_lists ADD COLUMN board_id INTEGER REFERENCES boards(id)")
    for row in db.execute("SELECT id,room_id,name FROM calendar_lists ORDER BY id").fetchall():
        board_id = create_calendar_board(db, row[1], row[2])
        db.execute("UPDATE calendar_lists SET board_id=? WHERE id=?", (board_id, row[0]))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scheduled_events'").fetchone():
        for row in db.execute("SELECT DISTINCT room_id FROM scheduled_events ORDER BY room_id").fetchall():
            ensure_legacy_board(db, row[0])
    db.execute("CREATE INDEX calendar_lists_board ON calendar_lists(board_id)")
    for op in ('INSERT','UPDATE'):
        db.execute("""CREATE TRIGGER calendar_lists_board_""" + op.lower() + """ BEFORE """ + op + """ ON calendar_lists
            WHEN NOT EXISTS(SELECT 1 FROM boards b JOIN calendar_boards cb ON cb.board_id=b.id
                            WHERE b.id=NEW.board_id AND b.room_id=NEW.room_id)
            BEGIN SELECT RAISE(ABORT,'calendar list requires a calendarized board in its room'); END""")


def _text(value, maximum, field):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise DomainError(f'{field} debe tener entre 1 y {maximum} caracteres.')
    return value.strip()


def _date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            result = date.fromisoformat(value)
            if result.isoformat() == value:
                return result
        except ValueError:
            pass
    raise DomainError('Fecha inválida; usá el formato AAAA-MM-DD.')


def _actor(actor):
    # The API supplies an authenticated user, never values from client input.
    if not isinstance(actor, dict):
        raise DomainError('Iniciá sesión para modificar la sala.', 401)
    identifier = actor.get('id')
    username = actor.get('username')
    name = actor.get('display_name')
    if type(identifier) is not int or identifier <= 0 or not isinstance(username, str) or not username or not isinstance(name, str) or not name:
        raise DomainError('Iniciá sesión para modificar la sala.', 401)
    return identifier, f'{name} (@{username})'


def _weekdays(recurrence, weekdays, start):
    if weekdays is None:
        weekdays = []
    if not isinstance(weekdays, (list, tuple)) or any(type(day) is not int or not 0 <= day <= 6 for day in weekdays):
        raise DomainError('Los días de la semana deben estar entre lunes (0) y domingo (6).')
    if recurrence != 'weekly':
        if weekdays:
            raise DomainError('Los días de la semana solo se usan en la repetición semanal.')
        return []
    return sorted(set(weekdays or [start.weekday()]))


def _event(row):
    event = dict(row)
    event['weekdays'] = json.loads(event['weekdays'])
    return event


def _valid_occurrence(event, day):
    if day < _date(event['start_date']) or (event['end_date'] and day > _date(event['end_date'])):
        return False
    if event['recurrence'] == 'once':
        return day == _date(event['start_date'])
    if event['recurrence'] == 'daily':
        return True
    return day.weekday() in event['weekdays']


def _occurrence(event_id, day, row=None):
    return {
        'event_id': event_id, 'date': day.isoformat(),
        'status': row['status'] if row else 'pending',
        'changed_at': row['changed_at'] if row else None,
        'changed_by': row['changed_by'] if row else None,
        'changed_by_id': row['changed_by_id'] if row else None,
    }


class CalendarLists:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def _owned_list(db, room_id, list_id):
        row = db.execute("""SELECT l.* FROM calendar_lists l JOIN boards b ON b.id=l.board_id
            JOIN calendar_boards cb ON cb.board_id=b.id
            WHERE l.id=? AND l.room_id=? AND b.room_id=l.room_id""", (list_id, room_id)).fetchone()
        if row is None:
            raise DomainError('Lista calendarizada no encontrada en esta sala.', 404)
        return dict(row)

    @staticmethod
    def _owned_event(db, room_id, event_id):
        row = db.execute("""SELECT e.* FROM calendar_events e
            JOIN calendar_lists l ON l.id=e.list_id JOIN boards b ON b.id=l.board_id
            JOIN calendar_boards cb ON cb.board_id=b.id WHERE e.id=? AND l.room_id=? AND b.room_id=l.room_id""", (event_id, room_id)).fetchone()
        if row is None:
            raise DomainError('Evento calendarizado no encontrado en esta sala.', 404)
        return _event(row)

    @staticmethod
    def _owned_board(db, room_id, board_id):
        row = db.execute("""SELECT b.id,b.name FROM boards b JOIN calendar_boards cb ON cb.board_id=b.id
            WHERE b.id=? AND b.room_id=?""", (board_id, room_id)).fetchone()
        if row is None:
            raise DomainError('Tablero calendarizado no encontrado en esta sala.', 404)
        return dict(row)

    def list(self, room_id, board_id=None):
        with self.store.connect() as db:
            sql = """SELECT l.* FROM calendar_lists l JOIN boards b ON b.id=l.board_id
                JOIN calendar_boards cb ON cb.board_id=b.id WHERE l.room_id=? AND b.room_id=l.room_id"""
            args = [room_id]
            if board_id is not None:
                self._owned_board(db, room_id, board_id)
                sql += ' AND l.board_id=?'
                args.append(board_id)
            return [dict(row) for row in db.execute(sql + ' ORDER BY l.id', args)]

    def create_list(self, room_id, name, actor, board_id=None):
        name = _text(name, 100, 'El nombre')
        actor_id, label = _actor(actor)
        with self.store.connect() as db:
            if db.execute('SELECT 1 FROM rooms WHERE id=?', (room_id,)).fetchone() is None:
                raise DomainError('Sala no encontrada.', 404)
            if board_id is None:  # Compatibility: v4 room-level list creates a real board.
                board_id = create_calendar_board(db, room_id, name)
            else:
                self._owned_board(db, room_id, board_id)
            cursor = db.execute('INSERT INTO calendar_lists(room_id,name,created_at,created_by,created_by_id,board_id) VALUES (?,?,?,?,?,?)',
                                (room_id, name, now(), label, actor_id, board_id))
            return self._owned_list(db, room_id, cursor.lastrowid)

    def create_event(self, room_id, list_id, title, start_date, end_date, recurrence, weekdays, actor, *, board_id=None):
        title = _text(title, 240, 'El título')
        start = _date(start_date)
        end = _date(end_date) if end_date is not None else None
        if end is not None and end < start:
            raise DomainError('La fecha final no puede ser anterior a la fecha inicial.')
        if recurrence not in _RECURRENCES:
            raise DomainError('Tipo de repetición inválido.')
        days = _weekdays(recurrence, weekdays, start)
        actor_id, label = _actor(actor)
        with self.store.connect() as db:
            if board_id is not None:
                # Serialize first event creation so two members cannot create duplicate
                # implicit storage lists. Older lists remain intact and all are shown.
                db.execute('BEGIN IMMEDIATE')
                board = self._owned_board(db, room_id, board_id)
                row = db.execute('SELECT id FROM calendar_lists WHERE room_id=? AND board_id=? ORDER BY id LIMIT 1',
                                 (room_id, board_id)).fetchone()
                if row is None:
                    list_id = db.execute('INSERT INTO calendar_lists(room_id,name,created_at,created_by,created_by_id,board_id) VALUES (?,?,?,?,?,?)',
                                         (room_id, board['name'], now(), label, actor_id, board_id)).lastrowid
                else:
                    list_id = row['id']
            self._owned_list(db, room_id, list_id)
            cursor = db.execute("""INSERT INTO calendar_events(
                list_id,title,start_date,end_date,recurrence,weekdays,created_at,created_by,created_by_id)
                VALUES(?,?,?,?,?,?,?,?,?)""", (list_id, title, start.isoformat(),
                end.isoformat() if end is not None else None, recurrence, json.dumps(days), now(), label, actor_id))
            return self._owned_event(db, room_id, cursor.lastrowid)

    def month(self, room_id, list_id, year, month, *, board_id=None):
        if type(year) is not int or type(month) is not int:
            raise DomainError('Mes o año inválido.')
        try:
            start = date(year, month, 1)
            day_count = calendar.monthrange(year, month)[1]
            end = date(year, month, day_count)
        except (ValueError, OverflowError):
            raise DomainError('Mes o año inválido.') from None
        dates = [date(year, month, day) for day in range(1, day_count+1)]
        counts = {'planned': 0, 'accepted': 0, 'rejected': 0, 'pending': 0}
        occurrences, events = [], []
        with self.store.connect() as db:
            db.execute('BEGIN')
            if board_id is None:
                listing = self._owned_list(db, room_id, list_id)
                scope = 'l.id=? AND l.room_id=?'
                params = (list_id, room_id)
                owner = {'list': listing}
            else:
                board = self._owned_board(db, room_id, board_id)
                scope = 'l.board_id=? AND l.room_id=?'
                params = (board_id, room_id)
                owner = {'board': board}
            # Fixed, server-selected SQL predicates; all values remain bound parameters.
            response_rows = db.execute(f"""SELECT r.* FROM calendar_responses r
                JOIN calendar_events e ON e.id=r.event_id JOIN calendar_lists l ON l.id=e.list_id
                WHERE {scope} AND r.occurrence_date BETWEEN ? AND ?""", (*params, start.isoformat(), end.isoformat()))
            marks = {(r['event_id'], r['occurrence_date']): r for r in response_rows}
            rows = db.execute(f"""SELECT e.* FROM calendar_events e JOIN calendar_lists l ON l.id=e.list_id
                WHERE {scope} AND e.start_date<=? AND (e.end_date IS NULL OR e.end_date>=?)
                AND (e.recurrence!='once' OR e.start_date>=?) ORDER BY e.id""",
                (*params, end.isoformat(), start.isoformat(), start.isoformat()))
            for row in rows:
                event = _event(row)
                event['occurrences'] = []
                for day in dates:
                    if not _valid_occurrence(event, day):
                        continue
                    occurrence = _occurrence(event['id'], day, marks.get((event['id'], day.isoformat())))
                    event['occurrences'].append(occurrence)
                    occurrences.append({**occurrence, 'title': event['title']})
                    counts['planned'] += 1
                    counts[occurrence['status']] += 1
                if event['occurrences']:
                    events.append(event)
        occurrences.sort(key=lambda o: (o['date'], o['event_id']))
        return {**owner, 'year': year, 'month': month, 'events': events,
                'occurrences': occurrences, 'counts': counts}

    def set_response(self, room_id, event_id, day, status, actor):
        day = _date(day)
        if status not in _STATUSES:
            raise DomainError('La respuesta debe ser pendiente, aceptada o rechazada.')
        actor_id, label = _actor(actor)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            event = self._owned_event(db, room_id, event_id)
            if not _valid_occurrence(event, day):
                raise DomainError('La fecha no corresponde a una ocurrencia de este evento.')
            key = (event_id, day.isoformat())
            row = db.execute('SELECT * FROM calendar_responses WHERE event_id=? AND occurrence_date=?', key).fetchone()
            if (row['status'] if row else 'pending') == status:
                return _occurrence(event_id, day, row)
            stamp = now()
            db.execute("""INSERT INTO calendar_responses(
                event_id,occurrence_date,status,changed_at,changed_by,changed_by_id) VALUES(?,?,?,?,?,?)
                ON CONFLICT(event_id,occurrence_date) DO UPDATE SET
                status=excluded.status, changed_at=excluded.changed_at,
                changed_by=excluded.changed_by, changed_by_id=excluded.changed_by_id""",
                (*key, status, stamp, label, actor_id))
            db.execute("""INSERT INTO calendar_history(event_id,occurrence_date,status,changed_at,actor,actor_id)
                VALUES(?,?,?,?,?,?)""", (*key, status, stamp, label, actor_id))
            row = db.execute('SELECT * FROM calendar_responses WHERE event_id=? AND occurrence_date=?', key).fetchone()
            return _occurrence(event_id, day, row)

    def history(self, room_id, event_id, day):
        day = _date(day)
        with self.store.connect() as db:
            event = self._owned_event(db, room_id, event_id)
            if not _valid_occurrence(event, day):
                raise DomainError('La fecha no corresponde a una ocurrencia de este evento.')
            return [dict(row) for row in db.execute("""SELECT status,changed_at,actor,actor_id
                FROM calendar_history WHERE event_id=? AND occurrence_date=? ORDER BY id DESC""",
                (event_id, day.isoformat()))]
