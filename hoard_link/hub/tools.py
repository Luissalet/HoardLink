"""The agent-facing tool catalogue: one source for ``/api/agent/tools``
and for the stdio MCP bridge, so the two never drift.

First line of every description ≤ 110 characters, with the words an
English *or* Spanish request would use — that is what a tool-retrieval
index sees. Read-only tools carry ``readOnlyHint``; the ones that start,
stop or close something do not.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from . import agent_call, app_catalogue, call_check, call_many, dojo, website_handoff
from .browser_lanes import LaneError

LANE_TOOL_OWNER = "mcp"            # lanes taken through the tools belong to this owner
LANE_TOOL_MAX_TTL_S = 600.0        # ...and are short: an agent renews them (hub_lane_renew) or they expire
from .core import Hub
from .isolation import passive_error
from .ops_watch import copies_off
from .repos import filter_rows

_PROFILE = {"type": "string", "description": "Profile name as listed by hub_profile_list."}
_APP_ID = {"type": "string", "description": "App id as listed by hub_list_apps (e.g. 'ledger', 'babel')."}
_REPO = {"type": "string", "description": "Repository folder name as listed by hub_repos (e.g. 'HoardLink'); a unique "
                                          "fragment such as 'phileas' also works."}


def _copilot_request(hub, arguments):
    import json
    from .copilot import proxy_for
    with proxy_for(hub).open("hub", arguments) as response:
        if response.status >= 400:
            return {"ok": False, "status": response.status, "error": json.load(response)}
        if "text/event-stream" in response.headers.get("Content-Type", ""):
            return {"status": response.status, "run_id": response.headers.get("X-Odysseus-Run-Id"),
                    "replayed": response.headers.get("X-Faustus-Idempotent-Replay") == "1", "detached": True}
        return {"status": response.status, "result": json.load(response)}


def catalogue() -> list[dict[str, Any]]:
    return [
        website_handoff.TOOL,
        dojo.TOOL,
        dojo.READ_TOOL,
        {
            "name": "hub_copilot_request",
            "description": "Use the shared Faustus copilot: conversations, context, imports and turns. Keywords: copilot, chat Hoard.",
            "inputSchema": {"type": "object", "properties": {
                "path": {"type": "string"}, "method": {"type": "string", "default": "GET"},
                "body": {"type": "object"}, "headers": {"type": "object"}}, "required": ["path"]},
        },
        {
            "name": "hub_faustus_status",
            "description": "Faustus status and whether it can start or stop here. Keywords: Faustus, estado.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_faustus_start",
            "description": "Start Faustus from the Hub. Keywords: iniciar Faustus, arrancar, encender.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "hub_faustus_stop",
            "description": "Stop Faustus, its tray instances and its local model helpers. Keywords: parar Faustus, apagar.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "hub_placement_status",
            "description": "Where Faustus, Hermes and Prometheus run now: this PC or a Spark (never both).\n"
                           "The current or default node is null when none is configured. Nodes lists selectable destinations. "
                           "Also the move in progress with its log, the tailnet links while they are on the Spark and what is "
                           "paused there, and whether each one is up there (remote: its user service and HTTP answer, checked every 30 s). "
                           "Keywords: dónde corre Faustus, Sparks, apagar el PC, ubicación, está en marcha en la Spark.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_placement_switch",
            "description": "Move Faustus, Hermes and Prometheus to the Spark (PC can be switched off) or back to this PC.\n"
                           "Stops them on one side, copies code and data, starts them on the other; takes minutes, follow it "
                           "with hub_placement_status. Set node to one of its nodes when moving from the PC to a Spark. "
                           "An explicit node is required when there is no default. To undo a completed move to a Spark, "
                           "call this tool with to=pc. "
                           "Keywords: ejecutar en las Sparks, volver al PC, mover Faustus.",
            "inputSchema": {"type": "object", "properties": {"to": {"type": "string", "enum": ["pc", "sparks"]},
                                                               "node": {"type": "string"}},
                            "required": ["to"], "additionalProperties": False},
        },
        {
            "name": "hub_list_apps",
            "description": "List the local apps and whether each runs. Keywords: apps, list, which are open, estado, qué hay abierto.\n"
                           "Returns id, name, purpose, url and state (running|starting|foreign|down), and why an app cannot start when it cannot; "
                           "an app hosted inside another whose module is switched off there is down with hosted_off, "
                           "hosted_in and module. full adds port, pid, memory and windows. hub_tool_find says which app does something.",
            "inputSchema": {"type": "object", "properties": {"full": {"type": "boolean"}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_app_status",
            "description": "Status of one app: health, process on its port, open windows, last log lines. Keywords: estado, log.",
            "inputSchema": {"type": "object", "properties": {"app": _APP_ID, "log_lines": {"type": "integer", "default": 40}},
                            "required": ["app"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_start_app",
            "description": "Start an app and wait; headless in isolated Hubs. "
                           "Keywords: start, launch, arrancar, iniciar, encender.",
            "inputSchema": {"type": "object", "properties": {"app": _APP_ID, "wait": {"type": "boolean", "default": True}},
                            "required": ["app"], "additionalProperties": False},
        },
        {
            "name": "hub_stop_app",
            "description": "Stop an app's server and close its windows. An agent's stop is temporary.\nThe app stays "
                           "remembered as running. Automatic starts wait 30 minutes by default and a Hub restart brings it back "
                           "(only the person's stop from the Hub page holds). Keywords: stop, kill, parar, cerrar, "
                           "detener, apagar.",
            "inputSchema": {"type": "object", "properties": {"app": _APP_ID}, "required": ["app"], "additionalProperties": False},
        },
        {
            "name": "hub_restart_app",
            "description": "Restart an app. Keywords: reiniciar, restart.\n"
                           "Stop and start the app, restore its active native modules, and list them in the result.",
            "inputSchema": {"type": "object", "properties": {"app": _APP_ID}, "required": ["app"], "additionalProperties": False},
        },
        {
            "name": "hub_open_app",
            "description": "Open an app, starting it if needed; isolated Hubs return its URL. "
                           "Keywords: abrir, ventana.",
            "inputSchema": {"type": "object", "properties": {"app": _APP_ID,
                                                            "mode": {"type": "string", "enum": ["window", "browser"], "default": "window"},
                                                            "autostart": {"type": "boolean", "default": True}},
                            "required": ["app"], "additionalProperties": False},
        },
        {
            "name": "hub_close_windows",
            "description": "Close the desktop windows of an app; its server keeps running. Keywords: close window, cerrar ventana.",
            "inputSchema": {"type": "object", "properties": {"app": _APP_ID}, "required": ["app"], "additionalProperties": False},
        },
        {
            "name": "hub_start_all",
            "description": "Start every launchable app that is not running. Keywords: start all, arrancar todo, encender todo.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "hub_stop_all",
            "description": "Stop apps, Faustus and managed backend servers; suspend recovery. Keywords: parar todo, cerrar todo.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "hub_backends",
            "description": "Which local model server serves each capability (llm, vision, tts…) and free VRAM. Keywords: modelos, GPU.",
            "inputSchema": {"type": "object", "properties": {"force": {"type": "boolean", "default": False}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_services",
            "description": "Local backend servers (ComfyUI, Ollama, configured) running or down / servidores locales.\n"
                           "Each one: state (running, starting, down, unavailable), who started it, whether it can "
                           "be started or stopped from here, plus free memory per GPU. Keywords: arrancar comfyui, "
                           "servidores, backend caido.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_gpu_memory",
            "description": "What each GPU holds and which server holds it / que hay cargado en cada GPU y quien.\n"
                           "Per GPU: free/total and the family servers on it (ComfyUI, llama.cpp, Ollama) with the "
                           "models they keep loaded; servers[].stoppable says whether hub_service_stop may stop it.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_comfy_profile_register",
            "description": "Register an image engine / Registra un motor de imagen.\n"
                           "Declare its dedicated port, template IDs and model files. Does not start it. Returns undo.",
            "inputSchema": {"type": "object", "properties": {
                "name": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_.-]{0,40}$"},
                "directory": {"type": "string"}, "python": {"type": "string"},
                "port": {"type": "integer", "minimum": 1024, "maximum": 65535},
                "templates": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "models": {"type": "array", "items": {"type": "string"},
                           "description": "Paths relative to the installation, or absolute paths for shared models."},
                "model_paths_config": {"type": "string", "description": "Existing file that maps extra model folders."},
                "disable_custom_nodes": {"type": "boolean", "default": False},
                "startup_vram_mb": {"type": "integer", "minimum": 1, "maximum": 100000, "default": 512}},
                "required": ["name", "directory", "python", "port", "templates", "models"],
                "additionalProperties": False},
        },
        {
            "name": "hub_comfy_profile_unregister",
            "description": "Remove a stopped engine profile / Retirar el perfil de un motor parado. Returns undo.",
            "inputSchema": {"type": "object", "properties": {
                "name": {"type": "string"}, "expected_registration": {"type": "string"}},
                "required": ["name"], "additionalProperties": False},
        },
        {
            "name": "hub_service_start",
            "description": "Start a local backend server without Faustus / arrancar ComfyUI, Ollama o un servidor.\n"
                           "id from hub_services: 'comfyui:<name>' (registered engine), 'comfyui@8188' (default install), "
                           "'ollama' or 'cmd:<id>' from ~/.hoard/backends.json. gpu: 'auto' (uncommitted VRAM) or an "
                           "index, ComfyUI only. lease_id attaches a granted reservation to this process until it stops. "
                           "wait_s waits until it answers (max 300).",
            "inputSchema": {"type": "object", "properties": {
                "id": {"type": "string"}, "gpu": {"type": ["string", "integer"], "default": "auto"},
                "lease_id": {"type": "string"},
                "wait_s": {"type": "number", "default": 0}}, "required": ["id"], "additionalProperties": False},
        },
        {
            "name": "hub_service_stop",
            "description": "Stop a backend server the Hoard family started / parar un servidor local arrancado aqui.\n"
                           "One started by hand or by Faustus is refused (stop it where it runs). "
                           "Use expected_pid from the start undo to stop only that process.",
            "inputSchema": {"type": "object", "properties": {
                "id": {"type": "string"}, "expected_pid": {"type": "integer"}},
                            "required": ["id"], "additionalProperties": False},
        },
        {
            "name": "hub_lease_status",
            "description": "GPU VRAM per GPU with active leases and the queue / VRAM libre, reservas y cola de la GPU.\n"
                           "Per GPU: total, used (nvidia-smi), reserved by granted leases, available. Then the granted "
                           "leases (owner, purpose, vram_mb, gpu, expires_in_s) and the queue in grant order. "
                           "protected_gpus lists the GPUs that only an explicit request may get.",
            "inputSchema": {"type": "object", "properties": {"force": {"type": "boolean", "default": False,
                                                                       "description": "Re-read nvidia-smi now."}},
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_lease_request",
            "description": "Reserve GPU memory before loading a model / reservar VRAM antes de cargar un modelo.\n"
                           "Returns lease_id and state granted (with the gpu to use) or queued (with position). "
                           "Release it with hub_lease_release when done; it expires after ttl_s otherwise.",
            "inputSchema": {"type": "object", "properties": {
                "vram_mb": {"type": "integer", "minimum": 0, "description": "MiB of VRAM needed."},
                "owner": {"type": "string", "description": "Who holds it (app id or agent name)."},
                "purpose": {"type": "string", "description": "What for, shown in the hub (e.g. 'whisper large-v3')."},
                "gpu": {"description": "GPU index, a list of GPU indices (any of them: [2, 3] or '2,3'), or 'any' "
                                       "(default; never a protected GPU).",
                        "anyOf": [{"type": "integer"}, {"type": "array", "items": {"type": "integer"}},
                                  {"type": "string"}]},
                "priority": {"type": "integer", "default": 0, "description": "Higher is served first."},
                "ttl_s": {"type": "integer", "default": 1800, "description": "Seconds until it expires unless renewed."},
                "wait": {"type": "boolean", "default": False, "description": "Wait up to 25 s for a grant."},
            }, "required": ["vram_mb"], "additionalProperties": False},
        },
        {
            "name": "hub_lease_release",
            "description": "Release a GPU memory lease so the next one can load / liberar una reserva de VRAM de la GPU.",
            "inputSchema": {"type": "object", "properties": {"lease_id": {"type": "string"}},
                            "required": ["lease_id"], "additionalProperties": False},
        },
        {
            "name": "hub_lane_status",
            "description": "Active browser lanes: which app drives which site now / carriles de navegador activos.\n"
                           "One lane per registrable root domain (shop.example.co.uk -> example.co.uk) and optionally per browser "
                           "profile folder. Each row: domain, holder, purpose, since, expires_in_s. Also who is waiting.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_lane_acquire",
            "description": "Take a site's browser lane before automating it / reservar el carril de un sitio antes de automatizarlo.\n"
                           "Two apps never drive the same shop at once."
                           " "
                           "Returns granted with lease_id, or busy with held_by and since after waiting up to wait_s. "
                           "Release it with hub_lane_release when done; it lasts at most 10 minutes, so renew it with hub_lane_renew.",
            "inputSchema": {"type": "object", "properties": {
                "domain": {"type": "string", "description": "A URL or host name; the lane is its registrable root domain."},
                "holder": {"type": "string", "description": "Who takes it (app id or agent name). Default 'agent'."},
                "purpose": {"type": "string", "description": "What for, shown in the hub."},
                "profile": {"type": "string", "description": "Optional browser profile folder: no two holders share it at once."},
                "ttl_s": {"type": "number", "default": 300, "description": "Seconds until it expires unless renewed."},
                "wait_s": {"type": "number", "default": 0, "description": "Wait up to this long (max 30) for a busy lane."},
            }, "additionalProperties": False},
        },
        {
            "name": "hub_lane_release",
            "description": "Release a browser lane so the next app can use the site / liberar un carril de navegador.\n"
                           "Only the holder that took it through these tools can; a lane whose app is gone frees itself "
                           "when its ttl runs out (or from the Hub page).",
            "inputSchema": {"type": "object", "properties": {
                "lease_id": {"type": "string"},
                "holder": {"type": "string", "description": "Must match the holder that took it. Default 'agent'."},
            }, "required": ["lease_id"], "additionalProperties": False},
        },
        {
            "name": "hub_lane_renew",
            "description": "Keep a browser lane you hold for longer / renovar un carril de navegador.\n"
                           "Call it before ttl_s runs out while the page is still in use (max 10 minutes each time).",
            "inputSchema": {"type": "object", "properties": {
                "lease_id": {"type": "string"},
                "holder": {"type": "string", "description": "Must match the holder that took it. Default 'agent'."},
                "ttl_s": {"type": "number", "default": 300, "description": "Seconds until it expires unless renewed again."},
            }, "required": ["lease_id"], "additionalProperties": False},
        },
        {
            "name": "hub_profile_list",
            "description": "List app profiles and whether each is running. Keywords: profiles, perfiles, grupos de apps.\n"
                           "A profile is a named set of apps, external commands (e.g. a ComfyUI instance) and apps to "
                           "open as windows, started and stopped together. Returns each member's state.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_profile_export",
            "description": "Export a launch profile as a portable JSON package. Keywords: export profile, compartir perfil.",
            "inputSchema": {"type": "object", "properties": {"name": _PROFILE}, "required": ["name"],
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_profile_patch",
            "description": "Change selected profile members without replacing other edits. Keywords: editar grupo, perfil.\n"
                           "apps and desktop map real app IDs to true/false. External commands and untouched members remain.",
            "inputSchema": {"type": "object", "properties": {
                "name": {"type": "string"},
                "apps": {"type": "object", "additionalProperties": {"type": "boolean"}},
                "desktop": {"type": "object", "additionalProperties": {"type": "boolean"}},
            }, "required": ["name"], "additionalProperties": False},
        },
        {
            "name": "hub_profile_import_preview",
            "description": "Preview profile import dependencies and conflicts. Keywords: import preview, revisar perfil.\n"
                           "Shows app-ID mappings, machine-specific command paths and missing local environment values; does not save or start.",
            "inputSchema": {"type": "object", "properties": {
                "document": {"type": "object", "description": "A hoardlink.launch-profile JSON package."},
                "name": {"type": "string", "description": "Optional imported profile name."},
                "app_map": {"type": "object", "additionalProperties": {"type": "string"},
                            "description": "Map package app IDs to registered local app IDs."},
                "command_overrides": {"type": "object", "additionalProperties": {"type": "object"},
                                      "description": "Local cmd/cwd/health/env values keyed by command name."},
                "replace": {"type": "boolean", "default": False, "description": "Replace an existing stopped profile."}},
                "required": ["document"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_profile_import",
            "description": "Save reviewed profile settings; never start apps or commands. Keywords: import profile, importar perfil.\n"
                           "Resolve app IDs and review local command paths in hub_profile_import_preview first.",
            "inputSchema": {"type": "object", "properties": {
                "document": {"type": "object", "description": "A hoardlink.launch-profile JSON package."},
                "name": {"type": "string", "description": "Optional imported profile name."},
                "app_map": {"type": "object", "additionalProperties": {"type": "string"},
                            "description": "Map package app IDs to registered local app IDs."},
                "command_overrides": {"type": "object", "additionalProperties": {"type": "object"},
                                      "description": "Local cmd/cwd/health/env values keyed by command name."},
                "replace": {"type": "boolean", "default": False, "description": "Replace an existing stopped profile."}},
                "required": ["document"], "additionalProperties": False},
        },
        {
            "name": "hub_profile_start",
            "description": "Start a profile: its apps, commands and windows. Keywords: start profile, arrancar perfil.",
            "inputSchema": {"type": "object", "properties": {"name": _PROFILE}, "required": ["name"],
                            "additionalProperties": False},
        },
        {
            "name": "hub_profile_stop",
            "description": "Stop a profile's apps and the commands the hub started. Keywords: parar perfil, detener.",
            "inputSchema": {"type": "object", "properties": {"name": _PROFILE}, "required": ["name"],
                            "additionalProperties": False},
        },
        # -- the family layer: events, calls between apps, rules, jobs, backups, audit --
        {
            "name": "hub_events",
            "description": "Recent events from the app family (what happened, when, who). Keywords: eventos, qué pasó, historial.\n"
                           "Filter by type glob (links.*, agent.call, hub.backup.*), source (app id), since/until (epoch s), "
                           "text. Newest first unless since_id is given.",
            "inputSchema": {"type": "object", "properties": {
                "type": {"type": "string", "description": "Glob on the event type; | joins several."},
                "source": {"type": "string"}, "since_id": {"type": "integer"},
                "since": {"type": "number", "description": "Epoch seconds."}, "until": {"type": "number"},
                "text": {"type": "string", "description": "Substring in type or data."},
                "limit": {"type": "integer", "default": 50}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_event_emit",
            "description": "Emit an event on the family bus so rules and other apps react. Keywords: emitir evento, avisar, notify.\n"
                           "type is dotted lower-case (e.g. 'digest.wanted'); data a small object with ids, never contents.",
            "inputSchema": {"type": "object", "properties": {"type": {"type": "string"}, "data": {"type": "object"}},
                            "required": ["type"], "additionalProperties": False},
        },
        {
            "name": "hub_event_stats",
            "description": "Counts of events by type and source, and the conventions. Keywords: estadísticas de eventos.",
            "inputSchema": {"type": "object", "properties": {"since": {"type": "number", "description": "Epoch seconds."}},
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_call_app",
            "description": "Call a tool of any app / usar una herramienta de cualquier app. Keywords: llamar, usar app.\n"
                           "Starts the app when it is stopped. hub_tool_find says which tool; a refused call answers what it expects. "
                           "After a write, `things` names what it made, with the address to go on from (hub_convert, hub_thing_preview). "
                           "Prefer the app's own MCP tools when they are connected.",
            "inputSchema": {"type": "object", "properties": {"app": _APP_ID, "tool": {"type": "string"},
                                                            "arguments": {"type": "object"},
                                                            "reason": {"type": "string", "minLength": 3, "maxLength": 300,
                                                                       "description": "Why: one sentence for the app's "
                                                                       "history. Apps with accountable agents refuse a "
                                                                       "write without it (reason_required)."},
                                                            "mode": {"type": "string", "enum": ["propose", "apply"],
                                                                     "description": "propose: do not write it; keep it apart as "
                                                                     "changes the person keeps or discards one by one."},
                                                            "proposal": {"type": "string", "description": "The proposal it goes to."},
                                                            "timeout_s": {"type": "number", "default": 120}},
                            "required": ["app", "tool"], "additionalProperties": False},
        },
        call_many.TOOL,
        {
            "name": app_catalogue.NAME,
            "description": "Tools of one app: search, list, explain one. Keywords: catálogo, herramientas de, qué sabe hacer."
                           "\nWith tool or tools, their arguments explained (required ones end in *). With query, the ones that fit a sentence. "
                           "Without either, names and arguments, 80 at a time. Works with the app stopped. hub_tool_find searches every app at once."
                           "\nScoped workers get a preview of the app instructions and summaries of their allowed tools.",
            "inputSchema": {"type": "object", "properties": {
                "app": _APP_ID,
                "query": {"type": "string", "description": "What you want to do, to search inside this app."},
                "tool": {"type": "string", "minLength": 1, "description": "Exact tool ID: its arguments explained."},
                "tools": {"type": "array", "items": {"type": "string"}, "maxItems": 12, "description": "Several exact tool IDs at once."},
                "full": {"type": "boolean", "description": "The JSON schemas as the app gives them (long)."},
                "summary": {"type": "boolean", "description": "List names, one-line descriptions and required arguments."},
                "include_instructions": {"type": "boolean", "description": "Return the full app instructions."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 400}, "offset": {"type": "integer", "minimum": 0},
            }, "required": ["app"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_rules",
            "description": "List automation rules (when an event → then actions) and their last runs. Keywords: reglas, automatizaciones.\n"
                           "hub_shortcuts lists them with the scheduled jobs and the shortcuts, in sentences.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_rule_add",
            "description": "Add an automation: when an event matches, run actions. Keywords: crear regla, cuando pase X haz Y.\n"
                           "when: {type: glob, source?, where?: {\"data.key\": value}}. then: list of actions "
                           "{kind: tool, app, tool, args} | {kind: hub, tool, args} | {kind: event, type, data} | "
                           "{kind: start_app|stop_app|restart_app, app} | {kind: profile_start|profile_stop, name}. "
                           "Strings may use ${event.data.x}, ${event.type}, ${today}, ${now}.",
            "inputSchema": {"type": "object", "properties": {
                "name": {"type": "string"}, "when": {"type": "object"}, "then": {"type": "array", "items": {"type": "object"}},
                "cooldown_s": {"type": "number", "default": 5}, "enabled": {"type": "boolean", "default": True},
                "note": {"type": "string"}}, "required": ["when", "then"], "additionalProperties": False},
        },
        {
            "name": "hub_rule_install_defaults",
            "description": "Install the recommended rules: transcript→cards, backup on stop, watch→digest, restart. Keywords: reglas.\n"
                           "Idempotent: a rule already present (by id) is left as it is unless refresh=true, which updates its "
                           "when/then/note to the current template (enabled, cooldown and counters are kept). Returns what was installed.",
            "inputSchema": {"type": "object", "properties": {"refresh": {"type": "boolean", "default": False}}, "additionalProperties": False},
        },
        {
            "name": "hub_rule_update",
            "description": "Change or enable/disable a rule by id. Keywords: editar regla, desactivar regla, activar.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "name": {"type": "string"},
                                                            "when": {"type": "object"}, "then": {"type": "array"},
                                                            "cooldown_s": {"type": "number"}, "enabled": {"type": "boolean"},
                                                            "note": {"type": "string"}},
                            "required": ["id"], "additionalProperties": False},
        },
        {
            "name": "hub_rule_remove",
            "description": "Delete a rule by id. Keywords: borrar regla, quitar automatización.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"], "additionalProperties": False},
        },
        {
            "name": "hub_rule_run",
            "description": "Run a rule now against an event (a past event_id or a synthetic type+data). Keywords: probar regla.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "event_id": {"type": "integer"},
                                                            "type": {"type": "string"}, "data": {"type": "object"}},
                            "required": ["id"], "additionalProperties": False},
        },
        {
            "name": "hub_jobs",
            "description": "List scheduled jobs (every 6h / at 04:00) with next and last runs. Keywords: tareas programadas, cron.\n"
                           "hub_shortcuts lists them with the rules and the shortcuts, in sentences.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_job_add",
            "description": "Schedule actions: every '30m'/'6h'/'1d', or daily at 'HH:MM' (days optional). Keywords: programar, cada noche.\n"
                           "then: the same action list as rules (${today}, ${now} available).",
            "inputSchema": {"type": "object", "properties": {
                "name": {"type": "string"}, "every": {"type": "string"}, "at": {"type": "string"},
                "days": {"type": "array", "items": {"type": "string"}}, "then": {"type": "array", "items": {"type": "object"}},
                "enabled": {"type": "boolean", "default": True}, "catch_up": {"type": "boolean", "default": True},
                "note": {"type": "string"}}, "required": ["then"], "additionalProperties": False},
        },
        {
            "name": "hub_job_update",
            "description": "Change, enable or disable a scheduled job by id. Keywords: editar tarea programada.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "name": {"type": "string"},
                                                            "every": {"type": "string"}, "at": {"type": "string"},
                                                            "days": {"type": "array"}, "then": {"type": "array"},
                                                            "enabled": {"type": "boolean"}, "catch_up": {"type": "boolean"},
                                                            "note": {"type": "string"}},
                            "required": ["id"], "additionalProperties": False},
        },
        {
            "name": "hub_job_remove",
            "description": "Delete a scheduled job by id. Keywords: borrar tarea programada.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"], "additionalProperties": False},
        },
        {
            "name": "hub_job_run",
            "description": "Run a scheduled job right now. Keywords: ejecutar ahora, lanzar tarea.",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"], "additionalProperties": False},
        },
        {
            "name": "hub_backup_run",
            "description": "Back up every app's data folder (deduplicated snapshot). Keywords: copia de seguridad, backup, guardar todo.\n"
                           "apps: ids to include (default all + the hub). SQLite databases have a separate size limit. "
                           "An omitted database is reported in sqlite_omitted and turns ok false.",
            "inputSchema": {"type": "object", "properties": {"apps": {"type": "array", "items": {"type": "string"}},
                                                            "label": {"type": "string"}}, "additionalProperties": False},
        },
        {
            "name": "hub_backup_status",
            "description": "Backup store: snapshots, sizes, last run, what each snapshot contains. Keywords: copias, backups, snapshots.",
            "inputSchema": {"type": "object", "properties": {"snapshot": {"type": "string", "description": "Detail of one snapshot."}},
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_backup_restore",
            "description": "Restore one app's data from a snapshot to a side folder, or in place when stopped. Keywords: restaurar.",
            "inputSchema": {"type": "object", "properties": {"snapshot": {"type": "string"}, "app": {"type": "string"},
                                                            "dest": {"type": "string"}, "in_place": {"type": "boolean", "default": False}},
                            "required": ["snapshot", "app"], "additionalProperties": False},
        },
        {
            "name": "hub_backup_verify",
            "description": "Re-hash every file a snapshot references (default: the latest). Keywords: verificar copia, comprobar backup.",
            "inputSchema": {"type": "object", "properties": {"snapshot": {"type": "string"}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_backup_prune",
            "description": "Keep the last N complete snapshots and the latest snapshot per app before deleting unreferenced files.\n"
                           "Keywords: limpiar copias antiguas.",
            "inputSchema": {"type": "object", "properties": {"keep": {"type": "integer", "default": 14}}, "additionalProperties": False},
        },
        {
            "name": "hub_family_audit",
            "description": "Audit the app family: contract, tokens, events, vendored library, data folders. Keywords: auditoría.\n"
                           "Returns a summary with recommendations and one line per app.",
            "inputSchema": {"type": "object", "properties": {"probe": {"type": "boolean", "default": True,
                                                                       "description": "Also query running apps (slower)."}},
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        # -- the Repos facet: the state of every git repository (read-only; the hub never pushes) --
        {
            "name": "hub_repos",
            "description": "State of every git repo: unpushed commits, dirty, stray branches, drift, CI / repos sin push.\n"
                           "Keywords: repos sin push, commits pendientes, ramas sueltas, deriva de hoard_link, cambios sin "
                           "commitear, CI fallando. filter: all|issues|unpushed|dirty|drift|ci_failing; text matches name, "
                           "branch, GitHub slug or issue kind. Compact rows from the cached scan (refreshes in the background). "
                           "The hub never pushes or changes a repo.",
            "inputSchema": {"type": "object", "properties": {
                "filter": {"type": "string", "enum": ["all", "issues", "unpushed", "dirty", "drift", "ci_failing"], "default": "all"},
                "text": {"type": "string"}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_repo",
            "description": "One repo in full: issues, unpushed commits, dirty paths, branches, remotes, drift, CI / detalle de un repo.\n"
                           "Keywords: ramas, commits sin subir, qué falta en este repo. Read-only.",
            "inputSchema": {"type": "object", "properties": {"name": _REPO}, "required": ["name"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_repos_refresh",
            "description": "Rescan every git repo now (local reads only) / reescanear los repos.\n"
                           "Keywords: actualizar repos, rescan git. Waits for the scan (wait=false returns at once); CI status "
                           "keeps arriving afterwards. Emits hub.repos.scan, and hub.repos.issue for each new error-level problem.",
            "inputSchema": {"type": "object", "properties": {"wait": {"type": "boolean", "default": True}}, "additionalProperties": False},
        },
        {
            "name": "hub_repo_fetch",
            "description": "git fetch --prune in one repo, then rescan it / traer el remoto de un repo (usa la red).\n"
                           "Keywords: fetch, actualizar remotos, behind. Only updates remote-tracking refs: never touches the "
                           "working tree, branches or commits.",
            "inputSchema": {"type": "object", "properties": {"name": _REPO}, "required": ["name"], "additionalProperties": False},
            "annotations": {"openWorldHint": True},
        },
        {
            "name": "hub_repo_push_command",
            "description": "The exact command to push a repo, as text; never run / el comando de push de un repo.\n"
                           "Keywords: cómo hago push, subir commits. Gives 'git -C \"<path>\" push', or 'push -u origin <branch>' "
                           "when the branch has no upstream. The hub never pushes: copy it and run it yourself.",
            "inputSchema": {"type": "object", "properties": {"name": _REPO}, "required": ["name"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        # -- models for every app: the hub's own Link, served over HTTP (/api/link/chat) --
        {
            "name": "hub_link_status",
            "description": "Which local model serves llm, vision, embed and tts right now / modelos locales disponibles.\n"
                           "Per capability: available, model, provider and the reason when none can serve it; plus the "
                           "chat queue (concurrency, active, queued). Keywords: qué modelo hay, hay modelo cargado, "
                           "modelo local, LLM disponible, visión.\n"
                           "Sinónimos: estado de los modelos, qué modelo se está usando, ¿hay un modelo disponible?, "
                           "modelos para las apps.",
            "inputSchema": {"type": "object", "properties": {"force": {"type": "boolean", "default": False,
                                                                       "description": "Re-probe the servers now."}},
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "hub_link_chat",
            "description": "Ask the local model (the one every app uses) a question through the hub / preguntar al modelo local.\n"
                           "Same call apps make on POST /api/link/chat: messages or a plain prompt, capability llm|vision "
                           "(vision needs images as base64), json true or a JSON Schema, effort off|low|medium|high|max. "
                           "Returns text, parsed json, model and provider, or error no_model / timeout / backend_error. "
                           "Not read-only (it may make the server load a model and takes a GPU lease), never destructive. "
                           "Nothing is stored.\n"
                           "Sinónimos: pregunta al modelo local, prueba el modelo, usa el LLM del hub, consulta al modelo.",
            "inputSchema": {"type": "object", "properties": {
                "prompt": {"type": "string", "description": "A single user message (instead of messages)."},
                "system": {"type": "string", "description": "System message to put before prompt."},
                "messages": {"type": "array", "items": {"type": "object"},
                             "description": "[{role: system|user|assistant, content}], used instead of prompt."},
                "capability": {"type": "string", "enum": ["llm", "vision"], "default": "llm"},
                "model": {"type": "string", "minLength": 1, "maxLength": 256, "description": "Exact registered model ID for this capability."},
                "images": {"type": "array", "items": {"type": "string"}, "description": "Base64 images (vision only)."},
                "json": {"description": "true, or a JSON Schema object, to get a JSON answer in `json`."},
                "effort": {"type": "string", "enum": ["off", "low", "medium", "high", "max"]},
                "chat_template_kwargs": {"type": "object", "description": "Explicit template options, e.g. clear_thinking:false. Verified GLM off uses Low effort."},
                "max_tokens": {"type": "integer"}, "temperature": {"type": "number"},
                "timeout_s": {"type": "number", "default": 300}},
                "additionalProperties": False},
            "annotations": {"readOnlyHint": False, "destructiveHint": False},
        },
        {
            "name": "hub_rescan",
            "description": "Re-read the app folders for new or removed manifests. Keywords: rescan, refresh list, actualizar lista.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    ]


def handlers(hub: Hub, *, agent: str = "", session: str = "") -> dict[str, Callable[[dict[str, Any]], Any]]:
    from . import portable_profiles

    def list_apps(a: dict[str, Any]) -> Any:
        snap = hub.snapshot()
        rows = [_compact(x) for x in snap["apps"]]
        if a.get("full") is True:
            return {"apps": rows, "counts": snap["counts"], "faustus": snap["faustus"]}
        short = []
        for r in rows:
            purpose = str(r["purpose"] or "")
            row = {k: r[k] for k in ("id", "name", "url", "state")}
            row["purpose"] = purpose if len(purpose) <= 150 else purpose[:149].rsplit(" ", 1)[0].rstrip(",;:.") + "…"
            row.update({k: r[k] for k in ("hosted_off", "hosted_in", "module") if r.get(k)})
            if not r["launchable"] and r["state"] == "down":
                row["cannot_start"] = r["launch_reason"]
            short.append(row)
        faustus = snap["faustus"] if isinstance(snap["faustus"], dict) else {}
        return {"apps": short, "counts": snap["counts"], "faustus": {k: faustus.get(k) for k in ("url", "reachable")}}

    def app_status(args: dict[str, Any]) -> Any:
        app = hub.get(str(args.get("app", "")))
        if app is None:
            return {"ok": False, "error": f"unknown app: {args.get('app')}"}
        d = hub.app_status(app)
        d["log_tail"] = hub.log_tail(app.id, int(args.get("log_lines") or 40)).get("lines", [])
        return d

    def lease_request(a: dict[str, Any]) -> Any:
        return _drop_status(hub.leases.request(
            owner=str(a.get("owner") or "agent"), purpose=str(a.get("purpose") or ""), vram_mb=a.get("vram_mb", 0),
            gpu=a.get("gpu"), priority=a.get("priority", 0), ttl_s=a.get("ttl_s"), wait=bool(a.get("wait", False))))

    def lane_acquire(a: dict[str, Any]) -> Any:
        # An agent has no process the hub can watch: its lane is short (renew it) and bound to the "mcp" owner.
        try:
            return _drop_status(hub.lanes.acquire(
                domain=str(a.get("domain") or a.get("url") or ""), holder=str(a.get("holder") or "agent"),
                purpose=str(a.get("purpose") or ""), ttl_s=a.get("ttl_s"), wait_s=a.get("wait_s", 0),
                profile=str(a.get("profile") or ""), owner=LANE_TOOL_OWNER, max_ttl_s=LANE_TOOL_MAX_TTL_S))
        except LaneError as exc:
            return {"ok": False, "error": str(exc)}

    def lane_renew(a: dict[str, Any]) -> Any:
        try:
            return _drop_status(hub.lanes.renew(str(a.get("lease_id") or ""), str(a.get("holder") or "agent"),
                                                a.get("ttl_s"), owner=LANE_TOOL_OWNER, max_ttl_s=LANE_TOOL_MAX_TTL_S))
        except LaneError as exc:
            return {"ok": False, "error": str(exc)}

    def lane_release(a: dict[str, Any]) -> Any:
        # No force from a tool: an agent cannot free a lane that is not its own (the Hub page can; a dead holder times out).
        return _drop_status(hub.lanes.release(str(a.get("lease_id") or ""), str(a.get("holder") or "agent"),
                                              owner=LANE_TOOL_OWNER))

    def events(a: dict[str, Any]) -> Any:
        evs = hub.events.query(since_id=int(a.get("since_id") or 0), type=a.get("type"), source=a.get("source"),
                               since_ts=a.get("since"), until_ts=a.get("until"), text=a.get("text"),
                               limit=int(a.get("limit") or 50))
        return {"ok": True, "last_id": hub.events.last_id, "count": len(evs), "events": evs}

    def event_emit(a: dict[str, Any]) -> Any:
        try:
            return {"ok": True, "event": hub.events.emit(str(a.get("type") or ""), a.get("data") or {}, source="hub")}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    def call_app(a: dict[str, Any]) -> Any:
        try:
            timeout = float(a.get("timeout_s") or 120)
        except (TypeError, ValueError):
            timeout = 120.0
        from .proposals import relay_mode

        app, tool = str(a.get("app") or ""), str(a.get("tool") or "").strip()
        refused, args, notes = call_check.before(hub, app, tool, relay_mode(a.get("arguments"), a))
        if refused is not None:
            return refused
        return call_check.after(hub, app, tool, agent_call.call(
            hub, app, tool, args, caller="hub-tool", timeout=max(1.0, min(timeout, 900.0)),
            reason=a.get("reason") if isinstance(a.get("reason"), str) else None,
            agent=agent or "hub-tool", session=session or None), notes)

    def start_app(a: dict[str, Any]) -> Any:
        app, automatic = str(a.get("app", "")), bool(a.get("_automatic"))
        if automatic or not a.get("wait", True):
            return hub.start(app, wait=bool(a.get("wait", True)), automatic=automatic)
        return agent_call.start(hub, app)

    def rule_run(a: dict[str, Any]) -> Any:
        rule = hub.rules.get(str(a.get("id") or ""))
        if rule is None:
            return {"ok": False, "error": f"unknown rule: {a.get('id')}"}
        ev = hub.events.get(int(a["event_id"])) if a.get("event_id") else None
        if ev is None:
            ev = {"id": None, "ts": time.time(), "type": str(a.get("type") or "manual.test"), "source": "hub",
                  "data": a.get("data") or {}}
        return hub.rules.run(rule, ev, manual=True)

    def backup_status(a: dict[str, Any]) -> Any:
        if a.get("snapshot"):
            m = hub.backups.load_snapshot(str(a["snapshot"]))
            if m is None:
                return {"ok": False, "error": "unknown snapshot"}
            return {"ok": True, "snapshot": {**m, "apps": {k: {"folder": v.get("folder"), "totals": v.get("totals"),
                                                              "skipped": (v.get("skipped") or [])[:20], "errors": v.get("errors")}
                                                          for k, v in (m.get("apps") or {}).items()}}}
        st = hub.backups.status()
        st["snapshots"] = hub.backups.list_snapshots()[-20:]
        st["automatic_off"] = copies_off(hub)
        st.update(hub.backup_source_inventory())
        return {"ok": True, **st}

    def audit_(a: dict[str, Any]) -> Any:
        rep = hub.family_audit(probe=bool(a.get("probe", True)))
        rep["apps"] = [{k: v for k, v in l.items() if k in ("id", "name", "state", "contract", "token_present", "events",
                                                            "vendored_hoard_link", "vendored_lags", "stack", "data_dir",
                                                            "data_dir_exists", "data_gitignored", "data_size", "tools")}
                       for l in rep["apps"]]
        return rep

    def repos_list(a: dict[str, Any]) -> Any:
        snap = hub.repos.snapshot(block_first=True)
        rows = filter_rows(snap["repos"], str(a.get("filter") or "all"), str(a.get("text") or ""))
        return {"ok": True, "age_s": snap["age_s"], "refreshing": snap["refreshing"], "ci_pending": snap["ci_pending"],
                "summary": snap["summary"], "count": len(rows), "repos": [_compact_repo(r) for r in rows]}

    def repo_detail(a: dict[str, Any]) -> Any:
        hub.repos.snapshot(block_first=True)
        res = hub.repos.detail(str(a.get("name") or ""))
        if not res.get("ok"):
            return res
        return {"ok": True, "age_s": res["age_s"], "github_url": res["github_url"], **res["repo"]}

    def repos_refresh(a: dict[str, Any]) -> Any:
        res = hub.repos.refresh(wait=bool(a.get("wait", True)), timeout=80.0)   # the MCP bridge gives up at 90 s
        snap = hub.repos.snapshot()
        return {**res, "summary": snap["summary"], "age_s": snap["age_s"], "ci_pending": snap["ci_pending"]}

    def link_chat(a: dict[str, Any]) -> Any:
        body = {k: v for k, v in a.items() if k not in ("prompt", "system")}
        if not a.get("messages"):
            msgs = ([{"role": "system", "content": str(a["system"])}] if a.get("system") else [])
            msgs.append({"role": "user", "content": str(a.get("prompt") or "")})
            body["messages"] = msgs
        _status, payload = hub.link.chat("hub-tool", body)
        return payload

    return {
        "hub_link_status": lambda a: hub.link.status(force=bool(a.get("force", False))),
        "hub_link_chat": link_chat,
        "hub_copilot_request": lambda a: _copilot_request(hub, a),
        "hub_repos": repos_list,
        "hub_repo": repo_detail,
        "hub_repos_refresh": repos_refresh,
        "hub_repo_fetch": lambda a: hub.repos.fetch(str(a.get("name") or "")),
        "hub_repo_push_command": lambda a: hub.repos.push_command(str(a.get("name") or "")),
        "hub_events": events,
        "hub_event_emit": event_emit,
        "hub_event_stats": lambda a: {"ok": True, **hub.events.stats(a.get("since"))},
        "hub_call_app": call_app,
        call_many.NAME: call_many.handler(hub, agent, session),
        website_handoff.NAME: lambda a: website_handoff.publish_piece(hub, a),
        app_catalogue.NAME: lambda a: app_catalogue.list_tools(hub, a),
        "hub_rules": lambda _: {"ok": True, "rules": hub.rules.list(), "history": hub.rules.history[-20:]},
        "hub_rule_add": lambda a: hub.rules.add(a),
        "hub_rule_install_defaults": lambda a: hub.rules.install_examples(refresh=bool(a.get("refresh"))),
        "hub_rule_update": lambda a: hub.rules.update(str(a.get("id") or ""), a),
        "hub_rule_remove": lambda a: hub.rules.remove(str(a.get("id") or "")),
        "hub_rule_run": rule_run,
        "hub_jobs": lambda _: {"ok": True, "jobs": hub.jobs.list(), "history": hub.jobs.history[-20:]},
        "hub_job_add": lambda a: hub.jobs.add(a),
        "hub_job_update": lambda a: hub.jobs.update(str(a.get("id") or ""), a),
        "hub_job_remove": lambda a: hub.jobs.remove(str(a.get("id") or "")),
        "hub_job_run": lambda a: hub.jobs.run_now(str(a.get("id") or "")),
        "hub_backup_run": lambda a: hub.backup_run(a.get("apps") or None, label=str(a.get("label") or "")),
        "hub_backup_status": backup_status,
        "hub_backup_restore": lambda a: hub.backup_restore(str(a.get("snapshot") or ""), str(a.get("app") or ""),
                                                           dest=a.get("dest"), in_place=bool(a.get("in_place", False))),
        "hub_backup_verify": lambda a: hub.backups.verify(a.get("snapshot")),
        "hub_backup_prune": lambda a: hub.backups.prune(int(a.get("keep") or 14)),
        "hub_family_audit": audit_,
        "hub_list_apps": list_apps,
        "hub_app_status": app_status,
        "hub_faustus_status": lambda _: hub.faustus_status(),
        "hub_dojo": lambda a: dojo.call(hub, a, agent),
        "hub_dojo_read": lambda a: dojo.read(hub, a, agent),
        "hub_faustus_start": lambda a: hub.faustus_start(automatic=bool(a.get("_automatic"))),
        "hub_faustus_stop": lambda _: hub.faustus_stop(by="agent"),
        "hub_placement_status": lambda _: hub.placement.status(),
        "hub_placement_switch": lambda a: hub.placement.switch(str(a.get("to") or ""), str(a.get("node") or "")),
        "hub_start_app": start_app,
        "hub_stop_app": lambda a: hub.stop(str(a.get("app", "")), by="agent"),
        "hub_restart_app": lambda a: hub.restart(str(a.get("app", "")), automatic=bool(a.get("_automatic"))),
        "hub_open_app": lambda a: hub.open(str(a.get("app", "")), mode=str(a.get("mode") or "window"),
                                          autostart=bool(a.get("autostart", True)), automatic=bool(a.get("_automatic"))),
        "hub_close_windows": lambda a: hub.close_windows(str(a.get("app", ""))),
        "hub_start_all": lambda a: hub.start_all(automatic=bool(a.get("_automatic"))),
        "hub_stop_all": lambda _: hub.stop_all(by="agent"),
        "hub_backends": lambda a: hub.backends(force=bool(a.get("force", False))),
        "hub_services": lambda a: hub.services(),
        "hub_comfy_profile_register": lambda a: hub.launcher.register_comfy(**a),
        "hub_comfy_profile_unregister": lambda a: hub.launcher.unregister_comfy(**a),
        "hub_gpu_memory": lambda a: hub.gpu_memory(),
        "hub_service_start": lambda a: hub.service_start(str(a.get("id") or ""), gpu=a.get("gpu"),
                                                         wait_s=float(a.get("wait_s") or 0),
                                                         automatic=bool(a.get("_automatic")), lease_id=a.get("lease_id")),
        "hub_service_stop": lambda a: hub.service_stop(str(a.get("id") or ""), expected_pid=a.get("expected_pid"), by="agent"),
        "hub_rescan": lambda _: {"ok": True, "apps": [a.id for a in hub.rescan()]},
        "hub_profile_list": lambda _: _compact_profiles(hub.profiles_status()),
        "hub_profile_patch": lambda a: hub.profile_patch(str(a.get('name') or ''), a.get('apps', {}), a.get('desktop', {})),
        "hub_profile_export": lambda a: portable_profiles.export_profile(hub, str(a.get("name") or "")),
        "hub_profile_import_preview": lambda a: portable_profiles.preview_import(
            hub, a.get("document"), name=a.get("name"), app_map=a.get("app_map"),
            command_overrides=a.get("command_overrides"), replace=a.get("replace", False)),
        "hub_profile_import": lambda a: portable_profiles.import_profile(
            hub, a.get("document"), name=a.get("name"), app_map=a.get("app_map"),
            command_overrides=a.get("command_overrides"), replace=a.get("replace", False)),
        "hub_profile_start": lambda a: hub.profile_start(str(a.get("name") or ""), automatic=bool(a.get("_automatic"))),
        "hub_profile_stop": lambda a: hub.profile_stop(str(a.get("name") or ""), by="agent"),
        "hub_lease_status": lambda a: hub.leases.status(force=bool(a.get("force", False))),
        "hub_lease_request": lease_request,
        "hub_lease_release": lambda a: _drop_status(hub.leases.release(str(a.get("lease_id") or ""))),
        "hub_lane_status": lambda a: hub.lanes.status(ids=False),
        "hub_lane_acquire": lane_acquire,
        "hub_lane_renew": lane_renew,
        "hub_lane_release": lane_release,
    }


def _compact_profiles(st: dict[str, Any]) -> dict[str, Any]:
    return {"profiles": [{"name": p["name"], "state": p["state"], "running": p["running"], "total": p["total"],
                          "members": [{k: m.get(k) for k in ("id", "kind", "name", "state")} for m in p["members"]],
                          "desktop": p["desktop"]} for p in st["profiles"]],
            "problems": st.get("problems", [])}


def _compact_repo(r: dict[str, Any]) -> dict[str, Any]:
    """One short row per repository for the agent: what to act on, nothing it can ask for with hub_repo."""
    return {
        "name": r["name"], "branch": r["branch"] if not r["detached"] else "(detached)", "github": r["github"],
        "ahead": r["ahead"], "behind": r["behind"], "unpushed": r["unpushed"], "never_pushed": r["never_pushed"],
        "dirty": r["dirty"]["total"], "stash": r["stash"], "stray_branches": r["stray_branches"],
        "ci": r["ci"]["state"], "drift": [k for k in ("vendored", "theme") if r["drift"][k]]
        + (["manifest:" + r["drift"]["manifest"]] if r["drift"]["manifest"] in ("differs", "invalid", "missing_in_faustus") else []),
        "issues": [i["kind"] for i in r["issues"]], "errors": [i["kind"] for i in r["issues"] if i["severity"] == "error"],
        **({"error": r["error"]} if r["error"] else {}),
    }


def _drop_status(res: dict[str, Any]) -> dict[str, Any]:
    res.pop("status", None)
    return res


def _compact(a: dict[str, Any]) -> dict[str, Any]:
    proc = a.get("process") or {}
    return {
        "id": a["id"], "name": a["name"], "purpose": a["purpose"], "url": a["url"], "port": a["port"],
        "state": a["state"], "pid": proc.get("pid"), "rss_mb": proc.get("rss_mb"), "uptime_s": proc.get("uptime_s"),
        "windows": len(a.get("windows") or []), "launchable": a["launchable"],
        "launch_reason": a["launch_reason"] if not a["launchable"] else "",
        **({"hosted_off": True, "hosted_in": a.get("hosted_in"), "module": a.get("module")} if a.get("hosted_off") else {}),
    }


def all_tools() -> list[dict[str, Any]]:
    """The hub's own tools plus every facet's, with one schema per MCP name."""
    from . import facets as _facets
    out = catalogue() + _facets.catalogue()
    seen: set[str] = set()
    duplicates: set[str] = set()
    for tool in out:
        name = str(tool.get("name") or "").strip()
        if not name:
            raise ValueError("agent tool catalogue contains a tool without a name")
        if name in seen:
            duplicates.add(name)
        seen.add(name)
    if duplicates:
        raise ValueError("duplicate agent tool names: " + ", ".join(sorted(duplicates)))
    return out


def owner_app(hub: Hub, name: str) -> str | None:
    """The app whose id prefixes a tool name the hub does not own (``darwin_find`` -> ``darwin``), or None.

    Hub tools (``hub_*``) never route. The longest matching id wins, and a dash in an id matches an underscore.
    Tools without their app's prefix (``family_delivery_get``) still need hub_call_app with the app named."""
    name = str(name or "").lower()
    if not name or name.startswith("hub_"):
        return None
    best: tuple[str, int] | None = None
    for app in getattr(hub, "apps", None) or []:
        key = str(getattr(app, "id", "") or "").lower().replace("-", "_") + "_"
        if len(key) > 1 and name.startswith(key) and len(name) > len(key) and (best is None or len(key) > best[1]):
            best = (app.id, len(key))
    return best[0] if best else None


