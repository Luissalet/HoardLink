"""A small stand-in for the central memory's ``mopple_recall`` that honours the search options the Search tab sends:
match (any, all, text, phrase, substring with an index that is "being built" for the first calls), prefix, order
(relevance, recent), offset and limit (0 = the count alone) with total and has_more, source_app, kinds, scope,
granularity passage (locator, chunk_uri), terms and freshness. Every item is invented."""

from __future__ import annotations

import time
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

STOPWORDS = {"de", "la", "el", "los", "las", "y", "que", "para", "con", "the", "of", "and", "a", "en"}
PAGED = ("match", "order", "offset", "prefix", "with_title", "meta", "locator_prefix", "locator_prefix_not", "order_by",
         "facets")
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "").lower()) if not unicodedata.combining(c))


def words_of(text: Any) -> list[str]:
    out, word = [], ""
    for ch in fold(text):
        if ch.isalnum():
            word += ch
        elif word:
            out.append(word)
            word = ""
    if word:
        out.append(word)
    return out


def item(app: str, kind: str, key: str, title: str, text: str, days_ago: float, sphere: str = "personal",
         locator: str = "", passages: Optional[list[tuple[str, str]]] = None) -> dict[str, Any]:
    return {"uri": f"hoard://{app}/{kind}/{key}", "app": app, "kind": kind, "title": title, "text": text,
            "valid_from": (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds"), "sphere": sphere,
            "passages": passages or [(locator, text)]}


def corpus() -> list[dict[str, Any]]:
    items = [
        item("kafka", "document", "roof", "Carta del seguro del tejado", "La carta del seguro sobre la gotera del tejado y el perito.", 3,
             passages=[("page:1", "Carta del seguro: la gotera del tejado."), ("page:2", "El perito vendrá el martes por la gotera.")]),
        item("kafka", "document", "light", "Factura de la luz de marzo", "Factura de la luz de marzo, con el importe y la lectura.", 40, passages=[("page:1", "Factura de la luz: importe de marzo.")]),
        item("people", "person", "7", "Marta, la perita del seguro", "Conocida en la visita del tejado; llama los martes.", 10, sphere="work"),
        item("links", "document", "article-9", "Guía para escribir cartas", "Una guía para escribir cartas formales al seguro.", 1, locator="c1"),
        item("guest", "note", "n1", "Notas del puerto", "Notas sobre el puerto viejo y el faro, para la novela.", 5, locator="p2"),
        item("people", "person", "8", "Andrés, el del taller multiagente", "Habla de sistemas multiagente en el taller.", 60, sphere="work"),
        item("guest", "note", "n2", "Diseño multiagente", "Ideas de diseño para agentes que se reparten el trabajo.", 2),
    ]
    for n in range(1, 31):                     # enough bills to need «load more»
        items.append(item("kafka", "document", f"bill-{n}", f"Factura del agua n.º {n}", f"Factura del agua número {n} del año.", 100 + n,
                          passages=[(f"page:{1 + n % 3}", f"Factura del agua {n}: consumo del trimestre.")]))
    return items


FRESHNESS = {
    "kafka": {"last_recorded": "2026-12-06T09:00:00+00:00",
              "imports": [{"importer": "kafka", "last_ok": "2026-12-05T09:00:00+00:00", "finished": "2026-12-05T09:01:00+00:00", "ok": True}]},
    "people": {"last_recorded": "2026-12-09T08:00:00+00:00",
               "imports": [{"importer": "people", "last_ok": "2026-12-09T08:00:00+00:00", "finished": "2026-12-09T08:00:30+00:00", "ok": True}]},
    "links": {"last_recorded": "2026-12-08T10:00:00+00:00",
              "imports": [{"importer": "links", "last_ok": "2026-12-08T10:00:00+00:00", "finished": "2026-12-09T10:00:00+00:00", "ok": False}]},
}


class FakeMemory:
    """``recall(args)`` answers like ``mopple_recall``; ``building`` substring calls answer "index being built" first."""

    def __init__(self, items: Optional[list[dict[str, Any]]] = None, *, building: int = 0, retry_after_s: int = 1,
                 freshness: Optional[dict[str, Any]] = None):
        self.items = items if items is not None else corpus()
        self.building = building
        self.retry_after_s = retry_after_s
        self.freshness = FRESHNESS if freshness is None else freshness
        self.calls: list[dict[str, Any]] = []

    def _matches(self, it: dict[str, Any], text: str, match: str, prefix: bool, content: list[str], raw: list[str]) -> int:
        tokens = words_of(text)
        has = (lambda w: any(t.startswith(w) for t in tokens)) if prefix else (lambda w: w in tokens)
        if match == "phrase":
            return fold(" ".join(words_of(text))).count(" ".join(raw)) if raw else 0
        if match == "substring":
            folded = fold(text)
            long = [w for w in content if len(w) >= 3]
            return sum(folded.count(w) for w in long) if long and all(w in folded for w in long) else 0
        if match == "all":
            return sum(1 for t in tokens for w in content if (t.startswith(w) if prefix else t == w)) if all(has(w) for w in content) else 0
        wanted = content if match == "text" else raw
        return sum(1 for t in tokens for w in wanted if (t.startswith(w) if prefix else t == w))

    def recall(self, a: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(a))
        match = a.get("match") or "any"
        if match == "substring" and self.building > 0:
            self.building -= 1
            return {"ok": False, "kind": "not_available", "retry_after_s": self.retry_after_s,
                    "error": "the substring index is being built: ask again in a few seconds",
                    "substring_index": {"state": "building", "rows_done": 10, "rows_total": 40}}
        raw = words_of(a.get("query"))
        content = [w for w in raw if w not in STOPWORDS] or raw
        dropped = [w for w in raw if w not in content]
        too_short = [w for w in content if len(w) < 3] if match == "substring" else []
        prefix = bool(a.get("prefix"))
        passages = a.get("granularity") == "passage"
        scope = a.get("scope") if isinstance(a.get("scope"), dict) else {}
        found = []
        for it in self.items:
            wanted_apps = a.get("source_app")
            if wanted_apps and it["app"] not in ([wanted_apps] if isinstance(wanted_apps, str) else wanted_apps):
                continue
            if a.get("kinds") and it["kind"] not in a["kinds"]:
                continue
            if scope.get("sphere") and it["sphere"] != scope["sphere"]:
                continue
            if passages:
                for locator, text in it["passages"]:
                    score = self._matches(it, it["title"] + " " + text, match, prefix, content, raw)
                    if score:
                        found.append((score, it, locator, text))
                        break
            else:
                score = self._matches(it, it["title"] + " " + it["text"], match, prefix, content, raw)
                if score:
                    found.append((score, it, "", it["text"]))
        if a.get("order") == "recent":
            found.sort(key=lambda x: (x[1]["valid_from"], x[1]["uri"]), reverse=True)
        else:
            found.sort(key=lambda x: (-x[0], x[1]["uri"]))
        offset, limit = int(a.get("offset") or 0), int(a.get("limit", 10))
        page = found[offset: offset + limit]
        hits = []
        for score, it, locator, text in page:
            hit = {"uri": it["uri"], "kind": it["kind"], "title": it["title"], "scope": {"sphere": it["sphere"]},
                   "by_app": it["app"], "locator": locator or None, "snippet": text[:240], "score": round(score / 10, 4),
                   "source": {"uri": it["uri"], "added_at": it["valid_from"]}}
            if passages:
                hit["chunk_uri"] = f"{it['uri']}#{locator}" if locator else None
                hit["also_in"] = []
            if a.get("dates") or (a.get("dates") is None and any(a.get(name) is not None for name in PAGED)):
                hit.update(valid_from=it["valid_from"], valid_to=None, recorded_from=it.get("recorded_from", it["valid_from"]))
            if a.get("matched_terms"):
                cited = words_of(it["title"] + " " + text)
                wanted = raw if match in ("any", "phrase") else content
                test = ((lambda t, w: w in t) if match == "substring" else (lambda t, w: t.startswith(w)) if prefix
                        else (lambda t, w: t == w))
                hit["matched_terms"] = [w for w in wanted if any(test(t, w) for t in cited)]
                hit["matched_words"] = list(dict.fromkeys(t for t in cited if any(test(t, w) for w in wanted)))
            hits.append(hit)
        out: dict[str, Any] = {"ok": True, "hits": hits}
        if a.get("facets"):
            by: dict[str, dict[str, int]] = {"origin_app": {}, "kind": {}}
            for _score, it, _locator, _text in found:
                by["origin_app"][it["app"]] = by["origin_app"].get(it["app"], 0) + 1
                by["kind"][it["kind"]] = by["kind"].get(it["kind"], 0) + 1
            out["facets"] = {name: dict(sorted(by[name].items(), key=lambda kv: (-kv[1], kv[0]))) for name in a["facets"]}
        if any(a.get(name) is not None for name in PAGED):
            terms = {"used": content, "dropped": dropped, "too_short": too_short}
            if prefix:
                terms["prefixed"] = [w for w in content if len(w) >= 3]
            out.update(match=match, order=a.get("order") or "relevance", offset=offset, total=len(found),
                       has_more=offset + len(page) < len(found), terms=terms)
            if a.get("freshness") is not False:
                named = a.get("source_app")
                apps = ([named] if isinstance(named, str) else list(named)) if named else sorted({h["by_app"] for h in hits})
                out["freshness"] = {app: self.freshness.get(app, {"last_recorded": None, "imports": []}) for app in apps}
        return out


def memory_schema() -> dict[str, Any]:
    props = {name: {} for name in ("query", "limit", "granularity", "source_app", "match", "order", "offset", "prefix",
                                   "with_title", "meta", "locator_prefix", "locator_prefix_not", "order_by", "freshness",
                                   "kinds", "scope", "per_document", "dates", "facets", "matched_terms")}
    return {"type": "object", "properties": props}


__all__ = ["FakeMemory", "corpus", "memory_schema", "FRESHNESS", "NOW", "time"]
