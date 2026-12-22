"""Working on the Sparks of the workshop from this computer: run there, carry code there and bring it back, leave things running.

The library under ``taller.cmd`` (``scripts/taller.py``), the ``workshop`` facet and its orders. It uses the SSH keys and aliases this
computer already has and moves code with git between this computer and the Spark: GitHub is only touched from here, with the
person's own credentials, so none ever reaches a Spark.

A **copy** is ``~/work/src/<copy>`` on one Spark: a repository with its branch, its own block of a hundred ports and its data folder. Where each
one is, what it is of and how it is tested is remembered in ``<data>/workshop/copies.json``, so afterwards its name is enough.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

HERE = Path(__file__).resolve().parent
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
AUTHOR = ("Luissalet", "luissalet@users.noreply.github.com")
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=20", "-o", "StrictHostKeyChecking=accept-new"]
MARK = "@@taller "


class WorkshopError(Exception):
    def __init__(self, message: str, code: str = "workshop", **details: Any):
        super().__init__(message)
        self.code, self.details = code, details


@dataclass
class Done:
    rc: int
    out: str

    @property
    def ok(self) -> bool:
        return self.rc == 0


def slug(name: str) -> str:
    """``Prometheus's Hoard`` → ``prometheus``; ``Hoard Hub`` → ``hub``; anything else, in lower case with dashes."""
    name = unicodedata.normalize("NFKD", str(name).replace("’", "'")).encode("ascii", "ignore").decode() or "repo"
    text = re.sub(r"(?i)'s\s+hoard$|^hoard\s+|\s+hoard$|hoard$", "", name.strip()) or name
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "repo"


