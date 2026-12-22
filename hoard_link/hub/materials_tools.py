"""The materials as an agent reads them.

The Hub's page gets every field in both languages; an agent pays for each letter. These are the same answers in one
language and without what is empty (``full: true`` gives everything), plus three things that save calls: an address
whose kind was guessed is put right, several things or several results go in one ``hub_convert``, and when no way is
declared the answer says what the thing can become and which tools come close.
"""

from __future__ import annotations

import time
from typing import Any, Optional

from .. import fam_materials as fm
from .agent_call import lean

_DONE = ("done",)


def language(facet: Any, a: dict[str, Any]) -> str:
    if a.get("lang") in ("es", "en"):
        return a["lang"]
    return "en" if str(getattr(getattr(facet.hub, "config", None), "language", "") or "").lower().startswith("en") else "es"


def _said(text: Any, lang: str) -> str:
    if isinstance(text, dict):
        return str(text.get(lang) or text.get("en") or text.get("es") or "")
    return str(text or "")


def address(facet: Any, uri: Any) -> tuple[Any, Optional[dict[str, Any]]]:
    """``(uri, None)``, with the kind put right when only that was wrong; or ``(uri, error)`` that names the app's kinds."""
    ref = fm.parse_uri(uri)
    if ref is None:
        return uri, None
    reg = facet.registry()
    kinds = {kind: label for (app, kind), label in reg.kinds.items() if app == ref.app}
    if not kinds or ref.kind in kinds:
        return uri, None

    def known() -> Optional[str]:
        tail = ref.uri.split(f"/{ref.kind}/", 1)[-1]
        rows = facet.rows("SELECT uri FROM things WHERE app=? AND substr(uri, -length(?))=? LIMIT 2", (ref.app, "/" + tail, "/" + tail))
        return rows[0]["uri"] if len(rows) == 1 else None

    right = known()
    if right is None and facet.status(ref.app)["running"]:
        facet.refresh(ref.app)
        right = known()
    if right is not None:
        return right, None
    return uri, {"ok": False, "code": "unknown_kind", "error": f"{ref.app} has nothing called '{ref.kind}'", "kinds": sorted(kinds)}


# -- short rows ----------------------------------------------------------------------------------------------------
def thing(row: dict[str, Any]) -> dict[str, Any]:
    made = row.get("made_from") if isinstance(row.get("made_from"), dict) else {}
    project = row.get("project") if isinstance(row.get("project"), dict) else {}
    return lean({"uri": row["uri"], "title": row.get("title"), "type": row.get("type"), "summary": row.get("summary"), "updated": row.get("updated"),
                 "project": project.get("title"), "from": made.get("uri") or made.get("title"), "outdated": made.get("outdated") or None,
                 "stale_results": row.get("stale") or None})


def route(row: dict[str, Any], lang: str) -> dict[str, Any]:
    steps = row.get("steps") or []
    gives = (steps[-1].get("gives") if steps else "") or row.get("to_type")
    return lean({"id": row["id"], "to": gives, "does": _said(row.get("does"), lang), "time": row.get("time"), "needs": row.get("needs"),
                 "asks": [x["arg"] + ("*" if x.get("required") else "") for x in row.get("asks") or []],
                 "through": " → ".join(dict.fromkeys(s["app"] for s in steps)) if len(steps) > 1 else row.get("app")})


def conversion(facet: Any, c: dict[str, Any], lang: str) -> dict[str, Any]:
    if not c.get("id"):
        return lean(c) if c.get("ok") is False else c
    result = c.get("result") if isinstance(c.get("result"), dict) else {}
    steps = [s for s in c.get("steps") or [] if isinstance(s, dict)]
    out: dict[str, Any] = {"ok": c.get("ok"), "id": c["id"], "state": c.get("state"),
                           "result": {k: result.get(k) for k in ("uri", "title", "type", "path", "url", "text", "open")},
                           "through": " → ".join(f"{s['app']}.{s['tool']}" for s in steps)}
    # What an earlier way made before this one was tried: it is still there.
    out["left"] = [{k: x.get(k) for k in ("uri", "title", "path")} for x in c.get("left") or [] if isinstance(x, dict)]
    if c.get("state") not in _DONE:
        out["steps"] = [{"app": s["app"], "tool": s["tool"], "state": s["state"], "error": s.get("error")} for s in steps]
        out["asks"] = [{**x, "label": _said(x.get("label"), lang)} for x in c.get("asks") or []]
        out["error"] = c.get("error")
    elif result.get("uri"):
        out["warning"] = _empty(facet, result["uri"], lang)
    return lean(out)