def call(hub: Hub, name: str, arguments: dict[str, Any], *, agent: str | None = None, session: str = "",
         hub_operator: bool = False) -> Any:
    from . import facets as _facets
    from . import agora_worker_credentials
    from .agora_quota_floors import ACTOR_BOUND_TOOLS

    if name == "hub_lifecycle" and not hub_operator:
        return {"ok": False, "status": 403, "error": _facets.HUB_ONLY_ERROR}
    if worker := agora_worker_credentials.current_worker.get():
        try:
            arguments = worker.tool_arguments(hub, name, arguments or {})
        except agora_worker_credentials.ScopeError as exc:
            return {"ok": False, "status": 403, "error": str(exc)}
        agent, session = worker.agent_id, worker.worker_id
    if agent is not None and name in ACTOR_BOUND_TOOLS:
        if not agent:
            return {"ok": False, "status": 403,
                    "error": "Set the caller's agent identity. / Indica la identidad del agente que llama."}
        arguments = {**(arguments or {}), "actor": agent}
    if getattr(getattr(hub, "config", None), "isolated", False):
        if name == "hub_placement_status":
            return {"ok": True, "location": "pc", "isolated": True}
        if name in ("hub_placement_switch", "hub_link_status", "hub_link_chat", "hub_copilot_request",
                    "hub_repos", "hub_repo", "hub_repos_refresh", "hub_repo_fetch", "hub_repo_push_command",
                    "hub_dojo", "hub_dojo_read", "hub_family_audit", "hub_comfy_profile_register",
                    "hub_comfy_profile_unregister"):
            return passive_error()
    fn = _facets.handlers(getattr(hub, "facets", [])).get(name)
    if fn is None:
        own = handlers(hub, agent=agent or "", session=session)
        fn = own.get(name)
    if fn is None:
        owner = owner_app(hub, name)
        if owner is None:
            return {"ok": False, "error": f"unknown tool: {name}"}
        args = arguments if isinstance(arguments, dict) else {}
        # ``darwin_find`` called on the hub goes to Darwin, exactly as hub_call_app would send it.
        return own["hub_call_app"]({"app": owner, "tool": name, "arguments": args,
                                    **({"reason": args["reason"]} if isinstance(args.get("reason"), str) else {})})
    who = _facets.calling.set((agent or "", session or ""))
    try:
        return fn(arguments or {})
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        _facets.calling.reset(who)
