#!/usr/bin/env python3
"""Hand the shared package to every app in one order, with a way back.

``sync_vendored.py`` copies files; a roll-out is that copy made safe to repeat over forty repositories:

    python scripts/rollout_vendored.py --dry-run            # what each app would get, and who is skipped and why
    python scripts/rollout_vendored.py                      # copy, check, one commit per app
    python scripts/rollout_vendored.py --verify             # also run each app before and after and compare its answers
    python scripts/rollout_vendored.py --restart --push     # also restart the ones running and push each commit
    python scripts/rollout_vendored.py --list               # earlier roll-outs
    python scripts/rollout_vendored.py --undo [ID]          # take the last one (or ID) back, one revert per app

For each app: its copy must have no uncommitted change (somebody is working on it: the app is skipped, never
overwritten), the new copy is imported with the app's own interpreter, and only the copied paths are committed. An app
that does not import the new copy, or that does not come back healthy after ``--restart``, gets its previous copy back
at once and the roll-out goes on with the next one. Everything done is written to ``<data>/rollouts/<id>.json``, which
is what ``--undo`` reads.

``--verify`` starts each app on a free port with empty data of its own (its manifest's ``x-family.isolated_instance``),
with the old copy and with the new one, and asks its page, routes and read-only tools both times. An app that no longer
starts, or that answers an error where it answered well, gets its previous copy back. ``--roots`` takes folders that
contain apps, or apps themselves.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

REPO = Path(__file__).resolve().parents[1]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sync = _load("sync_vendored")


def run(args: list[str], cwd: Path, timeout: float = 180.0) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)


def git(repo: Path, *args: str) -> str:
    res = run(["git", *args], repo)
    if res.returncode:
        raise RuntimeError((res.stderr or res.stdout).strip()[:400] or f"git {args[0]} failed")
    return res.stdout.strip()


def app_id(folder: Path) -> str:
    try:
        return str(json.loads((folder / "faustus-plugin.json").read_text(encoding="utf-8-sig")).get("id") or folder.name)
    except (OSError, ValueError):
        return folder.name


def targets(folder: Path) -> list[str]:
    """The vendored paths of an app, relative to it."""
    out = [t.relative_to(folder).as_posix() for t in sync.find_vendored(folder)]
    if (folder / "server" / "hoard-link.js").is_file() and not sync.drift.is_directory_link(folder / "server"):
        out += ["server/hoard-link.js", "server/hoard-commons"]
    return out


def pending(folder: Path) -> int:
    """How many files of the copies differ from the source."""
    total = sum(len(part) for t in sync.find_vendored(folder) for part in sync.drift.plan_tree(sync.SRC_PY, t))
    if sync.drift.vendored_js_stale(folder, sync.SRC_JS):
        total += 1
    commons = sync.drift.vendored_js_commons_plan(folder, sync.SRC_JS_COMMONS)
    return total + sum(len(part) for part in commons or ())


def apps(roots: list[str], wanted: Optional[list[str]] = None) -> list[tuple[str, Path]]:
    names = {w.lower() for w in wanted or []}
    found = []
    for root in roots:
        alone = (Path(root) / "faustus-plugin.json").is_file()
        for folder in [Path(root)] if alone else sorted(Path(root).iterdir()):
            if (not folder.is_dir() or folder.name.startswith(("_", ".")) or sync.drift.is_directory_link(folder)
                    or folder.resolve() == REPO.resolve() or not (folder / ".git").exists()):
                continue
            ident = app_id(folder)
            short = folder.name.lower().replace("'s hoard", "").replace(" hoard", "").strip()
            if names and not names & {ident.lower(), folder.name.lower(), short}:
                continue
            if targets(folder):
                found.append((ident, folder))
    return found


def blocked(folder: Path, paths: list[str]) -> Optional[str]:
    """Why this app must be left for later, or None."""
    git_dir = Path(git(folder, "rev-parse", "--absolute-git-dir"))
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        if (git_dir / name).exists():
            return "a merge or rebase is under way"
    if run(["git", "symbolic-ref", "-q", "HEAD"], folder).returncode:
        return "it is not on a branch"
    dirty = git(folder, "status", "--porcelain", "--", *paths)
    return f"its copy has uncommitted changes ({len(dirty.splitlines())} file(s))" if dirty else None


def interpreter(folder: Path) -> Optional[str]:
    for venv in (".venv", "venv"):
        for rel in (("Scripts", "python.exe"), ("bin", "python")):
            exe = folder.joinpath(venv, *rel)
            if exe.is_file():
                return str(exe)
    return None


def imports(folder: Path) -> Optional[str]:
    """None when the app's own Python imports every new copy; else why not."""
    exe = interpreter(folder)
    for target in sync.find_vendored(folder):
        package = ".".join(target.relative_to(folder).parts)
        code = (f"import importlib, pathlib, py_compile\n"
                f"for f in pathlib.Path({str(target)!r}).rglob('*.py'): compile(f.read_bytes(), str(f), 'exec')\n")
        if exe and all(part.isidentifier() for part in target.relative_to(folder).parts):
            code += f"importlib.import_module({package!r})\n"
        res = run([exe or sys.executable, "-B", "-c", code], folder)
        if res.returncode:
            return (res.stderr.strip().splitlines() or ["import failed"])[-1][:300]
    return None