def _empty(facet: Any, uri: str, lang: str) -> str:
    """«Done» is not enough: a page saved without its text is a failure nobody would notice."""
    try:
        seen = facet.preview(uri)
    except Exception:  # noqa: BLE001
        return ""
    if not seen.get("ok") or seen.get("saved"):
        return ""
    for block in seen.get("blocks") or []:
        if block.get("as") not in ("text", "facts", "link") or str(block.get("text") or "").strip() or block.get("items"):
            return ""
    return ("Se ha creado, pero está vacío: mira el original antes de seguir." if lang == "es"
            else "It was made, but it is empty: look at the original before going on.")


# -- the tools -----------------------------------------------------------------------------------------------------
def things(facet: Any, a: dict[str, Any]) -> dict[str, Any]:
    answer = facet.things(type_=a.get("type") or "", app=a.get("app") or "", q=a.get("q") or "", since=a.get("since") or "", project=a.get("project") or "",
                          limit=a.get("limit") or 25, offset=a.get("offset") or 0)
    if a.get("full") is True or not answer.get("ok"):
        return answer
    silent = {x["app"]: x["error"] for x in answer.get("apps") or [] if x.get("error") and x.get("running")}
    return lean({"ok": True, "total": answer.get("total"), "things": [thing(r) for r in answer["things"]], "did_not_answer": silent})


def _worth(rows: list[dict[str, Any]], aimed: bool, limit: int) -> list[dict[str, Any]]:
    """The ways a person would take: no third-hand detours while there are direct ones, one way to each result of an app."""
    if not rows:
        return []
    best = max(r.get("score") or 0 for r in rows)
    kept, seen = [], set()
    for r in rows:
        steps = r.get("steps") or []
        last = (steps[-1]["app"], steps[-1]["tool"], steps[-1].get("gives")) if steps else (r.get("app"), r["id"])
        if last in seen or (r.get("score") or 0) < best * (0.55 if aimed else 0.5):
            continue
        if len(steps) > (2 if aimed else 1) and len(kept) >= 3 and (r.get("score") or 0) < best * 0.75:
            continue
        seen.add(last)
        kept.append(r)
    return kept[:limit]


def routes(facet: Any, a: dict[str, Any]) -> dict[str, Any]:
    lang = language(facet, a)
    uri, wrong = address(facet, a.get("uri") or "")
    into, bad = address(facet, a.get("into") or "")
    if wrong or bad:
        return wrong or bad
    asked = {"uri": uri, "from_": a.get("from") or "", "into": into, "outside": a.get("outside") is True}
    answer = facet.routes(to=a.get("to") or "", limit=a.get("limit") or 0, **asked)
    answer.pop("status", None)
    if a.get("full") is True or not answer.get("ok"):
        return answer
    if "routes" not in answer:                           # what can be added to a thing
        return lean({**answer, "takes": [{**t, "does": _said(t.get("does"), lang)} for t in answer.get("takes") or []]})
    aimed = bool(a.get("to") or into)
    kept = _worth(answer["routes"], aimed, int(a.get("limit") or (4 if aimed else 14)))
    out: dict[str, Any] = {"ok": True, "from": {k: answer["from"].get(k) for k in ("uri", "title", "type")}, "routes": [route(r, lang) for r in kept],
                           "more": max(0, len(answer["routes"]) - len(kept)) or None}
    blocked = answer.get("unavailable") or []
    if blocked:
        out["unavailable"] = [{"id": r["id"], "why": r.get("blocked")} for r in blocked[:4]]
    if not kept:
        source = str(answer["from"].get("type") or "")
        every = facet.routes(limit=60, **{**asked, "into": ""}).get("routes") or []
        near = list(dict.fromkeys((r.get("steps") or [{}])[-1].get("gives") or r["to_type"] for r in _worth(every, False, 14)))
        out["can_become"] = near
        out["note"] = (f"No hay un camino declarado de {source} a {a.get('to') or into}." if lang == "es"
                       else f"No declared way from {source} to {a.get('to') or into}.")
        box = facet.hub.facet("toolbox")
        if box is not None:
            out["tools"] = [{k: t[k] for k in ("app", "tool", "does", "args") if k in t}
                            for t in box.find(f"{source.split('/')[0]} {str(a.get('to') or into).replace('/', ' ')}", limit=3, lang=lang).get("tools") or []]
    return lean(out)


