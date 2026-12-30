"""Versioned additive migrations. Preserve legacy rows and unknown authors."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

VERSION = 9

STATEMENTS = [
    """CREATE TABLE scheduled_events (
        id INTEGER PRIMARY KEY, room_id INTEGER NOT NULL REFERENCES rooms(id),
        source_list_id INTEGER REFERENCES lists(id), title TEXT NOT NULL,
        recurrence TEXT NOT NULL CHECK(recurrence IN ('once','daily','weekly')),
        start_date TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE scheduled_completions (
        task_id INTEGER NOT NULL REFERENCES scheduled_events(id), occurrence_date TEXT NOT NULL,
        completed_at TEXT, PRIMARY KEY(task_id, occurrence_date))""",
    """CREATE TABLE scheduled_history (
        id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES scheduled_events(id),
        occurrence_date TEXT NOT NULL, completed INTEGER NOT NULL CHECK(completed IN (0,1)),
        changed_at TEXT NOT NULL)""",
    """CREATE TABLE items (
        id INTEGER PRIMARY KEY, list_id INTEGER NOT NULL REFERENCES lists(id),
        title TEXT NOT NULL, created_at TEXT NOT NULL, completed_at TEXT)""",
    """CREATE TABLE item_history (
        id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id),
        completed INTEGER NOT NULL CHECK(completed IN (0,1)), changed_at TEXT NOT NULL)""",
    "CREATE INDEX scheduled_room ON scheduled_events(room_id)",
    "CREATE INDEX scheduled_source ON scheduled_events(source_list_id)",
    "CREATE INDEX scheduled_history_task ON scheduled_history(task_id, occurrence_date)",
    "CREATE INDEX items_list ON items(list_id, completed_at)",
    "CREATE INDEX item_history_item ON item_history(item_id)",
]


def migrate(db, path):
    # Lock writers while checking version, taking backup and applying the migration.
    # Do not use executescript here: it would implicitly commit the transaction.
    db.execute('BEGIN IMMEDIATE')
    db.execute('CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)')
    version = db.execute('SELECT COALESCE(MAX(version), 0) FROM schema_migrations').fetchone()[0]
    if version > VERSION:
        raise RuntimeError('La base pertenece a una versión más nueva. No se modificó.')
    if version == VERSION:
        return
    if version not in (0, 1, 2, 3, 4, 5, 6, 7, 8):
        raise RuntimeError('Versión de base no compatible.')
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('La base tiene referencias inválidas; se canceló la migración.')
    backup_path = None
    if version in (5, 6, 7, 8) or db.execute('SELECT EXISTS(SELECT 1 FROM rooms)').fetchone()[0]:
        folder = Path(path).resolve().parent / 'backups'
        folder.mkdir(exist_ok=True)
        name = Path(path).name + f'.pre-v{VERSION}-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid4().hex + '.sqlite3'
        backup_path = folder / name
        # A separate reader can take a consistent backup while BEGIN IMMEDIATE
        # prevents any concurrent writer from changing the source.
        source = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
        target = sqlite3.connect(backup_path)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
    if version == 8:
        migrate_item_management(db)
        return backup_path
    if version == 7:
        migrate_item_quantities(db)
        migrate_item_management(db)
        return backup_path
    if version == 6:
        migrate_room_owners(db)
        migrate_item_quantities(db)
        migrate_item_management(db)
        return backup_path
    if version == 5:
        migrate_beta(db)
        migrate_room_owners(db)
        migrate_item_quantities(db)
        migrate_item_management(db)
        return backup_path
    if version == 4:
        migrate_board_hierarchy(db)
        migrate_beta(db)
        migrate_room_owners(db)
        migrate_item_quantities(db)
        migrate_item_management(db)
        return backup_path
    if version == 3:
        migrate_uruk(db)
        migrate_board_hierarchy(db)
        migrate_beta(db)
        migrate_room_owners(db)
        migrate_item_quantities(db)
        migrate_item_management(db)
        return backup_path
    if version == 2:
        migrate_authorship(db)
        migrate_uruk(db)
        migrate_board_hierarchy(db)
        migrate_beta(db)
        migrate_room_owners(db)
        migrate_item_quantities(db)
        migrate_item_management(db)
        return backup_path

    db.execute("ALTER TABLE boards ADD COLUMN kind TEXT NOT NULL DEFAULT 'multiple' CHECK(kind IN ('simple','multiple'))")
    for statement in STATEMENTS:
        db.execute(statement)
    db.execute("""INSERT INTO scheduled_events(id,room_id,source_list_id,title,recurrence,start_date,created_at)
        SELECT t.id,b.room_id,t.list_id,t.title,t.recurrence,t.start_date,t.created_at
        FROM tasks t JOIN lists l ON l.id=t.list_id JOIN boards b ON b.id=l.board_id""")
    db.execute('INSERT INTO scheduled_completions SELECT * FROM completions')
    db.execute('INSERT INTO scheduled_history SELECT * FROM events')
    for old, new in [('tasks', 'scheduled_events'), ('completions', 'scheduled_completions'), ('events', 'scheduled_history')]:
        if db.execute('SELECT COUNT(*) FROM ' + old).fetchone()[0] != db.execute('SELECT COUNT(*) FROM ' + new).fetchone()[0]:
            raise RuntimeError('La copia de datos no coincide; se canceló la migración.')
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('La migración produjo referencias inválidas; se canceló.')

    # Fail closed if an obsolete server accidentally tries to write v1 task data.
    for table in ('tasks', 'completions', 'events'):
        for operation in ('INSERT', 'UPDATE', 'DELETE'):
            db.execute("CREATE TRIGGER archived_" + table + "_" + operation.lower() +
                       " BEFORE " + operation + " ON " + table +
                       " BEGIN SELECT RAISE(ABORT, 'v1 tables archived; use updated backend'); END")
    db.execute("""CREATE TRIGGER simple_board_single_list BEFORE INSERT ON lists
        WHEN (SELECT kind FROM boards WHERE id=NEW.board_id)='simple'
         AND EXISTS(SELECT 1 FROM lists WHERE board_id=NEW.board_id)
        BEGIN SELECT RAISE(ABORT, 'simple board already has its list'); END""")

    db.execute('INSERT INTO schema_migrations VALUES (?,?)', (2, datetime.now(timezone.utc).isoformat()))
    migrate_authorship(db)
    migrate_uruk(db)
    migrate_board_hierarchy(db)
    migrate_beta(db)
    migrate_room_owners(db)
    migrate_item_quantities(db)
    migrate_item_management(db)
    return backup_path


def migrate_authorship(db):
    # Old records have no trustworthy attribution: leave all new columns NULL.
    for table, column in [('items','created_by'), ('items','completed_by'),
                          ('item_history','actor'), ('scheduled_events','created_by'),
                          ('scheduled_completions','completed_by'), ('scheduled_history','actor')]:
        db.execute(f'ALTER TABLE {table} ADD COLUMN {column} TEXT')
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('La migración produjo referencias inválidas.')
    db.execute('INSERT INTO schema_migrations VALUES (?,?)', (3, datetime.now(timezone.utc).isoformat()))


def migrate_uruk(db):
    # No legacy authors or memberships are fabricated. Room invitation codes remain valid.
    from backend.identity import migrate_identity
    from backend.calendar_lists import migrate_calendar
    migrate_identity(db)
    for table, column in [('items','created_by_id'), ('items','completed_by_id'),
                          ('item_history','actor_id'), ('scheduled_events','created_by_id'),
                          ('scheduled_completions','completed_by_id'), ('scheduled_history','actor_id')]:
        db.execute(f'ALTER TABLE {table} ADD COLUMN {column} INTEGER REFERENCES users(id)')
    migrate_calendar(db)
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('La migración de Uruk produjo referencias inválidas.')
    db.execute('INSERT INTO schema_migrations VALUES (?,?)', (4, datetime.now(timezone.utc).isoformat()))


def migrate_board_hierarchy(db):
    from backend.calendar_lists import migrate_calendar_boards
    migrate_calendar_boards(db)
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('La migración de tableros produjo referencias inválidas.')
    db.execute('INSERT INTO schema_migrations VALUES (?,?)', (5, datetime.now(timezone.utc).isoformat()))

def migrate_beta(db):
    from backend.creation_permissions import migrate_creation_permissions
    migrate_creation_permissions(db)
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('La migración beta produjo referencias inválidas.')
    db.execute('INSERT INTO schema_migrations VALUES (?,?)', (6, datetime.now(timezone.utc).isoformat()))


def migrate_room_owners(db):
    # Older room creation was anonymous or did not persist ownership. Do not
    # infer an owner from the first member: only future creations get an owner.
    db.execute("""CREATE TABLE room_owners (
        room_id INTEGER PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        FOREIGN KEY(user_id, room_id) REFERENCES room_memberships(user_id, room_id)
    )""")
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise RuntimeError('La migración de propietarios produjo referencias inválidas.')
    db.execute('INSERT INTO schema_migrations VALUES (?,?)', (7, datetime.now(timezone.utc).isoformat()))


def migrate_item_quantities(db):
    db.execute("ALTER TABLE items ADD COLUMN quantity REAL NOT NULL DEFAULT 1 CHECK(quantity > 0)")
    db.execute("ALTER TABLE items ADD COLUMN unit TEXT NOT NULL DEFAULT 'Un' CHECK(unit IN ('Un','Kg','Gr'))")
    db.execute("ALTER TABLE item_history ADD COLUMN quantity REAL NOT NULL DEFAULT 1 CHECK(quantity > 0)")
    db.execute("ALTER TABLE item_history ADD COLUMN unit TEXT NOT NULL DEFAULT 'Un' CHECK(unit IN ('Un','Kg','Gr'))")
    db.execute("""ALTER TABLE item_history ADD COLUMN event_type TEXT NOT NULL DEFAULT 'completion'
                  CHECK(event_type IN ('completion','created','updated'))""")
    db.execute('INSERT INTO schema_migrations VALUES (?,?)', (8, datetime.now(timezone.utc).isoformat()))


def migrate_item_management(db):
    # Keep the item and its history for auditing; hide it from active lists.
    db.execute("ALTER TABLE items ADD COLUMN deleted_at TEXT")
    db.execute("ALTER TABLE items ADD COLUMN deleted_by TEXT")
    db.execute("ALTER TABLE items ADD COLUMN deleted_by_id INTEGER REFERENCES users(id)")
    # Old snapshots have no independently recorded title; keep them unknown.
    db.execute("ALTER TABLE item_history ADD COLUMN title TEXT")
    db.execute('INSERT INTO schema_migrations VALUES (?,?)', (9, datetime.now(timezone.utc).isoformat()))
