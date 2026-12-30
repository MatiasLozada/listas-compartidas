"""Account-wide room creation permission for the beta.

The administrator is provisioned only at startup, never through public APIs.
All approval checks and writes are made under the same SQLite writer lock.
"""
import time
from datetime import datetime, timezone

from backend.store import DomainError
from backend.identity import _normalize_username

REQUEST_COOLDOWN_SECONDS = 60
DECISIONS = {"approved", "rejected", "revoked"}


def migrate_creation_permissions(db):
    db.execute("""CREATE TABLE beta_admin (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE RESTRICT,
        bound_at INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE creation_requests (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','revoked')),
        requested_at INTEGER NOT NULL,
        decided_at INTEGER,
        decided_by INTEGER REFERENCES users(id) ON DELETE RESTRICT,
        CHECK((status='pending' AND decided_at IS NULL AND decided_by IS NULL)
            OR (status!='pending' AND decided_at IS NOT NULL AND decided_by IS NOT NULL)))""")
    db.execute("CREATE INDEX creation_requests_status ON creation_requests(status,requested_at)")


def _timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None


def _record(row):
    return {"user_id": row["user_id"], "username": row["username"],
            "display_name": row["display_name"], "status": row["status"],
            "requested_at": _timestamp(row["requested_at"]),
            "decided_at": _timestamp(row["decided_at"])}


class CreationPermissions:
    def __init__(self, store, *, beta_mode=None, admin_username=None):
        self.store = store
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT user_id FROM beta_admin WHERE singleton=1").fetchone()
            if admin_username is not None:
                normalized = _normalize_username(admin_username)
                candidate = db.execute("SELECT id FROM users WHERE username=?", (normalized,)).fetchone()
                if not candidate:
                    raise RuntimeError("LISTAS_ADMIN_USERNAME must refer to an already registered account.")
                if current and current["user_id"] != candidate["id"]:
                    raise RuntimeError("Configured admin differs from the persisted administrator.")
                if not current:
                    db.execute("INSERT INTO beta_admin VALUES (1,?,?)",
                               (candidate["id"], int(time.time())))
                    current = candidate
            if beta_mode and not current:
                raise RuntimeError("Beta mode requires a pre-existing, provisioned administrator.")
            self.beta_mode = bool(current)

    def _permission(self, db, user_id):
        if not db.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
            raise DomainError("Iniciá sesión para continuar.", 401)
        admin = db.execute("SELECT 1 FROM beta_admin WHERE singleton=1 AND user_id=?", (user_id,)).fetchone() is not None
        row = db.execute("SELECT status FROM creation_requests WHERE user_id=?", (user_id,)).fetchone()
        status = row["status"] if row else "not_requested"
        return {"is_admin": admin, "status": "approved" if admin else status,
                "can_create": not self.beta_mode or admin or status == "approved",
                "beta_mode": self.beta_mode}

    def permission(self, user_id):
        with self.store.connect() as db:
            return self._permission(db, user_id)

    def request(self, user_id):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            permission = self._permission(db, user_id)
            if permission["can_create"] or permission["status"] == "pending":
                return permission
            row = db.execute("SELECT decided_at FROM creation_requests WHERE user_id=?", (user_id,)).fetchone()
            timestamp = int(time.time())
            if row and timestamp - row["decided_at"] < REQUEST_COOLDOWN_SECONDS:
                raise DomainError("Esperá un minuto desde la última decisión antes de volver a solicitar acceso.", 429)
            db.execute("""INSERT INTO creation_requests(user_id,status,requested_at) VALUES (?,'pending',?)
                ON CONFLICT(user_id) DO UPDATE SET status='pending',requested_at=excluded.requested_at,
                decided_at=NULL,decided_by=NULL""", (user_id, timestamp))
            return self._permission(db, user_id)

    def _require_admin(self, db, user_id):
        if not self._permission(db, user_id)["is_admin"]:
            raise DomainError("Solo el administrador puede gestionar solicitudes.", 403)

    def _requests(self, db):
        return """SELECT r.*,u.username,u.display_name FROM creation_requests r
                  JOIN users u ON u.id=r.user_id"""

    def requests(self, user_id):
        with self.store.connect() as db:
            self._require_admin(db, user_id)
            return [_record(row) for row in db.execute(self._requests(db) +
                    " ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, requested_at DESC, user_id")]

    def decide(self, admin_id, user_id, status):
        if status not in DECISIONS:
            raise DomainError("Estado inválido.", 422)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_admin(db, admin_id)
            if user_id == admin_id:
                raise DomainError("No se puede modificar el acceso del administrador.", 403)
            row = db.execute(self._requests(db) + " WHERE r.user_id=?", (user_id,)).fetchone()
            if not row:
                raise DomainError("Solicitud no encontrada.", 404)
            transitions = {"pending": {"approved", "rejected"}, "approved": {"revoked"},
                           "rejected": {"approved"}, "revoked": {"approved"}}
            if row["status"] == status:
                return _record(row)
            if status not in transitions[row["status"]]:
                raise DomainError("No se puede cambiar la solicitud a ese estado.", 409)
            db.execute("UPDATE creation_requests SET status=?,decided_at=?,decided_by=? WHERE user_id=?",
                       (status, int(time.time()), admin_id, user_id))
            return _record(db.execute(self._requests(db) + " WHERE r.user_id=?", (user_id,)).fetchone())

    def create_room(self, user_id, name):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._permission(db, user_id)["can_create"]:
                raise DomainError("Necesitás aprobación para crear salas.", 403)
            room = self.store._create_room(db, name)
            db.execute("INSERT INTO room_memberships(user_id,room_id,joined_at) VALUES (?,?,?)",
                       (user_id, room["id"], int(time.time())))
            db.execute("INSERT INTO room_owners(room_id,user_id) VALUES (?,?)", (room["id"],user_id))
            return room


    @staticmethod
    def _can_rename(db, user_id, room_id):
        # Even the globally configured beta administrator must be a member.
        return db.execute("""SELECT 1 FROM room_memberships m
            WHERE m.user_id=? AND m.room_id=? AND (
                EXISTS (SELECT 1 FROM room_owners o WHERE o.room_id=m.room_id AND o.user_id=m.user_id)
                OR EXISTS (SELECT 1 FROM beta_admin a WHERE a.user_id=m.user_id)
            )""", (user_id, room_id)).fetchone() is not None

    def room_permissions(self, user_id, room_id):
        with self.store.connect() as db:
            return {"can_rename": self._can_rename(db, user_id, room_id)}

    def rename_room(self, user_id, room_id, name):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._can_rename(db, user_id, room_id):
                raise DomainError("Solo el propietario de la sala o el administrador miembro pueden editar nombres.", 403)
            db.execute("UPDATE rooms SET name=? WHERE id=?", (name, room_id))
            return dict(db.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone())

    def rename_board(self, user_id, room_id, board_id, name):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._can_rename(db, user_id, room_id):
                raise DomainError("Solo el propietario de la sala o el administrador miembro pueden editar nombres.", 403)
            b = self.store.owned(db, 'boards', board_id, room_id)
            db.execute("UPDATE boards SET name=? WHERE id=? AND room_id=?", (name, board_id, room_id))
            if b['kind'] == 'simple':
                # A simple board's automatically created list shares its title.
                db.execute("UPDATE lists SET name=? WHERE board_id=?", (name, board_id))
            return self.store.owned(db, 'boards', board_id, room_id)
