"""Record owned pilot resources before mutation and reconcile them on rollback."""

from __future__ import annotations

from hashlib import sha256
import json

from .pilot import write_json
from .protocol import ProtocolError
from .runtime import load_policy


def _plan_digest(plan):
    return sha256(json.dumps(plan, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class InstallJournal:
    """Each operation inspects its own marker and refuses objects it cannot attribute."""

    def __init__(self, path, plan, operations, *, open_new=False, hub=None):
        self.path = path
        self.operations = dict(operations)
        self.digest = _plan_digest(plan)
        if path.exists():
            previous = load_policy(path)
            if (previous.get("installation_id") != plan["installation_id"]
                    or previous.get("plan_sha256") != self.digest
                    or not set(previous["resources"]).issubset(self.operations)):
                raise ProtocolError("foreign_pilot_manifest")
            self.state = previous
        elif open_new:
            self.state = {"installation_id": plan["installation_id"], "plan_sha256": self.digest,
                          "state": "creating", "resources": {}}
            if hub is not None:
                self.state["hub"] = hub
            self._save()
        else:
            raise ProtocolError("pilot_manifest_missing")

    def _save(self):
        write_json(self.path, self.state)

    def record(self, **evidence):
        self.state.update(evidence)
        self._save()

    def _remember(self, name, state, identity=None):
        self.state["resources"][name] = {"state": state, "identity": identity}
        self._save()

    def require_forward(self):
        if self.state.get("rollback_ready") is True:
            raise ProtocolError("pilot_rollback_already_prepared")
        if self.state["state"] != "creating":
            raise ProtocolError("pilot_manifest_not_creating")

    def provision(self):
        self.require_forward()
        entries = self.state["resources"]
        for name, op in self.operations.items():
            if name not in entries:
                if op.inspect(None) is not None:
                    raise ProtocolError("pilot_target_already_exists")
                self._remember(name, "creating")
            entry = entries[name]
            live = op.inspect(entry["identity"])
            if live is None:
                if entry["state"] != "creating":
                    raise ProtocolError("pilot_target_disappeared")
                op.create()
                live = op.inspect(None)
            if live is None or (entry["identity"] is not None and live != entry["identity"]):
                raise ProtocolError("pilot_target_not_verified")
            self._remember(name, "present", live)

    def reconcile(self):
        for name, op in self.operations.items():
            entry = self.state["resources"].get(name)
            if entry is None:
                continue
            live = op.inspect(entry["identity"])
            if live is not None and entry["identity"] is not None and live != entry["identity"]:
                raise ProtocolError("pilot_target_identity_changed")
            if live is not None and entry["state"] == "creating":
                self._remember(name, "present", live)

    def remove(self):
        entries = self.state["resources"]
        self.record(state="removing")
        for name, op in reversed(tuple(self.operations.items())):
            if name not in entries:
                continue
            entry = entries[name]
            live = op.inspect(entry["identity"])
            if live is not None:
                if entry["state"] == "removed" or (entry["identity"] is not None and live != entry["identity"]):
                    raise ProtocolError("pilot_target_identity_changed")
                self._remember(name, "removing", live)
                op.remove(live)
            if op.inspect(entry["identity"]) is not None:
                raise ProtocolError("pilot_target_still_present")
            self._remember(name, "removed", live or entry["identity"])
        self.record(state="removed")

    def verify_removed(self):
        if self.state["state"] != "removed":
            raise ProtocolError("pilot_manifest_not_removed")
        entries = self.state["resources"]
        for name, entry in entries.items():
            if entry["state"] != "removed" or self.operations[name].inspect(entry["identity"]) is not None:
                raise ProtocolError("pilot_target_still_present")
