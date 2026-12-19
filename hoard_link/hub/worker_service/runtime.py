"""Local service policy and persistent request receipts."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import stat
from threading import RLock

from .protocol import ProtocolError, encode

MAX_INPUT = 131072
JOB_FILE_ATTRIBUTES = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def checked_path(value, *, directory=None):
    path = Path(value)
    if not path.is_absolute():
        raise ProtocolError("non_absolute_path")
    for part in (*reversed(path.parents), path):
        state = part.lstat()
        if stat.S_ISLNK(state.st_mode) or getattr(state, "st_file_attributes", 0) & JOB_FILE_ATTRIBUTES:
            raise ProtocolError("reparse_point")
    resolved = path.resolve(strict=True)
    if resolved != path or directory is not None and path.is_dir() != directory:
        raise ProtocolError("invalid_path")
    return path


def read_input(path):
    file = checked_path(path, directory=False)
    with file.open("rb") as stream:
        data = stream.read(MAX_INPUT + 1)
    if len(data) > MAX_INPUT:
        raise ProtocolError("input_too_large")
    try:
        row = json.loads(data)
    except (UnicodeError, ValueError) as exc:
        raise ProtocolError("invalid_input") from exc
    if not isinstance(row, dict) or set(row) != {"arguments"}:
        raise ProtocolError("invalid_input")
    arguments = row["arguments"]
    if (not isinstance(arguments, list) or len(arguments) > 64
            or not all(isinstance(arg, str) and 0 < len(arg) <= 30000 and "\0" not in arg for arg in arguments)):
        raise ProtocolError("invalid_arguments")
    return arguments


def load_policy(path):
    with checked_path(path, directory=False).open(encoding="utf-8") as stream:
        policy = json.load(stream)
    if not isinstance(policy, dict):
        raise ProtocolError("invalid_policy")
    return policy


class WorkerService:
    """Only an authenticated, admitted operation reaches process creation."""

    def __init__(self, policy, launcher, *, identity=None, delegation=None, probes=None):
        self.policy = policy
        self.delegation = delegation
        self.probes = probes or {}
        self.launcher = launcher
        self.identity = dict(identity or {})
        self.control = checked_path(policy["control"], directory=True)
        self.inbox = checked_path(policy["inbox"], directory=True)
        self.lock = RLock()
        self.running = {}
        self.closed = False
        self.db = sqlite3.connect(self.control / "receipts.sqlite3", check_same_thread=False)
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, fingerprint TEXT, response TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS runs (job TEXT, input TEXT, pid INTEGER, code INTEGER, "
                            "PRIMARY KEY(job,input))")
            # Runtime jobs are closed on service exit. Pending operations cannot be replayed as new starts.
            self.db.execute("UPDATE runs SET code = 125 WHERE code IS NULL")

    def dispatch(self, request):
        with self.lock:
            if self.closed:
                raise ProtocolError("service_stopping")
            action, arguments = request["operation"], request["arguments"]
            if action == "ping":
                return {"ready": True, **self.identity}
            if action == "status":
                return self._status(arguments)
            if action in ("provision_grant", "grant_binding"):
                store = self.delegation
                if store is None or store.installation != arguments["installation"]:
                    raise ProtocolError("pilot_grant_channel_disabled")
                return store.provision(arguments) if action == "provision_grant" else store.binding()
            if action in ("console_canary", "acl_canary", "provider_canary"):
                probe = self.probes.get(action)
                if (probe is None or self.delegation is None or self.delegation.installation != arguments["installation"]
                        or self.delegation.binding().get("stored") is not True):
                    raise ProtocolError("pilot_native_canary_disabled")
                return probe()
            fingerprint = sha256(encode([action, arguments])).hexdigest()
            previous = self.db.execute("SELECT fingerprint,response FROM requests WHERE id=?", (request["id"],)).fetchone()
            if previous:
                if previous[0] != fingerprint:
                    raise ProtocolError("request_id_conflict")
                if previous[1] is not None:
                    result = json.loads(previous[1])
                    if "error" in result:
                        raise ProtocolError(result["error"])
                    return result
                if action != "stop":
                    raise ProtocolError("interrupted_request")
                # Stop rechecks the exact run. It only terminates it if it is still active.
            else:
                with self.db:
                    self.db.execute("INSERT INTO requests VALUES (?,?,NULL)", (request["id"], fingerprint))
            try:
                result = self._start(arguments) if action == "start" else self._stop(arguments)
            except ProtocolError as exc:
                with self.db:
                    self.db.execute("UPDATE requests SET response=? WHERE id=?",
                                    (json.dumps({"error": str(exc)}), request["id"]))
                raise
            with self.db:
                self.db.execute("UPDATE requests SET response=? WHERE id=?", (json.dumps(result), request["id"]))
            return result

    def _key(self, arguments):
        return arguments["job_id"], arguments["input_id"]

    def _start(self, arguments):
        if self.policy.get("pilot_installation_id") is not None:
            raise ProtocolError("pilot_ordinary_admission_disabled")
        if self.delegation is not None and self.delegation.binding().get("stored") is not True:
            raise ProtocolError("pilot_admission_requires_sealed_delegation")
        key = self._key(arguments)
        if self.db.execute("SELECT 1 FROM runs WHERE job=? AND input=?", key).fetchone():
            raise ProtocolError("run_already_recorded")
        if any(old[0] == key[0] and self._poll(old) is None for old in list(self.running)):
            raise ProtocolError("job_already_running")
        entry = self.policy["worktrees"].get(arguments["worktree_id"])
        provider = self.policy["providers"].get(arguments["provider"])
        if (entry is None or provider is None or entry["job_id"] != key[0]
                or arguments["provider"] not in entry.get("providers", [])):
            raise ProtocolError("unregistered_job")
        cwd = checked_path(entry["path"], directory=True)
        output = checked_path(entry["output"], directory=True)
        argv = [str(checked_path(provider["executable"], directory=False)), *provider.get("prefix", [])]
        arguments_file = self.inbox / (key[1] + ".json")
        for value in read_input(arguments_file):
            if value == "{result}":
                argv.append(str(output / (key[1] + ".txt")))
            elif value == "{workspace}":
                argv.append(str(cwd))
            else:
                argv.append(value)
        environment = dict(provider.get("environment", {}))
        environment.update(entry.get("environment", {}))
        with self.db:
            self.db.execute("INSERT INTO runs VALUES (?,?,0,NULL)", key)
        try:
            with (output / (key[1] + ".jsonl")).open("xb") as log:
                process = self.launcher(argv, cwd=cwd, env=environment, log=log, job_sid=entry["job_sid"])
        except OSError as exc:
            with self.db:
                self.db.execute("UPDATE runs SET code=126 WHERE job=? AND input=?", key)
            raise ProtocolError("launch_failed") from exc
        self.running[key] = process
        with self.db:
            self.db.execute("UPDATE runs SET pid=? WHERE job=? AND input=?", (process.pid, *key))
        return {"pid": process.pid, "running": True}

    def _poll(self, key):
        process = self.running.get(key)
        if process is None:
            return self.db.execute("SELECT code FROM runs WHERE job=? AND input=?", key).fetchone()[0]
        code = process.poll()
        if code is not None:
            process.close()
            self.running.pop(key)
            with self.db:
                self.db.execute("UPDATE runs SET code=? WHERE job=? AND input=?", (code, *key))
        return code

    def _status(self, arguments):
        key = self._key(arguments)
        row = self.db.execute("SELECT pid FROM runs WHERE job=? AND input=?", key).fetchone()
        if row is None:
            raise ProtocolError("unknown_run")
        code = self._poll(key)
        return {"pid": row[0], "running": code is None, "code": code}

    def _stop(self, arguments):
        key = self._key(arguments)
        status = self._status(arguments)
        if status["running"]:
            self.running[key].terminate()
        return {"stop_requested": True}

    def close(self):
        with self.lock, closing(self.db):
            self.closed = True
            failure = None
            for process in self.running.values():
                try:
                    process.terminate()
                except OSError as exc:
                    failure = failure or exc
                finally:
                    process.close()
            self.running.clear()
            if failure is not None:
                raise failure
