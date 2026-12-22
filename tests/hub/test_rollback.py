"""The photo of the apps before an update and going back to it (hoard_link/hub/rollback*.py)."""

from __future__ import annotations

import errno
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from hoard_link.hub import rollback as rb
from hoard_link.hub import rollback_apps as apps
from hoard_link.hub import rollback_files as files
from hoard_link.hub import rollback_remote as remote
from hoard_link.hub.rollback_lost import sentences
from hoard_link.hub.rollback_selftest import Toy, selftest

QUIET = {"say": lambda _t: None, "reserve": 0}


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOARD_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("HOARD_ROLLBACK_DIR", raising=False)
    monkeypatch.setattr(apps, "STEADY_S", 0.2)


def database(path: Path, rows: list[str], *more: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, title TEXT)")
        conn.executemany("INSERT INTO notes (title) VALUES (?)", [(r,) for r in rows])
        for statement in more:
            conn.execute(statement)
        conn.commit()


def titles(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as conn:
        return [r[0] for r in conn.execute("SELECT title FROM notes ORDER BY id")]


def plain(base: Path, app_id: str = "plain") -> dict:
    """An app that is only a folder with data: nothing is started."""
    folder = base / app_id
    database(folder / "data" / "main.db", ["one", "two"])
    (folder / "data" / "settings.json").write_text('{"theme": "dark"}', encoding="utf-8")
    (folder / "data" / "notes").mkdir()
    (folder / "data" / "notes" / "Año.md").write_text("one\n", encoding="utf-8")
    (folder / "data" / "clip.mp4").write_bytes(os.urandom(4000))
    return {"id": app_id, "name": f"{app_id.title()}'s Hoard", "folder": str(folder), "kind": "app", "url": "", "port": None, "health": "",
            "service": None, "auto_start": True, "data": [{"path": str(folder / "data"), "skip": []}], "launch": None, "launchable": False, "modules": []}


def put(photo: rb.Photo, app_id: str, folder: Path) -> Path:
    """The data of the photo, in an empty folder."""
    folder.mkdir(parents=True)
    swap = files.Swap(str(folder) + ".work", str(folder)).prepare(files.scan(str(folder)), photo.entries(app_id, 0), str(photo.folder(app_id)))
    swap.apply()
    return folder


def test_the_whole_way_with_an_app_that_changes_its_tables():
    result = selftest(lambda _t: None)
    assert result["ok"], result["failed"]


def test_a_photo_cut_half_way_goes_on_with_what_is_missing(tmp_path, monkeypatch):
    sheets = [plain(tmp_path, a) for a in ("alpha", "bravo", "charlie")]
    photo = rb.Photo(tmp_path / "photo")
    real = files.keep_files
    calls = []

    def cut(root, rels, part):
        if "bravo" in root and not calls:
            calls.append(root)
            raise KeyboardInterrupt
        return real(root, rels, part)

    monkeypatch.setattr(files, "keep_files", cut)
    with pytest.raises(KeyboardInterrupt):
        rb.take(photo, sheets, workers=1, **QUIET)
    before = {a: photo.app(a)["at"] for a in photo.ids()}
    assert "bravo" not in before
    said = rb.take(photo, sheets, workers=1, **QUIET)
    assert said["ok"] and photo.ids() == ["alpha", "bravo", "charlie"]
    assert all(photo.app(a)["at"] == at for a, at in before.items())        # what was done is not done again
    assert titles(put(photo, "bravo", tmp_path / "out") / "main.db") == ["one", "two"]
    assert not list(photo.root.rglob("*.part"))


def test_what_nobody_writes_again_gets_a_second_name_and_comes_back(tmp_path, monkeypatch):
    sheet = plain(tmp_path)
    data = Path(sheet["data"][0]["path"])
    for rel in ("designs/one/.git/objects/ab/cdef", "legacy-material/old.json", "designs/one/.git/HEAD", "designs/one/page.html"):
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_text(rel, encoding="utf-8")
    os.chmod(data / "designs/one/.git/objects/ab/cdef", 0o444)      # as git leaves them
    monkeypatch.setattr(rb, "LINK_MANY", 2)                         # many: the small ones are linked without looking inside
    photo = rb.Photo(tmp_path / "photo")
    assert rb.take(photo, [sheet], **QUIET)["ok"]
    kinds = {rel: e["k"] for rel, e in photo.entries("plain", 0).items()}
    assert kinds["designs/one/.git/objects/ab/cdef"] == kinds["legacy-material/old.json"] == "heavy" and kinds["designs/one/.git/HEAD"] == "file"
    assert files.remove_tree(data / "designs") == []                # the new version removes a whole project
    root = str(data)
    files.Swap(tmp_path / "work", root).prepare(files.scan(root), photo.entries("plain", 0), str(photo.folder("plain"))).apply()
    assert (data / "designs/one/.git/objects/ab/cdef").read_text() == "designs/one/.git/objects/ab/cdef" and (data / "designs/one/page.html").is_file()
    assert rb.delete(photo)["ok"] and (data / "legacy-material/old.json").is_file()


def test_a_disk_that_fills_up_leaves_out_one_app_and_nothing_half_written(tmp_path, monkeypatch):
    sheets = [plain(tmp_path, a) for a in ("alpha", "bravo")]
    photo = rb.Photo(tmp_path / "photo")
    real = files._add

    def full(z, path, name):
        if "bravo" in path:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(z, path, name)

    monkeypatch.setattr(files, "_add", full)
    said = rb.take(photo, sheets, **QUIET)
    assert not said["ok"] and said["missing"] == ["bravo"] and photo.app("alpha")["state"] == "whole"
    assert [p.name for p in photo.folder("bravo").iterdir()] == ["app.json"]
    with pytest.raises(rb.Refused):
        rb.change(photo, "bravo")
    monkeypatch.setattr(files, "_add", real)
    assert rb.take(photo, sheets, **QUIET)["ok"] and photo.app("bravo")["state"] == "whole"


def test_what_does_not_fit_is_said_before_starting(tmp_path):
    sheet = plain(tmp_path)
    said: list[str] = []
    result = rb.take(rb.Photo(tmp_path / "photo"), [sheet], reserve=files.free_bytes(tmp_path) + (1 << 40), say=said.append, dry=True)
    assert not result["ok"] and any("No cabe" in line or "No room" in line for line in said) and not (tmp_path / "photo" / "photo.json").exists()


def test_a_database_held_by_its_app_is_completed_in_a_second_pass(tmp_path, monkeypatch):
    sheet = plain(tmp_path)
    photo = rb.Photo(tmp_path / "photo")
    path = Path(sheet["data"][0]["path"]) / "main.db"
    monkeypatch.setattr(files, "copy_database", lambda *a, **k: (_ for _ in ()).throw(TimeoutError("locked")))
    monkeypatch.setattr(files, "_keep_raw", lambda *a: (_ for _ in ()).throw(TimeoutError("locked")))
    said = rb.take(photo, [sheet], **QUIET)
    assert said["partial"] == ["plain"] and photo.app("plain")["pending"][0]["path"] == "main.db"
    monkeypatch.undo()
    monkeypatch.setenv("HOARD_HOME", str(tmp_path / "home"))
    database(path, ["three"])
    said = rb.take(photo, [sheet], second=True, **QUIET)
    assert said["ok"] and not said["partial"] and photo.app("plain")["state"] == "whole"
    assert titles(put(photo, "plain", tmp_path / "out") / "main.db") == ["one", "two", "three"]


def test_each_pass_takes_what_changed_and_loses_nothing_of_the_ones_before(tmp_path):
    sheet = plain(tmp_path)
    data = Path(sheet["data"][0]["path"])
    photo = rb.Photo(tmp_path / "photo")
    rb.take(photo, [sheet], **QUIET)
    for n in range(3):
        database(data / f"extra{n}.db", [f"extra {n}"])
        (data / f"page{n}.md").write_text(f"page {n}", encoding="utf-8")
        assert rb.take(photo, [sheet], second=True, **QUIET)["ok"]
    os.unlink(data / "page0.md")
    assert rb.take(photo, [sheet], second=True, **QUIET)["ok"]
    out = put(photo, "plain", tmp_path / "out")
    kept = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert kept == {p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file()} and "page0.md" not in kept
    assert titles(out / "main.db") == ["one", "two"] and titles(out / "extra1.db") == ["extra 1"] and (out / "page2.md").read_text() == "page 2"
    used = {e["p"] for e in photo.entries("plain", 0).values() if e.get("p")}
    assert {p.name for p in photo.folder("plain").glob("p*.zip")} == used   # and what nobody uses is not kept


def test_the_last_look_is_the_state_before_the_new_version_and_closes_the_photo(tmp_path):
    sheet = plain(tmp_path)
    db = Path(sheet["data"][0]["path"]) / "main.db"
    photo = rb.Photo(tmp_path / "photo")
    rb.take(photo, [sheet], **QUIET)
    database(db, ["written days later, still on the old version"])
    assert rb.last_look(photo, "plain", "abc", reserve=0)["passes"] == 2 and photo.closed("plain")["commit"] == "abc"
    assert not photo.app("plain").get("second")
    database(db, ["written by the new version"], "ALTER TABLE notes ADD COLUMN state TEXT")
    assert rb.last_look(photo, "plain", "abc", reserve=0) is None
    rb.take(photo, [sheet], second=True, **QUIET)
    assert titles(put(photo, "plain", tmp_path / "out") / "main.db") == ["one", "two", "written days later, still on the old version"]


def test_a_database_the_new_version_already_changed_does_not_replace_the_copy(tmp_path):
    sheet = plain(tmp_path)
    db = Path(sheet["data"][0]["path"]) / "main.db"
    photo = rb.Photo(tmp_path / "photo")
    rb.take(photo, [sheet], **QUIET)
    database(db, ["new"], "ALTER TABLE notes ADD COLUMN state TEXT")
    rb.take(photo, [sheet], second=True, **QUIET)
    assert titles(put(photo, "plain", tmp_path / "out") / "main.db") == ["one", "two"]
    assert rb.shapes(photo, "plain") == {"main.db": False}


def test_the_files_of_a_browser_store_go_together(tmp_path):
    sheet = plain(tmp_path)
    store = Path(sheet["data"][0]["path"]) / "IndexedDB" / "http_127.0.0.1_1.indexeddb.leveldb"
    store.mkdir(parents=True)
    for name, text in {"CURRENT": "MANIFEST-000001\n", "MANIFEST-000001": "m1", "000005.ldb": "table", "000006.log": "log", "LOCK": "", "LOG": "x"}.items():
        (store / name).write_text(text, encoding="utf-8")
    photo = rb.Photo(tmp_path / "photo")
    assert rb.take(photo, [sheet], **QUIET)["ok"]
    kept = {k: e for k, e in photo.entries("plain", 0).items() if e["k"] == "unit"}
    assert {Path(k).name for k in kept} == {"CURRENT", "MANIFEST-000001", "000005.ldb", "000006.log"}
    (store / "000006.log").write_text("log and more", encoding="utf-8")
    (store / "000005.ldb").unlink()
    (store / "000007.ldb").write_text("compacted", encoding="utf-8")
    root = sheet["data"][0]["path"]
    files.Swap(tmp_path / "work", root).prepare(files.scan(root), photo.entries("plain", 0), str(photo.folder("plain"))).apply()
    assert sorted(p.name for p in store.iterdir()) == ["000005.ldb", "000006.log", "CURRENT", "LOCK", "LOG", "MANIFEST-000001"]
    assert (store / "000006.log").read_text() == "log"


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("seed", range(3))
def test_a_cut_at_any_rename_can_be_undone_or_finished(tmp_path, monkeypatch, seed):
    """Whatever the rename where the power goes: ``revert`` gives the folder as it was, and ``apply`` again ends the change."""
    dice = random.Random(seed)
    root = tmp_path / "data"
    names = [f"{d}/{n}.{e}" for d in ("a", "b/c") for n in range(4) for e in ("txt", "json")] + ["x.txt"]

    def write(base: Path) -> None:
        shutil.rmtree(base, ignore_errors=True)
        for name in names:
            if dice.random() < 0.65:
                (base / name).parent.mkdir(parents=True, exist_ok=True)
                (base / name).write_bytes(dice.randbytes(dice.randrange(1, 40)))
        database(base / "main.db", [str(dice.random())])
        if dice.random() < 0.7:
            (base / "main.db-journal").write_bytes(b"")

    write(root)
    sheet = {**plain(tmp_path / "other"), "data": [{"path": str(root), "skip": []}]}
    photo = rb.Photo(tmp_path / "photo")
    rb.take(photo, [sheet], **QUIET)
    write(root)
    parts, then = str(photo.folder("plain")), photo.entries("plain", 0)
    now = tree(root)
    real = files.move
    whole = files.Swap(tmp_path / "count", str(root)).prepare(files.scan(str(root)), then, parts)
    count = [0]
    monkeypatch.setattr(files, "move", lambda a, b, **k: (count.__setitem__(0, count[0] + 1), real(a, b, **k)))
    whole.apply()
    wanted = tree(root)
    whole.revert()
    assert tree(root) == now
    for stop in range(1, count[0] // 2 + 1):
        for end in ("revert", "apply"):
            work = tmp_path / f"work-{stop}-{end}"
            swap = files.Swap(work, str(root)).prepare(files.scan(str(root)), then, parts)
            left = [stop]

            def move(a, b, **k):
                left[0] -= 1
                if left[0] < 0:
                    raise KeyboardInterrupt
                real(a, b, **k)

            monkeypatch.setattr(files, "move", move)
            try:
                swap.apply()
            except KeyboardInterrupt:
                pass
            monkeypatch.setattr(files, "move", real)
            again = files.Swap.load(work)
            getattr(again, end)()
            assert tree(root) == (now if end == "revert" else wanted), (seed, stop, end)
            if end == "apply":
                again.revert()
                assert tree(root) == now


def test_an_expired_photo_leaves_what_is_nowhere_else(tmp_path):
    toy = Toy(tmp_path / "Apps")
    other = plain(tmp_path)
    toy.start()
    try:
        photo = rb.Photo(tmp_path / "photo")
        rb.take(photo, [toy.sheet, other], days=21, **QUIET)
        assert not rb.expired(photo) and rb.expired(photo, time.time() + 21 * 86400 + 5)
        toy.update()
        toy.add("made on the new version")
        toy.stop()
        assert rb.change(photo, "toy")["ok"]
        gone = rb.delete(photo, everything=False)
        assert gone["standing"] == ["toy"] and photo.ids() == ["toy"] and not rb.expired(photo, time.time() + 90 * 86400)
        assert rb.change(photo, "toy", "undo")["ok"]                # the newer data was not deleted with it
        toy.start()
        assert "made on the new version" in toy.ask()["documents"]
        toy.stop()
        assert rb.delete(photo)["ok"] and not photo.root.exists() and rb.Photo.here() is None
        assert toy.git("for-each-ref", "--format=%(refname:short)", "refs/heads").split() == ["main"]
    finally:
        toy.stop()


def test_a_commit_that_undoes_the_update_is_yesterdays_version(tmp_path):
    toy = Toy(tmp_path / "Apps")
    first = toy.git("rev-parse", "HEAD")
    assert apps.commit_before(str(toy.folder), "")["commit"] == first
    toy.version("next", "")
    second = toy.git("rev-parse", "HEAD")
    toy.git("revert", "--no-edit", "HEAD")
    now = apps.head_of(str(toy.folder))
    assert now == {"commit": toy.git("rev-parse", "HEAD"), "branch": "main"}
    assert apps.same_code(str(toy.folder), first, now["commit"]) and not apps.same_code(str(toy.folder), first, second)


def test_another_git_with_the_index_for_a_moment_is_waited_for(tmp_path):
    toy = Toy(tmp_path / "Apps")
    toy.write("first.txt", "a change nobody committed")
    lock = toy.folder / ".git" / "index.lock"
    lock.write_text("", encoding="utf-8")
    threading.Timer(1.0, lock.unlink).start()
    assert apps.put_edits_aside(str(toy.folder), "x") and toy.git("show", "refs/rollback/x:first.txt") == "a change nobody committed"
    real, failed = apps.git, []

    def busy(folder, *args, **k):                                   # taken between the look and the command: git says nothing
        if args[0] == "stash" and not failed:
            failed.append(1)
            raise apps.CodeError("git stash: ")
        return real(folder, *args, **k)

    apps.git = busy
    try:
        assert apps.put_edits_aside(str(toy.folder), "y") and failed
    finally:
        apps.git = real


def test_whoever_is_asked_by_the_app_it_has_to_stop_does_not_stop_itself(tmp_path):
    """The Hub opens the program that puts the Hub back: that program is a child of the process it ends."""
    done = tmp_path / "done"
    inside = ("import sys, time; from hoard_link.hub import rollback_apps as a; time.sleep(0.3); a._end(int(sys.argv[1]), alone=sys.argv[3] == 'hub'); "
              "open(sys.argv[2], 'w').write('ended it')")
    outside = ("import os, subprocess, sys, time; other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); print(other.pid, flush=True); "
               "subprocess.Popen([sys.executable, '-c', sys.argv[1], str(os.getpid()), sys.argv[2], sys.argv[3]], start_new_session=True); time.sleep(60)")
    psutil = pytest.importorskip("psutil")
    for what in ("hub", "app"):
        done.unlink(missing_ok=True)
        parent = subprocess.Popen([sys.executable, "-c", outside, inside, str(done), what], stdout=subprocess.PIPE, text=True)
        other = psutil.Process(int(parent.stdout.readline()))
        try:
            assert parent.wait(20) != 0
            deadline = time.monotonic() + 10
            while not done.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert done.read_text() == "ended it"
            assert (other.is_running() and other.status() != psutil.STATUS_ZOMBIE) == (what == "hub")     # what the Hub opened stays
        finally:
            if other.is_running():
                other.kill()


def test_what_was_done_is_said_in_both_languages(tmp_path):
    sheet = plain(tmp_path)
    data = Path(sheet["data"][0]["path"])
    photo = rb.Photo(tmp_path / "photo")
    rb.take(photo, [sheet], **QUIET)
    database(data / "main.db", ["Contrato de alquiler"])
    (data / "Carta.txt").write_text("x", encoding="utf-8")
    with closing(sqlite3.connect(data / "index.db")) as conn:       # made by the new version, with nothing in it
        conn.execute("CREATE TABLE words (word TEXT)")
    seen = rb.lost(photo, "plain")
    assert seen["total"] == 2 and seen["fits"] and not seen["on_yesterday"]
    assert any("1 nuevo: Contrato de alquiler" in line for line in sentences(seen, "es")), sentences(seen, "es")
    assert any("1 new: Contrato de alquiler" in line for line in sentences(seen, "en"))


# ------------------------------------------------------------------------------------------------------------- an app of a Spark

class Spark:
    """Another machine: a home folder of its own, commands run with bash as ssh would, and a systemctl that starts the app."""

    def __init__(self, base: Path):
        self.home, self.up, self.drops = base / "spark", True, 0
        (self.home / "bin").mkdir(parents=True)
        self.port = free_port()
        self.app = self.home / "faustus-stack" / "hermes"
        self.app.mkdir(parents=True)
        (self.home / "bin" / "systemctl").write_text(f"#!{sys.executable}\n" + textwrap.dedent('''
            import os, pathlib, signal, subprocess, sys, time
            home = pathlib.Path(os.environ["HOME"]); pid = home / "pid"; args = [a for a in sys.argv[1:] if a != "--user"]
            guard = home / ".config/systemd/user/hermes.service.d/hoard-rollback.conf"
            def alive():
                try: os.kill(int(pid.read_text()), 0); return open(f"/proc/{pid.read_text()}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
                except (OSError, ValueError): return False
            if args[0] == "is-active": print("active" if alive() else "inactive"); sys.exit(0 if alive() else 3)
            if args[0] == "stop" and alive():
                os.kill(int(pid.read_text()), signal.SIGTERM)
                while alive(): time.sleep(0.02)
            if args[0] == "start" and not alive():
                if guard.is_file():
                    subprocess.run([l.split("=-", 1)[1] for l in guard.read_text().splitlines() if l.startswith("ExecStartPre")][0], shell=True, stdout=subprocess.DEVNULL)
                app = home / "faustus-stack/hermes"
                child = subprocess.Popen([sys.executable, "server.py"], cwd=app, stdin=subprocess.DEVNULL, stdout=open(home / "log", "w"),
                                         stderr=subprocess.STDOUT, start_new_session=True)
                pid.write_text(str(child.pid))
        ''').lstrip(), encoding="utf-8")
        (self.home / "bin" / "journalctl").write_text('#!/bin/sh\ncat "$HOME/log"\n', encoding="utf-8")
        for name in ("systemctl", "journalctl"):
            (self.home / "bin" / name).chmod(0o755)
        self.code("first")
        database(self.app / "data" / "main.db", ["Pedido de ayer"])
        self.sheet = remote.stack_sheet("hermes", port=self.port, url=f"http://127.0.0.1:{self.port}", health=f"http://127.0.0.1:{self.port}/api/health")

    def code(self, version: str, start: str = "") -> None:
        (self.app / "server.py").write_text(textwrap.dedent('''
            import http.server, json, pathlib, sqlite3
            db = sqlite3.connect("data/main.db", check_same_thread=False)
            %s
            class H(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a): pass
                def do_GET(self):
                    raw = json.dumps({"service": "hermes", "version": "%s", "notes": [r[0] for r in db.execute("SELECT title FROM notes")]}).encode()
                    self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
            http.server.ThreadingHTTPServer(("127.0.0.1", %d), H).serve_forever()
        ''') % (start, version, self.port), encoding="utf-8")
        (self.app / ".placement-revision").write_text(f"{version}|", encoding="utf-8")

    def runner(self, argv, *, input=None, stdin=None, capture_output=True, timeout=None):
        """What ``ssh host command`` would do."""
        if not self.up:
            return subprocess.CompletedProcess(argv, 255, b"", b"ssh: connect to host Spark9 port 22: No route to host")
        env = {"PATH": f"{self.home / 'bin'}:{os.environ['PATH']}", "HOME": str(self.home), "LANG": "C.UTF-8", "HOARD_ROLLBACK_STEADY": "0.2"}
        done = subprocess.run(["bash", "-c", argv[-1]], input=input, stdin=stdin, capture_output=True, timeout=timeout, env=env, cwd=self.home)
        if self.drops:
            self.drops -= 1
            return subprocess.CompletedProcess(argv, 255, b"", b"client_loop: send disconnect: Broken pipe")
        return done

    def systemctl(self, *args: str) -> str:
        return self.runner(["ssh", "x", " ".join(["systemctl", "--user", *args])]).stdout.decode().strip()

    def ask(self) -> dict:
        return apps.post(self.sheet["health"], None, timeout=5)

    def ask_ok(self) -> bool:
        try:
            return self.ask().get("service") == "hermes"
        except OSError:
            return False


def free_port() -> int:
    from hoard_link.hub.rollback_selftest import free_port as one
    return one()


@pytest.fixture
def spark(tmp_path):
    if os.name == "nt" or not shutil.which("setsid"):
        pytest.skip("the other machine is a Linux one")
    machine = Spark(tmp_path)
    try:
        yield machine
    finally:
        machine.up, machine.drops = True, 0
        machine.systemctl("stop", "hermes.service")


def test_a_spark_that_is_off_does_not_cost_the_others_their_photo(tmp_path, spark):
    photo = rb.Photo(tmp_path / "photo")
    rb.take(photo, [plain(tmp_path)], **QUIET)
    spark.up = False
    said = remote.take(photo, "Spark9", [spark.sheet], runner=spark.runner, say=lambda _t: None)
    assert not said["ok"] and said["unreachable"] and "hermes" in said["error_es"]
    assert remote.where(photo, "hermes")["state"] == "missing" and photo.app("plain")["state"] == "whole"
    assert not remote.answers("Spark9", runner=spark.runner)
    spark.up = True
    assert remote.take(photo, "Spark9", [spark.sheet], runner=spark.runner, say=lambda _t: None)["ok"]
    assert remote.where(photo, "Hermes's Hoard")["state"] == "whole"


def test_the_photo_of_a_spark_that_is_off_is_removed_when_it_is_back(tmp_path, spark, capsys):
    photo = rb.Photo(tmp_path / "photo")
    rb.take(photo, [plain(tmp_path)], **QUIET)
    remote.take(photo, "Spark9", [spark.sheet], runner=spark.runner, say=lambda _t: None)
    spark.up = False
    rows = remote.status(photo, runner=spark.runner)
    assert rows[0]["unreachable"]
    rb._show("status", {**rb.status(photo), "apps": [*rb.status(photo)["apps"], *rows]})
    assert "Spark9 no contesta" in capsys.readouterr().out or rb.LANG == "en"
    assert remote.delete(photo, runner=spark.runner) == ["Spark9"] and rb.delete(photo)["ok"]
    assert photo.ids() == [] and photo.info()["gone"] and remote.where(photo, "hermes")
    spark.up = True
    assert remote.delete(photo, runner=spark.runner) == [] and rb.delete(photo)["ok"]
    assert not photo.root.exists() and not (spark.home / "hoard-photo").exists()


def test_an_app_of_a_spark_goes_back_and_returns(tmp_path, spark):
    photo = rb.Photo(tmp_path / "photo")
    photo.root.mkdir()
    spark.systemctl("start", "hermes.service")
    ask = lambda *a, **k: remote.order(photo, "hermes", *a, runner=spark.runner, **k)  # noqa: E731
    assert remote.take(photo, "Spark9", [spark.sheet], runner=spark.runner, say=lambda _t: None)["ok"]
    spark.systemctl("stop", "hermes.service")
    spark.code("next", 'db.execute("ALTER TABLE notes ADD COLUMN state TEXT") if "state" not in str(db.execute("SELECT sql FROM sqlite_master").fetchall()) else None')
    spark.systemctl("start", "hermes.service")
    deadline = time.monotonic() + 10
    while not spark.ask_ok() and time.monotonic() < deadline:
        time.sleep(0.05)
    database(spark.app / "data" / "main.db", ["Pedido de hoy"])

    at = remote.order(photo, "hermes", "lost", runner=spark.runner)["row"]["taken"]
    assert remote.take(photo, "Spark9", [spark.sheet], second=True, runner=spark.runner, say=lambda _t: None)["ok"]     # too late: its data is of the new one
    assert remote.where(photo, "hermes")["state"] == "whole" and remote.order(photo, "hermes", "lost", runner=spark.runner)["row"]["taken"] == at
    seen = ask("lost")
    assert seen["ok"] and not seen["fits"] and seen["row"]["changed"] and any("Pedido de hoy" in r["titles"] for r in seen["things"])
    spark.up = False                                                # it is off when the person asks
    said = ask("back", "--job", "hermes-1")
    assert not said["ok"] and not said["reached"] and "No se ha tocado nada" in said["error_es"]
    spark.up, spark.drops = True, 1                                 # it did it, but the answer was lost on the way
    said = ask("back", "--job", "hermes-1")
    assert said["ok"] and spark.ask()["version"] == "first" and spark.ask()["notes"] == ["Pedido de ayer"]
    assert (spark.app / ".placement-revision").read_text() == "first|"
    spark.drops = 3
    said = ask("undo", "--job", "hermes-2")
    assert not said["ok"] and said["reached"] and "mira cómo ha quedado" in said["error_es"]
    seen = ask("lost")
    assert seen["ok"] and not seen["on_yesterday"] and spark.ask()["version"] == "next" and spark.ask()["notes"] == ["Pedido de ayer", "Pedido de hoy"]
    assert not (spark.home / ".config/systemd/user/hermes.service.d").exists()
    assert remote.delete(photo, runner=spark.runner) == [] and not (spark.home / "hoard-photo").exists()


def test_a_spark_that_goes_off_in_the_middle_puts_the_app_right_before_opening_it(tmp_path, spark):
    photo = rb.Photo(tmp_path / "photo")
    photo.root.mkdir()
    assert remote.take(photo, "Spark9", [spark.sheet], runner=spark.runner, say=lambda _t: None)["ok"]
    spark.code("next")
    database(spark.app / "data" / "main.db", ["Pedido de hoy"])
    before = {k: v for k, v in tree(spark.app).items() if not k.endswith(("-shm", "-wal"))}
    program = spark.home / "hoard-photo" / "program" / "hoard_link" / "hub" / "rollback_files.py"
    whole = program.read_text(encoding="utf-8")
    program.write_text(whole.replace('    os.makedirs(os.path.dirname(dst), exist_ok=True)\n    deadline, pause', '    global _N\n    _N = globals().get("_N", 0) + 1\n    if _N == 2: os._exit(9)\n'
                                     '    os.makedirs(os.path.dirname(dst), exist_ok=True)\n    deadline, pause'), encoding="utf-8")
    with pytest.raises(remote.Unreachable):
        remote.run("Spark9", "~/hoard-photo", "back", "hermes", runner=spark.runner)
    program.write_text(whole, encoding="utf-8")
    assert {k: v for k, v in tree(spark.app).items() if not k.endswith(("-shm", "-wal"))} != before      # half way: neither version
    spark.systemctl("start", "hermes.service")                      # what systemd does when the machine is back
    deadline = time.monotonic() + 10
    while not spark.ask_ok() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert spark.ask()["version"] == "next" and spark.ask()["notes"] == ["Pedido de ayer", "Pedido de hoy"]
    spark.systemctl("stop", "hermes.service")
    assert {k: v for k, v in tree(spark.app).items() if not k.endswith(("-shm", "-wal"))} == before
