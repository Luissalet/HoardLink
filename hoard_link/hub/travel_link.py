"""The PC's way to a Spark for the travel mode: one SSH command per thing asked, and pipes for the data."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shlex
import subprocess
import tarfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from .. import _process
from .._process import popen_hidden
from . import placement_remote, travel_carry, travel_front, travel_paths, travel_screen, travel_serve, travel_state

PROTOCOL = 1
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4", "-o", "TCPKeepAlive=yes"]
STACK = "~/hoard-travel"
#: What a dropped connection says for itself; a command that ran and failed is not asked again.
DROPPED = ("connection timed out", "connection reset", "connection closed", "connection refused", "broken pipe", "no route to host",
           "kex_exchange_identification", "not responding", "timed out", "could not resolve", "unreachable")
PUBLISH = """import hashlib, io, os, sys, tarfile
from pathlib import Path
home, data = Path(sys.argv[1]).expanduser(), sys.stdin.buffer.read()
if hashlib.sha256(data).hexdigest() != sys.argv[2]:
    sys.exit("incomplete upload")
(home / "bin").mkdir(parents=True, exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(data)) as tar:
    for member in tar:
        new = home / "bin" / (member.name + ".new")
        new.write_bytes(tar.extractfile(member).read())
        os.replace(new, home / "bin" / member.name)