@contextlib.contextmanager
def one_at_a_time(path: Path, wait_s: float = 600.0) -> Iterator[None]:
    """A lock between processes that the system lets go by itself if its owner dies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        end = time.time() + wait_s
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > end:
                    raise WorkshopError(f"{path.stem} is busy: another one is moving its code", "busy") from None
                time.sleep(0.5)
        yield
    finally:
        handle.close()


class Shell:
    def __init__(self, data_dir: str | os.PathLike, *, run: Callable[..., Any] = subprocess.run, ssh: str = "", home: Optional[Path] = None):
        self.data, self._run = Path(data_dir), run
        self.folder = self.data / "workshop"
        windows = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
        self.ssh = ssh or os.environ.get("TALLER_SSH") or (str(windows) if os.name == "nt" and windows.is_file() else shutil.which("ssh") or "ssh")
        self.home = home or Path.home()

    # ------------------------------------------------------------------ what is known
    def _json(self, name: str, default: Any) -> Any:
        try:
            return json.loads((self.folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _keep(self, name: str, data: Any) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / name
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def _from_config(self) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        with contextlib.suppress(OSError):
            for line in (self.home / ".ssh" / "config").read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"\s*Host\s+(.+)", line, re.I)
                for alias in (m[1].split() if m else []):
                    n = re.match(r"spark-?(\d+)", alias, re.I)
                    if n and not any(s["id"] == f"spark{n[1]}" for s in out):
                        out.append({"id": f"spark{n[1]}", "name": f"Spark{n[1]}", "ssh": alias})
        return out

    def sparks(self) -> list[dict[str, str]]:
        """``[{id, name, ssh}]``: what Prometheus told the Hub, else the hosts of the SSH configuration that are called Spark."""
        return self._json("sparks.json", []) or self._from_config()

    def learn_sparks(self, rows: list[dict[str, Any]]) -> None:
        """Keep the names Prometheus gives them; the alias is the one of this computer."""
        aliases = {s["id"]: s["ssh"] for s in self._from_config()}
        known = [{"id": r["id"], "name": r["name"], "ssh": aliases.get(r["id"]) or r.get("ssh") or r["name"]} for r in rows if r.get("id")]
        if known and known != self._json("sparks.json", []):
            self._keep("sparks.json", known)

    def spark(self, ref: Any) -> dict[str, str]:
        text = re.sub(r"[\s_-]", "", str(ref or "").lower())
        rows = self.sparks()
        for s in rows:
            if text in (s["id"].lower(), re.sub(r"\D", "", s["id"]), s["name"].lower().replace(" ", ""), s["ssh"].lower()):
                return s
        raise WorkshopError(f"There is no Spark called {ref!r}. Known: {', '.join(s['name'] for s in rows) or 'none'}", "not_found")

    def repos(self) -> dict[str, str]:
        """Repository id -> its folder on this computer, from the Hub's own list."""
        out: dict[str, str] = {}
        with contextlib.suppress(OSError, ValueError):
            raw = json.loads((self.data / "repos.json").read_text(encoding="utf-8"))
            for r in raw.get("repos") or [] if isinstance(raw, dict) else raw:
                if isinstance(r, dict) and r.get("path"):
                    out.setdefault(str(r.get("app") or slug(r.get("name") or Path(r["path"]).name)), r["path"])
        out.update(self._json("repos.json", {}))
        return dict(sorted(out.items()))

    def recent(self) -> list[str]:
        """The repositories, the one that changed last first: the one wanted is nearly always among them."""
        def at(row: tuple[str, str]) -> float:
            try:
                return os.stat(os.path.join(row[1], ".git", "logs", "HEAD")).st_mtime
            except OSError:
                return 0.0

        return [key for key, _ in sorted(self.repos().items(), key=at, reverse=True)]

    def repo(self, ref: str) -> tuple[str, str]:
        repos = self.repos()
        for key in (ref, slug(ref)):
            if key in repos:
                return key, repos[key]
        if ref and Path(ref).joinpath(".git").exists():
            return slug(Path(ref).name), str(Path(ref))
        close = [k for k in repos if str(ref).lower() in k]
        raise WorkshopError(f"There is no repository called {ref!r}." + (f" Close: {', '.join(close[:6])}." if close else ""), "not_found")

    def copies(self) -> dict[str, dict[str, Any]]:
        return self._json("copies.json", {})

    def copy(self, ref: str) -> dict[str, Any]:
        rows = self.copies()
        row = rows.get(str(ref or "").lstrip("@"))
        if row is None:
            raise WorkshopError(f"There is no copy called {ref!r}: «taller lleva REPO [COPIA]» creates it.", "not_found", copies=sorted(rows))
        return row

    def remember(self, copy: str, **fields: Any) -> dict[str, Any]:
        with one_at_a_time(self.folder / ".copies.lock", 30):
            rows = self.copies()
            row = {**rows.get(copy, {}), "copy": copy, **{k: v for k, v in fields.items() if v is not None}}
            rows[copy] = row
            self._keep("copies.json", rows)
        return row

    def forget(self, copy: str) -> None:
        with one_at_a_time(self.folder / ".copies.lock", 30):
            rows = self.copies()
            if rows.pop(copy, None):
                self._keep("copies.json", rows)

    # ------------------------------------------------------------------ running there
    def _exec(self, args: list[str], *, data: Optional[bytes] = None, timeout: Optional[float] = None, cwd: str = "") -> subprocess.CompletedProcess:
        # ssh inherits the caller's input when it has none of its own, and then sometimes never ends: it always gets a closed one.
        feed = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
        return self._run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, cwd=cwd or None, **({"creationflags": NO_WINDOW} if NO_WINDOW else {}), **feed)

    def _prelude(self, copy: Optional[dict[str, Any]], env: Optional[dict[str, str]] = None) -> str:
        lines = ['W=${TALLER_ROOT:-$HOME/work}; [ -f "$W/env.sh" ] && . "$W/env.sh"', "export PYTHONIOENCODING=utf-8 LC_ALL=C.UTF-8"]
        if copy:
            name = shlex.quote(copy["copy"])
            lines += [f"export COPIA={name} DATOS=\"$W/tmp/\"{name} PUERTO={int((copy.get('ports') or [0])[0])}", 'mkdir -p "$DATOS"',
                      f'cd "$W/src/"{name} || exit 97']
        else:
            lines += ['cd "$W" 2>/dev/null || cd']
        lines += [f"export {k}={shlex.quote(str(v))}" for k, v in (env or {}).items() if re.fullmatch(r"[A-Za-z_]\w*", k)]
        return "\n".join(lines)

    def run(self, spark: Any, script: str | bytes, *, copy: Optional[dict[str, Any]] = None, args: tuple = (), timeout: float = 900.0,
            env: Optional[dict[str, str]] = None) -> Done:
        """Run a bash script on a Spark. It travels as a file and runs with its input closed: a command that reads it (``rg x``, ``ssh``) does not eat the rest."""
        body = script.encode("utf-8") if isinstance(script, str) else script
        body = body.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")
        words = " ".join(shlex.quote(str(a)) for a in args)
        launcher = f"{self._prelude(copy, env)}\nF=$(mktemp \"${{TMPDIR:-/tmp}}/taller.XXXXXX\") && cat > \"$F\" || exit 98\nbash \"$F\" {words} < /dev/null; R=$?; unlink \"$F\"; exit $R"
        try:
            p = self._exec([self.ssh, *SSH_OPTIONS, self.spark(spark)["ssh"], "bash -c " + shlex.quote(launcher)], data=body + b"\n", timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            return Done(124, (exc.stdout or b"").decode("utf-8", "replace") + f"\n[more than {timeout:.0f} s: it was cut; «taller lanza» leaves it running]")
        text = p.stdout.decode("utf-8", "replace")
        if p.returncode == 97 and copy:
            text += f"\nThe copy {copy['copy']} is not on that Spark."
        return Done(p.returncode, text)

    def ask(self, spark: Any, op: str, *, timeout: float = 180.0, **fields: Any) -> dict[str, Any]:
        """One operation of ``workshop_remote.py`` on a Spark."""
        payload = base64.b64encode(json.dumps({"op": op, **fields}, ensure_ascii=False).encode("utf-8")).decode("ascii")
        code = (HERE / "workshop_remote.py").read_bytes().replace(b"\r\n", b"\n")
        row = self.spark(spark)
        # A long list of changes does not fit in a command line: the arguments travel in front of the program.
        head = f"import sys; sys.argv = ['taller', '{payload}']\n".encode("ascii")
        try:
            p = self._exec([self.ssh, *SSH_OPTIONS, row["ssh"], "bash -c " + shlex.quote(self._prelude(None) + "\nexec python3 -")], data=head + code, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise WorkshopError(f"{row['name']} did not finish in {timeout:.0f} s", "timeout") from None
        text = p.stdout.decode("utf-8", "replace")
        at = text.rfind(MARK)
        if at < 0:
            raise WorkshopError(f"{row['name']} does not answer: {text.strip()[-300:] or f'exit {p.returncode}'}", "unreachable")
        data = json.loads(text[at + len(MARK):].splitlines()[0])
        if data.get("code") == "remote":
            raise WorkshopError(f"{row['name']}: {data['error']}", "remote")
        return data

    # ------------------------------------------------------------------ files
    @staticmethod
    def _there(path: str, copy: Optional[dict[str, Any]]) -> str:
        """A path on the Spark as bash wants it: ``~`` opens, anything relative is of the copy."""
        if path.startswith("~"):
            return "~/" + shlex.quote(path[2:]) if len(path) > 2 else "~"
        if path.startswith("/") or not copy:
            return shlex.quote(path)
        return f'"$W/src/{copy["copy"]}"/' + shlex.quote(path)

    def put(self, spark: Any, files: list[str], dest: str = ".", *, copy: Optional[dict[str, Any]] = None, timeout: float = 1800.0) -> int:
        """Send files or folders in one go. One file to a path with a name takes that name; the rest go inside ``dest``."""
        paths = [Path(f) for f in files]
        for p in paths:
            if not p.exists():
                raise WorkshopError(f"{p} does not exist", "not_found")
        one = len(paths) == 1 and paths[0].is_file() and not dest.endswith("/") and dest not in (".", "")
        buffer, total = io.BytesIO(), 0
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            for p in paths:
                tar.add(p, arcname=os.path.basename(dest) if one else p.name, filter=lambda t: None if "__pycache__" in t.name else t)
                total += sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
        folder = self._there(os.path.dirname(dest) or "." if one else dest or ".", copy)
        p = self._exec([self.ssh, *SSH_OPTIONS, self.spark(spark)["ssh"], "bash -c " + shlex.quote(f'{self._prelude(copy)}\nD={folder}; mkdir -p "$D" && tar -C "$D" -xf - --no-same-owner')],
                       data=buffer.getvalue(), timeout=timeout)
        if p.returncode:
            raise WorkshopError(f"The files did not arrive: {p.stdout.decode('utf-8', 'replace')[-300:]}", "remote")
        return total

    def get(self, spark: Any, files: list[str], dest: str = ".", *, copy: Optional[dict[str, Any]] = None, timeout: float = 1800.0) -> list[str]:
        """Bring files or folders (wildcards too) to a folder here, or one file to a path with a name."""
        many = " ".join(re.sub(r"(?<!\\)'", "'", self._there(f, copy)) if not re.search(r"[*?]", f) else self._globbed(f, copy) for f in files)
        script = f'{self._prelude(copy)}\nset -- {many}\nfor f in "$@"; do [ -e "$f" ] || {{ echo "$f does not exist" >&2; exit 3; }}; done\nA=(); for f in "$@"; do A+=(-C "$(dirname "$f")" "$(basename "$f")"); done\ntar -chf - "${{A[@]}}"'
        p = self._run([self.ssh, *SSH_OPTIONS, self.spark(spark)["ssh"], "bash -c " + shlex.quote(script)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      timeout=timeout, **({"creationflags": NO_WINDOW} if NO_WINDOW else {}))
        if p.returncode:
            raise WorkshopError(p.stderr.decode("utf-8", "replace").strip()[-300:] or "the files did not come", "not_found" if p.returncode == 3 else "remote")
        out, target = [], Path(dest)
        with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tar:
            members = [m for m in tar.getmembers() if m.isfile()]
            alone = len(members) == 1 and not target.is_dir() and bool(target.suffix)
            if alone:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(members[0]).read())
                return [str(target)]
            target.mkdir(parents=True, exist_ok=True)
            tar.extractall(target, filter="data")
            out = [str(target / m.name) for m in members]
        return out

    @staticmethod
    def _globbed(path: str, copy: Optional[dict[str, Any]]) -> str:
        safe = re.sub(r"([^\w./*?~\[\]-])", r"\\\1", path)
        return safe if path.startswith(("~", "/")) or not copy else f'"$W/src/{copy["copy"]}"/{safe}'

    # ------------------------------------------------------------------ code
    def _git(self, folder: str, *args: str, timeout: float = 300.0, ok: bool = True) -> str:
        ssh = f"{self.ssh.replace(os.sep, '/')} {' '.join(SSH_OPTIONS)}"
        try:
            p = self._exec(["git", "-c", f"core.sshCommand={ssh}", *args], cwd=folder, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise WorkshopError(f"git {args[0]} did not finish in {timeout:.0f} s", "timeout") from None
        text = p.stdout.decode("utf-8", "replace").strip()
        if ok and p.returncode:
            raise WorkshopError(f"git {' '.join(args[:2])}: {text[-500:]}", "git")
        return text if ok else f"{p.returncode} {text}"

    def _branch(self, folder: str) -> str:
        return self._git(folder, "symbolic-ref", "--short", "HEAD")

    def carry(self, repo: str, copy: str = "", spark: Any = None, *, by: str = "") -> dict[str, Any]:
        """The PC's branch to a copy on a Spark: the first time it creates it, afterwards it leaves it there as the branch ``pc``."""
        repo_id, folder = self.repo(repo)
        copy = copy.lstrip("@") or repo_id
        known = self.copies().get(copy)
        if known and known["repo"] != repo_id:
            raise WorkshopError(f"{copy} is a copy of {known['repo']}", "invalid")
        where = self.spark(spark if spark is not None else (known or {}).get("spark") or self._roomiest())
        branch = self._branch(folder)
        with one_at_a_time(self.folder / f".carry-{repo_id}-{where['id']}.lock"):    # the first copy travels whole; the next ones take it from there
            made = self.ask(where["id"], "prepare", copy=copy, repo=repo_id, branch=branch, by=by, author=AUTHOR[0], email=AUTHOR[1])
            self._git(folder, "push", "--no-verify", "-q", "-f", f"{where['ssh']}:work/src/{copy}", "HEAD:refs/heads/pc", timeout=1800)
            now = self.ask(where["id"], "checkout", copy=copy, branch=branch)
        dirty = self._git(folder, "status", "--short")
        row = self.remember(copy, repo=repo_id, pc=folder, spark=where["id"], spark_name=where["name"], branch=branch, ports=made["ports"], data=made["data"], folder=made["folder"],
                            by=by or None, seen=time.time(), **({} if known else {"created": time.time()}))
        return {**row, **now, "new": made["new"], "pc_tip": self._git(folder, "log", "-1", "--format=%h %s"), "pc_dirty": [ln for ln in dirty.splitlines() if ln][:12]}

    def _roomiest(self) -> str:
        """Without being told where, a new copy goes to the Spark that has fewer."""
        rows = self.sparks()
        if not rows:
            raise WorkshopError("No Spark is known: open the workshop page once, or add them to the SSH configuration.", "not_found")
        count = {s["id"]: 0 for s in rows}
        for c in self.copies().values():
            if c.get("spark") in count:
                count[c["spark"]] += 1
        return min(count, key=lambda s: (count[s], s))

    def catch_up(self, copy: str) -> dict[str, Any]:
        """The newest code of the PC under the commits of the copy."""
        row = self.copy(copy)
        self.carry(row["repo"], row["copy"], row["spark"])
        return self.ask(row["spark"], "rebase", copy=row["copy"], timeout=300)

    def bring(self, copy: str, *, dist: Optional[list[str]] = None, push: bool = True, lang: str = "en") -> dict[str, Any]:
        """The commits of a copy to the PC's branch, only forwards, with its built folders, and up to GitHub."""
        row = self.copy(copy)
        folder, branch = self.repo(row["repo"])[1], row["branch"]
        if self._branch(folder) != branch:
            raise WorkshopError(f"The repository of {row['repo']} on the PC is not on {branch}", "wrong_branch")
        spark = self.spark(row["spark"])
        with one_at_a_time(self.folder / f".bring-{row['repo']}.lock"):
            mine = f"refs/workshop/{row['copy']}"            # a name of its own: FETCH_HEAD belongs to whoever fetched last in that repository
            self._git(folder, "fetch", "-q", "--no-write-fetch-head", f"{spark['ssh']}:work/src/{row['copy']}", f"+{branch}:{mine}", timeout=1800)
            new, old = self._git(folder, "rev-parse", mine), self._git(folder, "rev-parse", "HEAD")
            if not self._git(folder, "merge-base", "--is-ancestor", old, new, ok=False).startswith("0"):
                raise WorkshopError("The PC has commits this copy does not have: catch up («taller alinea»), test and repeat.", "behind")
            wrong = sorted({ln for ln in self._git(folder, "log", "--format=%an <%ae>%n%cn <%ce>", f"{old}..{new}").splitlines() if ln and ln != f"{AUTHOR[0]} <{AUTHOR[1]}>"})
            if wrong:
                raise WorkshopError(f"Commits signed by {', '.join(wrong)}: on the Spark, git rebase pc --exec 'git commit --amend --reset-author --no-edit'", "author")
            commits = [ln for ln in self._git(folder, "log", "--reverse", "--format=%h %s", f"{old}..{new}").splitlines() if ln]
            if commits:
                moved = self._git(folder, "merge", "--ff-only", new, ok=False)
                if not moved.startswith("0"):
                    if self._git(folder, "rev-parse", "HEAD") != old:       # somebody else integrated in between
                        raise WorkshopError("The PC has commits this copy does not have: catch up («taller alinea»), test and repeat.", "behind")
                    raise WorkshopError(f"git merge: {moved[-500:]}", "git")
            self._git(folder, "update-ref", "-d", mine, ok=False)
            for part in dist if dist is not None else row.get("dist") or []:
                self._bring_built(row, folder, part)
            if push:
                self._push(folder, branch, new)
            self._git(folder, "push", "--no-verify", "-q", "-f", f"{spark['ssh']}:work/src/{row['copy']}", "HEAD:refs/heads/pc", timeout=600, ok=False)   # the copy knows its commits are safe
        self.remember(row["copy"], brought=time.time(), seen=time.time())
        return {"copy": row["copy"], "repo": row["repo"], "commits": commits, "tip": self._git(folder, "log", "-1", "--format=%h %s"), "dist": dist if dist is not None else row.get("dist") or [], "pushed": push}

    def integrate(self, copy: str, *, tests: str = "", dist: Optional[list[str]] = None, tell: Callable[[str], None] = lambda text: None, tries: int = 6) -> dict[str, Any]:
        """Align, test and bring, as many times as the PC moves on meanwhile. Tests run again only when what came in touches the files of the copy.
        ``{ok: False, step, …}`` when it stops: a conflict, files without a commit or tests that fail; nothing reached the PC then."""
        row, tested, brought = self.copy(copy), "", {}
        folder = self.repo(row["repo"])[1]
        for _ in range(tries):
            caught = self.catch_up(copy)
            if not caught.get("ok"):
                return {**caught, "ok": False, "step": "align"}
            now = self._git(folder, "rev-parse", "HEAD")
            again = not tested
            if tests and tested and now != tested:
                came = set(self._git(folder, "diff", "--name-only", tested, now).splitlines())
                mine = set(self.run(row["spark"], "git diff --name-only pc...HEAD", copy=row).out.splitlines())
                again = bool(came & mine)
            if tests and again:
                tell(f"tests: {tests}")
                res = self.run(row["spark"], tests, copy=row, timeout=2400)
                if not res.ok:
                    return {"ok": False, "step": "tests", "code": "tests_failed", "output": res.out[-6000:]}
            tested = now
            try:
                brought = self.bring(copy, dist=dist)
                return {"ok": True, **brought}
            except WorkshopError as exc:
                if exc.code != "behind":
                    raise
                tell("the PC moved on: aligning again")
        raise WorkshopError("The PC moved on each time. Repeat it in a moment.", "behind")

    def _push(self, folder: str, branch: str, tip: str) -> None:
        """Up to GitHub. Two people pushing the same branch at once is not a failure when what was wanted is already there."""
        for wait in (0, 1, 3, None):
            said = self._git(folder, "push", "origin", branch, timeout=600, ok=False)
            if said.startswith("0"):
                return
            self._git(folder, "fetch", "-q", "--no-write-fetch-head", "origin", branch, timeout=600, ok=False)
            if self._git(folder, "merge-base", "--is-ancestor", tip, f"refs/remotes/origin/{branch}", ok=False).startswith("0"):
                return
            if wait is None:
                raise WorkshopError(f"The commits are on the PC but not on GitHub: {said[-400:]}", "push")
            time.sleep(wait)

    def _bring_built(self, row: dict[str, Any], folder: str, part: str) -> None:
        """A built folder that is not in git, swapped in one step."""
        target = Path(folder) / part
        if target.is_symlink() or (target.exists() and os.name == "nt" and os.lstat(target).st_file_attributes & 0x400):
            raise WorkshopError(f"{part} is a link on the PC: it is not touched", "invalid")
        fresh, old = target.with_name(target.name + ".new"), target.with_name(target.name + ".old")
        for leftover in (fresh, old):
            shutil.rmtree(leftover, ignore_errors=True)
        fresh.mkdir(parents=True)
        self._unpack(row, part, fresh)
        if target.exists():
            target.rename(old)
        fresh.rename(target)
        shutil.rmtree(old, ignore_errors=True)

    def _unpack(self, row: dict[str, Any], part: str, into: Path) -> None:
        script = f'{self._prelude(row)}\ncd {shlex.quote(part)} && tar -cf - .'
        p = self._run([self.ssh, *SSH_OPTIONS, self.spark(row["spark"])["ssh"], "bash -c " + shlex.quote(script)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      **({"creationflags": NO_WINDOW} if NO_WINDOW else {}))
        if p.returncode:
            raise WorkshopError(f"{part} is not built in {row['copy']}", "not_found")
        with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tar:
            tar.extractall(into, filter="data")

    def drop(self, copy: str, *, force: bool = False) -> dict[str, Any]:
        """Delete a copy from its Spark. One with commits or changes that never reached the PC is only deleted with ``force``."""
        row = self.copy(copy)
        res = self.ask(row["spark"], "drop", copy=row["copy"], force=force)
        if res.get("ok"):
            self.forget(row["copy"])
        return res

    # ------------------------------------------------------------------ pictures
    def shoot(self, spark: Any, url: str, dest: str, *, copy: Optional[dict[str, Any]] = None, phone: bool = False, light: bool = False, size: str = "", steps: str = "",
              wait_s: float = 1.0, whole: bool = False) -> dict[str, Any]:
        """A picture of a page that runs on the Spark, taken there with its test browser and brought here."""
        order = {"url": url, "phone": phone, "light": light, "size": size, "steps": steps, "wait_s": wait_s, "whole": whole}
        code = (HERE / "workshop_shot.py").read_text(encoding="utf-8")
        script = f"T=$(mktemp -d); cat > $T/shot.py <<'__SHOT__'\n{code}\n__SHOT__\ncat > $T/order.json <<'__SHOT__'\n{json.dumps(order, ensure_ascii=False)}\n__SHOT__\n" \
                 f"\"$W/tools/qa/bin/python\" $T/shot.py $T/order.json $T/shot.png && echo \"@@png $(base64 -w0 $T/shot.png)\"; find $T -delete"
        res = self.run(spark, "export W=${TALLER_ROOT:-$HOME/work}\n" + script, copy=copy, timeout=180)
        at = res.out.rfind("@@png ")
        if at < 0:
            raise WorkshopError(res.out.strip()[-500:] or "the picture was not taken", "remote")
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(base64.b64decode(res.out[at + 6:].split()[0]))
        told = next((json.loads(ln[7:]) for ln in res.out.splitlines() if ln.startswith("@@page ")), {})
        return {"file": str(dest), **told}


__all__ = ["AUTHOR", "Done", "Shell", "WorkshopError", "one_at_a_time", "slug"]
