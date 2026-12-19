"""Seal one isolated Hub grant in the service account's own DPAPI scope."""

from __future__ import annotations

from hmac import compare_digest
import json
import os
from pathlib import Path
import re
from time import time
from uuid import uuid4

from .protocol import ProtocolError
from .runtime import checked_path

STORE_NAME = "agora-delegation.dpapi"


class UserDPAPI:
    def protect(self, value, entropy):
        import win32crypt

        return win32crypt.CryptProtectData(value, "Agora pilot", entropy, None, None, 1)

    def unprotect(self, value, entropy):
        import win32crypt

        return win32crypt.CryptUnprotectData(value, entropy, None, None, 1)[1]


class DelegationStore:
    def __init__(self, control, installation, service_sid, identity, crypt, *, clock=time):
        path = checked_path(control, directory=True)
        if (not re.fullmatch(r"[0-9a-f]{32}", installation) or path.name != "control"
                or path.parent.name != "state" or path.parent.parent.name != installation
                or path.parent.parent.parent.name != "pilot-service" or "_qa" not in path.parts):
            raise ProtocolError("invalid_pilot_delegation_store")
        if (identity.get("user_sid") != service_sid or type(identity.get("session")) is not int
                or identity["session"] != 0 or identity.get("station_visible") is not False):
            raise ProtocolError("pilot_delegation_wrong_service_identity")
        self.path = path / STORE_NAME
        self.installation = installation
        self.sid = service_sid
        self.entropy = f"Agora pilot 1:{installation}:{service_sid}".encode("ascii")
        self.crypt = crypt
        self.clock = clock

    def _validate(self, fields):
        if (set(fields) != {"installation", "token", "expires"} or fields["installation"] != self.installation
                or not isinstance(fields["token"], str) or re.fullmatch(r"[0-9a-f]{64}", fields["token"]) is None
                or not isinstance(fields["expires"], str) or re.fullmatch(r"[0-9]{1,15}", fields["expires"]) is None):
            raise ProtocolError("invalid_pilot_delegation")
        if int(fields["expires"]) <= self.clock():
            raise ProtocolError("expired_pilot_delegation")

    def _read(self):
        file = checked_path(self.path, directory=False)
        with file.open("rb") as stream:
            data = stream.read(16385)
        if not data or len(data) > 16384:
            raise ProtocolError("invalid_pilot_delegation_blob")
        try:
            fields = json.loads(self.crypt.unprotect(data, self.entropy))
        except ValueError:
            raise ProtocolError("invalid_pilot_delegation_blob") from None
        if not isinstance(fields, dict):
            raise ProtocolError("invalid_pilot_delegation_blob")
        self._validate(fields)
        return fields

    def binding(self):
        if not os.path.lexists(self.path):
            return {"stored": False}
        grant = self._read()
        return {"stored": True, "grant_id": self.installation, "service_sid": self.sid,
                "expires": int(grant["expires"])}

    def provision(self, fields):
        self._validate(fields)
        if os.path.lexists(self.path):
            previous = self._read()
            if not compare_digest(previous["token"], fields["token"]) or previous["expires"] != fields["expires"]:
                raise ProtocolError("pilot_delegation_already_bound")
            return self.binding()
        sealed = self.crypt.protect(json.dumps(fields, separators=(",", ":")).encode(), self.entropy)
        if not sealed or len(sealed) > 16384:
            raise ProtocolError("invalid_pilot_delegation_blob")
        staged = self.path.with_name(f".{STORE_NAME}.{uuid4().hex}")
        try:
            with staged.open("xb") as stream:
                stream.write(sealed)
                stream.flush()
                os.fsync(stream.fileno())
            # The worker host serializes requests and the protected control folder denies worker writes.
            if os.path.lexists(self.path):
                raise ProtocolError("pilot_delegation_already_bound")
            staged.replace(self.path)
        finally:
            staged.unlink(missing_ok=True)
        return self.binding()
