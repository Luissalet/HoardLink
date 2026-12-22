"""The travel mode: what a copy proves, the PC's paths, who holds the data after every kind of cut, and what each app takes.

The trips here are whole ones. The Spark is a folder of this machine reached through a local shell instead of SSH, with a
``systemctl`` of its own that starts a small Hub; the PC's Hub is another small one.
"""

from __future__ import annotations

import importlib.util
import io
import json
import multiprocessing
import os
import sqlite3
import stat
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import pytest

from hoard_link.hub import travel, travel_apps, travel_carry as carry, travel_link, travel_paths, travel_power, travel_run, travel_state
from hoard_link.hub.loopback_ports import free_loopback_ports
from hoard_link.hub.placement_remote import CODE_REVISION

linux = pytest.mark.skipif(sys.platform != "linux", reason="the Spark's half needs Linux")


# ============================================================================================ helpers
def database(path: Path, rows: list[str], table: str = "notes") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute(f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY, body TEXT)")
    con.executemany(f"INSERT INTO {table} (body) VALUES (?)", [(row,) for row in rows])
    con.commit()
    con.close()
    return path


def rows(path: Path, table: str = "notes") -> list[str]:
    con = sqlite3.connect(path)
    try:
        return [row[0] for row in con.execute(f"SELECT body FROM {table} ORDER BY id")]
    finally:
        con.close()


def copy(source: Path, target: Path, *, patterns=(), **options) -> dict:
    """Both ends of a copy, each in its own thread."""
    down_r, down_w = os.pipe()
    up_r, up_w = os.pipe()
    result: dict = {}

    def taking() -> None:
        with os.fdopen(down_r, "rb") as read, os.fdopen(up_w, "wb") as write:
            try:
                result["taken"] = carry.take(target, patterns, read, write, **options)
            except carry.CarryError as exc:
                result["error"] = str(exc)
                carry.put_message(write, {"error": str(exc)})
    other = threading.Thread(target=taking)
    other.start()
    try:
        with os.fdopen(up_r, "rb") as read, os.fdopen(down_w, "wb") as write:
            result["given"] = carry.give(source, patterns, read, write)
    finally:
        other.join(10)
    return result


# ============================================================================================ the copy
def test_a_copy_brings_only_what_changed_and_checks_it(tmp_path):
    source, target = tmp_path / "a", tmp_path / "b"
    database(source / "app.db", ["one"])
    (source / "files").mkdir()
    (source / "files" / "x.pdf").write_bytes(b"x" * 3_000_000)
    (source / "logs").mkdir()
    (source / "logs" / "a.log").write_text("no")
    first = copy(source, target, patterns=["logs"])
    assert first["given"]["asked"] == 2 and rows(target / "app.db") == ["one"] and not (target / "logs").exists()
    database(source / "app.db", ["two"])
    (target / "files" / "old.txt").write_text("left over")
    second = copy(source, target, patterns=["logs"], aside=tmp_path / "aside")
    assert second["given"]["asked"] == 1 and rows(target / "app.db") == ["one", "two"]
    assert not (target / "files" / "old.txt").exists() and (tmp_path / "aside" / "files" / "old.txt").read_text() == "left over"


def test_a_database_that_changes_without_telling_is_noticed(tmp_path):
    """Same size and same date: only its content says so."""
    path = database(tmp_path / "app.db", ["aaaa"])
    before, when = carry.manifest(tmp_path), path.stat().st_mtime_ns
    path.write_bytes(path.read_bytes().replace(b"aaaa", b"bbbb"))
    os.utime(path, ns=(when, when))
    assert carry.differences(before, carry.manifest(tmp_path)) == ["app.db"]


def test_a_file_that_changes_during_the_copy_ends_it(tmp_path):
    source = tmp_path / "a"
    source.mkdir()
    (source / "x.bin").write_bytes(b"1" * 100)
    before = carry.manifest(source)
    (source / "late.txt").write_text("written meanwhile")
    out, back = io.BytesIO(), io.BytesIO()
    carry.put_message(back, {"send": ["x.bin"]})
    back.seek(0)
    with pytest.raises(carry.Moved, match="late.txt"):
        carry.give(source, [], back, out, before=before)


def test_settling_can_be_cut_repeated_and_undone(tmp_path):
    root, staged, kept = (tmp_path / name for name in ("root", "staged", "kept"))
    for folder, names in ((root, {"a": "old a", "b": "old b", "c": "old c"}), (staged, {"a": "new a", "b": "new b", "d": "new d"})):
        folder.mkdir()
        for name, text in names.items():
            (folder / name).write_text(text)
    carry.settle(root, staged, kept, ["a"], [])                       # the power went here
    carry.settle(root, staged, kept, ["a", "b", "d"], ["c"])
    assert {p.name: p.read_text() for p in root.iterdir()} == {"a": "new a", "b": "new b", "d": "new d"}
    carry.unsettle(root, kept, ["a", "b", "d"], ["c"], ["d"])
    assert {p.name: p.read_text() for p in root.iterdir()} == {"a": "old a", "b": "old b", "c": "old c"}


def test_undoing_a_settle_that_did_not_start_leaves_everything(tmp_path):
    (tmp_path / "root").mkdir()
    (tmp_path / "root" / "a").write_text("old")
    carry.unsettle(tmp_path / "root", tmp_path / "kept", ["a", "b"], [], ["b"])
    assert (tmp_path / "root" / "a").read_text() == "old"


def test_a_page_store_travels_whole_whatever_is_left_out(tmp_path):
    store = tmp_path / "Local Storage/leveldb"
    store.mkdir(parents=True)
    whole = ["000003.log", "000005.ldb", "CURRENT", "LOCK", "LOG", "MANIFEST-000001"]
    for name in whole:
        (store / name).write_text(name)
    (tmp_path / "app.log").write_text("x")
    assert sorted(carry.manifest(tmp_path, ["*.log", "*LOCK"])) == [f"Local Storage/leveldb/{name}" for name in whole]
    for known in [{"left": travel_apps.LEFT}, *travel_apps.KNOWN.values()]:
        assert not any(carry.left_out("IndexedDB/http_127.0.0.1_5174.indexeddb.leveldb/" + name, known.get("left") or []) for name in whole)


