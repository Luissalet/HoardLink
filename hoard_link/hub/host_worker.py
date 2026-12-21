"""The process of one hosted app. Run by path by ``host_front.py`` with the app's own interpreter; standard library only.

It runs the app's normal launch command (``-m package args`` or ``script.py args``) unchanged, with three differences:

* the app's vendored ``hoard_link`` resolves to the Hub's copy (``library: "hub"``), so every hosted app runs one version
  of the shared code. The vendored copy stays on disk for whoever runs the repository on its own;
* binding the app's public port gives it a free loopback port instead. The front keeps the public port and passes the
  traffic on. The app still reads its public port everywhere (``getsockname``, ``server_port``), and its own calls to that
  port reach itself;
* the front can ask it to finish (the same as Ctrl+C), which works the same on Windows and Linux.

If the front goes away, the process looks for its successor for a while (``front.json``) and ends when there is none.
"""

import _thread
import errno
import importlib.machinery
import importlib.util
import json
import os
import runpy
import socket
import sys
import threading
import time
from pathlib import Path

ORPHAN_S = 90.0
GRACE_S = 4.0
LOOPBACK = ("127.0.0.1", "localhost", "::1", "0.0.0.0", "::", "")

_bind, _listen, _connect, _connect_ex, _getsockname = (
    socket.socket.bind, socket.socket.listen, socket.socket.connect, socket.socket.connect_ex, socket.socket.getsockname)


class Control:
    """The line to the front: JSON lines over a loopback socket."""

    def __init__(self, spec):
        self.spec, self.lock, self.sock = spec, threading.Lock(), None
        self.listening = None            # {"port", "host"} once the app accepts connections
        self.stopping = False

    def open(self):
        self._dial(self.spec["control"])
        threading.Thread(target=self._read, name="hoard-host", daemon=True).start()

    def _dial(self, port):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(5)
            _connect(sock, ("127.0.0.1", port))
            sock.settimeout(None)
        except OSError:
            sock.close()
            raise
        with self.lock:
            self.sock = sock
        self.send(hello=self.spec["id"], run=self.spec["run"], pid=os.getpid(), library=self.spec["library"],
                  started=self.spec["started"], **({"listening": self.listening} if self.listening else {}))

    def send(self, **message):
        with self.lock:
            try:
                self.sock.sendall(json.dumps(message).encode("utf-8") + b"\n")
            except (OSError, AttributeError):
                pass

    def _read(self):
        while True:
            try:
                for line in self.sock.makefile("rb"):
                    message = json.loads(line)
                    if message.get("stop"):
                        threading.Thread(target=self.stop, name="hoard-host-stop", daemon=True).start()
            except (OSError, ValueError):
                pass
            if self.stopping or not self._find_front():
                return self.stop()

    def _find_front(self):
        """The front ended (an update, a fault): join the next one, which finds this app loaded."""
        deadline = time.monotonic() + ORPHAN_S
        while time.monotonic() < deadline:
            time.sleep(1.0)
            try:
                with open(self.spec["front_file"], encoding="utf-8") as fh:
                    self._dial(int(json.load(fh)["port"]))
                return True
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return False

    def stop(self):
        """What Ctrl+C does, twice if the first is not enough (open streams), then out."""
        self.stopping = True
        for _ in range(2):
            _thread.interrupt_main()
            time.sleep(GRACE_S)
        os._exit(0)