def convert(facet: Any, a: dict[str, Any]) -> dict[str, Any]:
    """One conversion, or several: ``to`` may be a list (one thing, several results) and ``uris`` several things (one result with all of them)."""
    lang, runner = language(facet, a), facet.runner
    wait = a.get("wait_s", 25.0)
    until = time.monotonic() + (float(wait) if isinstance(wait, (int, float)) and not isinstance(wait, bool) else 25.0)
    into, wrong = address(facet, a.get("into"))
    many = [u for u in a.get("uris") or [] if isinstance(u, str) and u]
    sources = []
    for uri in many or ([a["uri"]] if a.get("uri") else []):
        right, bad = address(facet, uri)
        wrong = wrong or bad
        sources.append(right)
    if wrong:
        return wrong
    base = {k: v for k, v in a.items() if k not in ("wait_s", "uris", "uri", "to", "into", "full") and v is not None}
    if into:
        base["into"] = into

    def run(**extra: Any) -> dict[str, Any]:
        begun = runner.convert({**base, **extra}, by="hub-tool")
        begun.pop("status", None)
        return begun

    def end(begun: dict[str, Any]) -> dict[str, Any]:
        if begun.get("ok") and begun.get("id"):
            begun = runner.wait(begun["id"], max(0.0, until - time.monotonic()))
        begun.pop("status", None)
        return begun

    targets = [t for t in a["to"] if isinstance(t, str)] if isinstance(a.get("to"), list) else [a["to"]] if a.get("to") else []
    if len(sources) <= 1 and len(targets) <= 1:
        done = end(run(**({"uri": sources[0]} if sources else {}), **({"to": targets[0]} if targets else {})))
        return done if a.get("full") is True else conversion(facet, done, lang)
    if len(sources) <= 1:
        begun = [run(**({"uri": sources[0]} if sources else {}), to=t) for t in targets]
        results = [end(b) for b in begun]
    else:
        results = []
        for uri in sources:                              # one after another: they end in the same thing
            first = next((r["result"]["uri"] for r in results if r.get("state") == "done" and (r.get("result") or {}).get("uri")), "") if not into else ""
            if first and facet.routes(uri=uri, into=first, limit=1).get("routes"):
                results.append(end(run(uri=uri, into=first)))
            else:
                results.append(end(run(uri=uri, **({"to": targets[0]} if targets else {}))))
    rows = [conversion(facet, r, lang) for r in results]
    labels = targets if len(sources) <= 1 else sources
    return {"ok": all(r.get("ok") and r.get("state") not in ("failed",) for r in rows), "results": [{"for": x, **r} for x, r in zip(labels, rows)]}


def status(facet: Any, answer: dict[str, Any], a: dict[str, Any]) -> dict[str, Any]:
    answer.pop("status", None)
    if a.get("full") is True:
        return answer
    lang = language(facet, a)
    if isinstance(answer.get("conversions"), list):
        return {"ok": True, "conversions": [{**conversion(facet, {**c, "state": c.get("state")}, lang), "title": c.get("title")} for c in answer["conversions"][:20]]}
    return conversion(facet, answer, lang)


def lineage(facet: Any, a: dict[str, Any]) -> dict[str, Any]:
    uri, wrong = address(facet, a.get("uri") or "")
    if wrong:
        return wrong
    answer = facet.lineage(uri)
    answer.pop("status", None)
    if a.get("full") is True or not answer.get("ok"):
        return answer

    def row(m: dict[str, Any], side: str) -> dict[str, Any]:
        end = m["source"] if side == "from" else m["result"]
        return {"uri": end.get("uri"), "path": end.get("path") if not end.get("uri") else None, "title": end.get("title"), "type": end.get("type"),
                "how": str(m.get("route") or "").rsplit(">", 1)[-1], "outdated": m.get("outdated") or None, "offer": m.get("offer"), "gone": end.get("gone") or None,
                "at": m.get("made_at"), side: [row(x, side) for x in m.get(side) or []]}
    return lean({"ok": True, "uri": answer.get("uri"), "title": answer.get("title"), "from": [row(m, "from") for m in answer.get("from") or []],
                 "made": [row(m, "made") for m in answer.get("made") or []]})


__all__ = ["address", "conversion", "convert", "language", "lineage", "routes", "status", "thing", "things"]
