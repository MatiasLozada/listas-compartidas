"""Beta gate tests use isolated temporary databases and a loopback HTTP server."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, build_opener, HTTPCookieProcessor
from urllib.error import HTTPError
from http.cookiejar import CookieJar

import uvicorn
from backend.creation_permissions import CreationPermissions, REQUEST_COOLDOWN_SECONDS
from backend.identity import Identity
from backend.main import create_app
from backend.store import Store
from backend.verify_uruk_migration import snapshot

PASSWORD = "local test passphrase only"


class BetaTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "test.sqlite3"
        self.store = Store(self.db)
        self.identity = Identity(self.store)
        self.owner = self.identity.register("matias", PASSWORD, "Matias")["user"]
        self.guest = self.identity.register("guest", PASSWORD, "Matias")["user"]
        self.room = self.store.create_room("Previous room")
        self.app = create_app(self.db, beta_mode=True, admin_username="MATIAS")

    def start(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.base = f"http://127.0.0.1:{self.sock.getsockname()[1]}/api/v1"
        self.server = uvicorn.Server(uvicorn.Config(self.app, log_level="error", lifespan="off"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(.05)
        self.assertTrue(self.server.started)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)
        self.sock.close()

    def call(self, client, method, path, body=None, code=None):
        headers = {"Content-Type": "application/json"}
        if code:
            headers["X-Room-Code"] = code
        req = Request(self.base + path, method=method, headers=headers,
                      data=json.dumps(body).encode() if body is not None else None)
        try:
            with client.open(req, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as e:
            with e:
                return e.code, json.load(e)

    def test_beta_request_approval_revocation_http(self):
        self.start()
        owner, guest, anon = [build_opener(HTTPCookieProcessor(CookieJar())) for _ in range(3)]
        for client, username in ((owner, "matias"), (guest, "guest")):
            self.assertEqual(self.call(client, "POST", "/auth/login", {"username":username,"password":PASSWORD})[0], 200)
        permission = "/auth/creation-permission"
        request = "/auth/creation-request"
        requests = "/admin/creation-requests"
        decision = requests + "/" + str(self.guest["id"])
        self.assertEqual(self.call(anon, "GET", permission)[0], 401)
        self.assertEqual(self.call(anon, "GET", requests)[0], 401)
        self.assertEqual(self.call(owner, "GET", permission)[1], {"is_admin":True,"status":"approved","can_create":True,"beta_mode":True})
        self.assertEqual(self.call(guest, "GET", permission)[1], {"is_admin":False,"status":"not_requested","can_create":False,"beta_mode":True})
        with patch.dict(os.environ, {"LISTAS_CREATE_KEY":"legacy-secret-key"}):
            self.assertFalse(self.call(guest, "GET", "/config")[1]["requires_create_key"])
            self.assertEqual(self.call(guest, "POST", "/rooms", {"name":"bad","create_key":"legacy-secret-key"})[0], 403)
        self.assertEqual(self.call(guest, "GET", requests)[0], 403)
        self.assertEqual(self.call(guest, "PUT", decision, {"status":"approved"})[0], 403)
        self.assertEqual(self.call(guest, "POST", "/rooms/join", {"code":self.room["code"]})[0], 200)
        self.assertEqual(self.call(guest, "GET", "/boards", code=self.room["code"])[0], 200)
        self.assertEqual(self.call(guest, "POST", request)[1]["status"], "pending")
        first = self.call(owner, "GET", requests)[1]
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["user_id"], self.guest["id"])
        self.assertEqual(set(first[0]), {"user_id","username","display_name","status","requested_at","decided_at"})
        self.assertEqual(self.call(guest, "POST", request)[1]["status"], "pending")
        self.assertEqual(self.call(owner, "GET", requests)[1], first)
        self.assertEqual(self.call(owner, "PUT", decision, {"status":"revoked"})[0], 409)
        self.assertEqual(self.call(owner, "PUT", decision, {"status":"rejected"})[1]["status"], "rejected")
        self.assertEqual(self.call(guest, "POST", request)[0], 429)
        with patch("backend.creation_permissions.time.time", return_value=time.time()+REQUEST_COOLDOWN_SECONDS+1):
            self.assertEqual(self.call(guest, "POST", request)[1]["status"], "pending")
        self.assertEqual(self.call(owner, "PUT", decision, {"status":"approved"})[1]["status"], "approved")
        self.assertEqual(self.call(guest, "GET", permission)[1]["can_create"], True)
        self.assertEqual(self.call(guest, "POST", "/rooms", {"name":"one"})[0], 201)
        self.assertEqual(self.call(guest, "POST", "/rooms", {"name":"two"})[0], 201)
        self.assertEqual(self.call(owner, "POST", "/rooms", {"name":"admin"})[0], 201)
        self.assertEqual(len(self.call(guest, "GET", "/auth/rooms")[1]), 3)
        self.assertEqual(self.call(owner, "PUT", requests+"/"+str(self.owner["id"]), {"status":"revoked"})[0], 403)
        self.assertEqual(self.call(owner, "PUT", decision, {"status":"revoked"})[1]["status"], "revoked")
        self.assertEqual(self.call(guest, "POST", "/rooms", {"name":"blocked"})[0], 403)
        self.assertEqual(len(self.call(guest, "GET", "/auth/rooms")[1]), 3)
        self.assertEqual(self.call(guest, "GET", "/boards", code=self.room["code"])[0], 200)
        persisted = CreationPermissions(Store(self.db), beta_mode=True)
        self.assertTrue(persisted.permission(self.owner["id"])["is_admin"])
        self.assertEqual(persisted.permission(self.guest["id"])["status"], "revoked")
        self.assertEqual(self.call(owner, "PUT", decision, {"status":"approved"})[0], 200)

    def test_admin_fail_closed_and_claim_prevention(self):
        with self.assertRaisesRegex(RuntimeError, "differs"):
            create_app(self.db, beta_mode=True, admin_username="guest")
        other = Path(self.temp.name) / "empty.sqlite3"
        with self.assertRaisesRegex(RuntimeError, "already registered"):
            create_app(other, beta_mode=True, admin_username="matias")
        with self.assertRaisesRegex(RuntimeError, "requires"):
            create_app(other, beta_mode=True)
        empty = Store(other)
        with empty.connect() as db:
            self.assertFalse(db.execute("SELECT 1 FROM beta_admin").fetchone())
        registered = Identity(empty).register("matias", PASSWORD, "other")["user"]
        self.assertFalse(CreationPermissions(empty).permission(registered["id"])["is_admin"])
        self.assertFalse(CreationPermissions(self.store).permission(self.guest["id"])["is_admin"])
        with self.assertRaisesRegex(RuntimeError, "without authentication"):
            create_app(self.db, require_auth=False)

    def test_v5_copy_and_backup_preserve_rows(self):
        other = Path(self.temp.name) / "v5.sqlite3"
        with patch("backend.migrations.migrate_beta"):
            old = Store(other)
        account = Identity(old).register("previous", PASSWORD, "Previous")
        room = old.create_room("Previous")
        Identity(old).join_room(account["user"]["id"], room["id"])
        before = snapshot(other)
        self.assertEqual(before[0], 5)
        upgraded = Store(other)
        self.assertEqual(snapshot(upgraded.migration_backup), before)
        after = snapshot(other, before[1], before[2])
        self.assertEqual(after, (6, *before[1:]))
        self.assertEqual(Identity(upgraded).authenticate(account["token"]), account["user"])
        self.assertEqual(Identity(upgraded).memberships(account["user"]["id"]), [room])
        self.assertIn(".pre-v6-", upgraded.migration_backup.name)
        self.assertIsNone(Store(other).migration_backup)

if __name__ == "__main__":
    unittest.main()