def test_a_path_of_windows_has_no_limit():
    assert carry.unlimited("E:\\Hoards\\data/a", windows=True) == "\\\\?\\E:\\Hoards\\data\\a"
    assert carry.unlimited("\\\\?\\E:\\x", windows=True) == "\\\\?\\E:\\x" and carry.unlimited("/home/x", windows=False) == "/home/x"


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="looks at who has the file open")
def test_a_page_store_that_somebody_has_open_is_noticed(tmp_path):
    store = tmp_path / "IndexedDB/http_127.0.0.1_5174.indexeddb.leveldb"
    store.mkdir(parents=True)
    for name in ("LOCK", "CURRENT", "000003.log"):
        (store / name).write_bytes(b"")
    assert carry.in_use(tmp_path) == []
    holder = subprocess.Popen([sys.executable, "-c", "import sys,time; f = open(sys.argv[1]); print(1, flush=True); time.sleep(30)", str(store / "LOCK")], stdout=subprocess.PIPE)
    try:
        holder.stdout.readline()
        assert carry.in_use(tmp_path) == ["IndexedDB/http_127.0.0.1_5174.indexeddb.leveldb/LOCK"]
    finally:
        holder.kill()
        holder.wait()


def test_names_that_windows_cannot_hold():
    assert carry.portable("notes/a:b?.md") == "notes/a%3Ab%3F.md" and carry.portable("con.txt") == "_con.txt" and carry.portable("ok/ñ 1.md") == "ok/ñ 1.md"


# ============================================================================================ paths of the PC
PAIRS = [["E:\\Hoards\\Kafka\\data", "/home/x/hoard-travel/apps/kafka/data"], ["E:\\Hoards\\Kafka", "/home/x/hoard-travel/apps/kafka"]]


def test_paths_travel_and_come_back_letter_by_letter(tmp_path):
    old = ["E:\\Hoards\\Kafka\\data\\files\\a b.pdf", "e:/hoards/kafka/data/files/B.pdf", '{"file": "E:\\\\Hoards\\\\Kafka\\\\data\\\\x.json", "n": 1.50}',
           "He dejado E:\\Hoards\\Kafka\\data\\x en el correo", "D:\\Other\\y.pdf"]
    path = database(tmp_path / "app.db", old)
    (tmp_path / "settings.json").write_text('{"inbox": "E:\\\\Hoards\\\\Kafka\\\\data\\\\inbox",  "keep":  "spacing"}', encoding="utf-8")
    record = travel_paths.write_out(tmp_path, PAIRS)
    there = rows(path)
    assert there[0] == "/home/x/hoard-travel/apps/kafka/data/files/a b.pdf" and there[1].endswith("/data/files/B.pdf")
    assert json.loads(there[2])["file"] == "/home/x/hoard-travel/apps/kafka/data/x.json" and there[3:] == old[3:]
    database(path, ["/home/x/hoard-travel/apps/kafka/data/files/new.pdf"])
    travel_paths.write_back(tmp_path, record, ["app.db", "settings.json"])
    assert rows(path) == [*old, "E:\\Hoards\\Kafka\\data\\files\\new.pdf"]
    assert (tmp_path / "settings.json").read_text(encoding="utf-8") == '{"inbox": "E:\\\\Hoards\\\\Kafka\\\\data\\\\inbox",  "keep":  "spacing"}'


def test_what_only_the_paths_touched_need_not_come_back(tmp_path):
    database(tmp_path / "app.db", ["E:\\Hoards\\Kafka\\data\\a.pdf"])
    database(tmp_path / "other.db", ["nothing"])
    left = carry.manifest(tmp_path)
    record = travel_paths.write_out(tmp_path, PAIRS)
    assert carry.differences(left, carry.manifest(tmp_path)) == ["app.db"]
    assert carry.differences(left, travel_paths.as_it_left(carry.manifest(tmp_path), tmp_path, record)) == []
    database(tmp_path / "app.db", ["used"])
    assert carry.differences(left, travel_paths.as_it_left(carry.manifest(tmp_path), tmp_path, record)) == ["app.db"]


def test_a_full_text_index_follows_its_table(tmp_path):
    con = sqlite3.connect(tmp_path / "app.db")
    con.executescript("""CREATE TABLE docs (id INTEGER PRIMARY KEY, path TEXT);
        CREATE VIRTUAL TABLE docs_fts USING fts5(path, content='docs', content_rowid='id');
        CREATE TRIGGER docs_u AFTER UPDATE ON docs BEGIN SELECT RAISE(ABORT, 'triggers must sleep'); END;
        INSERT INTO docs VALUES (1, 'E:\\Hoards\\Kafka\\data\\factura.pdf'); INSERT INTO docs_fts(docs_fts) VALUES('rebuild');""")
    con.close()
    travel_paths.write_out(tmp_path, PAIRS)
    con = sqlite3.connect(tmp_path / "app.db")
    assert con.execute("SELECT count(*) FROM docs_fts WHERE docs_fts MATCH 'home AND factura'").fetchone() == (1,)
    con.execute("INSERT INTO docs_fts(docs_fts) VALUES('integrity-check')")
    con.close()


