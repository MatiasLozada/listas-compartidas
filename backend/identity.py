"""Local accounts, revocable sessions and invite-based membership for Uruk.

Passwords and raw session tokens are never stored. Display names need not be
unique; normalized usernames are immutable identifiers in the local provider.
"""
import hashlib
import hmac
import re
import secrets
import time
import unicodedata
from collections import OrderedDict
from threading import Lock

PBKDF2_ROUNDS = 600_000
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60
SESSION_SECONDS = SESSION_TTL_SECONDS
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{2,31}\Z", re.ASCII)
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z", re.ASCII)
_DUMMY_SALT = bytes.fromhex("5fd78084cad4a5fc300c38a51ea1c244")
_DUMMY_HASH = bytes(32)


def _error(message, status=400):
    # Import lazily: migrations may load this module while Store is importing.
    from backend.store import DomainError
    return DomainError(message, status)


def migrate_identity(db):
    """Create account tables inside the caller's active migration transaction."""
    for sql in (
        """CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            display_name TEXT NOT NULL,
            password_salt BLOB NOT NULL,
            password_hash BLOB NOT NULL,
            password_rounds INTEGER NOT NULL,
            google_subject TEXT UNIQUE,
            created_at INTEGER NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS auth_sessions (
            token_digest BLOB PRIMARY KEY NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS auth_sessions_expires ON auth_sessions(expires_at)",
        "CREATE INDEX IF NOT EXISTS auth_sessions_user ON auth_sessions(user_id)",
        """CREATE TABLE IF NOT EXISTS room_memberships (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
            joined_at INTEGER NOT NULL,
            PRIMARY KEY(user_id, room_id))""",
        "CREATE INDEX IF NOT EXISTS room_memberships_room ON room_memberships(room_id)",
    ):
        db.execute(sql)


def _normalize_username(value):
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized if _USERNAME.fullmatch(normalized) else None


def _validated_display_name(value):
    if not isinstance(value, str):
        raise _error("Ingresá un nombre para mostrar.", 422)
    normalized = unicodedata.normalize("NFC", value.strip())
    if not 1 <= len(normalized) <= 80 or any(
        unicodedata.category(ch).startswith("C") for ch in normalized
    ):
        raise _error("El nombre debe tener entre 1 y 80 caracteres válidos.", 422)
    return normalized


def _valid_password(value):
    return isinstance(value, str) and 10 <= len(value) <= 128


def _hash_password(password, salt, rounds=PBKDF2_ROUNDS):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)


def _public_user(row):
    return {"id": row["id"], "username": row["username"], "display_name": row["display_name"]}


def _token_digest(token):
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        return None
    return hashlib.sha256(token.encode("ascii")).digest()


class _LoginThrottle:
    # Per-process protection, bounded to avoid a memory leak. Production has one
    # server replica; a restart resets this modest defense. A shared gateway
    # limiter may be added for stricter production abuse controls.
    WINDOW_SECONDS = 300
    USER_ATTEMPTS = 8
    CLIENT_ATTEMPTS = 40
    MAX_KEYS = 4096

    def __init__(self):
        self._entries = OrderedDict()
        self._lock = Lock()

    def reserve(self, username, client_id):
        now = time.monotonic()
        user_key = ("user", username or "")
        keys = [(user_key, self.USER_ATTEMPTS)]
        if client_id:
            keys.append((("client", str(client_id)[:128]), self.CLIENT_ATTEMPTS))
        with self._lock:
            # Store fixed-window counters, reserving before the password hash.
            for key, limit in keys:
                start, count = self._entries.get(key, (now, 0))
                if now - start < self.WINDOW_SECONDS and count >= limit:
                    raise _error("Demasiados intentos. Esperá unos minutos e intentá de nuevo.", 429)
            for key, _ in keys:
                start, count = self._entries.get(key, (now, 0))
                if now - start >= self.WINDOW_SECONDS:
                    start, count = now, 0
                self._entries[key] = (start, count + 1)
                self._entries.move_to_end(key)
            while len(self._entries) > self.MAX_KEYS:
                self._entries.popitem(last=False)

    def success(self, username):
        with self._lock:
            self._entries.pop(("user", username), None)


class Identity:
    def __init__(self, store):
        self.store = store
        self._throttle = _LoginThrottle()

    def _new_session(self, db, user_id):
        timestamp = int(time.time())
        # Expired sessions need not remain indefinitely. No write on GET requests.
        db.execute("DELETE FROM auth_sessions WHERE expires_at<=?", (timestamp,))
        for _ in range(3):
            token = secrets.token_urlsafe(32)
            cursor = db.execute(
                """INSERT INTO auth_sessions(token_digest,user_id,created_at,expires_at)
                   VALUES(?,?,?,?) ON CONFLICT(token_digest) DO NOTHING""",
                (_token_digest(token), user_id, timestamp, timestamp + SESSION_TTL_SECONDS),
            )
            if cursor.rowcount:
                return token
        raise _error("No se pudo iniciar sesión. Intentá nuevamente.", 503)

    def register(self, username, password, display_name):
        normalized = _normalize_username(username)
        if normalized is None:
            raise _error("El usuario debe tener entre 3 y 32 caracteres: letras, números, punto, guion o guion bajo.", 422)
        name = _validated_display_name(display_name)
        if not _valid_password(password):
            raise _error("La contraseña debe tener entre 10 y 128 caracteres.", 422)
        # Derive the hash before taking SQLite's writer lock.
        salt = secrets.token_bytes(16)
        digest = _hash_password(password, salt)
        with self.store.connect() as db:
            cursor = db.execute(
                """INSERT INTO users(username,display_name,password_salt,password_hash,password_rounds,created_at)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(username) DO NOTHING""",
                (normalized, name, salt, digest, PBKDF2_ROUNDS, int(time.time())),
            )
            if not cursor.rowcount:
                raise _error("Ese nombre de usuario ya existe.", 409)
            user = {"id": cursor.lastrowid, "username": normalized, "display_name": name}
            token = self._new_session(db, user["id"])
        return {"user": user, "token": token}

    def login(self, username, password, client_id=None):
        normalized = _normalize_username(username)
        self._throttle.reserve(normalized, client_id)
        if not _valid_password(password):
            raise _error("Usuario o contraseña incorrectos.", 401)
        with self.store.connect() as db:
            row = db.execute(
                """SELECT id,username,display_name,password_salt,password_hash,password_rounds
                   FROM users WHERE username=?""",
                (normalized,),
            ).fetchone() if normalized else None
        # Use the same costly derivation for unknown users to reduce account
        # enumeration via timing. The generic login error never reveals user existence.
        salt = row["password_salt"] if row else _DUMMY_SALT
        rounds = row["password_rounds"] if row else PBKDF2_ROUNDS
        expected = row["password_hash"] if row else _DUMMY_HASH
        actual = _hash_password(password, salt, rounds)
        matches = hmac.compare_digest(actual, expected)
        if row is None or not matches:
            raise _error("Usuario o contraseña incorrectos.", 401)
        user = _public_user(row)
        self._throttle.success(normalized)
        with self.store.connect() as db:
            token = self._new_session(db, user["id"])
        return {"user": user, "token": token}

    def authenticate(self, token):
        digest = _token_digest(token)
        if digest is None:
            raise _error("Iniciá sesión para continuar.", 401)
        with self.store.connect() as db:
            row = db.execute(
                """SELECT u.id,u.username,u.display_name
                   FROM auth_sessions s JOIN users u ON u.id=s.user_id
                   WHERE s.token_digest=? AND s.expires_at>?""",
                (digest, int(time.time())),
            ).fetchone()
        if row is None:
            raise _error("La sesión venció o ya no es válida. Volvé a ingresar.", 401)
        return _public_user(row)

    def logout(self, token):
        digest = _token_digest(token)
        if digest is not None:
            with self.store.connect() as db:
                db.execute("DELETE FROM auth_sessions WHERE token_digest=?", (digest,))

    def join_room(self, user_id, room_id):
        """Grant membership only after service has validated the invite code."""
        with self.store.connect() as db:
            room = db.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
            if room is None:
                raise _error("Sala no encontrada.", 404)
            if db.execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone() is None:
                raise _error("Iniciá sesión para continuar.", 401)
            db.execute(
                """INSERT INTO room_memberships(user_id,room_id,joined_at)
                   VALUES(?,?,?) ON CONFLICT(user_id,room_id) DO NOTHING""",
                (user_id, room_id, int(time.time())),
            )
            return dict(room)

    def memberships(self, user_id):
        with self.store.connect() as db:
            return [
                dict(row) for row in db.execute(
                    """SELECT r.* FROM room_memberships m JOIN rooms r ON r.id=m.room_id
                       WHERE m.user_id=? ORDER BY m.joined_at,r.id""",
                    (user_id,),
                )
            ]

    def require_membership(self, user_id, room_id):
        with self.store.connect() as db:
            row = db.execute(
                """SELECT r.* FROM room_memberships m JOIN rooms r ON r.id=m.room_id
                   WHERE m.user_id=? AND m.room_id=?""",
                (user_id, room_id),
            ).fetchone()
        if row is None:
            raise _error("No pertenecés a esta sala.", 403)
        return dict(row)
