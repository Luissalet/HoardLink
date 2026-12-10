"""Authenticated Hub facade for Atlas shared projects and live file references."""

from __future__ import annotations

from typing import Any

from .facets import Facet, Reply, Request


def _field(kind: str = "string", **extra: Any) -> dict[str, Any]:
    return {"type": kind, **extra}


_PROJECT = {"project_id": _field()}
_ANCHOR_KINDS = ["text", "cell", "pdf", "image", "time", "mesh", "code"]
_RECEIPT = {"request_id": _field(maxLength=128)}
_RECIPE = {"recipe": _field("object", description="Operation/version, model revision and options. Different recipes never share results."),
           "source_ids": _field("array", items=_field(), minItems=1, maxItems=20)}

# This is the Hub's thin MCP-facing mirror of Atlas's published catalogue.
# Integration tests compare these schemas with the real Atlas server catalogue.
_SPECS = (
    ("project_create", "Create a local shared project: shared files and native folders for its Hoards. Returns real filesystem paths. Never imports existing data automatically.",
     {"name": _field(maxLength=200), "owner": _field(), "members": _field("array", items=_field()), "sphere": _field(), "goal": _field(maxLength=2000), **_RECEIPT}, ["name"], False),
    ("project_update", "Change project title, goal, membership or archive status. Its path stays stable; no original file is moved or deleted.",
     {**_PROJECT, "name": _field(), "goal": _field(), "members": _field("array", items=_field()), "state": _field(enum=["active", "archived"]), **_RECEIPT}, ["project_id"], False),
    ("projects", "List all projects this caller may access. Optional sphere, active/archived state, and all query words across name and goal (case/accent insensitive). Reads project metadata, never file contents.",
     {"sphere": _field(), "state": _field(enum=["active", "archived"]), "query": _field(maxLength=200),
      "include_pins": _field("boolean")}, [], True),
    ("project", "Read one shared project and registered live files. File paths point to the same originals all members open.", _PROJECT, ["project_id"], True),
    ("files_search", "Find registered files in one project by title/path words, ignoring case and accents. Filter folder and current file presence. Reads metadata, never file contents or unregistered folders; does not refresh hashes.",
     {**_PROJECT, "query": _field(maxLength=200), "area": _field(description="all (default), shared, or a project member's application ID for its native folder"),
      "availability": _field(enum=["all", "present", "missing"]), "limit": _field("integer", minimum=1, maximum=200), "offset": _field("integer", minimum=0)}, ["project_id"], True),
    ("location", "Resolve a real shared or native Hoard folder. Save native files directly there; no file copy or proprietary container.",
     {**_PROJECT, "area": _field(enum=["shared", "hoard"]), "app": _field()}, ["project_id"], True),
    ("file_register", "Register a file already saved inside the project. Hashes it; never modifies or copies its contents.",
     {**_PROJECT, "relative_path": _field(), "app": _field(), "title": _field(), **_RECEIPT}, ["project_id", "relative_path"], False),
    ("file_resolve", "Resolve the live path and refresh its content revision. Missing/changed files are reported honestly; never rewrites them.",
     {"file_id": _field()}, ["file_id"], False),
    ("file_link_source", "Operator-only: register an explicit external file as a read-only live input; records its path and hash without copying it. Changed sources refresh to a new revision.",
     {**_PROJECT, "source_path": _field(description="Absolute path to an existing source file outside the project."), "app": _field(), "title": _field(), **_RECEIPT}, ["project_id", "source_path"], False),
    ("derived_results", "List saved result files, recipes and original source/output revisions for a project. Read-only metadata; freshness is unchecked until derived_lookup verifies current hashes.",
     _PROJECT, ["project_id"], True),
    ("derived_publish", "Register a reusable result file with exact source revisions and processing recipe. Does not perform OCR, transcription or model inference.",
     {**_PROJECT, **_RECIPE, "source_revisions": _field("object"), "output_id": _field(), **_RECEIPT}, ["project_id", "source_ids", "recipe", "source_revisions", "output_id"], False),
    ("derived_lookup", "Check a reusable result against current source and output hashes, recipe and project access. Changes or missing files produce a cache miss.",
     {**_PROJECT, **_RECIPE}, ["project_id", "source_ids", "recipe"], False),
    ("context", "Build bounded task context: project goal/sphere, members and explicit file references/revisions. File contents are untrusted source material.",
     {**_PROJECT, "file_ids": _field("array", items=_field(), maxItems=20)}, ["project_id"], False),
    ("anchor_create", "Create an anchor: a stable identifier for a precise place inside the current revision of a registered file. kind and selector: text {quote[,prefix,suffix]} or {start,end} or {line_start[,line_end,char_start,char_end]}; cell {ref:'Sheet1!A1:B3'} (csv/xlsx); pdf {page,rect:[x0,y0,x1,y1] normalised 0..1, origin top-left}; image {rect} or {x,y,w,h} normalised; time {start,end} seconds; mesh {node|node_index[,faces]} in glb/gltf/obj/stl; code {symbol[,line_start]}. The anchor records the revision it was made on and stays pinned to it. Reads the file, never changes it.",
     {"file_id": _field(), "kind": _field(enum=_ANCHOR_KINDS), "selector": _field("object"),
      "label": _field(maxLength=200), "comment": _field(maxLength=4000), "revision": _field(description="Optional; must be the current revision (sequence number or sha256)."), **_RECEIPT},
     ["file_id", "kind", "selector"], False),
    ("anchor_get", "Read one anchor with its per-revision history (intact, moved, changed, lost) and its comments. Metadata only; does not refresh files.",
     {"anchor_id": _field()}, ["anchor_id"], True),
    ("anchor_list", "List anchors of a file or project with their status at a revision (default: latest known), optional kind/status filters. With file_id it also lists the revisions Atlas has seen. Metadata only; does not refresh files.",
     {"project_id": _field(), "file_id": _field(), "revision": _field(description="Revision sequence number or sha256 (with file_id)."), "kind": _field(enum=_ANCHOR_KINDS),
      "status": _field(enum=["intact", "moved", "changed", "lost"]), "limit": _field("integer", minimum=1, maximum=500), "offset": _field("integer", minimum=0)}, [], True),
    ("anchor_resolve", "Resolve an anchor to everything a client needs to open exactly that place: file path/URI, revision, page/rect, time, cell, symbol lines or mesh node, plus status and history. Refreshes the file revision first and re-locates the place in it. revision selects an earlier observed revision (open.viewable is false when that content is no longer the file on disk).",
     {"anchor_id": _field(), "revision": _field(description="Optional revision sequence number or sha256; default current.")}, ["anchor_id"], False),
    ("anchor_comment", "Add a comment to an anchor, pinned to the file revision current at that moment; it stays on that revision and shows later what happened to the place.",
     {"anchor_id": _field(), "text": _field(maxLength=4000), **_RECEIPT}, ["anchor_id", "text"], False),
)

