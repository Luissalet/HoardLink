"""Short-lived installation grants for the isolated Hub's acceptance probe."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
from hmac import compare_digest
from secrets import token_hex
import sqlite3
from time import time

from .protocol import ProtocolError


class PilotGrants:
    def __init__(self, path, *, clock=time):
        self.path = path
        self.clock = clock
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS pilot_grants (
                installation TEXT PRIMARY KEY, digest TEXT NOT NULL, expires INTEGER NOT NULL,
                revoked INTEGER NOT NULL
            )""")

    def issue(self, installation):
        token = token_hex(32)
        expires = int(self.clock()) + 1800
        with closing(sqlite3.connect(self.path)) as db, db:
            changed = db.execute("INSERT OR IGNORE INTO pilot_grants VALUES (?,?,?,0)",
                                 (installation, sha256(token.encode()).hexdigest(), expires)).rowcount
        if not changed:
            raise ProtocolError("pilot_grant_already_recorded")
        return {"grant_id": installation, "scope": "worker-pilot:check", "expires": expires, "token": token}

    def status(self, installation):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT expires,revoked FROM pilot_grants WHERE installation=?", (installation,)).fetchone()
        if row is None:
            return {"grant_id": installation, "state": "absent"}
        expires, revoked = row
        state = "revoked" if revoked else "expired" if expires <= self.clock() else "active"
        return {"grant_id": installation, "state": state, "scope": "worker-pilot:check", "expires": expires}

    def permits(self, installation, token):
        if not isinstance(token, str) or len(token) != 64 or any(char not in "0123456789abcdef" for char in token):
            return False
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT digest,expires,revoked FROM pilot_grants WHERE installation=?",
                             (installation,)).fetchone()
        return bool(row and not row[2] and row[1] > self.clock()
                    and compare_digest(row[0], sha256(token.encode()).hexdigest()))

    def revoke(self, installation):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO pilot_grants VALUES (?,'',0,1) "
                       "ON CONFLICT(installation) DO UPDATE SET revoked=1", (installation,))
        return self.status(installation)