def observe(folder: Path) -> tuple[Optional[dict[str, Any]], str]:
    """What the app answers when it runs on its own with empty data: ``(answers, "")``, or ``(None, why)``."""
    check = _load("check_app_host")
    app = check.registry.read_manifest(folder / "faustus-plugin.json")
    if app is None or not app.launchable:
        return None, "it cannot be started here" + (f": {app.launch_reason}" if app is not None else "")
    place = Path(tempfile.mkdtemp(prefix="rollout-"))
    try:
        return check.alone(app, place / "run", check.free_port())["answers"], ""
    except Exception as exc:  # noqa: BLE001 - told, never raised: a check must not stop the roll-out
        return None, re.sub(r"\s+", " ", str(exc))[-300:]
    finally:
        shutil.rmtree(place, ignore_errors=True)


def worse(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What answered well before and does not now. New answers and different contents are not a fault."""
    def status(answers: dict[str, Any], key: str) -> int:
        value = answers.get(key)
        return (value[0] or 599) if isinstance(value, list) and value and not isinstance(value[0], str) else 200
    gone = [f"tool {name} is gone" for name in sorted(set(before.get("tools") or []) - set(after.get("tools") or []))]
    return gone + [f"{key} answered {status(before, key)} and now {status(after, key) if key in after else 'nothing'}"
                   for key in before if key != "tools" and status(before, key) < 400
                   and (key not in after or status(after, key) >= 400)]


def restore(folder: Path, paths: list[str]) -> None:
    """The copy as it was committed: only the vendored paths, which had nothing uncommitted."""
    git(folder, "reset", "-q", "--", *paths)
    tracked = [p for p in paths if git(folder, "ls-files", "--", p)]
    if tracked:
        git(folder, "checkout", "-q", "--", *tracked)
    git(folder, "clean", "-qfd", "--", *paths)


class HubApps:
    """The running Hub, to restart what was running."""

    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def _call(self, path: str, body: Any = None, timeout: float = 90.0) -> Any:
        token = REPO / "data" / "mcp-token"
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if token.is_file():
            headers["Authorization"] = "Bearer " + token.read_text(encoding="utf-8").strip()
        req = urllib.request.Request(self.url + path, headers=headers,
                                     data=None if body is None else json.dumps(body).encode("utf-8"))
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as resp:
            return json.load(resp)

    def state(self, ident: str) -> str:
        try:
            res = self._call(f"/api/apps/{ident}/status")
            return str((res.get("app") or res).get("state") or "")
        except Exception:  # noqa: BLE001
            return ""

    def restart(self, ident: str, wait_s: float = 60.0) -> bool:
        try:
            self._call(f"/api/apps/{ident}/restart", {})
        except Exception:  # noqa: BLE001 - judged below by its state
            pass
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if self.state(ident) == "running":
                return True
            time.sleep(1.0)
        return False


def receipts(data: Path) -> list[Path]:
    return sorted((data / "rollouts").glob("*.json"), key=lambda path: path.stem)


def save(data: Path, receipt: dict[str, Any]) -> None:
    folder = data / "rollouts"
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / (receipt["id"] + ".part")
    part.write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(part, folder / (receipt["id"] + ".json"))


def roll_out(roots: list[str], data: Path, wanted: Optional[list[str]] = None, *, dry: bool = False, push: bool = False,
             hub: Optional[HubApps] = None, check: Callable[[Path], Optional[str]] = imports,
             look: Optional[Callable[[Path], tuple[Optional[dict[str, Any]], str]]] = None,
             say: Callable[[str], None] = print) -> dict[str, Any]:
    source = git(REPO, "rev-parse", "--short", "HEAD") if (REPO / ".git").exists() else ""
    ident = stamp = time.strftime("%Y%m%d-%H%M%S")
    turn = 1
    while (data / "rollouts" / f"{ident}.json").exists():     # two in one second: the first one's way back is kept
        turn += 1
        ident = f"{stamp}-{turn}"
    receipt: dict[str, Any] = {"id": ident, "source": source, "version": sync._version(), "apps": []}
    if unreadable := _load("py311").check([sync.SRC_PY]):       # every app asks for 3.11: one such file stops them all
        raise RuntimeError("Python 3.11 cannot read: " + "; ".join(unreadable[:5]))
    if not dry:
        # The Node commons generated from Python sources must be current before they are handed out.
        sync.regenerate_js(None, False)
    found = apps(roots, wanted)
    seen: dict[str, Any] = {}
    if look is not None and not dry:
        ready = [(ident, folder) for ident, folder in found if pending(folder) and not blocked(folder, targets(folder))]
        with ThreadPoolExecutor(4) as pool:          # the old copies, side by side: nothing is written yet
            seen = dict(zip([ident for ident, _ in ready], pool.map(lambda pair: look(pair[1]), ready)))
    for ident, folder in found:
        row: dict[str, Any] = {"app": ident, "repo": str(folder), "files": pending(folder)}
        try:
            paths = targets(folder)
            if not row["files"]:
                row["state"] = "current"
            elif why := blocked(folder, paths):
                row.update(state="skipped", why=why)
            elif dry:
                row["state"] = "would update"
            else:
                row.update(_one(ident, folder, paths, source, push, hub, check, look, seen.get(ident)))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            row.update(state="failed", why=str(exc)[:300])
        receipt["apps"].append(row)
        if not dry:
            save(data, receipt)          # after each app: a roll-out cut half way can still be undone
        say(f"  {ident}: {row['state']}" + (f", {row['files']} file(s)" if row["files"] else "")
            + (f" - {row['why']}" if row.get("why") else "") + (f" [{row['verified']}]" if row.get("verified") else ""))
    return receipt


def _one(ident: str, folder: Path, paths: list[str], source: str, push: bool, hub: Optional[HubApps],
         check: Callable[[Path], Optional[str]], look: Optional[Callable[[Path], tuple[Optional[dict[str, Any]], str]]] = None,
         seen: Optional[tuple[Optional[dict[str, Any]], str]] = None) -> dict[str, Any]:
    before = git(folder, "rev-parse", "HEAD")
    for target in sync.find_vendored(folder):
        sync.copy_tree(sync.SRC_PY, target, False)
    js = folder / "server" / "hoard-link.js"
    if "server/hoard-link.js" in paths:
        js.write_bytes(sync.SRC_JS.read_bytes())
        sync._sync_js_commons(folder, False)
    if why := check(folder):
        restore(folder, paths)
        return {"state": "restored", "why": "the app cannot load the new copy: " + why}
    verified = ""
    if look is not None and seen is not None:
        before_answers, reason = seen
        if before_answers is None:
            verified = "not run: " + reason
        else:
            after_answers, reason = look(folder)
            faults = ["it does not start with the new copy: " + reason] if after_answers is None else worse(before_answers, after_answers)
            if faults:
                restore(folder, paths)
                return {"state": "restored", "why": "; ".join(faults[:4])}
            same = sum(before_answers[key] == after_answers.get(key) for key in before_answers)
            verified = f"{len(after_answers)} answers, {same} the same"
    present = [p for p in paths if (folder / p).exists()]
    git(folder, "add", "--", *present)
    if not git(folder, "diff", "--cached", "--name-only", "--", *present):
        return {"state": "current"}
    git(folder, "commit", "-q", "-m", f"Update the shared library to {sync._version()}" + (f" ({source})" if source else ""),
        "--", *present)
    out: dict[str, Any] = {"state": "updated", "before": before, "commit": git(folder, "rev-parse", "HEAD"), "paths": present,
                           **({"verified": verified} if verified else {})}
    if hub is not None and hub.state(ident) == "running":
        if not hub.restart(ident):
            git(folder, "revert", "--no-edit", out["commit"])
            hub.restart(ident)
            return {**out, "state": "reverted", "why": "it did not come back healthy with the new copy"}
        out["restarted"] = True
    if push:
        _push(folder, out)
    return out


def _push(folder: Path, out: dict[str, Any]) -> None:
    res = run(["git", "push", "-q", "origin", "HEAD"], folder)
    out["pushed"] = res.returncode == 0
    if res.returncode:
        out["why"] = "committed, but not pushed: " + (res.stderr.strip().splitlines() or ["refused"])[-1][:200]


def undo(data: Path, ident: Optional[str] = None, *, push: bool = False, hub: Optional[HubApps] = None,
         say: Callable[[str], None] = print) -> dict[str, Any]:
    """Revert the commits of a roll-out that are still in effect, one per app."""
    known = [json.loads(p.read_text(encoding="utf-8")) for p in receipts(data)]
    if ident:
        known = [r for r in known if r["id"] == ident]
    else:
        known = [r for r in known if any(a["state"] == "updated" for a in r["apps"])]
    if not known:
        raise RuntimeError("there is no roll-out to undo" + (f" with id {ident}" if ident else ""))
    receipt = known[-1]
    for row in receipt["apps"]:
        if row["state"] != "updated":
            continue
        folder = Path(row["repo"])
        try:
            if why := blocked(folder, row["paths"]):
                row["undo_error"] = why
            else:
                git(folder, "revert", "--no-edit", row["commit"])
                row.update(state="undone", undo_commit=git(folder, "rev-parse", "HEAD"))
                row.pop("undo_error", None)
                if push:
                    _push(folder, row)
                if hub is not None and hub.state(row["app"]) == "running":
                    hub.restart(row["app"])
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            run(["git", "revert", "--abort"], folder)
            row["undo_error"] = str(exc)[:300]
        save(data, receipt)
        say(f"  {row['app']}: {row['state']}" + (f" - {row['undo_error']}" if row.get("undo_error") else ""))
    return receipt


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--roots", nargs="*", default=[str(REPO.parent)])
    ap.add_argument("--apps", nargs="*", help="only these apps (manifest ids or folder names)")
    ap.add_argument("--data-dir", default=str(REPO / "data"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true", help="run each app before and after, and take the copy back where it answers worse")
    ap.add_argument("--push", action="store_true", help="push each commit")
    ap.add_argument("--restart", action="store_true", help="restart the apps that are running and revert the ones that do not come back")
    ap.add_argument("--hub", default="http://127.0.0.1:8810")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--undo", nargs="?", const="", default=None, metavar="ID")
    args = ap.parse_args(argv)
    data, hub = Path(args.data_dir), HubApps(args.hub) if args.restart else None
    if args.list:
        for path in receipts(data):
            r = json.loads(path.read_text(encoding="utf-8"))
            states: dict[str, int] = {}
            for row in r["apps"]:
                states[row["state"]] = states.get(row["state"], 0) + 1
            print(f"{r['id']}  {r['version']} {r['source']}  " + ", ".join(f"{n} {s}" for s, n in states.items()))
        return 0
    try:
        if args.undo is not None:
            receipt = undo(data, args.undo or None, push=args.push, hub=hub)
            return int(any(row.get("undo_error") for row in receipt["apps"]))
        receipt = roll_out(args.roots, data, args.apps, dry=args.dry_run, push=args.push, hub=hub,
                           look=observe if args.verify else None)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    done = sum(row["state"] == "updated" for row in receipt["apps"])
    print(f"{done} app(s) updated" + ("" if args.dry_run or not done else f"; undo with --undo {receipt['id']}"))
    return int(any(row["state"] in ("failed", "restored", "reverted") for row in receipt["apps"]))


if __name__ == "__main__":
    sys.exit(main())
