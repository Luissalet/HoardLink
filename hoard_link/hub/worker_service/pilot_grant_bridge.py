"""Relay one active grant from its isolated Hub into the authenticated service pipe."""

from __future__ import annotations

import os
from pathlib import Path

from .adapter import NativeClient
from .protocol import ProtocolError
from .runtime import checked_path, load_policy


def initialise_signer(data_dir, installation, hub_sid):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    import win32crypt

    from .pilot import write_json

    root = checked_path(data_dir, directory=True)
    if root.name != installation or root.parent.name != "pilot-data" or "_qa" not in root.parts:
        raise ProtocolError("pilot_signer_outside_isolated_hub")
    private = root / "worker-pilot-signing.dpapi"
    public = root / "worker-pilot-public.key"
    relay = root / "worker-pilot-relay.json"
    if any(os.path.lexists(path) for path in (private, public, relay)):
        raise ProtocolError("pilot_signer_already_exists")
    key = Ed25519PrivateKey.generate()
    sealed = win32crypt.CryptProtectData(key.private_bytes_raw(), "Agora pilot signing", None, None, None, 1)
    for path, value in ((private, sealed), (public, key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))):
        with path.open("xb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
    write_json(relay, {"installation_id": installation, "hub_sid": hub_sid, "signing_blob": str(private),
                       "pipe": r"\\.\pipe\HoardAgoraWorker.v1"})


class GrantRelay:
    def __init__(self, data_dir, installation, hub_sid, grants, *, client_factory=NativeClient):
        self.root = Path(data_dir)
        self.installation = installation
        self.hub_sid = hub_sid
        self.grants = grants
        self.client_factory = client_factory
        self._delegated_probe_token = None

    def _policy(self):
        spec = load_policy(self.root / "worker-pilot-relay.json")
        expected_key = self.root / "worker-pilot-signing.dpapi"
        if (spec.get("installation_id") != self.installation or spec.get("hub_sid") != self.hub_sid
                or spec.get("fixture", False) is not False or spec.get("signing_blob") != str(expected_key)):
            raise ProtocolError("pilot_grant_relay_policy_mismatch")
        return spec

    def _client(self):
        return self.client_factory(self._policy())

    def deliver(self, fields):
        if (set(fields) != {"installation", "token", "expires", "service_sid"}
                or fields["installation"] != self.installation
                or not self.grants.permits(self.installation, fields["token"])):
            raise ProtocolError("pilot_grant_relay_rejected")
        expires = fields["expires"]
        if type(expires) is not int or self.grants.status(self.installation).get("expires") != expires:
            raise ProtocolError("pilot_grant_relay_rejected")
        proof = self._client().request("provision_grant", {
            "installation": self.installation, "token": fields["token"], "expires": str(expires),
        })
        result = {"grant_id": self.installation, "service_sid": fields["service_sid"], "stored": True,
                  "expires": expires}
        if proof != result:
            raise ProtocolError("pilot_grant_relay_binding_mismatch")
        # The isolated Hub already issued this credential. Keep it in memory only so the
        # same request can be checked after SCM has stopped and the service DPAPI is unavailable.
        self._delegated_probe_token = fields["token"]
        return result

    def delegated_check(self):
        from .pilot import request

        token = self._delegated_probe_token
        if token is None:
            raise ProtocolError("pilot_delegated_probe_missing")
        status, _ = request(f"/api/worker-pilot/grants/{self.installation}/check", token)
        if status not in (200, 401, 403):
            raise ProtocolError("pilot_delegated_probe_unconfirmed")
        return {"grant_id": self.installation, "status": status}

    def discard_signing(self):
        if self.grants.status(self.installation)["state"] not in {"absent", "revoked"}:
            raise ProtocolError("pilot_signing_key_still_in_use")
        self._policy()
        for name in ("worker-pilot-signing.dpapi", "worker-pilot-public.key"):
            path = self.root / name
            if os.path.lexists(path):
                checked_path(path, directory=False).unlink()
        return {"grant_id": self.installation, "signing_key_absent": True}

    def service_identity(self):
        from .signer_check import check_from_hub

        client = self._client()
        peer = client.request("ping", {})
        return {"identity": peer, "missing_key_rejected": client.probe_rejected_key(missing=True),
                "incorrect_signature_rejected": client.probe_rejected_key(missing=False),
                "same_sid_signer_accepted": check_from_hub(self.root, self.installation, self.hub_sid, peer)}

    def canary(self, operation):
        if operation == "provider_canary":
            if self.grants.status(self.installation)["state"] != "revoked":
                raise ProtocolError("pilot_provider_requires_revoked_grant")
        elif operation not in ("console_canary", "acl_canary"):
            raise ProtocolError("pilot_native_canary_disabled")
        return self._client().request(operation, {"installation": self.installation})

    def binding(self):
        result = self._client().request("grant_binding", {"installation": self.installation})
        if result == {"stored": False}:
            return result
        if (set(result) != {"grant_id", "service_sid", "stored", "expires"}
                or result["grant_id"] != self.installation or result["stored"] is not True
                or type(result["expires"]) is not int):
            raise ProtocolError("pilot_grant_relay_binding_mismatch")
        return result
