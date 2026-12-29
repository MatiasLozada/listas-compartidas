"""Identity tests without real application data or external dependencies."""
import sqlite3
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

from backend.identity import Identity, migrate_identity, SESSION_TTL_SECONDS
from backend.store import DomainError


class FixtureStore:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.execute("""CREATE TABLE rooms (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                code TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)""")
            db.execute("INSERT INTO rooms VALUES(1,'Casa','ROOMCODE01','2026-12-29')")
            db.execute("INSERT INTO rooms VALUES(2,'Otro','ROOMCODE02','2026-12-29')")
            migrate_identity(db)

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


class IdentityTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = FixtureStore(Path(self.folder.name) / "identity.sqlite3")
        self.identity = Identity(self.store)

    def register(self, username="matias", password="correct horse battery", display_name="Matías"):
        return self.identity.register(username, password, display_name)

    def test_unique_username_duplicate_display_names_and_no_credentials(self):
        first = self.register(" Matias ")
        second = self.register("matias.otro")
        self.assertEqual(first["user"]["display_name"], second["user"]["display_name"])
        self.assertEqual(first["user"]["username"], "matias")
        self.assertNotEqual(first["user"]["id"], second["user"]["id"])
        self.assertNotEqual(first["token"], second["token"])
        self.assertEqual(set(first["user"]), {"id", "username", "display_name"})
        with self.assertRaises(DomainError) as duplicate:
            self.register("MATIAS")
        self.assertEqual(duplicate.exception.status, 409)

    def test_password_hash_and_token_digest_stored_not_plaintext(self):
        first = self.register()
        self.register("otra")
        with self.store.connect() as db:
            users = db.execute("SELECT * FROM users ORDER BY id").fetchall()
            sessions = db.execute("SELECT * FROM auth_sessions").fetchall()
        self.assertNotEqual(users[0]["password_salt"], users[1]["password_salt"])
        self.assertNotEqual(users[0]["password_hash"], users[1]["password_hash"])
        self.assertNotEqual(users[0]["password_hash"], b"correct horse battery")
        self.assertEqual(len(users[0]["password_hash"]), 32)
        for session in sessions:
            self.assertEqual(len(session["token_digest"]), 32)
            self.assertNotEqual(session["token_digest"], first["token"].encode())
            self.assertEqual(session["expires_at"] - session["created_at"], SESSION_TTL_SECONDS)

    def test_login_errors_generic_case_insensitive_login_and_revocation(self):
        first = self.register()
        login = self.identity.login("MATIAS", "correct horse battery")
        self.assertEqual(login["user"], first["user"])
        self.assertNotEqual(login["token"], first["token"])
        self.assertEqual(self.identity.authenticate(login["token"]), first["user"])
        failures = []
        for username in ["matias", "unknown"]:
            with self.assertRaises(DomainError) as error:
                self.identity.login(username, "not the password")
            failures.append((error.exception.status, str(error.exception)))
        self.assertEqual(failures[0], failures[1])
        self.identity.logout(login["token"])
        self.identity.logout(login["token"])  # idempotent
        with self.assertRaises(DomainError) as expired:
            self.identity.authenticate(login["token"])
        self.assertEqual(expired.exception.status, 401)
        self.assertEqual(self.identity.authenticate(first["token"]), first["user"])

    def test_expired_and_invalid_tokens(self):
        first = self.register()
        with self.store.connect() as db:
            db.execute("UPDATE auth_sessions SET expires_at=?", (int(time.time())-1,))
        for token in [first["token"], None, "", "abc", "A"*43]:
            with self.assertRaises(DomainError) as error:
                self.identity.authenticate(token)
            self.assertEqual(error.exception.status, 401)

    def test_memberships_and_room_isolation(self):
        a = self.register()["user"]["id"]
        b = self.register("other")["user"]["id"]
        self.assertEqual(self.identity.memberships(a), [])
        self.assertEqual(self.identity.join_room(a, 1)["id"], 1)
        self.identity.join_room(a, 1)
        self.assertEqual([room["id"] for room in self.identity.memberships(a)], [1])
        self.identity.join_room(b, 2)
        self.assertEqual(self.identity.require_membership(a, 1)["code"], "ROOMCODE01")
        for uid, rid in [(a, 2), (b, 1)]:
            with self.assertRaises(DomainError) as error:
                self.identity.require_membership(uid, rid)
            self.assertEqual(error.exception.status, 403)

    def test_login_throttles_failed_attempts(self):
        for _ in range(8):
            with self.assertRaises(DomainError) as error:
                self.identity.login("MATIAS", "short", client_id="test")
            self.assertEqual(error.exception.status, 401)
        with self.assertRaises(DomainError) as error:
            self.identity.login("matias", "short", client_id="test")
        self.assertEqual(error.exception.status, 429)
        # A username's lockout does not block a different username.
        with self.assertRaises(DomainError) as error:
            self.identity.login("otro", "short", client_id="test")
        self.assertEqual(error.exception.status, 401)

    def test_invalid_registration_and_idempotent_migrate(self):
        for username, password, name in [
            ("a", "correct horse battery", "Matías"),
            ("a b", "correct horse battery", "Matías"),
            ("matias", "short", "Matías"),
            ("matias", "correct horse battery", "\x00"),
        ]:
            with self.assertRaises(DomainError) as error:
                self.register(username, password, name)
            self.assertEqual(error.exception.status, 422)
        user = self.register()
        with self.store.connect() as db:
            migrate_identity(db)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.identity.authenticate(user["token"]), user["user"])


if __name__ == "__main__":
    unittest.main()
