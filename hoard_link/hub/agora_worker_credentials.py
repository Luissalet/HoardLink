"""Credentials and environment for a console worker's Ágora session."""

from __future__ import annotations

from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import secrets
import sqlite3


TOKEN_ENV = "HOARD_AGORA_WORKER_TOKEN"
WORKER_ID_ENV = "HOARD_AGORA_WORKER_ID"
MISSING_TOKEN = f"A worker requires {TOKEN_ENV}. / El trabajador necesita {TOKEN_ENV}."
PREFIX = "agw."
_TOKEN = re.compile(r"agw\.([a-zA-Z0-9][a-zA-Z0-9_.-]{0,95})\.[A-Za-z0-9_-]{43}\Z")
_ENV = frozenset({
    "APPDATA", "COMSPEC", "HOME", "HOMEDRIVE", "HOMEPATH", "LANG", "LANGUAGE", "LC_ALL", "LC_COLLATE",
    "LC_CTYPE", "LC_MESSAGES", "LC_MONETARY", "LC_NUMERIC", "LC_TIME", "LOCALAPPDATA", "LOGNAME",
    "NUMBER_OF_PROCESSORS", "OS", "PATH", "PATHEXT", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TERM", "TMP", "TMPDIR", "USER", "USERNAME", "USERPROFILE",
    "WINDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
})
_PROVIDER_ENV = {
    "codex": frozenset({"CODEX_HOME", "CODEX_API_KEY", "OPENAI_API_KEY"}),
    "claude": frozenset({"CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"}),
    "cursor": frozenset({"CURSOR_CONFIG_DIR", "CURSOR_API_KEY"}),
}
_OPERATOR_ONLY = frozenset({
    "space_create", "space_update", "watch/bind", "watch_bind", "agent_watch_bind",
    "orphan_sweep", "members_prune", "console/model_rank", "quota_floors_set", "usage/report", "usage_report",
})
_WORKER_TOOLS = frozenset({"console_worker", "console/worker"})
_OPERATOR_HUB_TOOLS = frozenset({
    "hub_lifecycle", "hub_watchdog",
    "hub_executors", "hub_executor_run", "hub_executor_status", "hub_executor_cancel",
    "hub_job_add", "hub_job_remove", "hub_job_run", "hub_job_update", "hub_rule_add", "hub_rule_install_defaults",
    "hub_rule_remove", "hub_rule_run", "hub_rule_update", "hub_skill_bench_start", "hub_skill_bench_undo",
})

SCHEMA = """
CREATE TABLE IF NOT EXISTS worker_credentials (
    worker_id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE);
CREATE TRIGGER IF NOT EXISTS worker_credential_revoke
AFTER UPDATE OF state, agent_id ON workers
WHEN NEW.state NOT IN ('running', 'paused') OR NEW.agent_id <> OLD.agent_id
BEGIN
    DELETE FROM worker_credentials WHERE worker_id=NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS worker_credential_delete
AFTER DELETE ON workers
BEGIN
    DELETE FROM worker_credentials WHERE worker_id=OLD.id;
END;
"""


class ScopeError(ValueError):
    pass


