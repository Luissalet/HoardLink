"""Running a route of :mod:`materials_graph`: the conversions of the ``materials`` facet.

A conversion is an errand of :mod:`flows` with a ``material`` block (what it starts from, where it goes, the answers of
the person) and one step per tool of the route, plus one more when the result is saved in a format. ``flows`` keeps every
step's state on disk before and after it runs and calls back here for each step (:meth:`Runner.flow_step`), which

1. starts the app that holds the material and the one that takes it, when they are stopped;
2. takes the thing out of its app in the format the tool wants (or hands over its address) and fills the tool's arguments;
3. calls the tool, waits for its job when it answers with one, and reads the result where the manifest says it is.

What a step leaves in hand is a thing (``uri``) or a loose material (``type`` and a ``path`` or ``url``); it is the
``result`` of the step, so the next one, or a later resume, goes on from it. A tool that was called and whose answer was
lost is never called again on a guess: the step waits for ``confirm``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from typing import Any, Optional
from urllib.parse import quote

from .. import fam_materials as fm
from .. import fam_world as fw
from .order_plan import words_arg

logger = logging.getLogger("hoard_hub.materials")

TOOL_TIMEOUT_S = {"seconds": 180.0, "minutes": 1800.0, "hours": 6 * 3600.0}
JOB_TIMEOUT_S = {"seconds": 900.0, "minutes": 3 * 3600.0, "hours": 24 * 3600.0}
TELL_AFTER_S = 45.0


class Stopped(Exception):
    """The Hub is closing: the step is left where it is."""


class NoMaterial(Exception):
    """A material could not be had; the text says which and why."""


def clean_name(text: str) -> str:
    return re.sub(r'[<>:|?*/\\"\x00-\x1f]+', " ", text).strip()[:100] or "material"


def read_text(path: str) -> str:
    """A text file as it was written: UTF-8 (with or without its mark), UTF-16 with its mark, or the Windows one."""
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def named_by(record: Any, type_: str) -> dict[str, Any]:
    """The title a loose record gives itself and, for a passage, the thing it was taken from."""
    if not isinstance(record, dict) or fm.split_type(type_)[0] in ("table", "data"):
        return {}
    title = next((record[k] for k in ("title", "name") if isinstance(record.get(k), str) and record[k].strip()), "")
    out: dict[str, Any] = {"title": " ".join(title.split())[:200]} if title else {}
    ref = fm.parse_uri(record.get("uri")) if type_.startswith("quote") else None
    if ref is not None:
        out["origin"] = {"uri": ref.uri, "title": title, **({"revision": str(record["revision"])} if record.get("revision") else {})}
    return out


def titled(path: str, type_: str) -> str:
    """What a loose file is called: the heading a text opens with, else its name without the ending («el-faro.md» is «El faro»)."""
    if type_ == "text/markdown" and os.path.getsize(path) < 5_000_000:
        first = next((line.strip() for line in read_text(path).splitlines() if line.strip()), "")
        if first.startswith("# "):
            return first.strip("# *_").strip()[:120] or os.path.basename(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    if re.fullmatch(r"[^\W\d_]+([-_][^\W\d_]+)+", stem):
        stem = re.sub(r"[-_]", " ", stem)
        return stem[:1].upper() + stem[1:]
    return stem


def file_revision(path: str) -> str:
    try:
        info = os.stat(path)
        return f"f-{info.st_mtime_ns:x}-{info.st_size:x}"
    except OSError:
        return ""


def put(target: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    for part in parts[:-1]:
        target = target.setdefault(part, {})
    target[parts[-1]] = value


def web_source(value: Any) -> dict[str, str]:
    """Where a loose material was on the web: ``{url, title, author, site, published, license}``, only what is known."""
    if not isinstance(value, dict) or not re.match(r"^https?://\S+$", str(value.get("url") or "")):
        return {}
    return {k: " ".join(str(value[k]).split())[:1000 if k == "url" else 300] for k in ("url", "title", "author", "site", "published", "license")
            if isinstance(value.get(k), str) and value[k].strip()}


#: What a tool says to the agent about how to treat its answer, which is no reason for anything.
_WARNS = re.compile(r"no instrucciones|not instructions|datos de terceros|untrusted", re.I)


class Runner:
    def __init__(self, facet: Any):
        self.facet = facet
        self.hub = facet.hub
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self._again: set[str] = set()                                    # conversions that go on by another route

    @property
    def flows(self) -> Any:
        return self.hub.facet("flows")

    def join(self) -> None:
        for thread in list(self._threads.values()):
            thread.join(timeout=2.0)

    def lang(self, args: dict[str, Any]) -> str:
        lang = str(args.get("lang") or getattr(self.hub.config, "language", "") or "").lower()[:2]
        if lang not in ("es", "en"):
            from .config import system_language
            lang = system_language()
        return lang if lang in ("es", "en") else "es"

    # -- starting -------------------------------------------------------------------------------------------------------------
    def convert(self, args: dict[str, Any], *, by: str = "hub", offers: Optional[int] = None) -> dict[str, Any]:
        """Start a conversion: ``{uri | path | text | url | json, to | route, into?, title?, args?, project?, lang?}``. A ``uri`` may carry
        the moment of the story (``#at:``). ``offers`` puts the new one beside an older result, to be decided. A loose
        material may say the thing it came from (``origin: {uri, title?}``), and its receiver gets that address. ``say`` is what the
        person says about the result: it goes in the argument each tool has for words (:func:`order_plan.words_arg`)."""
        facet, reg = self.facet, self.facet.registry()
        if self.flows is None:
            return {"ok": False, "status": 503, "error": "errands are not available"}
        uri, into = str(args.get("uri") or "").strip(), str(args.get("into") or "").strip()
        given = args.get("args") if isinstance(args.get("args"), dict) else {}
        if uri:
            row = facet.look(uri, fresh=True)
            holder, kept = facet.holder(uri)
            row = row or kept
            ref = fm.parse_uri(row["uri"] if row else uri)
            if holder is None or ref is None:
                return {"ok": False, "status": 404, "reason": "unknown_app", "error": "no installed app owns that address"}
            start = {"uri": ref.uri, "app": ref.app, "kind": ref.kind, "id": ref.id, "type": holder.type, "title": (row or {}).get("title") or ref.id,
                     "revision": (row or {}).get("revision") or ""}
            world, at = self.hub.facet("world"), fw.split_moment(uri)[1]
            if world is not None and (row or {}).get("traits"):
                try:
                    moment, values = world.snapshot(row, at)
                except ValueError as exc:
                    return {"ok": False, "status": 400, "reason": "bad_moment", "error": str(exc)}
                start.update(at=moment, traits=values)
        else:
            start, problem = self._loose(args)
            if start is None:
                return {"ok": False, "status": 400, "reason": "bad_request", "error": problem}
            source = args.get("origin")
            if isinstance(source, dict) and fm.parse_uri(source.get("uri")):
                start["origin"] = {k: source[k] for k in ("uri", "title", "revision") if source.get(k)}
            if source := web_source(args.get("source")):
                start["source"] = source
            holder = reg.loose(start["type"])
        wanted, chosen = str(args.get("to") or "").strip(), str(args.get("route") or "").strip()
        spot = fm.parse_uri(into) if into else None
        if into and spot is None:
            return {"ok": False, "status": 400, "reason": "bad_into", "error": "into must be hoard://<app>/<kind>/<id>"}
        if chosen:
            try:
                route = reg.build(chosen)
            except (KeyError, ValueError):
                return {"ok": False, "status": 409, "reason": "route_gone", "error": "that route is no longer possible: ask for the routes again"}
            if route.start.thing != holder.thing or (holder.thing and route.start.key != holder.key) or (not holder.thing and route.start.base != holder.base):
                return {"ok": False, "status": 400, "reason": "other_start", "error": "that route starts from something else"}
            route.start = holder
        else:
            if not wanted and spot is None:
                return {"ok": False, "status": 400, "reason": "bad_request", "error": "to, route or into is required"}
            if wanted and not (fm.is_type(wanted) or wanted in reg.names or tuple(wanted.split("/", 1)) in reg.kinds):
                return {"ok": False, "status": 400, "reason": "bad_type", "error": f"{wanted!r} is not a type, an app or app/kind", "types": list(fm.TYPES)}
            found = reg.routes(holder, wanted, into=(spot.app, spot.kind) if spot else None, status=facet.status, trust=facet.trust(), limit=3)
            free = [r for r in found if not r.blocked]
            adds = reg.receivers(holder, wanted) if not free and wanted in reg.names else []
            if adds:
                kinds = ", ".join(dict.fromkeys(a["kind"] for a in adds))
                return {"ok": False, "status": 400, "reason": "needs_into", "adds": adds,
                        "error": f"{wanted} only adds it to something it already has ({kinds}): give into=hoard://{wanted}/<kind>/<id>"}
            if not free:
                return {"ok": False, "status": 409, "reason": "no_route", "error": f"nothing installed can turn that into {wanted or into}",
                        "blocked": [b for r in found for b in r.blocked]}
            route = free[0]
        for step in route.steps:
            if step.entry["into"] and (spot is None or (spot.app, spot.kind) != (step.app, step.entry["into"])):
                return {"ok": False, "status": 400, "reason": "needs_into", "error": f"into: the {step.app}/{step.entry['into']} that receives it is required"}
        shown = reg.describe(route, facet.status)
        say = str(args.get("say") or "").strip()[:4000]
        if say:
            given = {**{a["arg"]: say for s in route.steps for a in s.entry["asks"] if a["arg"] == words_arg(s.entry)}, **given}
        missing = [{**a, "app": s.app} for s in route.steps for a in s.entry["asks"] if a["required"] and given.get(a["arg"]) in (None, "") and a.get("default") is None]
        if missing:
            return {"ok": True, "id": None, "state": "needs_input", "asks": missing, "route": route.id, "to": wanted or shown["to"],
                    "from": {k: start[k] for k in ("uri", "path", "type", "title", "revision") if start.get(k)}}
        steps = self._steps(route)
        title, lang = " ".join(str(args.get("title") or "").split())[:200], self.lang(args)
        meta = {"start": start, "to": wanted or shown["to"], "route": route.id, "into": into, "title": title, "args": given, "lang": lang,
                "project": args.get("project"), "offers": offers, "by": by, "time": shown["time"], "does": shown["does"],
                **({"propose": True} if args.get("propose") is True else {}), **({"say": say} if say else {})}
        if chosen:
            meta["chosen"] = True
        if args.get("trial") is True:
            meta["trial"] = True
        if start.get("traits"):
            meta["reads"] = fw.reads_for(route.export or shown["to_type"], args.get("reads") or (route.steps[0].entry.get("reads") if route.steps else None))
        # Letters after the day: its folder is named so, and a long run of digits in a path reads as a card number to whoever hides them.
        flow_id = f"mat-{time.strftime('%Y%m%d')}-{''.join(secrets.choice('abcdefghijkmnpqrstuvwxyz') for _ in range(8))}"
        begun = self.flows.adopt({"flow_id": flow_id, "title": f"{title or start['title']} → {shown['to_label'][lang]}", "steps": steps}, {"material": meta})
        if not begun.get("ok"):
            return begun
        self.launch(flow_id)
        return self.conversion(flow_id)

    @staticmethod
    def _loose(args: dict[str, Any]) -> tuple[Optional[dict[str, Any]], str]:
        kind = str(args.get("type") or "").strip()
        if kind and not fm.is_type(kind):
            return None, f"{kind!r} is not a type"
        if args.get("path"):
            path = os.path.abspath(os.path.expanduser(str(args["path"])))
            if not os.path.isfile(path):
                return None, "that file is not there"
            type_ = kind if "/" in kind else fm.type_of_file(path)
            given = str(args.get("title") or "")
            start = {"path": path, "type": type_, "title": given if given and given != os.path.basename(path) else titled(path, type_),
                     "name": os.path.basename(path), "revision": file_revision(path)}
            if type_.endswith("/json") and os.path.getsize(path) < 2_000_000:   # a record says its own name, and a passage where it is from
                try:
                    record = json.loads(read_text(path))
                except ValueError:
                    record = None
                start.update({k: v for k, v in named_by(record, type_).items() if k != "title" or not args.get("title")})
            return start, ""
        if args.get("text"):
            text = str(args["text"])
            marked = re.search(r"^(#{1,6} |[-*] |\d+\. )|\*\*|\[.+\]\(", text, re.M)
            first = next((line.strip("# *").strip() for line in text.splitlines() if line.strip()), "")
            return {"text": text, "type": kind if "/" in kind else "text/markdown" if marked else "text/plain", "title": args.get("title") or first[:80] or "Texto",
                    "revision": ""}, ""
        if args.get("url"):
            if not re.match(r"^https?://\S+$", str(args["url"])):
                return None, "url must be a web address"
            return {"url": str(args["url"]), "type": "link/url", "title": args.get("title") or str(args["url"]), "revision": ""}, ""
        if isinstance(args.get("json"), (dict, list)):
            if "/" not in kind:
                return None, "json needs its type, such as expense/json"
            start = {"json": args["json"], "type": kind, "title": "", "revision": "", **named_by(args["json"], kind)}
            return {**start, **({"title": args["title"]} if args.get("title") else {})}, ""
        return None, "uri, path, text, url or json is required"

    def _steps(self, route: Any, prefix: str = "s") -> list[dict[str, Any]]:
        """The steps of a route as ``flows`` keeps them."""
        steps, previous = [], None
        for i, step in enumerate(route.steps, 1):
            steps.append({"id": f"{prefix}{i}", "app": step.app, "tool": step.tool, "via": self.facet.id, "needs": [previous] if previous else [],
                          "arguments": {"takes": step.takes, "entry": step.entry, "give": step.give, "step": step.id, "from": previous}})
            previous = f"{prefix}{i}"
        if route.export:
            steps.append({"id": f"{prefix}{len(steps) + 1}", "app": route.end.app, "tool": "family_material", "via": self.facet.id,
                          "needs": [previous] if previous else [], "arguments": {"export": route.export, "from": previous}})
        return steps

    def _another_way(self, flow: dict[str, Any]) -> bool:
        """What a route made cannot be had in the format asked for: take the next route, unless the person chose this one. What
        was made on the way stays in its app and is said (``left``)."""
        from .flows import validate
        meta, failed = flow["material"], next((s for s in flow["steps"] if s["status"] == "failed"), None)
        if failed is None or failed.get("reason") != "no_format" or meta.get("chosen") or meta.get("into") or len(meta.get("tried") or []) >= 3:
            return False
        reg, start = self.facet.registry(), meta["start"]
        held = self.facet.holder(start["uri"])[0] if start.get("uri") else reg.loose(start["type"])
        tried = [*(meta.get("tried") or []), meta["route"]]
        found = reg.routes(held, meta["to"], status=self.facet.status, trust=self.facet.trust(), limit=5) if held else []
        route = next((r for r in found if not r.blocked and r.id not in tried and not any(s.lacks or any(a["required"] for a in s.entry["asks"]) for s in r.steps)), None)
        if route is None:
            return False
        fresh, error = validate({"flow_id": flow["flow_id"], "title": flow.get("title") or "", "steps": self._steps(route, f"r{len(tried)}s")})
        if fresh is None:
            logger.warning("no second way for %s: %s", flow["flow_id"], error)
            return False
        for step in fresh["steps"]:
            step["via"] = self.facet.id
        shown = reg.describe(route, self.facet.status)
        made = [{k: s["result"].get(k) for k in ("uri", "title", "app")} for s in flow["steps"] if s["status"] == "done" and (s.get("result") or {}).get("uri")]
        meta.update(tried=tried, route=route.id, left=[*(meta.get("left") or []), *made], time=shown["time"], does=shown["does"])
        flow["steps"] = fresh["steps"]
        self.flows._save(flow)
        self._again.add(flow["flow_id"])
        return True

    def launch(self, flow_id: str, confirm: Optional[list[str]] = None) -> None:
        def work() -> None:
            try:
                self.flows.run(flow_id, confirm)
                while flow_id in self._again:
                    self._again.discard(flow_id)
                    self.flows.run(flow_id)
            except Exception:  # noqa: BLE001
                if not self.facet.closing.is_set():
                    logger.exception("conversion %s stopped", flow_id)
            finally:
                self._threads.pop(flow_id, None)
        with self._lock:
            if flow_id in self._threads:
                return
            thread = self._threads[flow_id] = threading.Thread(target=work, name=f"convert-{flow_id}", daemon=True)
            thread.start()

    def go_on(self) -> None:
        """After a restart: go on with the conversions that were running. A step whose tool had been called and whose
        answer was lost waits for the person, as any errand does."""
        if self.flows is None or self.facet.closing.is_set():
            return
        try:
            for flow in self.flows.stored("material"):
                states = {s["status"] for s in flow["steps"]}
                if states & {"running", "waiting"} and not states & {"failed", "needs_confirm"} and time.time() - (flow.get("updated") or 0) < 2 * 86400:
                    self.launch(flow["flow_id"])
        except Exception:  # noqa: BLE001
            logger.exception("could not go on with the conversions")

    # -- looking ----------------------------------------------------------------------------------------------------------------
    def conversion(self, flow_id: Any) -> dict[str, Any]:
        flow = self.flows._get(str(flow_id or "")) if self.flows else None
        if flow is None or not flow.get("material"):
            return {"ok": False, "status": 404, "reason": "unknown", "error": f"no conversion {flow_id}"}
        meta, view = flow["material"], self.flows.view(flow)
        names, steps, asks = self.facet.registry().names, [], []
        for s in flow["steps"]:
            entry = s["arguments"].get("entry") or {}
            row = {"id": s["id"], "app": s["app"], "app_name": names.get(s["app"], s["app"]), "tool": s["tool"], "state": s["status"],
                   "does": entry.get("does") or {"es": "Lo guarda en el formato pedido", "en": "Saves it in the format asked"}}
            row.update({k: s[k] for k in ("phase", "error") if s.get(k)})
            row.update({k: fm.iso(s[k]) for k in ("started", "finished") if s.get(k)})
            asks += [{**a, "app": s["app"]} for a in s.get("asks") or []]
            steps.append(row)
        state = view["state"]
        if state == "failed" and asks:
            state = "needs_input"
        elif state in ("pending", "paused"):
            state = "running" if flow["flow_id"] in self._threads else "waiting"
        out = {"ok": True, "id": flow["flow_id"], "state": state, "title": flow.get("title") or "", "to": meta["to"], "route": meta["route"],
               "from": {k: meta["start"][k] for k in ("uri", "path", "url", "type", "title", "revision") if meta["start"].get(k)}, "done": view["completed"],
               "total": view["total"], "time": meta.get("time"), "by": meta.get("by") or "hub", "steps": steps, "result": None, "created": fm.iso(flow.get("created")), "updated": fm.iso(flow.get("updated"))}
        if meta.get("left"):
            out["left"] = meta["left"]
        if meta.get("trial"):
            out["trial"] = True
        if asks:
            out["asks"] = asks
        if state in ("failed", "needs_confirm", "needs_input"):
            out["error"] = next((s["error"] for s in steps if s.get("error")), "")
        if state == "done":
            out["result"] = self._result_view(flow["flow_id"], flow["steps"][-1].get("result") or {})
        return out

    def _result_view(self, flow_id: str, result: dict[str, Any]) -> dict[str, Any]:
        out = {k: result[k] for k in ("uri", "type", "title", "path", "text", "url", "name", "revision", "app", "kind") if result.get(k) not in (None, "")}
        if result.get("uri"):
            opener = self.hub.facet("open_uri")
            try:
                found = opener.resolve(result["uri"], lookup_memory=False) if opener else {}
            except Exception:  # noqa: BLE001
                found = {}
            if found.get("url"):
                out["open"] = found["url"]
        elif result.get("path"):
            out["open"] = f"/api/materials/convert/file?id={quote(flow_id, safe='')}"
        elif result.get("url"):
            out["open"] = result["url"]
        return out

    def conversions(self, limit: int = 20) -> dict[str, Any]:
        rows = self.flows.stored("material")[:max(1, min(200, int(limit or 20)))] if self.flows else []
        return {"ok": True, "conversions": [self.conversion(f["flow_id"]) for f in rows]}

    def resume(self, args: dict[str, Any]) -> dict[str, Any]:
        """Go on with a conversion: ``{id, args?, confirm?}``. ``args`` answers what it asked for; ``confirm: true`` calls
        again a tool whose answer was lost."""
        flow_id = str(args.get("id") or "")
        flow = self.flows._get(flow_id) if self.flows else None
        if flow is None or not flow.get("material"):
            return {"ok": False, "status": 404, "reason": "unknown", "error": f"no conversion {flow_id}"}
        ending = self._threads.get(flow_id)
        if ending is not None and flow_id not in self.flows._running:    # its last run is closing: let it, then go on
            ending.join(timeout=5.0)
            flow = self.flows._get(flow_id) or flow
        if flow_id not in self._threads:
            if isinstance(args.get("args"), dict) and args["args"]:
                flow["material"]["args"] = {**(flow["material"].get("args") or {}), **args["args"]}
                for step in flow["steps"]:                                # refused for want of this answer: now it can be asked again
                    if step["status"] == "failed":
                        step["retryable"] = True
                self.flows._save(flow)
            confirm = [s["id"] for s in flow["steps"] if s["status"] in ("needs_confirm", "running")] if args.get("confirm") is True else \
                args.get("confirm") if isinstance(args.get("confirm"), list) else None
            self.launch(flow_id, confirm)
        return self.conversion(flow_id)

    def wait(self, flow_id: str, seconds: float) -> dict[str, Any]:
        thread = self._threads.get(flow_id)
        if thread is not None and seconds > 0:
            thread.join(timeout=min(110.0, seconds))
        return self.conversion(flow_id)

    # -- one step (called by flows) ------------------------------------------------------------------------------------------------
    def flow_step(self, flow: dict[str, Any], step: dict[str, Any], results: dict[str, Any], mark: Any) -> dict[str, Any]:
        """Run one step: ``{status: "done", result}``, ``{status: "failed", error, retryable}`` or ``{status: "lost", error}``
        when the tool was called and nobody knows whether it did it. ``mark(**fields)`` keeps fields of the step on disk."""
        meta, args = flow["material"], step["arguments"]
        held = results[args["from"]] if args.get("from") else meta["start"]
        started = time.perf_counter()
        for app in dict.fromkeys(a for a in (held.get("app") if held.get("uri") else None, step["app"]) if a):
            why = self._ensure_running(app)
            if why:
                return {"status": "failed", "error": why, "retryable": True}
        if args.get("export"):
            got = self.facet.take(held["uri"], args["export"])
            maker = next((s["arguments"].get("step") for s in flow["steps"] if s["id"] == args.get("from")), None)
            missing = got.get("reason") in ("no_format", "not_found")
            if maker and (got.get("ok") or missing):
                self.facet.record(f"{maker}>{args['export']}", bool(got.get("ok")), (time.perf_counter() - started) * 1000, str(got.get("error") or ""))
            if maker:
                mark(reason="no_format" if missing else None)
            if not got.get("ok"):
                return {"status": "failed", "error": got.get("error") or "could not be saved", "retryable": True}
            return {"status": "done", "result": self._material(flow, got, held)}
        entry = args["entry"]
        if step.get("job"):                                              # it was waiting for a job when it was cut
            return self._collect(flow, step, held, step["job"], started, mark, again=True)
        try:
            known = self._known(flow, held, args)
            sent = fm.fill(entry["args"], known)
        except KeyError as exc:
            return {"status": "failed", "error": f"there is no {exc.args[0]} to give to {step['tool']}", "retryable": False}
        except NoMaterial as exc:
            return {"status": "failed", "error": str(exc), "retryable": True}
        answers = meta.get("args") or {}
        for ask in entry["asks"]:
            value = answers.get(ask["arg"], ask.get("default"))
            if value not in (None, ""):
                put(sent, ask["arg"], value)
        if entry.get("handoff"):
            asks = self._payload(step, sent, known, answers)
            if asks:
                mark(asks=asks)
                return {"status": "failed", "error": "it needs: " + ", ".join(a["arg"] for a in asks), "retryable": True}
        props = self.flows.properties(step["app"], step["tool"])
        asked = {a["arg"] for a in entry["asks"]}
        for key, value in answers.items():                               # an argument the tool declares, given by name
            if key in props and key not in asked and key not in entry["args"] and value not in (None, ""):
                sent.setdefault(key, value)
        told = words_arg(entry, props) if meta.get("say") else None
        if told and fm.pick(sent, told) in (None, ""):
            put(sent, told, meta["say"])
        for key, value in (("v", 1), ("flow_id", flow["flow_id"]), ("request_id", step["request_id"])):
            if key in props:
                sent.setdefault(key, value)
        if meta.get("propose") and entry["into"]:                        # the change waits inside the thing until the person keeps it
            sent["_mode"] = "propose"
        mark(phase="sent", sent_request_id=sent.get("request_id") == step["request_id"], asks=None)
        answer, error = self.flows._call(step["app"], step["tool"], sent, timeout=TOOL_TIMEOUT_S[entry["time"]],
                                         reason=f"{entry['does']['es']}: {held.get('title') or ''}"[:200], session=flow["flow_id"])
        if error is not None:
            from .flows import never_arrived
            self.facet.record(args["step"], False, (time.perf_counter() - started) * 1000, error)
            if never_arrived(error) or error.startswith("refused:") or "module_disabled" in error:
                return {"status": "failed", "error": error, "retryable": True}
            return {"status": "lost", "error": error}
        return self._collect(flow, step, held, answer, started, mark)

    def flow_answer(self, flow: dict[str, Any], step: dict[str, Any], results: dict[str, Any], answer: Any, mark: Any) -> dict[str, Any]:
        """The receiver remembers the request whose answer was lost: go on from what it says."""
        args = step["arguments"]
        held = results[args["from"]] if args.get("from") else flow["material"]["start"]
        return self._collect(flow, step, held, answer, time.perf_counter(), mark)

    def _ensure_running(self, app_id: str) -> Optional[str]:
        """Start the app a step needs; the reason when it cannot be."""
        if self.hub.guest(app_id) is not None:                   # its own tool opens it
            return None
        app = self.facet.host(app_id)
        if app is None:
            return f"{app_id} is not installed"
        if self.facet.elsewhere(app) is not None or app.port in self.facet.read_ports():
            return None
        if not app.launchable:
            return f"{app.name} is stopped and cannot be started from here: {app.launch_reason}"
        started = self.hub.start(app.id, wait=True)
        self.facet.read_ports()
        if not started.get("ok"):
            return f"{app.name} did not start: {started.get('error') or 'unknown reason'}"
        return f"{app.name} is still starting" if started.get("ready") is False else None

    def _collect(self, flow: dict[str, Any], step: dict[str, Any], held: dict[str, Any], answer: Any, started: float, mark: Any, again: bool = False) -> dict[str, Any]:
        """Wait for the job when there is one, and read the result where the manifest says it is."""
        args = step["arguments"]
        entry, wait, job = args["entry"], args["entry"].get("wait"), None

        def failed(error: str, retryable: bool) -> dict[str, Any]:
            self.facet.record(args["step"], False, (time.perf_counter() - started) * 1000, error)
            return {"status": "failed", "error": error, "retryable": retryable}
        if wait:
            job = answer if again else fm.pick(self._plain(answer), wait["job"])
            if job not in (None, ""):
                if not again:                                            # a tool may say what it will make before it is made: a production and its render
                    mark(first=self._named(self._plain(answer), entry["gives"][args["give"]]))
                mark(phase="waiting", job=job)
                answer, error = self._job(step["app"], wait, job, JOB_TIMEOUT_S[entry["time"]])
                mark(job=None)
                if error:
                    return failed(error, True)
        give, first = entry["gives"][args["give"]], step.pop("first", None)
        try:
            named = self._named(self._plain(answer), give) if first else None
            # What the job says of itself has its own id: that is not what it made.
            if first and (named is None or job not in (None, "") and str(named.get("id")) == str(job) and str(first.get("id")) != str(job)):
                answer, give = first, {**give, "id": ["id"], "uri": ["uri"]}
            result = self._result(flow, step, held, answer, give)
        except NoMaterial as exc:
            return failed(str(exc), False)
        self.facet.record(args["step"], True, (time.perf_counter() - started) * 1000)
        return {"status": "done", "result": result}

    @staticmethod
    def _plain(answer: Any) -> Any:
        from .search import _unwrap
        return _unwrap(answer)

    def _job(self, app: str, wait: dict[str, Any], job: Any, limit: float) -> tuple[Any, Optional[str]]:
        until, silent = time.monotonic() + limit, 0
        done, failed = {s.lower() for s in wait["done"]}, {s.lower() for s in wait["failed"]}
        every = min(0.5, wait["every_s"])
        while time.monotonic() < until:
            if self.facet.closing.wait(every):
                raise Stopped()
            every = min(wait["every_s"], every * 1.6)
            answer, error = self.flows._call(app, wait["tool"], fm.fill(wait["args"], {"job": job}), timeout=30.0)
            if error:
                silent += 1
                if silent > 20:
                    return None, "La app ha dejado de contestar mientras lo hacía / The app stopped answering while it made it"
                continue
            silent, answer = 0, self._plain(answer)
            state = str(fm.pick(answer, wait["state"]) or "").lower()
            if state in done:
                return answer, None
            if state in failed:
                said = fm.pick(answer, ["error", "job.error", "message", "job.message", "detail"])
                if isinstance(said, dict):                                # {code, message, message_es}: what it says, not how it is kept
                    said, es = (str(said.get(k) or "").replace(" / ", "/").strip() for k in ("message", "message_es"))
                    said = f"{es} / {said}" if es and said else es or said
                return None, str(said) if said else f"No ha salido ({state}) / It did not come out ({state})"
        return None, "Ha tardado demasiado / It took too long"

    def _known(self, flow: dict[str, Any], held: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        """What the marks of ``args`` stand for."""
        meta, entry = flow["material"], args["entry"]
        origin = held if held.get("uri") else held.get("origin") or {}
        title = meta.get("title") or held.get("title") or origin.get("title") or ""
        spot = fm.parse_uri(meta.get("into") or "")
        known: dict[str, Any] = {"title": title, "uri": origin.get("uri"), "id": held.get("id") if held.get("uri") else None, "revision": origin.get("revision"),
                                 "into": spot.id if spot else None, "lang": meta.get("lang"), "project": meta.get("project"),
                                 "origin": {"uri": origin["uri"], "revision": str(origin.get("revision") or "")} if origin.get("uri") else None}
        if source := meta["start"].get("source"):
            known.update(source=source, source_url=source["url"], author=source.get("author"), license=source.get("license"))
        asked = fm.marks_in(entry["args"])
        if "folder" in asked:                                            # where a tool may leave what it makes, away from the source
            known["folder"] = self.facet.room(flow["flow_id"])
        marks = asked & fm.CONTENT_MARKS
        if not marks:
            return known
        got = held
        if held.get("uri"):
            # The format the route chose, or another the tool takes: not every thing of a kind can be had in all of them.
            whole = held["uri"] + (f"#at:{held['at']['id']}" if held.get("at") else "")
            got = self.facet.take(whole, args["takes"])
            if got.get("reason") in ("no_format", "not_found"):
                holder, _ = self.facet.holder(held["uri"])
                for wanted in self.facet.registry().ways_in(holder, entry) if holder else []:
                    if wanted != args["takes"] and (another := self.facet.take(whole, wanted)).get("ok"):
                        got = another
                        break
            if not got.get("ok"):
                raise NoMaterial(f"{held.get('title') or held['uri']}: {got.get('error') or 'could not be taken out'}")
        type_ = got.get("type") or args["takes"]
        name = got.get("name") or (os.path.basename(got["path"]) if got.get("path") else f"{clean_name(title)}.{fm.suffix_of(type_)}")
        written = self._written_as(type_, entry["types"]) if "path" in marks else ""
        if written:                                                      # a text file, not a record or an extension the tool does not read
            got = {"text": self._text(got, type_) or ""}
            type_, name = written, f"{os.path.splitext(name)[0]}.{fm.suffix_of(written)}"
        known.update(type=type_, format=fm.split_type(type_)[1], name=name)
        if "path" in marks:
            known["path"] = got.get("path") or self.facet.save(flow["flow_id"], name, fm.raw_bytes(got))
        if "text" in marks:
            known["text"] = self._text(got, type_)
        if "url" in marks:
            known["url"] = got.get("url")
        if "json" in marks:
            known["json"] = got.get("json")
            if known["json"] is None:
                try:
                    known["json"] = json.loads(self._text(got, type_) or "null")
                except ValueError:
                    raise NoMaterial("the file does not hold JSON") from None
        return known

    @staticmethod
    def _written_as(type_: str, asked: list[str]) -> str:
        """The text a passage, a program or some subtitles are handed over as where only a plainer text is asked ("" when it goes as it is)."""
        kind = fm.split_type(type_)[0]
        if kind not in ("quote", "code", "text") or any(t in (kind, type_) for t in asked):
            return ""
        near = next((t for t in asked if fm.fits(type_, t) and fm.split_type(t)[0] == "text"), "")
        if not near:
            return ""
        if kind == "quote" and ("text" in asked or "text/markdown" in asked):
            return "text/markdown"
        return near if "/" in near else "text/plain"

    @staticmethod
    def _text(got: dict[str, Any], type_: str) -> Optional[str]:
        body = got.get("json")
        if got.get("path"):
            text = read_text(got["path"])
            if not type_.startswith("quote"):
                return text
            try:
                body = json.loads(text)
            except ValueError:
                return text
        elif got.get("text") is not None:
            return got["text"]
        if body is None:
            return got.get("url")
        if type_.startswith("quote") and isinstance(body, dict) and body.get("text"):
            source = body.get("title") or body.get("uri") or ""
            return f"{body['text']}\n\n({source})" if source else str(body["text"])
        return json.dumps(body, ensure_ascii=False, indent=1)

    def _payload(self, step: dict[str, Any], sent: dict[str, Any], known: dict[str, Any], given: dict[str, Any]) -> list[dict[str, Any]]:
        """Fill the ``payload`` of a receiver declared as a handoff; what is left for the person to say."""
        from .handoffs import compose
        try:
            catalogue = self.hub.app_tools(step["app"])
        except Exception:  # noqa: BLE001
            catalogue = {}
        tool = next((t for t in catalogue.get("tools") or [] if isinstance(t, dict) and t.get("name") == step["tool"]), None)
        if tool is None:
            return []
        payload, asks = dict(sent.get("payload") or {}), []
        for f in compose(tool, payload)["fields"]:
            name, default = f["name"], f.get("default")
            if name in given:
                payload[name] = given[name]
            elif isinstance(default, str) and default.startswith("$"):
                if default == "$url" and not known.get("url") and known.get("uri"):
                    known["url"] = self.facet.take(known["uri"], "link/url").get("url")
                if known.get(default[1:]) not in (None, ""):
                    payload[name] = known[default[1:]]
                elif f["required"]:
                    asks.append(f)
            elif f["type"] == "ref" and f["required"]:
                payload[name] = known.get("origin")
            elif f["required"] and default is None:
                asks.append(f)
        sent["payload"] = payload
        return [{"arg": f["name"], "label": {"es": f.get("title") or f["name"], "en": f.get("title") or f["name"]}, "required": True, "type": f["type"],
                 **({"options": f["enum"]} if f.get("enum") else {}), **({"description": f["description"]} if f.get("description") else {})} for f in asks]

    @staticmethod
    def _named(answer: Any, give: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The thing an answer names, or None: ``{id}`` or ``{uri}``."""
        found = {k: v for k in ("uri", "id") if give.get("kind") and give.get(k) and (v := fm.pick(answer, give[k])) not in (None, "")}
        return found or None

    def _result(self, flow: dict[str, Any], step: dict[str, Any], held: dict[str, Any], answer: Any, give: dict[str, Any]) -> dict[str, Any]:
        """What a step leaves in hand, from its tool's answer."""
        answer, app, tool = self._plain(answer), step["app"], step["tool"]
        title = fm.pick(answer, give["title"]) if give.get("title") else None
        revision = fm.pick(answer, give["revision"]) if give.get("revision") else None
        if give.get("kind"):
            uri = flow["material"].get("into") if give.get("into") is True else fm.pick(answer, give["uri"]) if give.get("uri") else None
            if not uri and give.get("id"):
                found = fm.pick(answer, give["id"])
                uri = fm.uri_of(app, give["kind"], found) if found not in (None, "") else None
            ref = fm.parse_uri(uri)
            if ref is None:
                raise NoMaterial(self._nothing(answer, tool, give["kind"], give.get("id") or give.get("uri")))
            row = self.facet.look(ref.uri, fresh=True) or {}
            return {"uri": row.get("uri") or ref.uri, "app": ref.app, "kind": ref.kind, "id": ref.id, "origin": self._origin(held),
                    "type": row.get("type") or self.facet.registry().type_of_kind(ref.app, ref.kind),
                    "title": str(title or row.get("title") or flow["material"].get("title") or held.get("title") or ref.id),
                    "revision": str(row.get("revision") or revision or "")}
        got: dict[str, Any] = {"type": give["type"], "title": title or flow["material"].get("title") or held.get("title"), "revision": revision}
        for place in ("path", "text", "url", "json"):
            value = fm.pick(answer, give[place]) if give.get(place) else None
            if value in (None, ""):
                continue
            if place == "url" and isinstance(value, str) and value.startswith("/") and not give["type"].startswith("link"):
                code, _, raw = self.facet.fetch(app, value, timeout=600.0)
                if code != 200:
                    raise NoMaterial(f"{tool} answered, but {value} could not be fetched ({code})")
                got["path"] = self.facet.save(flow["flow_id"], f"{clean_name(str(got['title'] or 'material'))}.{fm.suffix_of(give['type'])}", raw)
                break
            if place == "path":
                value = str(value)
                if not os.path.isabs(value) or not os.path.isfile(value):
                    data_dir = getattr(self.hub.get(app), "data_dir", "") or ""
                    inside = os.path.join(data_dir, value) if data_dir and not os.path.isabs(value) else ""
                    if not inside or not os.path.isfile(inside):
                        raise NoMaterial(f"{tool} answered, but the file it names is not there: {value}")
                    value = inside
                real = fm.type_of_file(value)
                if fm.split_type(real)[0] == fm.split_type(give["type"])[0]:
                    got["type"] = real                                   # declared as wav and made as mp3: the file is right
            got[place] = value
            break
        else:
            raise NoMaterial(self._nothing(answer, tool, give["type"], next((give[p] for p in ("path", "text", "url", "json") if give.get(p)), "")))
        return self._material(flow, got, held)

    @staticmethod
    def _nothing(answer: Any, tool: str, what: str, where: Any) -> str:
        """The app did its part and made nothing: what it says about it, or where the result was expected."""
        said = answer if isinstance(answer, dict) else {}
        why = next((" ".join(str(said[k]).split()) for k in ("message", "error", "note", "hint", "reason", "detail", "warning") if isinstance(said.get(k), str) and said[k].strip() and not _WARNS.search(said[k])), "")
        if not why and any(_WARNS.search(v) for v in said.values() if isinstance(v, str)):
            return "Lo ha leído y no ha encontrado nada que sacar / It read it and found nothing to take out"
        if re.search(r"\s", why):
            return why[:300]
        if any(isinstance(v, str) and v == "no_model" for part in (said, *(v for v in said.values() if isinstance(v, dict))) for v in part.values()):
            return "Para leer esto hace falta el modelo de lenguaje, que ahora no contesta / Reading this takes the language model, which does not answer now"
        logger.info("%s answered%s, but its answer has no %s at %s", tool, f" «{why}»" if why else "", what, where)
        return "No ha sacado nada de ahí / It took nothing out of it"

    @staticmethod
    def _origin(held: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The nearest thing a material came out of."""
        return {k: held.get(k) for k in ("uri", "revision", "title")} if held.get("uri") else held.get("origin")

    def _material(self, flow: dict[str, Any], got: dict[str, Any], held: dict[str, Any]) -> dict[str, Any]:
        """A loose material as a step's result: texts and data go to a file, so the errand stays small."""
        out = {k: got[k] for k in ("type", "title", "name", "revision", "path", "url") if got.get(k)}
        out["origin"], out["title"] = self._origin(held), str(out.get("title") or held.get("title") or "")
        if out.get("path"):
            out.setdefault("name", os.path.basename(out["path"]))
        elif got.get("text") is not None or got.get("json") is not None:
            name = got.get("name") or f"{clean_name(out['title'])}.{fm.suffix_of(out['type'])}"
            out.update(path=self.facet.save(flow["flow_id"], name, fm.raw_bytes(got)), name=name)
            if isinstance(got.get("text"), str) and len(got["text"]) <= 4000:
                out["text"] = got["text"]
        return out

    # -- when an errand ends ----------------------------------------------------------------------------------------------------------
    def flow_finished(self, flow: dict[str, Any]) -> None:
        """Called by ``flows`` when a run of an errand ends: keep where each result came from, and say so."""
        meta = flow.get("material")
        if not meta or meta.get("recorded") or self.facet.closing.is_set() or self._another_way(flow) or meta.get("trial"):
            return                                                       # a trial is nobody's result until it is kept (can_trial.py)
        shown = self.conversion(flow["flow_id"])
        if shown.get("state") != "done":
            if shown.get("state") in ("failed", "needs_input", "needs_confirm"):
                self.hub.events.emit("materials.failed", {"id": flow["flow_id"], "title": flow.get("title"), "state": shown["state"], "error": shown.get("error")})
                self._tell(flow, shown)
            return
        source, last = meta["start"], None
        options = json.dumps({k: meta.get(k) for k in ("title", "args", "lang", "project", "to") if meta.get(k)}, ensure_ascii=False)
        near = {k: (source if source.get("uri") else source.get("origin") or {}).get(k) or "" for k in ("uri", "revision", "title")}
        columns = ("flow_id, result_uri, result_path, result_type, result_title, result_rev, app, into_uri, ts, source_uri, source_path, source_title, source_rev, "
                   "route, options, whole, source_at, reads, used, offer, offers")
        insert = f"INSERT INTO made({columns}) VALUES({','.join('?' * 21)})"
        reads = meta.get("reads") or []
        world = (json.dumps(source["at"], ensure_ascii=False) if source.get("at") else "", json.dumps(reads), json.dumps(fw.only(source["traits"], reads), ensure_ascii=False)) \
            if source.get("traits") else ("", "", "")
        for step in flow["steps"]:
            result, final = step.get("result") or {}, step is flow["steps"][-1]
            if not final and not result.get("uri"):
                continue
            if self.hub.guest(str(result.get("app") or "")) is not None:      # a scene that was given a piece is not made from it
                continue
            into = meta.get("into") if (step["arguments"].get("entry") or {}).get("into") else ""
            row = (flow["flow_id"], result.get("uri") or "", result.get("path") or "", result.get("type") or "data", result.get("title") or "",
                   result.get("revision") or "", result.get("app") or step["app"], into or "", time.time())
            if final:
                last = self.facet.write(insert, (*row, source.get("uri") or "", source.get("path") or "", source.get("title") or "", source.get("revision") or "",
                                                 meta["route"], options, 1, *world, "pending" if meta.get("offers") else "", meta.get("offers")))
            if near["uri"] and (not final or near["uri"] != source.get("uri")) and result.get("uri") != near["uri"]:
                self.facet.write(insert, (*row, near["uri"], "", near["title"], near["revision"], "", "{}", 0, "", "", "", "", None))
            if result.get("uri"):
                near = {k: result.get(k) or "" for k in ("uri", "revision", "title")}
        if meta.get("replaces") and last:                                 # an errand of before there were offers
            self.facet.write("UPDATE made SET replaced_by=? WHERE id=?", (last, meta["replaces"]))
        meta["recorded"] = True
        self.flows._save(flow)
        result, refs = shown["result"] or {}, self.hub.facet("refs")
        if refs is not None and source.get("uri") and result.get("uri") and source["uri"] != result["uri"]:
            refs.link(source["uri"], result["uri"], "made_into", from_label=source.get("title") or "", to_label=result.get("title") or "")
        if source.get("traits") or meta.get("offers"):
            self.hub.events.emit("world.offer" if meta.get("offers") else "world.changed", {"source": source["uri"], "what": "made", "title": source.get("title"), "id": last,
                                                                                           "result": result.get("uri") or result.get("path"), "type": result.get("type")})
        if result.get("uri") and (page := (source.get("source") or {}).get("url") or source.get("url")):
            self.facet.on_web(result["uri"], [{"url": page, "how": "made"}], keep=True)
        self.hub.events.emit("materials.converted", {"id": flow["flow_id"], "title": flow.get("title"), "from": source.get("uri") or source.get("path"),
                                                     "result": result.get("uri") or result.get("path") or result.get("url"), "type": result.get("type"), "app": result.get("app")})
        self._tell(flow, shown)

    def _tell(self, flow: dict[str, Any], shown: dict[str, Any]) -> None:
        """Tell the person only what they are not looking at any more: what took a while."""
        notify = self.hub.facet("notify")
        if notify is None or time.time() - (flow.get("created") or time.time()) < TELL_AFTER_S:
            return
        if str(flow["material"].get("by") or "").startswith("shortcut:"):
            return                                                       # its shortcut says it
        es = self.lang(flow["material"]) == "es"
        body = {"failed": ("No ha salido: " if es else "It did not come out: ") + str(shown.get("error") or ""),
                "needs_input": "Falta un dato para seguir" if es else "One detail is missing to go on",
                "needs_confirm": "Se perdió la respuesta: confirma si se repite" if es else "The answer was lost: confirm whether to repeat it",
                "done": "Ya está hecho" if es else "It is done"}[shown["state"]]
        result = shown.get("result") or {}
        link = str(result.get("open") or "")
        try:
            notify.send(str(flow.get("title") or ""), body, app=result.get("app") or flow["steps"][-1]["app"], url=link if link.startswith("http") else "",
                        group="materials", dedupe_key=f"materials:{flow['flow_id']}:{shown['state']}")
        except Exception:  # noqa: BLE001
            logger.exception("could not tell the person")


__all__ = ["Runner", "Stopped", "NoMaterial", "clean_name", "file_revision"]