def install_port(control, public):
    """The app binds ``public``; it gets a free loopback port and the front is told which."""
    state = {"port": None}

    def bind(self, address):
        if (state["port"] is None and isinstance(address, tuple) and len(address) >= 2 and address[1] == public
                and self.type & 0xF == socket.SOCK_STREAM and self.family == socket.AF_INET):
            _bind(self, ("127.0.0.1", 0))
            state.update(port=_getsockname(self)[1], host=address[0], up=False)
            if "uvloop" in sys.modules:             # it listens without going through socket.listen
                threading.Thread(target=watch, daemon=True).start()
            return None
        if isinstance(address, tuple) and len(address) >= 2 and address[1] == public and self.family == socket.AF_INET6:
            return _bind(self, ("::1", 0))          # the second family of "localhost": the front only needs one
        return _bind(self, address)

    def ready():
        if not state["up"]:
            state["up"] = True
            control.listening = {"port": state["port"], "host": state["host"]}
            control.send(listening=control.listening)

    def watch():
        while not state["up"]:
            with socket.socket() as probe:
                if _connect_ex(probe, ("127.0.0.1", state["port"])) == 0:
                    return ready()
            time.sleep(0.02)

    def listen(self, *args):
        result = _listen(self, *args)
        if state["port"] is not None and self.family == socket.AF_INET and _getsockname(self)[1] == state["port"]:
            ready()
        return result

    def getsockname(self):
        name = _getsockname(self)
        if state["port"] is not None and isinstance(name, tuple) and len(name) >= 2 and name[1] == state["port"]:
            return (name[0], public, *name[2:])
        return name

    def own(address):
        return isinstance(address, tuple) and len(address) >= 2 and address[1] == public and address[0] in LOOPBACK

    def connect(self, address):
        # Asking whether another copy already runs, or calling itself: never through the front, which waits for this app.
        if own(address):
            if not state.get("up"):
                raise ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
            if self.family == socket.AF_INET:
                address = ("127.0.0.1", state["port"])
        return _connect(self, address)

    def connect_ex(self, address):
        if own(address):
            if not state.get("up"):
                return errno.ECONNREFUSED
            if self.family == socket.AF_INET:
                address = ("127.0.0.1", state["port"])
        return _connect_ex(self, address)

    for name, value in (("bind", bind), ("listen", listen), ("connect", connect), ("connect_ex", connect_ex),
                        ("getsockname", getsockname)):
        setattr(socket.socket, name, value)


class SharedLibrary:
    """Import hook: ``<package>.hoard_link`` comes from the Hub when the app would load its vendored copy."""

    def __init__(self, library, app_dir):
        self.library, self.app_dir = Path(library), Path(app_dir).resolve()

    def find_spec(self, fullname, path=None, target=None):
        if fullname.rpartition(".")[2] != "hoard_link":
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        origin = Path(spec.origin).resolve() if spec is not None and spec.origin else None
        if origin is None or not origin.is_relative_to(self.app_dir) or not (origin.parent / "VENDORED.txt").is_file():
            return None                             # not a vendored copy of this app: leave it alone
        shared = importlib.util.spec_from_file_location(
            fullname, self.library / "__init__.py", submodule_search_locations=[str(self.library)])
        execute, app_dir = shared.loader.exec_module, self.app_dir

        def exec_module(module):
            module.__app_dir__ = str(app_dir)       # the folder of the app that uses it (see hoard_link/_install.py)
            execute(module)
        shared.loader.exec_module = exec_module
        return shared


def command(argv):
    """``(module or None, script or None, args)`` of an interpreter command line, its options already dropped."""
    if argv[:1] == ["-m"]:
        return argv[1], None, argv[2:]
    return None, argv[0], argv[1:]


def main():
    spec = json.loads(os.environ.pop("HOARD_HOST_SPEC"))
    os.environ.pop("__PYVENV_LAUNCHER__", None)     # only for this process: another Python started from here is not this venv
    here = os.path.dirname(os.path.abspath(__file__))
    script_first = bool(sys.path) and os.path.abspath(sys.path[0] or os.getcwd()) == here
    if script_first:
        del sys.path[0]                             # this folder has modules named like public packages
    control = Control(spec)
    control.open()
    if spec["library"] == "hub":
        sys.meta_path.insert(0, SharedLibrary(spec["library_dir"], spec["app_dir"]))
    install_port(control, spec["port"])
    module, script, args = command(spec["argv"])
    if module:
        if script_first:
            sys.path.insert(0, os.getcwd())         # what ``python -m`` does
        sys.argv = [module, *args]
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    else:
        path = os.path.abspath(script)
        if script_first:
            sys.path.insert(0, os.path.dirname(path))
        sys.argv = [path, *args]
        runpy.run_path(path, run_name="__main__")


if __name__ == "__main__":
    main()
