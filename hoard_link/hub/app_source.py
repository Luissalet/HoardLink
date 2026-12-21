"""App source: the version of an app that is installed here, and a branch for a change somebody made elsewhere.

A Faustus on a Spark can test an app on its own machine, but the app's repository is on this PC:

* ``GET /api/app-source/<app>`` answers a ``.tar.gz`` of the last commit, with the commit in ``X-App-Commit``. Work
  that is not committed does not travel.
* ``POST /api/app-source/<app>/branch`` turns a patch into a branch with one commit. It goes through a separate index,
  so the files on disk, what is staged and the current branch stay as they are.
* ``POST /api/app-source/<app>/branch/remove`` takes that branch away again, if it still is where it was left.

Only the Hub operator (its page or its bearer token) may use it.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from typing import Any, Optional

from .._process import run_hidden
from .facets import Facet, Reply, Request
from .repos import git_env

BRANCH_RE = re.compile(r"^[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9._-]{0,80}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{7,64}$")
MAX_BODY = 16 * 1024 * 1024  # a patch brings along the compiled page of an app that keeps it in its repository
ROUTE_RE = re.compile(r"^/api/app-source/([\w-]+)(/branch(?:/remove)?)?$")


class GitError(RuntimeError):
    pass


def _git(repo: str, *args: str, data: Optional[bytes] = None, env: Optional[dict[str, str]] = None, check: bool = True) -> bytes:
    done = run_hidden(["git", "-C", repo, "-c", "core.autocrlf=false", *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      timeout=120, env={**git_env(), **(env or {})})
    if check and done.returncode:
        raise GitError((done.stderr or done.stdout or b"").decode("utf-8", "replace").strip()[:600] or f"git {args[0]} failed")
    return done.stdout if done.returncode == 0 else b""


def _text(repo: str, *args: str, **kwargs: Any) -> str:
    return _git(repo, *args, **kwargs).decode("utf-8", "replace").strip()


class AppSourceFacet(Facet):
    id = "app_source"

    def _repo(self, app_id: str) -> str:
        app = self.hub.get(app_id)
        if app is None or not app.folder:
            raise LookupError(f"There is no app {app_id}")
        if not _text(app.folder, "rev-parse", "--is-inside-work-tree", check=False):
            raise LookupError(f"{app_id} is not a git repository here")
        return app.folder

    def archive(self, app_id: str) -> tuple[bytes, str]:
        repo = self._repo(app_id)
        commit = _text(repo, "rev-parse", "HEAD")
        return _git(repo, "archive", "--format=tar.gz", commit), commit

    def branch(self, app_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """One commit with ``patch`` on a new branch. Tried on the current commit first, then on ``base``."""
        name, base = str(body.get("branch") or ""), str(body.get("base") or "")
        patch, message = str(body.get("patch") or ""), str(body.get("message") or "").strip()
        if not BRANCH_RE.match(name):
            return {"ok": False, "status": 400, "error": "branch is a name such as test-users/kafka-add-date"}
        if not patch.strip() or not message:
            return {"ok": False, "status": 400, "error": "patch and message are required"}
        if base and not COMMIT_RE.match(base):
            return {"ok": False, "status": 400, "error": "base is a commit id"}
        repo = self._repo(app_id)
        if _text(repo, "rev-parse", "--verify", "-q", f"refs/heads/{name}", check=False):
            return {"ok": False, "status": 409, "error": f"The branch {name} already exists"}
        head = _text(repo, "rev-parse", "HEAD")
        problem = ""
        for start in dict.fromkeys(filter(None, (head, _text(repo, "rev-parse", "--verify", "-q", f"{base}^{{commit}}", check=False) if base else ""))):
            with tempfile.TemporaryDirectory(prefix="hub-branch-") as folder:
                env = {"GIT_INDEX_FILE": os.path.join(folder, "index")}
                _git(repo, "read-tree", start, env=env)
                try:
                    _git(repo, "apply", "--cached", "--whitespace=nowarn", "-", data=patch.encode("utf-8"), env=env)
                except GitError as exc:
                    problem = str(exc)
                    continue
                tree = _text(repo, "write-tree", env=env)
            if tree == _text(repo, "rev-parse", f"{start}^{{tree}}"):
                return {"ok": False, "status": 409, "error": "The app already has that change"}
            who = _text(repo, "log", "-1", "--format=%an%n%ae", start).splitlines()
            identity = {"GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1], "GIT_COMMITTER_NAME": who[0], "GIT_COMMITTER_EMAIL": who[1]}
            commit = _text(repo, "commit-tree", tree, "-p", start, "-F", "-", data=message.encode("utf-8"), env=identity)
            _git(repo, "update-ref", f"refs/heads/{name}", commit, "0" * 40)
            files = _text(repo, "diff", "--name-only", start, commit).splitlines()
            return {"ok": True, "app": app_id, "branch": name, "commit": commit, "on": start, "current": start == head, "files": files,
                    "undo": {"tool": "hub_app_branch_remove", "arguments": {"app": app_id, "branch": name, "commit": commit}}}
        return {"ok": False, "status": 409, "error": f"The change no longer fits this version of the app: {problem}"[:700]}

    def remove(self, app_id: str, body: dict[str, Any]) -> dict[str, Any]:
        name, commit = str(body.get("branch") or ""), str(body.get("commit") or "")
        if not BRANCH_RE.match(name) or not COMMIT_RE.match(commit):
            return {"ok": False, "status": 400, "error": "branch and the commit it was left at are required"}
        repo = self._repo(app_id)
        now = _text(repo, "rev-parse", "--verify", "-q", f"refs/heads/{name}", check=False)
        if not now:
            return {"ok": True, "app": app_id, "branch": name, "already": True}
        if now != commit:
            return {"ok": False, "status": 409, "error": f"{name} has moved since: somebody has worked on it"}
        if name in _text(repo, "worktree", "list", "--porcelain"):
            return {"ok": False, "status": 409, "error": f"{name} is open in a work folder"}
        _git(repo, "update-ref", "-d", f"refs/heads/{name}", commit)
        return {"ok": True, "app": app_id, "branch": name, "removed": True}

    # ------------------------------------------------------------------ http
    def _answer(self, req: Request, action: Any) -> Any:
        if not (req.caller() in ("hub", "ui") or req.agent()):
            return {"ok": False, "status": 403, "error": "only the Hub operator may read or branch an app's source"}
        return self._guard(action)

    @staticmethod
    def _guard(action: Any) -> Any:
        try:
            return action()
        except LookupError as exc:
            return {"ok": False, "status": 404, "error": str(exc)}
        except (GitError, OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "status": 500, "error": str(exc)[:600]}

    def get(self, req: Request) -> Any:
        found = ROUTE_RE.match(req.path)
        if not found or found[2]:
            return None

        def send() -> Any:
            body, commit = self.archive(found[1])
            return Reply(body=body, content_type="application/gzip", headers={"X-App-Commit": commit})
        return self._answer(req, send)

    def post(self, req: Request) -> Any:
        found = ROUTE_RE.match(req.path)
        if not found or not found[2]:
            return None
        return self._answer(req, lambda: (self.branch if found[2] == "/branch" else self.remove)(found[1], req.body or {}))

    # ------------------------------------------------------------------ tools
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        return [
            {"name": "hub_app_branch", "description": "Put a patch on a new branch of an app's repository on this PC, as one commit. The files on disk and the "
                                                       "current branch do not change. Returns the branch, the commit and undo.",
             "inputSchema": {"type": "object", "additionalProperties": False, "required": ["app", "branch", "patch", "message"],
                             "properties": {"app": text, "branch": {**text, "description": "area/name, e.g. test-users/kafka-add-date"},
                                            "patch": {**text, "description": "A git diff"}, "message": text,
                                            "base": {**text, "description": "Commit the patch was made on, used when it does not fit the current one"}}}},
            {"name": "hub_app_branch_remove", "description": "Remove a branch made with hub_app_branch, if nobody has added anything to it.",
             "inputSchema": {"type": "object", "additionalProperties": False, "required": ["app", "branch", "commit"],
                             "properties": {"app": text, "branch": text, "commit": text}}},
        ]

    def handlers(self) -> dict[str, Any]:
        return {"hub_app_branch": lambda a: self._guard(lambda: self.branch(str(a.get("app") or ""), a)),
                "hub_app_branch_remove": lambda a: self._guard(lambda: self.remove(str(a.get("app") or ""), a))}