# ============================================================================================ whole trips
SYSTEMCTL = """#!/usr/bin/env python3
# a systemctl for one test: units are files of $VJ/units, a running one is a process whose number is in $VJ/run
import os, pathlib, re, signal, subprocess, sys, time
base = pathlib.Path(os.environ["VJ"]); (base / "run").mkdir(exist_ok=True)
words = [w for w in sys.argv[1:] if not w.startswith("--")]
if "show" in words: print("[not set]"); sys.exit()
what, unit = words[0], words[-1]; mark = base / "run" / unit
def alive():
    try: os.kill(int(mark.read_text()), 0); return True
    except (OSError, ValueError): return False
def stop():
    if alive():
        pid = int(mark.read_text()); os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if not alive(): break
            time.sleep(.02)
    mark.unlink(missing_ok=True)
if what == "is-active": print("active" if alive() else "failed" if (base / "broken").exists() else "inactive"); sys.exit(0 if alive() else 3)
if what in ("stop", "restart"): stop()
if what in ("start", "restart") and unit.endswith("-hub.service") and not alive():
    text = (base / "units" / "systemd" / "user" / unit).read_text(); allowed = re.search("ExecCondition=(.+)", text)[1]
    if subprocess.run(allowed, shell=True).returncode or (base / "broken").exists(): sys.exit(1)
    p = subprocess.Popen([sys.executable, str(base / "hub.py"), os.environ["VJ_PORT"]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    mark.write_text(str(p.pid))
"""
HUB = """import http.server, json, sys
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self): b = json.dumps({"ok": True, "service": "hoard-hub"}).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


class Near(travel_link.Node):
    """A Spark that is a folder of this machine."""

    def _args(self, command):
        return ["bash", "-c", command]


class Home:
    """The PC's Hub, as far as a trip can tell."""

    def __init__(self):
        self.running, self.asked = True, []

    def ask(self, path, body=None, timeout=0):
        self.asked.append(path)
        if path == "/api/travel/leave":
            self.running = False
        return {"ok": True}

    def up(self):
        return self.running

    def wait(self, up, seconds):
        return self.running is up


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A PC with a Hub and two apps, a Spark with nothing, and a trip ready to go."""
    pc, node, tools = tmp_path / "pc", tmp_path / "node", tmp_path / "bin"
    port = free_loopback_ports(2)
    tools.mkdir()
    (tools / "systemctl").write_text(SYSTEMCTL)
    (tools / "systemctl").chmod(0o755)
    (tools / "journalctl").write_text("#!/bin/sh\n")
    (tools / "journalctl").chmod(0o755)
    (tmp_path / "hub.py").write_text(HUB)
    for name, value in {"VJ": tmp_path, "VJ_PORT": port[1], "XDG_RUNTIME_DIR": tmp_path / "units", "PATH": f"{tools}:{os.environ['PATH']}",
                        "HOARD_TRAVEL_STACK": node}.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.delenv(travel_state.HOME_ENV, raising=False)
    data = pc / "hub" / "data"
    database(data / "agora.db", ["a decision"])
    (data / "hub.json").write_text('{"language": "es", "roots": ["here"]}')
    notes, files = pc / "notes" / "data", pc / "ledger" / "data"
    database(notes / "notes.db", ["one", f"{notes}/files/a.txt"])
    (notes / "files").mkdir()
    (notes / "files" / "a.txt").write_text("a")
    database(files / "ledger.db", ["bread 1,20"])

    def item(app, path):
        return {"id": app, "name": app.title(), "parts": [{"into": "data", "path": str(path), "patterns": travel_apps.HUB_LEFT if app == "hub" else [], "env": ""}],
                "running": app != "hub", "revision": "r1", "packages": {"key": "k1", "kind": "none"}, "trial": None}
    for app in ("hub", "apps/notes", "apps/ledger"):
        (node / app).mkdir(parents=True)
        carry.write_json(node / app / ".travel-ready", {"key": "k1", "left": []})
        (node / app / CODE_REVISION).write_text("r1")
    for tool in ("bin/uv", "node/bin/node"):                            # already there: a test downloads nothing
        (node / "tools" / tool).parent.mkdir(parents=True)
        (node / "tools" / tool).write_text("#!/bin/sh\necho /it/is/here\n")
        (node / "tools" / tool).chmod(0o755)
    plan = {"id": "trip-1", "node": {"name": "Spark9", "ssh": "near"}, "home": str(node), "url": "http://127.0.0.1:1/", "urls": {}, "bundles": {},
            "pairs": [[str(notes), f"{node}/apps/notes/data"], [str(files), f"{node}/apps/ledger/data"]], "hub": item("hub", data),
            "apps": [item("notes", notes), item("ledger", files)],
            "configure": {"files": {"hub/data/hub.json": {"language": "es", "launch_overrides": {"notes": {}, "ledger": {}}}}, "front": {"routes": [{"app": "hub"}, {"app": "notes"}]},
                          "env": {}, "node": {"units": "test", "hub_port": port[1], "runtime_units": True, "serve": False}}}
    carry.write_json(data / "travel" / "trip.json", plan)
    monkeypatch.setattr(travel_run, "Node", Near)
    monkeypatch.setattr(travel_run.Trip, "_reached", staticmethod(lambda url: False))

    class World:
        home = Home()
        folder, there, notes_dir, ledger_dir, hub_dir = data / "travel", node, notes, files, data

        def trip(self):
            one = travel_run.Trip(data, port=port[0])
            one.hub = self.home
            one._start_hub = lambda: setattr(self.home, "running", True)
            return one

        def record(self):
            return travel_state.Record.of_pc(data).read()

        def over_there(self):
            return travel_state.Record.of_node(node).read()

        def call(self, *words, **more):
            return Near("near", name="Spark9").call(*words, **more)

        def killed(self, what):
            """``what(trip)`` in a process of its own that dies in the middle, as in a power cut."""
            child = multiprocessing.get_context("fork").Process(target=lambda: (what(self.trip()), os._exit(0)))
            child.start()
            child.join(60)
            assert child.exitcode == 9
            self.home.running = False
    made = World()
    yield made
    subprocess.run(["systemctl", "stop", "test-hub.service"], check=False)


@linux
def test_packages_go_next_to_the_program_that_asks_for_them(tmp_path):
    one = app(tmp_path, "games")
    one.launch.argv[:] = ["server/index.mjs"]
    here = Path(one.folder)
    (here / "server").mkdir(exist_ok=True)
    (here / "package.json").write_text(json.dumps({"workspaces": ["apps/mobile"]}))
    (here / "server/package.json").write_text(json.dumps({"dependencies": {"express": "4"}}))
    git = ["git", "-C", str(here), "-c", "user.name=x", "-c", "user.email=x@x"]
    for step in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "one"]):
        subprocess.run([*git, *step], check=True)
    first = travel_apps.packages(travel_apps.bag(one))
    assert first["kind"] == "node" and first["folders"] == ["server"]
    (here / "other.txt").write_text("x")
    for step in (["add", "-A"], ["commit", "-qm", "two"]):
        subprocess.run([*git, *step], check=True)
    assert travel_apps.packages(travel_apps.bag(one))["key"] != first["key"], "new code arrives without the packages inside its folders"



def test_a_program_that_stops_says_why(tmp_path, monkeypatch):
    pytest.importorskip("fcntl")
    monkeypatch.setenv(travel_state.HOME_ENV, str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "path", list(sys.path))
    loader = importlib.util.spec_from_file_location("travel_node_here", Path(travel_apps.__file__).with_name("travel_node.py"))
    travel_node = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(travel_node)
    node = ("node:internal/modules/package_json_reader:314\n  throw new ERR_MODULE_NOT_FOUND(packageName, x);\n        ^\n\n"
            "Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'express' imported from /x/server/app.mjs\n    at a (node:1:2)\n\nNode.js v22.24.0\n")
    assert travel_node._why(node) == "Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'express' imported from /x/server/app.mjs"
    python = "Traceback (most recent call last):\n  File \"a.py\", line 1, in <module>\nValueError: one\n\nDuring handling:\nModuleNotFoundError: No module named 'fitz'\n"
    assert travel_node._why(python) == "ModuleNotFoundError: No module named 'fitz'"
    assert travel_node._why("listening\nbye\n") == "listening\nbye"


@linux
def test_out_use_and_back(world):
    trip = world.trip()
    before = (world.notes_dir / "notes.db").read_bytes()
    assert trip.go() is True, trip.job.data
    assert world.record()["hub"] == "node" and world.record()["apps"] == {"notes": "node", "ledger": "node"}
    assert world.over_there()["phase"] == "active" and trip.node.call("status")["hub"]["ok"] and trip.stand is not None
    there = world.there / "apps/notes/data"
    assert rows(there / "notes.db") == ["one", f"{there}/files/a.txt"] and (world.notes_dir / "notes.db").read_bytes() == before
    database(there / "notes.db", ["written away", f"{there}/files/b.txt"])
    (there / "files" / "b.txt").write_text("b")
    (there / "files" / "a.txt").unlink()
    settings = world.there / "hub/data/hub.json"
    settings.write_text(settings.read_text().replace('"es"', '"en"'))
    assert trip.back() is True, trip.job.data
    assert rows(world.notes_dir / "notes.db") == ["one", f"{world.notes_dir}/files/a.txt", "written away", f"{world.notes_dir}/files/b.txt"]
    assert sorted(p.name for p in (world.notes_dir / "files").iterdir()) == ["b.txt"] and rows(world.ledger_dir / "ledger.db") == ["bread 1,20"]
    assert world.record()["hub"] == "pc" and set(world.record()["apps"].values()) == {"pc"} and world.over_there()["hub"] == "pc"
    assert world.home.running and trip.stand is None and trip.job.data["state"] == "done"
    assert json.loads((world.hub_dir / "hub.json").read_text())["language"] == "en" and json.loads((world.hub_dir / "hub.json").read_text())["roots"] == ["here"]
    assert "/api/apps/notes/start" in world.home.asked and trip.job.data["apps"]["ledger"]["changes"] == 0


@linux
def test_an_app_that_somebody_has_open_stays(world, monkeypatch):
    monkeypatch.setattr(travel_run.time, "sleep", lambda s: None)
    holder = subprocess.Popen([sys.executable, "-c", f"import sqlite3,time; c=sqlite3.connect({str(world.ledger_dir / 'ledger.db')!r}); c.execute('select 1 from notes'); print('open', flush=True); time.sleep(60)"],
                              stdout=subprocess.PIPE)
    holder.stdout.readline()
    try:
        trip = world.trip()
        assert trip.go() is True
    finally:
        holder.kill()
    assert trip.job.data["apps"]["ledger"]["state"] == "stays" and world.record()["apps"] == {"notes": "node"}
    assert list(json.loads((world.there / "hub/data/hub.json").read_text())["launch_overrides"]) == ["notes"]
    trip.stand.close()


@linux
def test_a_hub_that_does_not_start_there_comes_back_by_itself(world, tmp_path):
    (tmp_path / "broken").touch()
    trip = world.trip()
    assert trip.go() is False
    assert world.record()["hub"] == "pc" and world.home.running and trip.job.data["because"] and trip.job.data["state"] == "done"


@linux
def test_cancelled_before_the_handover_nothing_has_moved(world, monkeypatch):
    trip = world.trip()
    carried = trip._carry
    monkeypatch.setattr(trip, "_carry", lambda item: ((trip.folder / "cancel").touch(), carried(item)))
    assert trip.go() is False
    assert trip.job.data["state"] == "cancelled" and not trip.record.away() and world.home.running and world.over_there()["hub"] == "pc"


@linux
def test_a_cut_right_after_the_handover_goes_on(world):
    def go(trip):
        trip.arrive = lambda: os._exit(9)
        trip.go()
    world.killed(go)
    assert world.record()["hub"] == "node" and world.over_there()["hub"] == "pc"         # the PC let go, the Spark has not taken over yet
    trip = world.trip()
    assert trip.resume() is True and trip.job.data["state"] == "done" and world.over_there()["hub"] == "node"


@linux
def test_a_connection_lost_at_the_start_asks_instead_of_guessing(world, monkeypatch):
    trip, real = world.trip(), Near.call

    def call(self, command, *words, **more):
        if command == "activate":
            raise travel_link.LinkError("connection timed out", dropped=True)
        return real(self, command, *words, **more)
    monkeypatch.setattr(Near, "call", call)
    assert trip.go() is False and trip.job.data.get("ask") == "arrive", trip.job.data
    assert world.record()["hub"] == "node"
    monkeypatch.setattr(Near, "call", real)
    assert trip.arrive() is True
    trip.stand.close()


@linux
@pytest.mark.parametrize("moment", ["settling", "signed"])
def test_a_cut_on_the_way_back_loses_nothing(world, monkeypatch, moment):
    trip = world.trip()
    assert trip.go() is True
    trip.stand.close()
    database(world.there / "apps/notes/data/notes.db", ["written away"])
    database(world.there / "apps/ledger/data/ledger.db", ["fuel 40,00"])

    def back(trip):
        if moment == "signed":
            trip._signed = lambda *a: os._exit(9)
        else:
            real, calls = carry.settle, []

            def settle(*args):
                calls.append(1)
                real(*args)
                if len(calls) == 2:
                    os._exit(9)
            carry.settle = settle
        trip.back()
    world.killed(back)
    assert world.record()["hub"] == "node" and world.over_there()["hub"] == ("pc" if moment == "signed" else "node")
    again = world.trip()
    assert again.resume() is True, again.job.data
    assert again.job.data["state"] == "done" and world.record()["hub"] == "pc" and world.home.running
    assert rows(world.notes_dir / "notes.db")[-1] == "written away" and rows(world.ledger_dir / "ledger.db") == ["bread 1,20", "fuel 40,00"]


@linux
@pytest.mark.parametrize("keep", ["node", "pc"])
def test_both_sides_changed_and_the_person_decides(world, keep):
    trip = world.trip()
    assert trip.go() is True
    database(world.there / "apps/notes/data/notes.db", ["written away"])
    database(world.notes_dir / "notes.db", ["written at home"])
    assert trip.back() is True
    assert trip.job.data["state"] == "asks" and trip.job.data["apps"]["notes"]["state"] == "conflict" and world.record()["apps"] == {"notes": "node", "ledger": "pc"}
    assert rows(world.notes_dir / "notes.db")[-1] == "written at home"
    assert world.trip().back(decisions={"notes": keep}, only=["notes"]) is True
    assert world.record()["apps"] == {"notes": "pc", "ledger": "pc"}
    other = [p for p in (world.folder / "kept").rglob("notes.db")]
    assert rows(world.notes_dir / "notes.db")[-1] == ("written away" if keep == "node" else "written at home")
    assert len(other) == 1 and rows(other[0])[-1] == ("written at home" if keep == "node" else "written away")


@linux
def test_a_return_that_nobody_finishes_leaves_the_spark_working(world):
    trip = world.trip()
    assert trip.go() is True
    ticket = world.call("begin-return", "1")["pass"]
    assert world.call("status")["hub"] is None
    with pytest.raises(travel_link.LinkError):
        world.call("commit-return", "another-pass", body={"apps": ["notes"], "hub": True})
    assert world.call("cancel-return", ticket)["ok"] and world.over_there()["phase"] == "active"
    with pytest.raises(travel_link.LinkError):                         # what the PC signed late no longer counts
        world.call("commit-return", ticket, body={"apps": ["notes"], "hub": True})
    assert world.over_there()["hub"] == "node"
    trip.stand.close()


@linux
@pytest.mark.parametrize("ours", [True, False])
def test_an_app_outside_the_service_is_given_time_and_asked_to_close(world, ours):
    """A desktop app leaves the group of the service: it is still there when the Hub has stopped. Somebody else's program is not touched."""
    trip = world.trip()
    assert trip.go() is True
    trip.stand.close()
    path = world.there / "apps/ledger/data/ledger.db"
    env = {k: v for k, v in os.environ.items() if k != travel_state.HOME_ENV} | ({travel_state.HOME_ENV: str(world.there)} if ours else {})
    holder = subprocess.Popen([sys.executable, "-c", f"import sqlite3,time; c=sqlite3.connect({str(path)!r}); c.execute('select 1 from notes'); print('open', flush=True); time.sleep(120)"],
                              stdout=subprocess.PIPE, env=env)
    holder.stdout.readline()
    try:
        if ours:
            assert world.call("begin-return", "1")["ok"] and holder.wait(5) is not None
            return
        with pytest.raises(travel_link.LinkError, match=r"ledger \(ledger\.db\)"):
            world.call("begin-return", "1")
        assert holder.poll() is None and world.over_there()["phase"] == "active"
    finally:
        holder.kill()