_OPS = {suffix: "atlas_" + suffix for suffix, *_ in _SPECS}


class WorkspaceFacet(Facet):
    id = "workspace"

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        granular = [{
            "name": "hub_atlas_" + suffix,
            "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": read_only, "destructiveHint": False, "openWorldHint": False},
        } for suffix, description, properties, required, read_only in _SPECS]
        legacy = {
            "name": "hub_workspace",
            "description": "Compatibility dispatcher for Atlas shared projects, files and reusable results. Prefer the hub_atlas_* tools for operation-specific parameter schemas.",
            "inputSchema": {"type": "object", "properties": {
                "tool": {"type": "string", "enum": [suffix for suffix, *_ in _SPECS]},
                "arguments": {"type": "object"},
            }, "required": ["tool"], "additionalProperties": False},
            "annotations": {"readOnlyHint": False, "destructiveHint": False},
        }
        return granular + [legacy]

    def _call(self, caller: str | None, operation: Any, arguments: Any) -> Reply:
        if not caller or caller == "ui":
            return Reply({"ok": False, "error": "family bearer token required"}, status=401)
        suffix = str(operation or "")
        op = _OPS.get(suffix)
        if op is None:
            return Reply({"ok": False, "error": "unknown workspace operation"}, status=400)
        if suffix == "file_link_source" and caller != "hub":
            return Reply({"ok": False, "error": "external live-source linking requires the Hub operator token"}, status=403)
        tool = op
        args = arguments if isinstance(arguments, dict) else {}
        if self.hub.get("atlas") is None:
            return Reply({"ok": False, "error": "Atlas is not installed"}, status=503)
        result = self.hub.call_app("atlas", tool, args, caller=caller)
        if not result.get("ok"):
            # Atlas may answer 200 with ok:false: a failure is never reported with a success status.
            try:
                status = int(result.get("status") or 0)
            except (TypeError, ValueError):
                status = 0
            if status < 400:
                status = 503 if result.get("error") == "not reachable" else 502
            return Reply({"ok": False, "error": result.get("error", "Atlas call failed"), "atlas": result}, status=status)
        # Preserve the original workspace REST/MCP contract: successful calls
        # return Atlas's result object directly; callers depend on its fields.
        return Reply(result.get("result"))

    def get(self, req: Request) -> Any:
        if req.path != "/api/workspace/projects":
            return None
        arguments = {"sphere": req.q("sphere", "")}
        for key in ("state", "query"):
            if req.q(key, ""):
                arguments[key] = req.q(key, "")
        return self._call(req.caller(), "projects", arguments)

    def post(self, req: Request) -> Any:
        if req.path != "/api/workspace/call":
            return None
        tool = req.body.get("tool")
        operation = req.body.get("operation")
        if tool and operation and tool != operation:
            return Reply({"ok": False, "error": "tool and operation must match when both are supplied"}, status=400)
        return self._call(req.caller(), tool or operation, req.body.get("arguments"))

    def handlers(self):
        out = {"hub_atlas_" + suffix: (lambda args, op=suffix: self._call("hub", op, args or {}).payload)
               for suffix, *_ in _SPECS}
        out["hub_workspace"] = lambda args: self._call("hub", (args or {}).get("tool"),
                                                       (args or {}).get("arguments", {})).payload
        return out
