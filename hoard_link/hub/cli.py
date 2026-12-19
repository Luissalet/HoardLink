"""Terminal client for workers with no MCP connection."""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ..agent_journal import clean_identity
from ..bridge import agent_headers
from .agora_quota_floors import ACTOR_BOUND_TOOLS
from .agora_worker_credentials import worker_token
from .config import HubConfig
from .order_receipts import CONTEXT, request_context


def _read_setting(path):
    try:
        return path.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return ""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, *, hub_url=None, data_dir=None, token_file=None):
        scoped_token = worker_token()
        if scoped_token is not None:
            hub_url = hub_url or os.environ.get("HOARD_HUB_URL")
            if not hub_url:
                raise ValueError("A worker requires HOARD_HUB_URL / El trabajador requiere HOARD_HUB_URL")
        if hub_url is None:
            selected_dir = data_dir if data_dir is not None else os.environ.get("HOARD_HUB_DATA_DIR")
            if selected_dir:
                folder = Path(selected_dir).expanduser()
                hub_url = _read_setting(folder / "url")
                if not hub_url:
                    raise ValueError(f"No Hub URL in {folder / 'url'} / No hay una URL del Hub en ese fichero")
                token_file = token_file or folder / "mcp-token"
            else:
                config = HubConfig.load()
                hub_url = os.environ.get("HOARD_HUB_URL") or _read_setting(Path(config.url_file)) or config.url
                token_file = token_file or os.environ.get("HOARD_HUB_TOKEN_FILE") or config.token_file
        parsed = urlsplit(hub_url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
                or parsed.query or parsed.fragment or any(char.isspace() for char in hub_url)):
            raise ValueError("Use an HTTP(S) Hub URL without credentials, query or fragment / Usa una URL HTTP(S) del Hub sin credenciales, consulta ni fragmento")
        self.url = hub_url.rstrip("/")
        self.token = scoped_token if scoped_token is not None else (_read_setting(Path(token_file)) if token_file else "")
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def request(self, path, body=None, *, timeout=90, fallback_agent=""):
        data = json.dumps(body, allow_nan=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json", "User-Agent": "hoard-hub-cli"}
        if data is not None:
            headers.update(agent_headers())
            if fallback_agent:
                headers.setdefault("X-Agent-Id", fallback_agent)
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        request = Request(self.url + path, data=data, headers=headers)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                try:
                    return exc.code, json.load(exc)
                except ValueError:
                    return exc.code, {"error": f"HTTP {exc.code}"}
        except (URLError, OSError):
            return None, {"ok": False, "error": "Hoard Hub did not answer / Hoard Hub no ha respondido"}
        except ValueError:
            return None, {"ok": False, "error": "Invalid Hub response / Respuesta del Hub no válida"}

    def tool(self, name, arguments, *, timeout=90):
        context = request_context()
        if context is not None:
            arguments = {CONTEXT: context, **arguments}
        actor = arguments.get("actor")
        identity = {"fallback_agent": clean_identity(actor)} if name in ACTOR_BOUND_TOOLS and isinstance(actor, str) else {}
        status, body = self.request("/api/agent/tools/" + quote(name, safe=""), arguments, timeout=timeout, **identity)
        if status == 404 and body == {"ok": False, "error": "not found"}:
            # Older Hubs only have the shared endpoint. Never retry after loss of observation.
            status, body = self.request("/api/agent/call", {"tool": name, "arguments": arguments}, timeout=timeout, **identity)
        return status, body


def _timeout(value):
    seconds = float(value)
    if not math.isfinite(seconds) or not 1 <= seconds <= 900:
        raise argparse.ArgumentTypeError("use 1–900 seconds")
    return seconds


def _parser():
    parser = argparse.ArgumentParser(prog="hub.cmd", description="Hoard Hub commands for agents / Órdenes para agentes")
    parser.add_argument("--json", action="store_true", help="Machine-readable output")

    def connection_options(target, *, default):
        source = target.add_mutually_exclusive_group()
        source.add_argument("--hub-url", default=default, help="Hub URL / URL del Hub")
        source.add_argument("--data-dir", type=Path, default=default, help="Hub data directory / Carpeta de datos del Hub")
        target.add_argument("--token-file", type=Path, default=default, help="Hub bearer file / Fichero de acceso al Hub")

    connection_options(parser, default=None)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help_text):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        connection_options(sub, default=argparse.SUPPRESS)
        return sub

    for name, help_text in [
        ("start", "Start an app"), ("stop", "Stop an app"), ("state", "Read app state"),
        ("tools", "List an app's tools")
    ]:
        command(name, help_text).add_argument("app")
    call = command("call", "Call an app tool")
    call.add_argument("app")
    call.add_argument("tool")
    call.add_argument("--args-file", type=Path, help="UTF-8 JSON object")
    call.add_argument("--timeout", type=_timeout, default=120, help="App call budget in seconds (default 120)")
    call.add_argument("--reason", help="Reason for an app write")
    hub = command("tool", "Call a Hub tool by its MCP name")
    hub.add_argument("tool")
    hub.add_argument("--args-file", type=Path, help="UTF-8 JSON object")
    hub.add_argument("--timeout", type=_timeout, default=90, help="Observation timeout in seconds (default 90)")
    knowledge = command("knowledge-scan", "Report local knowledge stores in registered source repos")
    knowledge.add_argument("--app", help="Registered app ID (default: all apps)")
    command("stations", "List production stations")
    chain = command("chain", "Find a production chain")
    chain.add_argument("from_type")
    chain.add_argument("to_type")
    programs = command("programs", "List local programs")
    programs.add_argument("--refresh", action="store_true")
    return parser


