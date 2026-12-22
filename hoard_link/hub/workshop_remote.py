"""Runs on a Spark, sent over SSH by ``workshop_shell`` (``python3 - <arguments in base64>``): the copies of the workshop, what is left running
in them, text changes and what a copy has to hand in. Only the standard library; prints one JSON line."""
import base64
import difflib
import fcntl
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time

A = json.loads(base64.b64decode(sys.argv[1])) if len(sys.argv) > 1 else {}
W = os.path.realpath(os.path.expanduser(os.environ.get("TALLER_ROOT") or A.get("root") or "~/work"))
SRC, BOOK = os.path.join(W, "src"), os.path.join(W, "src", ".taller")
PORTS, BLOCK, LAST = 23000, 100, 29900
NAME = re.compile(r"[A-Za-z0-9][\w.-]{0,79}")


def sh(*cmd, cwd=None, timeout=120):
    p = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8", "replace").strip()


def git(folder, *args, timeout=300):
    return sh("git", "-C", folder, *args, timeout=timeout)


def name(value):
    if not NAME.fullmatch(str(value or "")):
        raise ValueError(f"{value!r} is not the name of a copy")
    return str(value)


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def card(copy):
    return os.path.join(BOOK, copy + ".json")


def free_block(taken):
    for first in range(PORTS, LAST, BLOCK):
        if first in taken:
            continue
        busy = False
        for port in (first, first + 1, first + BLOCK // 2):
            with socket.socket() as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    s.bind(("0.0.0.0", port))
                except OSError:
                    busy = True
        if not busy:
            return first
    raise RuntimeError("no free ports are left in the workshop")


def prepare():
    """A copy ready to receive the code: its repository, its ports and its data folder. A sister copy lends its objects, so only what is new travels."""
    copy, repo = name(A["copy"]), name(A["repo"])
    os.makedirs(BOOK, exist_ok=True)
    with open(os.path.join(BOOK, ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        row = load(card(copy)) or {}
        if row.get("repo") and row["repo"] != repo:
            raise ValueError(f"{copy} is already a copy of {row['repo']}")
        if not row.get("ports"):
            taken = {(load(os.path.join(BOOK, f)) or {}).get("ports", [0])[0] for f in os.listdir(BOOK) if f.endswith(".json")}
            first = free_block(taken)
            row.update(copy=copy, repo=repo, ports=[first, first + BLOCK - 1], created=time.time(), by=A.get("by") or "")
        row["data"] = os.path.join(W, "tmp", copy)
        save(card(copy), row)
    os.makedirs(row["data"], exist_ok=True)
    folder = os.path.join(SRC, copy)
    seeded = ""
    if not os.path.isdir(os.path.join(folder, ".git")):
        os.makedirs(folder, exist_ok=True)
        git(folder, "init", "-q", "-b", "_empty")
        for key, value in (("user.name", A.get("author") or "workshop"), ("user.email", A.get("email") or "workshop@localhost"), ("core.autocrlf", "false"), ("advice.detachedHead", "false")):
            git(folder, "config", key, value)
    if git(folder, "rev-parse", "-q", "--verify", "refs/heads/pc")[0]:
        best, when = "", 0
        for other in os.listdir(SRC):
            there = os.path.join(SRC, other)
            if other == copy or not (other == repo or other.startswith(repo + "-")) or not os.path.isdir(os.path.join(there, ".git")):
                continue
            rc, stamp = git(there, "log", "-1", "--format=%ct", "refs/heads/pc")
            if not rc and int(stamp or 0) > when:
                best, when = there, int(stamp)
        if best:
            tip = git(best, "rev-parse", "refs/heads/pc")[1]
            subprocess.run(["cp", "-rln", best + "/.git/objects/.", folder + "/.git/objects/"], stderr=subprocess.DEVNULL)
            if not git(folder, "cat-file", "-e", tip + "^{tree}")[0]:
                git(folder, "update-ref", "refs/seed/pc", tip)
                seeded = os.path.basename(best)
    new = git(folder, "rev-parse", "-q", "--verify", f"refs/heads/{A['branch']}")[0] != 0
    return {"copy": copy, "folder": folder, "new": new, "seeded": seeded, "ports": row["ports"], "data": row["data"]}


def checkout():
    folder, branch = os.path.join(SRC, name(A["copy"])), A["branch"]
    if git(folder, "rev-parse", "-q", "--verify", f"refs/heads/{branch}")[0]:
        rc, out = git(folder, "checkout", "-q", "-b", branch, "pc")
        if rc:
            raise RuntimeError(out[-400:])
    return state(folder)


LEFTOVERS = "__pycache__/\n*.pyc\n.pytest_cache/\n.ruff_cache/\n.mypy_cache/\n.venv/\nnode_modules/\ntest-results/\n.DS_Store\n"


def leftovers():
    """What tools leave behind is nobody's work: a repository that does not say it in its .gitignore must not stop a delivery for that."""
    path = os.path.join(W, "tmp", ".workshop-ignore")
    if not os.path.isfile(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(LEFTOVERS)
    return path


def state(folder):
    _, branch = git(folder, "symbolic-ref", "--short", "-q", "HEAD")
    _, tip = git(folder, "log", "-1", "--format=%h %s")
    _, counts = git(folder, "rev-list", "--left-right", "--count", "pc...HEAD")
    behind, ahead = (int(n) for n in counts.split()) if re.fullmatch(r"\d+\s+\d+", counts) else (0, 0)
    _, dirty = git(folder, "-c", "core.excludesFile=" + leftovers(), "status", "--short")
    rows = [ln for ln in dirty.splitlines() if ln.strip()]
    return {"branch": branch, "tip": tip, "ahead": ahead, "behind": behind, "dirty": len(rows), "dirty_files": rows[:20]}


def info():
    """One copy, or all of them, with what is running in each."""
    out = []
    wanted = [name(A["copy"])] if A.get("copy") else sorted(d for d in os.listdir(SRC) if os.path.isdir(os.path.join(SRC, d, ".git"))) if os.path.isdir(SRC) else []
    for copy in wanted:
        folder = os.path.join(SRC, copy)
        row = load(card(copy)) or {"copy": copy}
        if os.path.isdir(os.path.join(folder, ".git")):
            row.update(state(folder), folder=folder, there=True, changed=max(os.stat(folder).st_mtime, _mtime(folder + "/.git/logs/HEAD")))
        else:
            row["there"] = False
        row["running"] = procs(copy)
        out.append(row)
    return {"copies": out, "root": W}


def _mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0


def rebase():
    folder = os.path.join(SRC, name(A["copy"]))
    before = state(folder)
    if before["dirty"]:
        return {"ok": False, "code": "dirty", **before}
    rc, out = git(folder, "rebase", "pc")
    if rc:
        _, files = git(folder, "diff", "--name-only", "--diff-filter=U")
        if not A.get("leave"):
            git(folder, "rebase", "--abort")
        return {"ok": False, "code": "conflict", "files": files.splitlines()[:20], "out": out[-600:], **before}
    return {"ok": True, **state(folder)}


def handover():
    """What a copy hands in: its commits over the PC's branch, what they touch, and what was left without committing."""
    folder = os.path.join(SRC, name(A["copy"]))
    _, log = git(folder, "log", "--format=%H%x1f%h%x1f%an <%ae>%x1f%s", "pc..HEAD")
    _, stat = git(folder, "diff", "--stat=110", "pc...HEAD")
    commits = [dict(zip(("hash", "short", "author", "subject"), ln.split("\x1f"))) for ln in log.splitlines() if "\x1f" in ln]
    delivery = ""
    for path in (os.path.join(W, "tmp", A["copy"], "entrega.md"), os.path.join(W, "tmp", A["copy"], "ENTREGA.md")):
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as fh:
                delivery = fh.read()[:40000]
            break
    return {"commits": commits, "stat": stat[-3000:], "delivery": delivery, **state(folder)}


def drop():
    """Delete a copy, its data and its card. Commits that never reached the PC stop it, unless that is what was decided."""
    copy = name(A["copy"])
    folder = os.path.join(SRC, copy)
    if os.path.isdir(folder + "/.git") and not A.get("force"):
        now = state(folder)
        if now["ahead"] or now["dirty"]:
            return {"ok": False, "code": "unsaved", **now}
    for proc in procs(copy):
        stop_one(copy, proc["name"])
    for path in (folder, os.path.join(W, "tmp", copy)):
        if os.path.realpath(path).startswith((SRC + os.sep, os.path.join(W, "tmp") + os.sep)) and os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
    if os.path.exists(card(copy)):
        os.unlink(card(copy))
    return {"ok": not os.path.isdir(folder), "copy": copy}


# ---------------------------------------------------------------------------------------------- what is left running
def _procs_dir(copy):
    return os.path.join(W, "tmp", copy, ".procs")


def born(pid):
    try:
        with open(f"/proc/{pid}/stat") as fh:
            fields = fh.read().rsplit(")", 1)[-1].split()
        return fields[19] if fields[0] != "Z" else ""
    except (OSError, IndexError):
        return ""


def procs(copy):
    out, folder = [], _procs_dir(copy)
    if os.path.isdir(folder):
        for f in sorted(os.listdir(folder)):
            row = load(os.path.join(folder, f)) if f.endswith(".json") else None
            if row and born(row["pid"]) == row["born"]:
                out.append({k: row[k] for k in ("name", "pid", "command", "started")})
    return out


def start():
    copy, which = name(A["copy"]), name(A["name"])
    folder = _procs_dir(copy)
    os.makedirs(folder, exist_ok=True)
    stop_one(copy, which)
    log = os.path.join(folder, which + ".log")
    cwd = os.path.join(SRC, copy)
    with open(log, "wb") as fh:
        p = subprocess.Popen(["bash", "-c", A["command"]], cwd=cwd if os.path.isdir(cwd) else W, stdin=subprocess.DEVNULL, stdout=fh, stderr=fh, start_new_session=True)
    save(os.path.join(folder, which + ".json"), {"name": which, "pid": p.pid, "born": born(p.pid), "command": A["command"], "started": time.time()})
    until = time.time() + float(A.get("wait_s") or 2)
    port = A.get("port")
    while time.time() < until:
        time.sleep(0.25)
        if p.poll() is not None:
            break
        if port:
            with socket.socket() as s:
                s.settimeout(0.5)
                if s.connect_ex(("127.0.0.1", int(port))) == 0:
                    break
    code = p.poll()
    return {"name": which, "pid": p.pid, "running": code is None, "rc": code, "log": tail(log, 12)}


def tail(path, lines):
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 200 * max(lines, 1) - 4000))
            return "\n".join(fh.read().decode("utf-8", "replace").splitlines()[-lines:])
    except OSError:
        return ""


def look():
    copy, which = name(A["copy"]), name(A["name"])
    row = load(os.path.join(_procs_dir(copy), which + ".json"))
    if not row:
        raise ValueError(f"nothing called {which} was left running in {copy}")
    alive = born(row["pid"]) == row["born"]
    return {**row, "running": alive, "log": tail(os.path.join(_procs_dir(copy), which + ".log"), int(A.get("lines") or 40))}


def stop_one(copy, which):
    path = os.path.join(_procs_dir(copy), which + ".json")
    row = load(path)
    if not row:
        return False
    if row["born"] and born(row["pid"]) == row["born"]:
        for sig, wait in ((signal.SIGTERM, 6), (signal.SIGKILL, 2)):
            try:
                os.killpg(row["pid"], sig)
            except OSError:
                break
            end = time.time() + wait
            while time.time() < end and born(row["pid"]) == row["born"]:
                time.sleep(0.1)
            if born(row["pid"]) != row["born"]:
                break
    os.unlink(path)
    return True


def stop():
    copy = name(A["copy"])
    names = [name(A["name"])] if A.get("name") else [p["name"] for p in procs(copy)]
    return {"stopped": [n for n in names if stop_one(copy, n)]}


# ---------------------------------------------------------------------------------------------- text changes
BLOCK_RE = re.compile(r"(?ms)^<<<<<<< (?:BUSCAR|SEARCH)(?: x ?(\d+))?[ \t]*\n(.*?)^=======[ \t]*\n(.*?)^>>>>>>> (?:CAMBIAR|REPLACE)")


def _swap(text, old, new, times):
    """``(text, how)``: how is changed, already (it was there) or why not."""
    for a, b in ((old, new), (old[:-1], new[:-1] if new.endswith("\n") else new)):         # a whole line, else a piece of one
        if a and text.count(a) == times:
            return text.replace(a, b), "changed"
    if new.strip() and text.count(new) == times and not text.count(old):
        return text, "already"
    seen = text.count(old) or text.count(old[:-1])
    if seen:
        return text, f"appears {seen} times, not {times}"
    lines, want = text.split("\n"), [ln.rstrip() for ln in old.rstrip("\n").split("\n")]
    bare = [ln.rstrip() for ln in lines]
    spots = [i for i in range(len(bare) - len(want) + 1) if bare[i:i + len(want)] == want]
    if len(spots) == times:                                                                 # the same but for blanks at the end of a line
        for i in reversed(spots):
            lines[i:i + len(want)] = new.rstrip("\n").split("\n") if new else []
        return "\n".join(lines), "changed"
    first = next((ln for ln in want if ln.strip()), "")
    near = difflib.get_close_matches(first, [ln for ln in bare if ln.strip()], 1, 0.5)
    hint = f"; the closest line is {bare.index(near[0]) + 1}: {near[0].strip()[:140]!r}" if near else ""
    return text, "is not there" + hint


def apply():
    """All the changes or none. ``@@@@ path`` with search/replace blocks, ``@@@@ path NUEVO|NEW`` with the whole file, ``@@@@ path BORRAR|DELETE``."""
    base = os.path.join(SRC, name(A["copy"]))
    pending, told, bad = {}, [], []
    for part in re.split(r"(?m)^@@@@ ", A["changes"].replace("\r\n", "\n"))[1:]:
        head, _, body = part.partition("\n")
        m = re.match(r"(.*?)\s+(NUEVO|NEW|BORRAR|DELETE)$", head.strip())
        path, mode = (m[1], m[2]) if m else (head.strip(), "")
        full = os.path.realpath(os.path.join(base, path))
        if not full.startswith(base + os.sep):
            bad.append(f"{path}: is outside the copy")
            continue
        if mode in ("BORRAR", "DELETE"):
            pending[full] = None
            told.append({"file": path, "did": "deleted"})
            continue
        if mode:
            pending[full] = body.encode("utf-8")
            told.append({"file": path, "did": "written", "bytes": len(pending[full])})
            continue
        raw = pending.get(full)
        if raw is None:
            if full in pending or not os.path.isfile(full):
                bad.append(f"{path}: does not exist")
                continue
            with open(full, "rb") as fh:
                raw = fh.read()
        text = raw.decode("utf-8")
        crlf, text, blocks, changed = "\r\n" in text, text.replace("\r\n", "\n"), BLOCK_RE.findall(body), 0
        if not blocks:
            bad.append(f"{path}: no valid block (<<<<<<< BUSCAR, =======, >>>>>>> CAMBIAR, each at the start of its line)")
            continue
        already = 0
        for i, (times, old, new) in enumerate(blocks, 1):
            text, how = _swap(text, old, new, int(times or 1))
            if how == "changed":
                changed += 1
            elif how == "already":
                already += 1
            else:
                bad.append(f"{path}: block {i} {how}. It begins {old.strip()[:90]!r}")
        pending[full] = (text.replace("\n", "\r\n") if crlf else text).encode("utf-8")
        told.append({"file": path, "did": "changed", "blocks": changed, "already": already})
    if bad:
        return {"ok": False, "code": "not_applied", "problems": bad}
    if not told:
        return {"ok": False, "code": "not_applied", "problems": ["there is nothing to change: every file begins with a line «@@@@ path»"]}
    for full, data in pending.items():
        if data is None:
            if os.path.exists(full):
                os.unlink(full)
            continue
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(data)
    return {"ok": True, "files": told}


OPS = {f.__name__: f for f in (prepare, checkout, info, rebase, handover, drop, start, look, stop, apply)}
try:
    print("\n@@taller " + json.dumps(OPS[A["op"]](), ensure_ascii=False))
except Exception as exc:  # noqa: BLE001 - the other side reads the reason
    print("\n@@taller " + json.dumps({"ok": False, "code": "remote", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