"""


class LinkError(RuntimeError):
    """The Spark could not be reached (``dropped``) or said no."""

    def __init__(self, text: str, *, dropped: bool = False, answer: Optional[dict[str, Any]] = None):
        super().__init__(text)
        self.dropped, self.answer = dropped, answer or {}


def helper_files() -> dict[str, bytes]:
    """What runs on the Spark, from this very copy of the Hub. ``travel_node.py`` is read, never imported: it is for Linux."""
    modules = {"travel_node.py": Path(__file__).with_name("travel_node.py"), "travel_front.py": travel_front.__file__, "travel_carry.py": travel_carry.__file__,
               "travel_paths.py": travel_paths.__file__, "travel_state.py": travel_state.__file__, "placement_remote.py": placement_remote.__file__,
               "placement_process.py": _process.__file__, "travel_screen.py": travel_screen.__file__, "travel_serve.py": travel_serve.__file__,
               "travel_screen.html": Path(__file__).with_name("travel_screen.html")}
    return {name: Path(file).read_bytes().replace(b"\r\n", b"\n") for name, file in modules.items()}


class Node:
    """One Spark. ``ssh`` is its name in this PC's SSH settings."""

    def __init__(self, ssh: str, *, name: str = "", stack: str = ""):
        self.ssh, self.name = ssh, name or ssh
        self.stack = stack or os.environ.get("HOARD_TRAVEL_STACK") or STACK
        self.home = ""
        self._stopped, self._running = False, set()

    def stop(self) -> None:
        """Let go of whatever is being asked or copied: the person has cancelled."""
        self._stopped = True
        for process in list(self._running):
            with contextlib.suppress(OSError):
                process.kill()

    def go_on(self) -> None:
        self._stopped = False

    def _open(self, command: str) -> subprocess.Popen:
        if self._stopped:
            raise LinkError("cancelled / cancelado")
        process = popen_hidden(self._args(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._running.add(process)
        return process

    # -- plumbing
    def _args(self, command: str) -> list[str]:
        extra = shlex.split(os.environ.get("HOARD_TRAVEL_SSH_OPTIONS", ""))
        return [SSH[0], *extra, *SSH[1:], self.ssh, command]

    def _command(self, *words: str) -> str:
        return " ".join([f"python3 {self.stack}/bin/travel_node.py", *(shlex.quote(w) for w in words)])

    def raw(self, command: str, data: bytes = b"", timeout: float = 60) -> tuple[int, bytes, str]:
        process = self._open(command)
        try:
            out, err = process.communicate(data, timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise LinkError(f"{self.name}: no answer in {timeout:.0f} s / {self.name}: sin respuesta en {timeout:.0f} s", dropped=True) from None
        finally:
            self._running.discard(process)
        return process.returncode, out, err.decode("utf-8", "replace").strip()

    def call(self, command: str, *words: str, body: Any = None, data: bytes = b"", timeout: float = 60, tries: int = 3,
             said: Optional[Callable[[dict[str, Any]], None]] = None) -> dict[str, Any]:
        """Run one command of ``travel_node.py`` and return what it says. A dropped connection is tried again; a refusal raises."""
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        for attempt in range(1, tries + 1):
            try:
                code, out, err = self._said(self._command(command, *words), data, timeout, said)
                rows = [line for line in out.decode("utf-8", "replace").splitlines() if line.startswith("{")]
                answer = json.loads(rows[-1]) if rows else {}
                if answer.get("ok"):
                    return answer
                if answer and "say" not in answer:
                    raise LinkError(str(answer.get("error") or "")[:600] or f"{command}: {json.dumps(answer)[:300]}", answer=answer)
                text = err[-400:] or f"exit {code}"
                raise LinkError(f"{self.name}: {text}", dropped=code == 255 or any(mark in text.lower() for mark in DROPPED))
            except LinkError as exc:
                if not exc.dropped or attempt == tries or self._stopped:
                    raise
                time.sleep(2.0 * attempt)
        raise AssertionError

    def _said(self, command: str, data: bytes, timeout: float, said: Optional[Callable[[dict[str, Any]], None]]) -> tuple[int, bytes, str]:
        if said is None:
            return self.raw(command, data, timeout)
        process, rows, errors = self._open(command), [], []
        clock = threading.Timer(timeout, process.kill)
        clock.start()
        drain = threading.Thread(target=lambda: errors.append(process.stderr.read()), daemon=True)
        drain.start()
        try:
            with contextlib.suppress(OSError):
                process.stdin.write(data)
                process.stdin.close()
            for line in process.stdout:
                rows.append(line)
                if line.startswith(b'{"say"'):
                    with contextlib.suppress(ValueError):
                        said(json.loads(line))
            process.wait()
        finally:
            clock.cancel()
            process.kill()
            self._running.discard(process)
        drain.join(5)
        return process.returncode, b"".join(rows), b"".join(errors).decode("utf-8", "replace").strip()

    @contextlib.contextmanager
    def pipe(self, command: str, *words: str) -> Iterator[subprocess.Popen]:
        """The command with its two pipes open. What it wrote on its error channel explains a copy that breaks."""
        process, errors = self._open(self._command(command, *words)), []
        drain = threading.Thread(target=lambda: errors.append(process.stderr.read()), daemon=True)
        drain.start()
        try:
            yield process
            with contextlib.suppress(OSError):
                process.stdin.close()
            process.wait(60)
        except (travel_carry.CarryError, OSError, ValueError) as exc:
            text = self._reason(process) if isinstance(exc, OSError) else ""
            process.kill()
            drain.join(5)
            err = b"".join(errors).decode("utf-8", "replace").strip()
            dropped = isinstance(exc, OSError) or "connection ended" in str(exc)
            raise LinkError(text or (f"{exc}" + (f" ({err[-200:]})" if err else "")), dropped=dropped and not text) from exc
        finally:
            self._running.discard(process)
            if process.poll() is None:
                process.kill()
            process.wait()

    @staticmethod
    def _reason(process: subprocess.Popen) -> str:
        """The other side closes its end when it refuses; its last message says why."""
        try:
            while True:
                travel_carry.get_message(process.stdout)
        except travel_carry.CarryError as exc:
            return "" if "connection ended" in str(exc) else str(exc)
        except Exception:  # noqa: BLE001 - no reason to be had
            return ""

    # -- the helper
    def publish(self) -> None:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            for name, data in helper_files().items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        data = buffer.getvalue()
        for attempt in (1, 2, 3):
            code, _, err = self.raw(f"python3 -c {shlex.quote(PUBLISH)} {self.stack} {hashlib.sha256(data).hexdigest()}", data, 90)
            if code == 0:
                return
            if code != 255 or attempt == 3:
                raise LinkError(f"{self.name}: {err[-300:] or code}", dropped=code == 255)
            time.sleep(2.0 * attempt)

    def hello(self, *, publish: bool = True) -> dict[str, Any]:
        if publish:
            self.publish()
        answer = self.call("hello")
        if answer.get("protocol") != PROTOCOL:
            raise LinkError(f"{self.name}: helper {answer.get('protocol')}, expected {PROTOCOL}")
        self.home = answer["home"]
        return answer

    # -- data
    def send(self, app: str, part: dict[str, Any], listing: travel_carry.Manifest, progress: Optional[Callable[[int, int], None]] = None) -> dict[str, Any]:
        with self.pipe("take", app) as process:
            travel_carry.put_message(process.stdin, {"patterns": part["patterns"], "into": part["into"]})
            return travel_carry.give(part["path"], part["patterns"], process.stdout, process.stdin, progress, before=listing)

    def fetch(self, app: str, part: dict[str, Any], staged: str | Path, mine: travel_carry.Manifest, *, exact: bool = False,
              progress: Optional[Callable[[int, int], None]] = None, names: Callable[[str], str] = lambda rel: rel) -> dict[str, Any]:
        with self.pipe("give", app) as process:
            travel_carry.put_message(process.stdin, {"patterns": part["patterns"], "into": part["into"], "exact": exact})
            return travel_carry.take(part["path"], part["patterns"], process.stdout, process.stdin, progress, staged=staged, mine=mine, names=names)

    def tunnel(self, local: int, remote: int) -> subprocess.Popen:
        """This PC's ``local`` port is the Spark's ``remote`` one while the process lives."""
        args = self._args("cat")
        return popen_hidden([*args[:-2], "-o", "ExitOnForwardFailure=yes", "-L", f"127.0.0.1:{local}:127.0.0.1:{remote}", *args[-2:]],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