@linux
def test_a_handover_called_off_cannot_start_later(world):
    trip = world.trip()
    trip.node.hello()
    assert world.call("begin-return", "4")["home"] is True
    with pytest.raises(travel_link.LinkError, match="called off"):
        world.call("activate", body={"epoch": 4, "trip": "trip-1", "apps": ["notes"]})
    assert world.over_there()["hub"] == "pc"


@linux
def test_another_spark_goes_on_when_the_first_dies(world, tmp_path, monkeypatch):
    """The folder was copied to a second Spark, which adopts the trip; the first comes back, steps aside, and the PC brings the second's."""
    import shutil

    second, real = tmp_path / "node2", Near._command
    monkeypatch.setattr(Near, "_command", lambda self, *words: real(self, *words).replace(f"{world.there}/bin", f"{second if self.ssh == 'second' else world.there}/bin"))
    plan = carry.read_json(world.folder / "trip.json")
    carry.write_json(world.folder / "trip.json", {**plan, "nodes": [{"name": "Spark9", "ssh": "near"}, {"name": "Spark8", "ssh": "second"}, {"name": "Spark7", "ssh": "never"}]})
    trip = world.trip()
    assert trip.go() is True
    trip.stand.close()
    subprocess.run(["systemctl", "stop", "test-hub.service"], check=False)
    shutil.copytree(world.there, second)
    adopted = Near("second", name="Spark8").call("adopt", "Spark9")
    assert adopted["epoch"] == 1001 and travel_state.Record.of_node(second).read()["phase"] == "active"
    database(second / "apps/notes/data/notes.db", ["written on the second"])
    assert world.call("yield", "1001", "Spark8")["ok"] and world.over_there()["phase"] == "moved"
    back = world.trip()
    assert back.back() is True, back.job.data
    assert back.node.name == "Spark8" and rows(world.notes_dir / "notes.db")[-1] == "written on the second"
    assert world.record()["hub"] == "pc" and travel_state.Record.of_node(second).read()["hub"] == "pc"