def _run(client, args, arguments):
    command = args.command
    if command == "tool":
        return client.tool(args.tool, arguments, timeout=args.timeout)
    if command == "knowledge-scan":
        from .knowledge import TIMEOUT_S, TOOL_NAME

        return client.tool(TOOL_NAME, {"app": args.app} if args.app is not None else {}, timeout=TIMEOUT_S)
    if command in ("stations", "chain"):
        filters = {"from_type": args.from_type, "to_type": args.to_type} if command == "chain" else {}
        return client.tool("hub_station_catalog", filters)
    if command == "programs":
        return client.tool("hub_programs", {"refresh": args.refresh})
    if command in ("start", "stop"):
        return client.tool(f"hub_{command}_app", {"app": args.app})
    app_path = "/api/apps/" + quote(args.app.strip().lower(), safe="")
    if command == "call":
        context = arguments.get(CONTEXT, request_context())
        return client.request(app_path + "/call", {
            "tool": args.tool, "arguments": {key: value for key, value in arguments.items() if key != CONTEXT},
            **({CONTEXT: context} if context is not None else {}), "timeout_s": args.timeout,
            "reason": args.reason,
        }, timeout=args.timeout + 15)
    status, body = client.request(app_path + ("/status" if command == "state" else "/tools"))
    if command == "state" and status == 404 and body == {"ok": False, "error": "not found"}:
        return client.request(app_path)
    return status, body


def _human(command, body):
    if not isinstance(body, dict):
        return json.dumps(body, ensure_ascii=False, indent=2)
    if command == "state" and "state" in body:
        return f"{body['name']} ({body['id']}): {body['state']}"
    if command == "knowledge-scan":
        from .knowledge import format_report

        return format_report(body)
    if command == "tools" and isinstance(body.get("tools"), list):
        lines = [f"{row['name']}  " + str(row.get("description") or "").partition("\n")[0]
                 for row in body["tools"]]
        return "\n".join(lines) or "No tools / Sin herramientas"
    if command == "stations":
        lines = [f"{row['app']}: {edge['accepts']} → {', '.join(edge['produces'])}"
                 for row in body.get("stations", []) for edge in row["handoffs"]]
        return "\n".join(lines) or "No stations / Sin puestos"
    if command == "chain":
        chains = body.get("chains", [])
        return "\n".join(
            " → ".join([body["from_type"], *(f"{step['app']}: {step['produces']}" for step in steps)])
            for steps in chains
        ) or "No chain / Sin cadena"
    if command == "programs":
        return "\n".join(
            f"{row['name']}  {row['version'] or '—'}  {row['path'] or 'Not found / Sin detectar'}\n"
            f"  {row['headless']}"
            for row in body.get("programs", [])
        )
    return json.dumps(body, ensure_ascii=False, indent=2)


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    if args.hub_url is not None and args.data_dir is not None:
        parser.error("--hub-url and --data-dir are mutually exclusive / Elige --hub-url o --data-dir")
    status = None
    try:
        file = getattr(args, "args_file", None)
        arguments = json.loads(file.read_text(encoding="utf-8-sig")) if file else {}
        if not isinstance(arguments, dict):
            raise ValueError("Arguments must be a JSON object / Los argumentos deben ser un objeto JSON")
        client = Client(hub_url=args.hub_url, data_dir=args.data_dir, token_file=args.token_file)
        print(f"Hub: {client.url}", file=sys.stderr, flush=True)
        status, body = _run(client, args, arguments)
    except (OSError, ValueError) as exc:
        body = {"ok": False, "error": str(exc)}

    result = body.get("result", body) if isinstance(body, dict) else body
    success = status is not None and status < 400 and not any(
        isinstance(value, dict) and value.get("ok") is False for value in (body, result)
    )
    if isinstance(body, dict) and status is not None and status >= 400:
        body.setdefault("status", status)
    if args.json:
        print(json.dumps(body, ensure_ascii=False))
    elif success:
        print(_human(args.command, result if args.command != "call" else body))
    else:
        print(json.dumps(body, ensure_ascii=False, indent=2), file=sys.stderr)
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
