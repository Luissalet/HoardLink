"""Verify that a separate process under the isolated Hub SID can sign a Ping."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from time import monotonic, sleep
from uuid import uuid4

from .protocol import ProtocolError
from .runtime import checked_path


def inspect_signer_report(report, parent, child_pid, peer):
    seen = report.get("caller")
    server = report.get("service")
    if (not isinstance(seen, dict) or not isinstance(server, dict) or seen.get("pid") != child_pid
            or child_pid == parent["pid"] or seen.get("user_sid") != parent["user_sid"]
            or not str(seen.get("desktop", "")).startswith("HoardAgora-")
            or seen.get("has_console_window") is not False
            or server.get("ready") is not True
            or any(server.get(key) != peer.get(key) for key in ("pid", "user_sid", "created_filetime"))):
        raise ProtocolError("native_independent_signer_unconfirmed")
    return True


def _root(value, installation):
    root = checked_path(value, directory=True)
    if (re.fullmatch(r"[0-9a-f]{32}", installation) is None or root.name != installation
            or "_qa" not in root.parts or root.parent.name != "pilot-data"):
        raise ProtocolError("independent_signer_outside_pilot")
    return root


def report_from_child(root, installation, expected_sid):
    from .pilot_grant_bridge import GrantRelay
    from .windows_launch import identity

    root = _root(root, installation)
    recorded = identity()
    if (recorded["user_sid"] != expected_sid or not recorded["desktop"].startswith("HoardAgora-")
            or recorded["has_console_window"]):
        raise ProtocolError("independent_signer_wrong_identity")
    permitted = {key: recorded[key] for key in ("pid", "user_sid", "desktop", "has_console_window")}
    client = GrantRelay(root, installation, expected_sid, None)._client()
    print(json.dumps({"caller": permitted, "service": client.request("ping", {})}), flush=True)


def check_from_hub(root, installation, hub_sid, peer):
    from .pilot import CLOSED
    from .windows_launch import identity, launch

    root = _root(root, installation)
    parent = identity()
    exe = checked_path(Path(sys.executable).resolve(), directory=False)
    if (getattr(sys, "frozen", False) is not True or exe.name != "HoardAgoraPilotCtl.exe"
            or parent["user_sid"] != hub_sid):
        raise ProtocolError("independent_signer_requires_isolated_hub_executable")
    log = root / f"signer-check-{uuid4().hex}.json"
    argv = [str(exe), "signer-check", "--root", str(root), "--installation-id", installation, "--hub-sid", hub_sid]
    with log.open("xb") as out:
        child = launch(argv, cwd=root, env={**CLOSED, "FAUSTUS_DIR": str(root / "faustus")},
                       log=out, job_sid=None, policy={"service_sid": hub_sid}, fixture=True)
    try:
        deadline = monotonic() + 10
        while (code := child.poll()) is None:
            if monotonic() >= deadline:
                raise ProtocolError("independent_signer_timeout")
            sleep(0.05)
        if code != 0:
            raise ProtocolError("independent_signer_failed")
        with log.open("r", encoding="utf-8") as received:
            report = json.loads(received.read(4096))
        if not isinstance(report, dict):
            raise ProtocolError("independent_signer_invalid_report")
        return inspect_signer_report(report, parent, child.pid, peer)
    finally:
        try:
            child.terminate()
        finally:
            child.close()