@linux
def test_a_witness_can_keep_the_hub_from_starting(world):
    trip = world.trip()
    assert trip.go() is True
    trip.stand.close()
    may = ["python3", str(world.there / "bin/travel_node.py"), "may-run"]
    witness = world.there / "witness"
    assert subprocess.run(may).returncode == 0
    witness.write_text("#!/bin/sh\n[ \"$1\" = 7 ]\n")
    witness.chmod(0o755)
    assert subprocess.run(may).returncode == 1


@linux
def test_a_spark_without_services_uses_the_hands_left_there(world):
    """Whoever goes on with the trip on a Spark where the user has no session leaves what answers as systemctl."""
    trip = world.trip()
    assert trip.go() is True
    trip.stand.close()
    hands, said = world.there / "hands", world.there / "said"
    hands.mkdir()
    (hands / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> {said}\n[ "$2" = is-active ] && echo inactive && exit 3\nexit 0\n')
    (hands / "systemctl").chmod(0o755)
    assert world.call("adopt", "Spark9")["ok"]
    told = said.read_text()
    assert "--user restart test-front.service" in told and "--user start test-hub.service" in told
    assert f"WorkingDirectory={world.there}/hub" in (world.there / "units" / "test-hub.service").read_text()
    begun = world.call("begin-return", "1001")
    assert begun["ok"] and "--user stop test-hub.service" in said.read_text()


@linux
def test_the_stand_in_answers_for_the_hub(world):
    import urllib.request

    trip = world.trip()
    assert trip.go() is True

    def get(path):
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{trip.port}{path}", timeout=10) as answer:
            return answer.read()
    health = json.loads(get("/api/health"))
    assert health["service"] == "hoard-hub" and health["away"] is True and health["where"] == "Spark9"
    seen = json.loads(get("/api/travel"))
    assert seen["place"] == "node" and seen["stand_in"] and [a["id"] for a in seen["apps"]] == ["ledger", "notes"]
    assert b"travel.js" in get("/") and b"<svg" in get("/api/travel/qr.svg")
    trip.stand.close()


# ============================================================================================ what each app takes
def app(tmp_path, app_id, **launch):
    from hoard_link.hub.registry import App, LaunchSpec
    folder = tmp_path / app_id
    (folder / "data").mkdir(parents=True)
    one = App(id=app_id, name=app_id.title(), purpose="", folder=str(folder), url="http://127.0.0.1:1", health_path="/api/health", expect_service=[],
              data_dir=str(folder / "data"))
    one.launch = LaunchSpec(executable=launch.get("executable", "node"), argv=["server/index.js"], cwd=str(folder), env=launch.get("env", {}), readiness_url="")
    return one


def test_the_start_command_is_written_for_the_spark(tmp_path):
    one = app(tmp_path, "people", env={"PEOPLE_FILES": str(tmp_path / "people/data/files"), "TOOL": "C:\\Program Files\\tool.exe", "X_GPU": "1"})
    one.family = {"isolated_instance": {"data_env": "PEOPLE_DATA_DIR", "port_env": "PEOPLE_PORT"}}
    bag = travel_apps.bag(one)
    pairs = travel_apps.pairs([bag], "/home/x/hoard-travel")
    start = travel_apps.launch(bag, "/home/x/hoard-travel", pairs)
    assert start["executable"] == "/home/x/hoard-travel/tools/node/bin/node" and start["cwd"] == "/home/x/hoard-travel/apps/people"
    assert start["env"] == {"PEOPLE_FILES": "/home/x/hoard-travel/apps/people/data/files", "PEOPLE_DATA_DIR": "/home/x/hoard-travel/apps/people/data"}
    assert start["left"] == ["TOOL"]
    trial = travel_apps.trial(bag, "/home/x/hoard-travel", pairs)
    assert trial["env"]["PEOPLE_DATA_DIR"] == "{DATA_DIR}" and trial["env"]["PEOPLE_PORT"] == "{PORT}"


def test_the_pages_made_here_travel_wherever_they_are(tmp_path):
    ignored = {"dist/index.html": 1, "bridge/web/index.html": 1, "bridge/web/a/b.js": 1, "pkg/static/index.html": 1, "pkg/static/assets/x.js": 1,
               "native/dist/tool.exe": 0, "node_modules/thing/dist/index.html": 0, "data/page/index.html": 0, "build/lib/x.py": 0, ".env": 1}
    for name in [*ignored, "pkg/static/logo.svg", "server.py"]:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(name)
    (tmp_path / ".gitignore").write_text("dist/\nbridge/web/\npkg/static/index.html\npkg/static/assets/\nnode_modules/\ndata/\nbuild/\n.env\n")
    for step in (["init", "-q"], ["add", "-A"], ["-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "one"]):
        subprocess.run(["git", "-C", str(tmp_path), *step], check=True)
    out = io.BytesIO()
    travel_apps.write_code(str(tmp_path), out)
    out.seek(0)
    with tarfile.open(fileobj=out) as tar:
        names = tar.getnames()
    assert {n for n in names if n in ignored} == {n for n, goes in ignored.items() if goes}
    assert "pkg/static/logo.svg" in names and len(names) == len(set(names))
    before = travel_apps.revision(str(tmp_path))
    os.utime(tmp_path / "bridge/web/a/b.js", (time.time() + 60, time.time() + 60))
    assert travel_apps.revision(str(tmp_path)) != before


def test_what_stays_says_why(tmp_path):
    assert travel_apps.bag(app(tmp_path, "hyde")).stays["es"].startswith("Trabaja con las gráficas")
    assert travel_apps.bag(app(tmp_path, "thing", executable="C:\\Apps\\thing.exe")).stays == travel_apps.WINDOWS
    said = app(tmp_path, "other")
    said.family = {"travel": {"ok": False, "why": {"es": "Porque no.", "en": "Because not."}}}
    assert travel_apps.bag(said).stays["es"] == "Porque no."


def test_an_app_says_how_it_runs_with_no_graphics_card(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1"\ndependencies = ["fastapi"]\n[project.optional-dependencies]\n'
                                             'processor = ["onnxruntime>=1.22"]\nspeech = ["ctranslate2"]\n')
    for step in (["init", "-q"], ["add", "-A"], ["-c", "user.name=x", "-c", "user.email=x@x", "commit", "-qm", "one"]):
        subprocess.run(["git", "-C", str(tmp_path), *step], check=True)
    voice = app(tmp_path, "boltagon", executable="python3", env={"VOICE_ENGINE": "auto"})
    voice.folder = str(tmp_path)
    voice.family = {"travel": {"ok": True, "suggested": True, "left": ["models"], "extras": ["processor"], "after": [["venv/bin/python", "-m", "models"]],
                               "env": {"VOICE_ENGINE": "cpu", "VOICE_MODELS": "{data}/models"}}}
    bag = travel_apps.bag(voice)
    assert bag.stays is None and bag.suggested and "models" in bag.parts[0].patterns
    spec = travel_apps.packages(bag)
    assert spec["requirements"] == ["fastapi", "onnxruntime>=1.22"] and spec["after"] == [["venv/bin/python", "-m", "models"]]
    env = travel_apps.launch(bag, "/home/x/hoard-travel", travel_apps.pairs([bag], "/home/x/hoard-travel"))["env"]
    assert env["VOICE_ENGINE"] == "cpu" and env["VOICE_MODELS"] == "/home/x/hoard-travel/apps/boltagon/data/models"


# ============================================================================================ switching the PC on and off
CARD = {"card": "Intel(R) Ethernet Controller I226-V", "wired": True, "mac": "AA-BB-CC-DD-EE-FF"}


def test_waking_the_pc_needs_a_cable():
    wifi = travel_power.judge({"cards": [{**CARD, "up": False}, {"card": "Wi-Fi", "wired": False, "up": True}], "armed": [CARD["card"]], "fast": 1, "board": "ASUSTeK X"})
    assert wifi["can"] is False and "cable" in wifi["steps"][0]["es"] and any("inicio rápido" in s["es"] for s in wifi["steps"]) and any("Power On By PCI-E" in s["es"] for s in wifi["steps"])
    wired = travel_power.judge({"cards": [{**CARD, "up": True}], "armed": [CARD["card"]], "fast": 0, "board": "ASUSTeK X"})
    assert wired["can"] is True and wired["mac"] == "AABBCCDDEEFF"
    assert travel_power.judge({"cards": []})["can"] is False


def test_the_packet_that_wakes_it():
    sent = []
    assert travel_power.wake("AA-BB-CC-DD-EE-FF", send=lambda data, to: sent.append(data))["ok"]
    assert sent[0] == b"\xff" * 6 + bytes.fromhex("AABBCCDDEEFF") * 16 and travel_power.wake("nothing")["ok"] is False


# ============================================================================================ the facet
class Hub:
    class config:
        data_dir = port = ""
        isolated = False
    apps: list = []


def facet(tmp_path, monkeypatch, **record):
    monkeypatch.delenv(travel_state.HOME_ENV, raising=False)
    hub = Hub()
    hub.config = type("C", (), {"data_dir": str(tmp_path), "port": 8810, "isolated": False, "language": "es"})()
    if record:
        travel_state.Record.of_pc(tmp_path).change(**record)
    return travel.TravelFacet(hub)


def test_an_app_that_has_not_come_back_does_not_start_here(tmp_path, monkeypatch):
    one = facet(tmp_path, monkeypatch, apps={"notes": "node"}, node={"name": "Spark9"})
    assert "Spark9" in one.blocks("notes") and one.blocks("ledger") is None and one.elsewhere("notes")["where"] == "Spark9"


def test_what_would_make_a_trip_fail_is_said_first(tmp_path, monkeypatch):
    monkeypatch.delenv("HOARD_TRAVEL_PUBLIC", raising=False)
    one = facet(tmp_path, monkeypatch)
    plan = {"node": {"name": "Spark9", "tailnet_state": "ready", "disk_free": 1 << 40}, "memory": {"free_mb": 2000, "model_loaded": True}, "held": False,
            "hub": {"bytes": 10, "orders_bytes": 0}, "apps": [{"id": "a", "can": True, "bytes": 10, "memory_mb": 1700}, {"id": "b", "can": True, "bytes": 10, "memory_mb": 900, "hosted": True}]}
    assert one.refuse(plan, [], False) is None and "memoria" in one.refuse(plan, ["a"], False) and one.refuse(plan, ["b"], False) is None
    empty = {**plan, "memory": {"free_mb": 2000, "model_loaded": False}, "node": {**plan["node"], "free_mb": 90000}}
    assert one.refuse(empty, ["a"], False) is None, "the model is not loaded: its room is free"
    assert "Tailscale" in one.refuse({**plan, "node": {**plan["node"], "tailnet_state": "off"}}, [], False)
    assert "sitio" in one.refuse({**plan, "node": {**plan["node"], "disk_free": 1 << 30}}, [], False) and "sin terminar" in one.refuse({**plan, "held": True}, [], False)


def test_the_names_come_before_the_sizes(tmp_path, monkeypatch):
    """The page shows which apps can go, and how much each one held the last time, while everything is measured again."""
    one = facet(tmp_path / "hub", monkeypatch)
    for name in ("people", "cookhoard"):
        database(tmp_path / name / "data" / "x.db", ["one"])
    apps = [app(tmp_path / "people", "people", executable="python3"), app(tmp_path / "cookhoard", "cookhoard", executable="python3"), app(tmp_path / "baird", "baird")]
    for item in apps:
        item.data_dir = str(tmp_path / item.id / "data")
    one.hub.apps = apps
    one.hub.placement = type("P", (), {"state": lambda self: {"node": {"name": "Spark9", "ssh": "near"}, "location": "pc"}, "_placement_nodes": lambda self, now: {"Spark9": now}})()
    carry.write_json(tmp_path / "hub" / "travel" / "sizes.json", {"at": 0, "rows": {"people": {"bytes": 7, "files": 1}}})
    go_on, measured = threading.Event(), threading.Event()

    def now(node):
        sizes = one._sizes()
        measured.set()
        go_on.wait(20)
        raise RuntimeError("no answer / sin respuesta" if sizes else "")
    monkeypatch.setattr(one, "_now", now)
    first = one.plan()
    assert first["busy"] and first["draft"] and first["node"] == {"name": "Spark9"}
    rows = {row["id"]: row for row in first["apps"]}
    assert rows["baird"]["can"] is False and rows["baird"]["why"]["es"] and rows["people"]["can"] and rows["people"]["suggested"]
    assert measured.wait(20)
    seen = {row["id"]: row.get("bytes") for row in one.plan()["apps"]}
    assert seen["people"] > 1000 and seen["cookhoard"] > 1000 and one.plan()["hub"]["bytes"] is not None
    with pytest.raises(LookupError):
        one._chosen({"apps": ["people"]})                                    # nothing starts with half a plan
    go_on.set()
    for _ in range(100):
        if not one._planning:
            break
        time.sleep(0.05)
    assert one._error["es"] == "sin respuesta"


@linux
def test_a_downloaded_model_goes_once_and_whole(tmp_path):
    """Its files are links to a folder of blobs. An app's own ``blobs`` are data and always go."""
    pc, spark = tmp_path / "pc", tmp_path / "spark"
    one = pc / "models" / "models--maker--name"
    for name, text in ((pc / "models/blobs/ab/abc", "the weights"), (one / "refs/main", "r1"), (pc / "blobs/x", "mine"), (pc / "snapshots/y", "mine too"), (tmp_path / "outside", "not here")):
        name.parent.mkdir(parents=True, exist_ok=True)
        name.write_text(text)
    for folder in (one / "blobs", one / "snapshots/r1"):
        folder.mkdir(parents=True)
    (one / "blobs/abc").symlink_to("../../blobs/ab/abc")
    (one / "snapshots/r1/model.onnx").symlink_to("../../blobs/abc")
    (pc / "elsewhere").symlink_to(tmp_path / "outside")
    copy(pc, spark)
    there = spark / "models/models--maker--name/snapshots/r1/model.onnx"
    assert there.read_text() == "the weights" and not there.is_symlink()
    assert sorted(carry.manifest(spark)) == ["blobs/x", "models/models--maker--name/refs/main", "models/models--maker--name/snapshots/r1/model.onnx", "snapshots/y"]
    assert carry.compare(carry.manifest(spark), carry.manifest(pc)) == ([], []), "nothing to bring back when nothing changed"


def test_a_python_of_the_pc_does_not_travel(tmp_path):
    database(tmp_path / "x.db", ["one"])
    for name in ("setup/py313/python.exe", "setup/py313/Lib/os.py", "env/pyvenv.cfg", "env/lib/a.py", "setup/wheels/a.whl", "setup/notes.txt"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    assert sorted(carry.manifest(tmp_path)) == ["setup/notes.txt", "x.db"]
    assert travel._measure([{"path": str(tmp_path), "patterns": ["setup"]}]) == {"bytes": (tmp_path / "x.db").stat().st_size, "files": 1}
    assert travel._measure([{"path": str(tmp_path), "patterns": []}])["files"] == 2


def test_a_trip_cut_before_the_handover_is_told(tmp_path, monkeypatch):
    one = facet(tmp_path, monkeypatch)
    job = travel_run.Job(tmp_path / "travel")
    job.begin("go", [{"id": "notes", "name": "Notes"}])
    job.set(pid=2 ** 22 + 12345, phase="copy")
    started = []
    one.hub.start = started.append
    carry.write_json(tmp_path / "travel" / "trip.json", {"apps": [{"id": "notes", "running": True}]})
    job.app("notes", state="copying")
    assert travel.view(tmp_path)["job"]["state"] == "cut"
    one.start()
    time.sleep(0.3)
    assert travel.view(tmp_path)["job"]["state"] == "failed" and started == ["notes"]


def test_the_page_is_told_that_it_cannot_be_called_off_any_more(tmp_path):
    job = travel_run.Job(tmp_path / "travel")
    job.begin("go", [])
    job.set(phase="copy")
    assert travel.cancel(tmp_path)["ok"] is True and (tmp_path / "travel" / "cancel").exists()
    job.set(phase="start")
    assert travel.cancel(tmp_path)["ok"] is False


def test_the_screen_is_complete_in_both_languages():
    text = (Path(travel.__file__).parent / "ui" / "travel.js").read_text(encoding="utf-8")
    for state in ("waiting", "copying", "checking", "stays", "conflict", "settling"):
        assert f"{state}: ['" in text
    assert stat.S_ISREG((Path(travel.__file__).parent / "ui" / "travel_away.html").stat().st_mode)