@dataclass(frozen=True)
class WorkerIdentity:
    worker_id: str
    agent_id: str
    space_id: str

    def check_claims(self, values: dict) -> None:
        identity = {"agent": self.agent_id, "actor": self.agent_id, "caller": self.agent_id, "space_id": self.space_id}
        if any(values.get(key) not in (None, "", expected) for key, expected in identity.items()):
            raise ScopeError("Use the worker's own identity and space. / Usa la identidad y el espacio del trabajador.")

    def bind(self, values: dict) -> dict:
        self.check_claims(values)
        return {key: value for key, value in {
            **values, "agent": self.agent_id, "actor": self.agent_id, "space_id": self.space_id,
        }.items() if key != "_person"}

    def bind_context(self, context):
        if not isinstance(context, dict):
            return context
        self.check_claims(context)
        if context.get("run_id") not in (None, "", self.worker_id):
            raise ScopeError("Use the worker's own benchmark. / Usa la prueba asignada a este trabajador.")
        return {**context, "space_id": self.space_id}

    def authorize(self, operation: str, values: dict, *, write: bool = True) -> None:
        if (operation in _OPERATOR_ONLY or (write and operation == "console/quota_floors")
                or operation.startswith("spaces/") and operation != f"spaces/{self.space_id}"):
            raise ScopeError("This operation requires an operator. / Esta operación requiere un operador.")
        if operation in _WORKER_TOOLS:
            action = str(values.get("action") or "create").strip().lower()
            if action == "propose_files":
                return
            if action not in ("heartbeat", "finish", "stop", "cancel") or values.get("worker_id") != self.worker_id:
                raise ScopeError("Use this credential for your own worker. / Usa esta credencial con tu propio trabajador.")

    def tool_arguments(self, hub, name: str, values: dict) -> dict:
        self.check_claims(values)
        if name in _OPERATOR_HUB_TOOLS:
            raise ScopeError("This tool requires an operator. / Esta herramienta requiere un operador.")
        if name == "hub_call_app":
            app = hub.get(str(values.get("app") or ""))
            if app is not None and str(app.url).rstrip("/") == hub.config.url.rstrip("/"):
                raise ScopeError("Use the Hub agent tool directly. / Llama directamente a la herramienta del Hub.")
        if name.startswith("hub_agora_"):
            values = self.bind(values)
            self.authorize(name.removeprefix("hub_agora_"), values)
        if name.startswith(("hub_order_", "hub_skill_bench_")):
            values = {**values, "space_id": self.space_id}
            if name == "hub_order_call" and values.get("run_id"):
                receipts = hub.facet("order_receipts")
                if receipts is None:
                    raise ScopeError("Benchmark is unavailable. / La prueba no está disponible.")
                values = receipts.worker_benchmark_arguments(self, values)
        return values


current_worker: ContextVar[WorkerIdentity | None] = ContextVar("agora_worker", default=None)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def worker_token() -> str | None:
    token = os.environ.get(TOKEN_ENV)
    if (WORKER_ID_ENV in os.environ or token is not None) and not (token or "").strip():
        raise ValueError(MISSING_TOKEN)
    return token


def environment(hub, identity: WorkerIdentity, provider: str) -> tuple[dict[str, str], str]:
    token = f"{PREFIX}{identity.space_id}.{secrets.token_urlsafe(32)}"
    secret_values = tuple(filter(None, (getattr(hub, "token", ""), os.environ.get("FAUSTUS_OWNER_API_TOKEN"),
                                       os.environ.get("FAUSTUS_API_TOKEN"))))
    token_paths = tuple(str(path).replace("\\", "/").casefold() for path in
                        (getattr(hub.config, "token_file", ""), os.environ.get("HOARD_HUB_TOKEN_FILE")) if path)
    allowed = _ENV | _PROVIDER_ENV[provider]
    env = {key: value for key, value in os.environ.items()
           if key.upper() in allowed and not any(secret in value for secret in secret_values)
           and not any(path in value.replace("\\", "/").casefold() for path in token_paths)}
    env.update({TOKEN_ENV: token, WORKER_ID_ENV: identity.worker_id, "HOARD_HUB_URL": str(hub.config.url), "HOARD_HUB_AUTOSTART": "0",
                "HOARD_HUB_DATA_DIR": str(hub.config.data_dir), "AGORA_SPACE": identity.space_id,
                "AGORA_AGENT": identity.agent_id, "HOARD_AGENT_ID": identity.agent_id,
                "HOARD_AGENT_SESSION": identity.worker_id})
    return env, _digest(token)


def record(db: sqlite3.Connection, worker_id: str, digest: str) -> None:
    db.execute("INSERT INTO worker_credentials(worker_id,digest) VALUES(?,?) "
               "ON CONFLICT(worker_id) DO UPDATE SET digest=excluded.digest", (worker_id, digest))


def resolve(data_dir: str, token: str) -> WorkerIdentity | None:
    match = _TOKEN.fullmatch(token)
    if not match:
        return None
    space = match[1]
    name = "agora-console.db" if space == "ecosystem" else f"agora-console-{space}.db"
    path = Path(data_dir).resolve() / name
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            row = db.execute("SELECT w.id,w.agent_id FROM worker_credentials c JOIN workers w ON w.id=c.worker_id "
                             "WHERE c.digest=? AND w.state IN ('running','paused')", (_digest(token),)).fetchone()
    except sqlite3.Error:
        return None
    return WorkerIdentity(*row, space) if row and row[1] else None
