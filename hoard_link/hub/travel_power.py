"""Switching the PC off when everything is on the Spark, and what it takes to switch it on from far away.

Nothing here changes a setting of Windows or of the board: :func:`look` only reads, and says what the person would have to
do. Waking works through the network cable: a card with current keeps listening while the PC is off; Wi-Fi does not."""

from __future__ import annotations

import json
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Optional

from .._process import run_hidden

GRACE_S = 30
_cache: dict[str, Any] = {}
_lock = threading.Lock()

ASK = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$cards = @(Get-NetAdapter -Physical | ForEach-Object { [pscustomobject]@{ name = $_.Name; card = $_.InterfaceDescription; up = ($_.Status -eq 'Up'); mac = $_.MacAddress; wired = ("$($_.MediaType)" -eq '802.3') } })
$armed = @(powercfg /devicequery wake_armed)
$fast = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power').HiberbootEnabled
$board = Get-CimInstance Win32_BaseBoard
$logon = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon').AutoAdminLogon
[pscustomobject]@{ cards = $cards; armed = $armed; fast = $fast; board = "$($board.Manufacturer) $($board.Product)"; logon = "$logon" } | ConvertTo-Json -Compress -Depth 4
"""


def _t(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def judge(seen: dict[str, Any]) -> dict[str, Any]:
    """From what the machine says: can it be woken now, with which card, and the steps that are missing."""
    cards = [c for c in seen.get("cards") or [] if isinstance(c, dict)]
    armed = {str(name).strip().lower() for name in seen.get("armed") or []}
    # A card on the board outlives a dock or a USB one, which lose current when the PC is off.
    wired = sorted((c for c in cards if c.get("wired")), key=lambda c: ("usb" in str(c.get("card")).lower(), not c.get("up")))
    best = next((c for c in wired if c.get("up")), wired[0] if wired else None)
    steps = []
    if best is None:
        return {"can": False, "why": _t("Este PC no tiene tarjeta de red por cable.", "This PC has no wired network card."), "steps": [], "mac": ""}
    if not best.get("up"):
        steps.append(_t(f"Conecta un cable de red a la toma de la placa ({best['card']}): por Wi-Fi no se puede encender.",
                        f"Plug a network cable into the board ({best['card']}): it cannot be switched on over Wi-Fi."))
    if str(best.get("card")).lower() not in armed:
        steps.append(_t(f"En el Administrador de dispositivos, «{best['card']}», Administración de energía: marca «Permitir que este dispositivo reactive el equipo».",
                        f"In Device Manager, “{best['card']}”, Power Management: tick “Allow this device to wake the computer”."))
    if seen.get("fast"):
        steps.append(_t("En Opciones de energía, desactiva «Activar inicio rápido»: con él, muchas placas no escuchan la red apagadas.",
                        "In Power Options, turn off “fast startup”: with it, many boards do not listen to the network when off."))
    board = str(seen.get("board") or "").strip()
    if not seen.get("tried"):
        where = "Advanced, APM Configuration, Power On By PCI-E" if "asus" in board.lower() else "Wake on LAN"
        steps.append(_t(f"En la BIOS{f' de tu placa ({board})' if board else ''}, activa «{where}».", f"In the BIOS{f' of your board ({board})' if board else ''}, turn on “{where}”."))
    after = None if str(seen.get("logon")) == "1" else _t("Al encenderse se queda en la pantalla de inicio de sesión: el Hub del PC no arranca hasta que entres.",
                                                          "Once on, it waits at the sign-in screen: the PC's Hub does not start until you sign in.")
    can = bool(best.get("up")) and str(best.get("card")).lower() in armed
    return {"can": can, "card": best.get("card"), "mac": re.sub(r"[^0-9A-F]", "", str(best.get("mac") or "").upper()), "steps": steps, "after": after,
            "why": None if can else _t("Ahora mismo no se puede encender a distancia.", "Right now it cannot be switched on from far away.")}


def look(*, fresh: bool = False) -> dict[str, Any]:
    """Read-only, about a second the first time; remembered for a while."""
    with _lock:
        if not fresh and _cache and time.monotonic() - _cache["at"] < 600:
            return _cache["said"]
        said: dict[str, Any] = {"can": False, "steps": [], "mac": "", "why": _t("Solo se sabe en Windows.", "Only known on Windows.")}
        if sys.platform == "win32":
            try:
                done = run_hidden(["powershell", "-NoProfile", "-NonInteractive", "-Command", ASK], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=60)
                said = judge(json.loads(done.stdout.decode("utf-8", "replace").strip() or "{}"))
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                said = {**said, "why": _t(f"No se ha podido mirar: {exc}", f"It could not be read: {exc}")}
        _cache.update(at=time.monotonic(), said=said)
        return said


def _command(name: str, usual: list[str]) -> Optional[list[str]]:
    """The command of this system; ``HOARD_TRAVEL_SHUTDOWN`` (``off command|cancel command``) replaces both in tests."""
    given = os.environ.get("HOARD_TRAVEL_SHUTDOWN", "")
    if given:
        off_, _, cancel_ = given.partition("|")
        return shlex.split(off_ if name == "off" else cancel_)
    return usual if sys.platform == "win32" else None


def _run(command: Optional[list[str]]) -> dict[str, Any]:
    if command is None:
        return {"ok": False, "status": 409, "error": "Esto solo se hace en Windows."}
    try:
        done = run_hidden(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "status": 500, "error": str(exc)}
    return {"ok": done.returncode == 0, **({} if done.returncode == 0 else {"status": 500, "error": done.stdout.decode("utf-8", "replace").strip()[-300:]})}


def off(grace_s: int = GRACE_S) -> dict[str, Any]:
    """A full shutdown (not the hybrid one of the Start menu, after which the network cannot wake the PC), with time to cancel."""
    return {**_run(_command("off", ["shutdown", "/s", "/t", str(grace_s)])), "in_s": grace_s}


def cancel() -> dict[str, Any]:
    return _run(_command("cancel", ["shutdown", "/a"]))


def wake(mac: str, *, port: int = 9, send: Any = None) -> dict[str, Any]:
    """The packet that a sleeping card waits for, from this machine to every device of its networks."""
    digits = re.sub(r"[^0-9A-Fa-f]", "", mac)
    if len(digits) != 12:
        return {"ok": False, "status": 409, "error": "No se sabe la dirección de la tarjeta del PC."}
    packet = b"\xff" * 6 + bytes.fromhex(digits) * 16
    addresses = {"255.255.255.255", *_broadcasts()}
    sent = 0
    for address in sorted(addresses):
        for _ in range(3):
            try:
                if send is not None:
                    send(packet, address)
                else:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
                        out.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                        out.sendto(packet, (address, port))
                sent += 1
            except OSError:
                break
    return {"ok": sent > 0, "sent": sent, **({} if sent else {"status": 500, "error": "No se ha podido enviar nada a la red."})}


def _broadcasts() -> set[str]:
    """The broadcast address of each network of this Linux machine."""
    if not sys.platform.startswith("linux"):
        return set()
    try:
        rows = json.loads(run_hidden(["ip", "-j", "-4", "addr"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout or b"[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        return set()
    out = set()
    for row in rows:
        for info in row.get("addr_info") or []:
            address, bits = info.get("local") or "", int(info.get("prefixlen") or 32)
            if info.get("scope") != "global" or row.get("ifname", "").startswith(("docker", "br-", "veth", "tailscale")):
                continue
            # An address given as a single host (/32) still sits on the usual home network.
            import ipaddress
            out.add(str(ipaddress.ip_network(f"{address}/{24 if bits == 32 else bits}", strict=False).broadcast_address))
    return out
