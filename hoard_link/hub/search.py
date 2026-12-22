"""Global search — the ``search`` facet: one question, every app that can answer it.

Each app of the family has its own search tool (``notes_search``, ``recall_search``, ``cards_search``...).
The hub does not know their names in advance: it reads every app's tool catalogue (``hub.app_tools``,
cached 10 minutes), picks the read-only ones that look like a search (:func:`pick_search_tools`), calls
them in parallel (6 s each) and normalises whatever they answer (:func:`normalise`) into one shape,
``{title, snippet, id, url, score?}``. Besides the apps, the hub's own stores are searched: mail and chat
messages (``mailgate``), the labels of linked records (``refs``) and the notification history (``notify``).

``GET /api/search?q=&apps=a,b&limit=8`` -> ``{ok, q, groups: [{app, name, tool, ms, results, error?}], took_ms}``;
groups with hits first (best score, then most hits), apps that failed or found nothing after them.

The central memory is the first knowledge source. Its hits form the first group (``knowledge: true``) and each hit names
its origin app. A combined search runs the recall alongside the other sources. With ``sources: "memory"`` the page can
show those results and then ask each entry in ``other_sources`` independently with ``sources: "apps"`` and an app id.
Each secondary request shares a deadline between catalogue discovery and search. Stable hit keys remove repeats across
groups and pages. ``providers`` and ``skipped`` report how the sources answered.

``passages=true`` (``GET /api/search?...&passages=1``, ``hub_search {passages: true}``) asks Mopple for
``granularity: "passage"``: its hits are then passages, each with the cited ``locator`` and ``chunk_uri`` and the other
documents that hold the same text (``also_in: [{uri, title, chunk_uri, locator, app}]``). The apps' own searches do not
change. A Mopple too old to know passages is reported in ``skipped`` with a hint, and is not asked again without them.

Search options (``hub_search`` and both routes): ``match``, ``prefix``, ``with_title``, ``order``, ``order_by``,
``offset``, ``per_document``, ``kinds``, ``meta``, ``locator_prefix``, ``locator_prefix_not``, ``scope``,
``scope_mode``, ``freshness``, ``dates`` and ``matched_terms`` go to the memory after validation. The scope catalogue is
available through ``GET /api/search/scopes`` and ``hub_search_scopes``. ``limit`` is 0 to
500 (above 100 only with a paged option; 0 = the memory's count alone). A paged answer adds ``total``, ``has_more``,
``offset``, ``terms`` (words used / dropped / too short) and ``freshness`` (per app, with ``stale``). Options only the
memory understands (types, meta, locators, scope), a page after the first and ``limit: 0`` ask the memory alone
(``sources: "memory"``). ``memory`` says how it went: ``up``, ``down``, ``error``, ``building`` (a substring search
while its index is being built: ``retry_after_s``), ``absent`` or ``skipped``. ``apps`` with several origin apps is
the memory's own ``source_app`` list, so ``total`` stays exact. ``facets=true`` adds exact hit counts per origin app
and per type, counted by the memory in the page's own call (:meth:`SearchFacet._facet_block`; a dimension that has a
filter is counted once more without it, so the other chips keep their numbers). ``dates`` and ``matched_terms`` add
to each memory hit ``dates`` and ``matched_terms`` / ``matched_words``. An older memory that refuses ``dates``,
``matched_terms`` or ``facets`` is asked once more without them (``providers.mopple.unsupported``). Every hit with a
``hoard://`` URI carries ``open``: where it opens (:func:`open_uri.resolve`), and ``date`` when the memory gives one.
The page uses ``POST /api/search`` with a desktop session and the same-origin GET route otherwise.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any, Optional

from .. import fam_know
from . import open_uri
from .facets import Facet, Request, deny_anonymous

CALL_TIMEOUT_S = 6.0
SOURCE_TIMEOUT_S = 2.0
CATALOGUE_TTL_S = 600.0
CATALOGUE_FAIL_TTL_S = 20.0
MAX_TOOLS_PER_APP = 3
EXACT_NAMES = ("search", "recall_search", "library_search")
QUERY_PROPS = ("query", "q", "text", "term", "search")
LIST_KEYS = ("results", "items", "hits", "matches", "links", "cards", "documents", "messages", "data", "records", "entries",
             "rows", "notes", "files", "pages", "list", "found")
TITLE_KEYS = ("title", "name", "subject", "front", "label", "filename", "heading", "headline")
SNIPPET_KEYS = ("snippet", "summary", "text", "excerpt", "back", "description", "content", "body", "preview")
ID_KEYS = ("id", "uid", "key", "slug")
URL_KEYS = ("url", "link", "href")
SCORE_KEYS = ("score", "relevance", "similarity")
OWN_GROUPS = ("mail", "refs", "notify")
MOPPLE_APP = "mopple"
MOPPLE_TOOL = "mopple_recall"
SCOPES_TOOL = "mopple_scopes"
MOPPLE_TIMEOUT_S = 4.0
MIN_ID_DEDUPE_LEN = 16     # an id shorter than this (a counter, a slug) is not unique enough to merge two hits on


def _fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "").lower()) if not unicodedata.combining(c))


# ---- choosing the tools ---------------------------------------------------------------------

#: Tools that look like a search but reach the internet (a web search, stock footage, a shop): a family search stays home.
_OUTSIDE_WORDS = ("web", "internet", "online", "stock_search", "hf_", "huggingface", "secondhand", "market_search")
_OUTSIDE_DESC = ("internet", "the web", "en la web", "online", "hugging face", "wallapop", "yahoo", "coingecko", "en línea")


def _is_search_name(name: str) -> bool:
    return name.endswith("_search") or name.startswith("search_") or name in EXACT_NAMES


def _is_find_name(name: str) -> bool:
    return name.startswith("find_") or name.endswith("_find")


def _reaches_outside(tool: dict[str, Any]) -> bool:
    name = str(tool.get("name") or "").lower()
    first = str(tool.get("description") or "").split("\n", 1)[0].lower()
    ann = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
    return bool(ann.get("openWorldHint")) or any(w in name for w in _OUTSIDE_WORDS) or any(w in first for w in _OUTSIDE_DESC)


def pick_search_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tools of a catalogue the hub may call for a global search, best first:
    ``[{name, prop, limit}]`` — the name looks like a search, it is not marked as changing anything, it has an input
    property for the text (``query|q|text|term|search``) and needs nothing else."""
    out: list[dict[str, Any]] = []
    for t in tools or []:
        if not isinstance(t, dict):
            continue
        name = str(t.get("name") or "")
        if not name or _reaches_outside(t):
            continue
        ann = t.get("annotations") if isinstance(t.get("annotations"), dict) else None
        if ann and (ann.get("readOnlyHint") is False or ann.get("destructiveHint") is True):
            continue
        if not (_is_search_name(name) or (_is_find_name(name) and ann and ann.get("readOnlyHint") is True)):
            continue
        schema = t.get("inputSchema") or t.get("input_schema") or {}
        props = schema.get("properties") if isinstance(schema, dict) and isinstance(schema.get("properties"), dict) else {}
        prop = next((p for p in QUERY_PROPS if p in props), None)
        if prop is None:
            continue
        required = [r for r in (schema.get("required") or []) if isinstance(r, str)] if isinstance(schema, dict) else []
        if any(r not in (prop, "limit") for r in required):
            continue
        out.append({"name": name, "prop": prop, "limit": "limit" in props})
    # a plain "search" first, then the shortest names (the most general ones)
    out.sort(key=lambda t: (0 if t["name"] in EXACT_NAMES else 1, len(t["name"]), t["name"]))
    return out[:MAX_TOOLS_PER_APP]


# ---- reading the answers ---------------------------------------------------------------------

def _unwrap(result: Any) -> Any:
    """A tool answer as plain data: JSON text is parsed, an MCP-style ``{content: [{text}]}`` unwrapped."""
    for _ in range(3):
        if isinstance(result, str):
            text = result.strip()
            if text[:1] in "[{":
                try:
                    result = json.loads(text)
                    continue
                except ValueError:
                    pass
            return result
        if isinstance(result, dict) and isinstance(result.get("content"), list) and result["content"] \
                and all(isinstance(c, dict) and "text" in c for c in result["content"]):
            joined = "".join(str(c.get("text") or "") for c in result["content"])
            result = joined
            continue
        if isinstance(result, dict) and set(result) <= {"ok", "tool", "result", "name"} and "result" in result:
            result = result["result"]
            continue
        break
    return result


def find_list(result: Any) -> Optional[list[Any]]:
    """The first list in a tool answer: a known key (``results``, ``items``, ``hits``...), else any list of dicts,
    looking one level into ``result``/``data`` objects."""
    result = _unwrap(result)
    if isinstance(result, list):
        return result
    if not isinstance(result, dict):
        return None
    for k in LIST_KEYS:
        v = result.get(k)
        if isinstance(v, list):
            return v
    for v in result.values():
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            return v
    for k in ("result", "data", "response", "payload"):
        inner = result.get(k)
        if isinstance(inner, (dict, list)):
            found = find_list(inner)
            if found is not None:
                return found
    for v in result.values():
        if isinstance(v, list):
            return v
    return None


#: Searches of the whole family at once, those of a single app at once, and how long one more waits for its turn.
MAX_SEARCHES = 4
MAX_APP_SEARCHES = 8
SEARCH_WAIT_S = 10.0
#: When the memory took too long: how soon it is worth asking again.
SLOW_RETRY_S = 2


def timed_out(error: Any) -> bool:
    """Whether an error of a call says that nobody answered in time (and not that nobody was there)."""
    return bool(re.search(r"tim(?:ed|e)[ -]?out", str(error or ""), re.IGNORECASE))


def _clean(text: Any, limit: int) -> str:
    s = re.sub(r"<[^>]+>", " ", str(text))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _first(item: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        v = item.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def normalise_item(item: Any, base_url: str = "") -> Optional[dict[str, Any]]:
    """One search hit as ``{title, snippet, id, url, score?, ref?}``; None when there is nothing to show."""
    if isinstance(item, str):
        text = _clean(item, 240)
        return {"title": text[:90], "snippet": text if len(text) > 90 else "", "id": "", "url": ""} if text else None
    if not isinstance(item, dict):
        return None
    title = _first(item, TITLE_KEYS)
    snippet = _first(item, SNIPPET_KEYS)
    rid = _first(item, ID_KEYS)
    if rid is None:
        for k, v in item.items():
            if k.endswith("_id") and isinstance(v, (str, int)) and v != "":
                rid = v
                break
    url = _first(item, URL_KEYS)
    ref = item.get("uri") or item.get("ref")
    if url is None and isinstance(ref, str) and not ref.startswith("hoard://"):
        url = ref
    if isinstance(title, (dict, list)):
        title = None
    if isinstance(snippet, (dict, list)):
        snippet = None
    if title is None and snippet is not None:
        title = _clean(snippet, 90)
    if title is None and rid is not None:
        title = str(rid)
    if title is None:
        return None
    out: dict[str, Any] = {"title": _clean(title, 160), "snippet": _clean(snippet, 240) if snippet is not None else "",
                           "id": "" if rid is None else str(rid), "url": ""}
    if isinstance(url, str) and url.strip():
        u = url.strip()
        if base_url and (u.startswith("/") or u.startswith("#") or u.startswith("?")):
            u = base_url.rstrip("/") + (u if u[0] != "?" else "/" + u)
        out["url"] = u
    for k in SCORE_KEYS:
        v = item.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out["score"] = round(float(v), 4)
            break
    if isinstance(ref, str) and ref.startswith("hoard://"):
        out["ref"] = ref
    return out


def normalise(result: Any, base_url: str = "", limit: int = 8) -> list[dict[str, Any]]:
    """A tool's answer -> a list of hits (any shape in, ``{title, snippet, id, url, score?}`` out)."""
    items = find_list(result)
    if not items:
        return []
    out = []
    for it in items:
        hit = normalise_item(it, base_url)
        if hit is not None:
            out.append(hit)
        if len(out) >= limit:
            break
    return out


def _best_score(results: list[dict[str, Any]]) -> float:
    scores = [r["score"] for r in results if isinstance(r.get("score"), (int, float))]
    return max(scores) if scores else 0.0


# ---- Mopple (the family's memory) -------------------------------------------------------------------

def _origin_app(uri: Any, fallback: Any = "") -> str:
    """The app a ``hoard://<app>/...`` URI belongs to; ``fallback`` when it is not one."""
    m = re.match(r"hoard://([^/]+)/", str(uri or ""))
    return m.group(1) if m else str(fallback or "")


def _also_in(value: Any) -> list[dict[str, Any]]:
    """The ``also_in`` list of a passage hit, cleaned: ``[{uri, title, chunk_uri, locator, app}]``."""
    out: list[dict[str, Any]] = []
    for doc in value if isinstance(value, list) else []:
        if not isinstance(doc, dict) or not isinstance(doc.get("uri"), str) or not doc["uri"]:
            continue
        out.append({"uri": doc["uri"], "title": _clean(doc.get("title") or "", 160) if isinstance(doc.get("title"), str) else "",
                    "chunk_uri": doc.get("chunk_uri") if isinstance(doc.get("chunk_uri"), str) else None,
                    "locator": doc.get("locator") if isinstance(doc.get("locator"), str) else "",
                    "app": _origin_app(doc["uri"])})
    return out


def mopple_hits(result: Any, limit: int, wanted: Optional[set[str]] = None, *, passages: bool = False) -> list[dict[str, Any]]:
    """The hits of a ``mopple_recall`` answer as search hits ``{title, snippet, id, url, ref, app, kind, score?, scope?}``.
    ``app`` is the app the item came from. With ``wanted`` only the hits of those apps stay. With ``passages`` (an answer
    to ``granularity: "passage"``) each hit also carries ``locator``, ``chunk_uri`` and ``also_in``."""
    data = _unwrap(result)
    items = data.get("hits") if isinstance(data, dict) else None
    out: list[dict[str, Any]] = []
    for h in items if isinstance(items, list) else []:
        if not isinstance(h, dict):
            continue
        uri = str(h.get("uri") or "")
        title = h.get("title") if isinstance(h.get("title"), str) else ""
        snippet = h.get("snippet") if isinstance(h.get("snippet"), str) else ""
        if not (uri or title or snippet):
            continue
        app = _origin_app(uri, h.get("by_app"))
        if wanted is not None and app not in wanted:
            continue
        hit: dict[str, Any] = {"title": _clean(title or snippet or uri, 160), "snippet": _clean(snippet, 240), "id": uri,
                               "url": "", "app": app, "kind": str(h.get("kind") or "")}
        if uri.startswith("hoard://"):
            hit["ref"] = uri
            source = h.get("source")
            revision = h.get("revision")
            if revision is None and isinstance(source, dict):
                revision = source.get("revision")
            if isinstance(revision, (str, int)) and not isinstance(revision, bool):
                hit["revision"] = str(revision)
        if isinstance(h.get("score"), (int, float)) and not isinstance(h.get("score"), bool):
            hit["score"] = round(float(h["score"]), 4)
        if isinstance(h.get("scope"), dict):
            hit["scope"] = h["scope"]
        dates = {k: h[k].strip() for k in ("valid_from", "valid_to", "recorded_from")
                 if isinstance(h.get(k), str) and h[k].strip()}
        if dates:
            hit["dates"] = dates
        for key in ("matched_terms", "matched_words"):
            if isinstance(h.get(key), list):
                hit[key] = [w for w in h[key] if isinstance(w, str) and w][:MATCHED_MAX]
        if passages:
            hit["locator"] = h.get("locator") if isinstance(h.get("locator"), str) else ""
            hit["chunk_uri"] = h.get("chunk_uri") if isinstance(h.get("chunk_uri"), str) else None
            hit["also_in"] = _also_in(h.get("also_in"))
        out.append(hit)
        if len(out) >= limit:
            break
    return out


def _hit_keys(hit: dict[str, Any], app: str) -> list[tuple[str, ...]]:
    keys = []
    if ref := hit.get("ref"):
        keys.append(("ref", ref))
    where = hit.get("open") or {}
    url = hit.get("url") or (where.get("url") if where.get("exact") else None)
    if url:
        keys.append(("url", url))
    rid = str(hit.get("id") or "").rsplit("/", 1)[-1]
    title = _fold(hit.get("title"))
    if app and rid:
        if len(rid) >= MIN_ID_DEDUPE_LEN:
            keys.append(("id", app, rid))
        elif title:
            keys.append(("id-title", app, rid, title))
    if app and title and hit.get("snippet"):
        keys.append(("text", app, title, _fold(hit["snippet"])))
    return keys


def drop_known(groups: list[dict[str, Any]], known: list[dict[str, Any]]) -> int:
    """Remove records already displayed in memory or an earlier secondary group."""
    seen = {key for h in known for key in _hit_keys(h, h.get("app") or "")}
    dropped = 0
    for g in groups:
        if g.get("knowledge"):
            continue
        keep = []
        for r in g["results"]:
            keys = _hit_keys(r, g["app"])
            if seen.intersection(keys):
                dropped += 1
            else:
                keep.append(r)
                seen.update(keys)
        g["results"] = keep
    return dropped


# ---- the central memory's search options ---------------------------------------------------------------------------

#: Options of the central memory's recall that ``hub_search`` forwards, checked here as ``fam_know.recall`` and the
#: memory check them (a wrong value or a refused combination is a 400 before anything is asked).
MEMORY_OPTIONS = ("match", "prefix", "with_title", "order", "order_by", "offset", "per_document", "meta",
                  "locator_prefix", "locator_prefix_not", "freshness", "kinds", "scope", "scope_mode", "dates", "matched_terms")
#: What only dresses the answer (each hit's dates and matched words, the counts). An older memory that refuses one of
#: them is asked once more without it: the hits matter more than their dressing.
PRESENTATION_OPTIONS = ("dates", "matched_terms", "facets")
MATCHED_MAX = 50                          # matched words kept per hit
#: Options only the memory understands. With any of them, with ``limit: 0`` or with a page after the first
#: (``offset > 0``) the apps' own searches and the hub's stores are not asked: they could not apply it.
MEMORY_ONLY_OPTIONS = ("kinds", "meta", "locator_prefix", "locator_prefix_not", "scope")
_FLAGS = ("prefix", "with_title", "freshness", "dates", "matched_terms")
_LISTS = ("kinds", "locator_prefix", "locator_prefix_not")
_SCOPE_KEYS = ("sphere", "project", "world")
_KIND = re.compile(r"[\w.:\-]{1,64}")
MAX_LIMIT = fam_know.PAGED_LIMIT          # hits of the memory per page (paged answer); the classic answer stops at 100
APP_LIMIT = 50                            # hits per app for the apps' own searches
FACET_TIMEOUT_S = 1.5                     # the deadline of a count asked beside the page (a filtered dimension)
#: The memory's name for each dimension of the counts, and the filter that narrows it.
FACET_DIMENSIONS = (("origin_app", "source_app", "apps", "app"), ("kind", "kinds", "kinds", "kind"))
STALE_AFTER_S = 48 * 3600.0               # an importer without a successful run for this long makes its app late
#: What a resolved hit carries about where it opens (the subset of :func:`open_uri.resolve` the page needs).
OPEN_KEYS = ("ok", "url", "exact", "app", "app_name", "state", "action", "launchable", "locator_used", "hosted_in",
             "guest_name", "module", "reason", "note", "code", "error", "memory_page")


def _kinds(value: Any) -> Optional[list[str]]:
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    if (not isinstance(value, (list, tuple)) or not value or len(value) > fam_know.MAX_VALUES
            or not all(isinstance(k, str) and _KIND.fullmatch(k) for k in value)):
        raise ValueError(f"kinds must be a list of 1 to {fam_know.MAX_VALUES} type names")
    return list(dict.fromkeys(value))


def _scope(value: Any) -> Optional[dict[str, str]]:
    """``{sphere, project, world}`` (only the given ones) from a dict, a JSON object or a bare sphere name."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{"):
            try:
                value = json.loads(text)
            except ValueError:
                raise ValueError("scope is not valid JSON") from None
        else:
            value = {"sphere": text}
    if not isinstance(value, dict) or set(value) - set(_SCOPE_KEYS):
        raise ValueError("scope must be a sphere name or {sphere, project, world}")
    out: dict[str, str] = {}
    for key in _SCOPE_KEYS:
        v = value.get(key)
        if v is None:
            continue
        if not isinstance(v, str) or not v.strip() or len(v) > 120:
            raise ValueError(f"scope.{key} must be a short string")
        out[key] = v.strip()
    return out or None


_CHECKS = {
    "match": lambda v: fam_know._choice(v, "match", fam_know.MATCHES),
    "order": lambda v: fam_know._choice(v, "order", fam_know.ORDERS),
    "offset": fam_know._offset,
    "per_document": fam_know._per_document,
    "prefix": lambda v: fam_know._flag(v, "prefix"),
    "with_title": lambda v: fam_know._flag(v, "with_title"),
    "freshness": lambda v: fam_know._flag(v, "freshness"),
    "dates": lambda v: fam_know._flag(v, "dates"),
    "matched_terms": lambda v: fam_know._flag(v, "matched_terms"),
    "meta": fam_know._meta,
    "locator_prefix": lambda v: fam_know._prefixes(v, "locator_prefix"),
    "locator_prefix_not": lambda v: fam_know._prefixes(v, "locator_prefix_not"),
    "order_by": fam_know._order_by,
    "kinds": _kinds,
    "scope": _scope,
    "scope_mode": lambda v: fam_know._choice(v, "scope_mode", ("all", "sphere", "project")),
}


def memory_options(raw: Any) -> dict[str, Any]:
    """The central memory's search options, checked: ``{name: value}`` with only the given ones (None = not given).
    Raises ``ValueError`` for an unknown name, a wrong value or a combination the memory refuses
    (``prefix`` outside match all/text/phrase, ``with_title`` outside all/phrase/substring, ``order_by`` without
    order recent)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("options must be an object")
    unknown = sorted(str(k) for k in raw if k not in MEMORY_OPTIONS)
    if unknown:
        raise ValueError("unknown option: " + ", ".join(unknown))
    out: dict[str, Any] = {}
    for name in MEMORY_OPTIONS:
        value = _CHECKS[name](raw.get(name))
        if value is not None:
            out[name] = value
    fam_know._cross_check(out)
    mode, scope = out.get("scope_mode"), out.get("scope", {})
    if mode == "all" and scope:
        raise ValueError("scope_mode all cannot be combined with scope")
    if mode in ("sphere", "project") and not scope.get("sphere"):
        raise ValueError(f"scope_mode {mode} requires scope.sphere")
    if mode == "project" and not scope.get("project"):
        raise ValueError("scope_mode project requires scope.project")
    return out


def options_from_query(get: Any) -> dict[str, Any]:
    """The memory options of a query string (``get(name) -> str | None``), parsed but not checked: booleans as
    1/0/true/false, integers, ``meta`` as a JSON object, lists as a JSON list or comma-separated, ``scope`` as a sphere
    name or a JSON object."""
    out: dict[str, Any] = {}
    for name in MEMORY_OPTIONS:
        raw = get(name)
        if raw is None or not str(raw).strip():
            continue
        raw = str(raw).strip()
        if name in _FLAGS:
            low = raw.lower()
            if low not in ("1", "true", "yes", "on", "0", "false", "no", "off"):
                raise ValueError(f"{name} must be true or false")
            out[name] = low in ("1", "true", "yes", "on")
        elif name in ("offset", "per_document"):
            try:
                out[name] = int(raw)
            except ValueError:
                raise ValueError(f"{name} must be an integer") from None
        elif name == "meta":
            try:
                out[name] = json.loads(raw)
            except ValueError:
                raise ValueError("meta must be a JSON object") from None
        elif name in _LISTS:
            if raw.startswith("["):
                try:
                    out[name] = json.loads(raw)
                except ValueError:
                    raise ValueError(f"{name} must be a JSON list or comma-separated") from None
            else:
                out[name] = [x.strip() for x in raw.split(",") if x.strip()]
        else:
            out[name] = raw
    return out


def _when(value: Any) -> Optional[float]:
    """Seconds since the epoch of an ISO date or an epoch number (seconds or milliseconds); None otherwise."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
        return float(value) / 1000.0 if value > 1e11 else float(value)
    if isinstance(value, str) and value.strip():
        try:
            when = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when.timestamp()
    return None


def freshness_view(block: Any, now: Optional[float] = None) -> dict[str, Any]:
    """The memory's ``freshness`` block, per app: ``{last_recorded, imports: [{importer, last_ok, finished, ok}],
    last_ok?, lag_s?, failing?, stale}``. ``last_ok`` is the newest successful import, ``lag_s`` how long ago it was.
    An app is ``stale`` when one of its importers failed on its last run or none succeeded within
    :data:`STALE_AFTER_S`; an app without importers (it writes to the memory itself) is never stale."""
    now = time.time() if now is None else now
    out: dict[str, Any] = {}
    if not isinstance(block, dict):
        return out
    for app, info in block.items():
        if not isinstance(app, str) or not isinstance(info, dict):
            continue
        imports = [{k: i.get(k) for k in ("importer", "last_ok", "finished", "ok") if k in i}
                   for i in (info.get("imports") if isinstance(info.get("imports"), list) else []) if isinstance(i, dict)]
        oks = [t for t in (_when(i.get("last_ok")) for i in imports) if t is not None]
        last_ok = max(oks) if oks else None
        failing = [str(i.get("importer") or "") for i in imports if i.get("ok") is False]
        lag = max(0, int(now - last_ok)) if last_ok is not None else None
        entry: dict[str, Any] = {"last_recorded": info.get("last_recorded"), "imports": imports,
                                 "stale": bool(imports) and (bool(failing) or lag is None or lag > STALE_AFTER_S)}
        if last_ok is not None:
            entry["last_ok"] = datetime.fromtimestamp(last_ok, timezone.utc).isoformat(timespec="seconds")
            entry["lag_s"] = lag
        if failing:
            entry["failing"] = failing
        out[app] = entry
    return out


def _terms(value: Any) -> dict[str, list[str]]:
    """The memory's ``terms`` block (words used, dropped as common, too short for substrings, used as prefixes)."""
    out: dict[str, list[str]] = {}
    for key in ("used", "dropped", "too_short", "prefixed"):
        words = value.get(key) if isinstance(value, dict) else None
        if isinstance(words, list):
            out[key] = [w for w in words if isinstance(w, str)][:50]
    return out


def _counts(value: Any) -> dict[str, int]:
    """A ``{name: count}`` block of the memory's ``facets``, cleaned."""
    return {str(k): n for k, n in (value.items() if isinstance(value, dict) else [])
            if isinstance(k, str) and k and isinstance(n, int) and not isinstance(n, bool) and n >= 0}


def _substring_not_ready(error: str, inner: Any) -> bool:
    """The memory refused a ``substring`` search because its index is still being built."""
    text = error.lower()
    if isinstance(inner, dict):
        text += " " + str(inner.get("reason") or "").lower() + " " + json.dumps(inner.get("substring_index") or "")
    return "substring index" in text or "substring_index" in text


# ---- the facet ------------------------------------------------------------------------------------------------------

class SearchFacet(Facet):
    id = "search"
    ui_scripts = ("search.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self._lock = threading.Lock()
        self._catalogue: dict[str, tuple[float, list[dict[str, Any]], str]] = {}   # app id -> (ts, picked tools, error)
        self._gate = threading.BoundedSemaphore(MAX_SEARCHES)
        self._app_gate = threading.BoundedSemaphore(MAX_APP_SEARCHES)
        self.search_wait_s = SEARCH_WAIT_S
        self.call_timeout_s = CALL_TIMEOUT_S
        self.mopple_timeout_s = MOPPLE_TIMEOUT_S
        self.facet_timeout_s = FACET_TIMEOUT_S

    def _cached_apps(self) -> list[dict[str, Any]]:
        cached = getattr(self.hub, "_snapshot_cache", None)
        if cached and time.monotonic() - cached[0] < 10 and cached[1] is self.hub._snapshot_epoch:
            return cached[2].get("apps", [])
        return []

    def _running_ids(self, *, refresh: bool = True) -> Optional[set[str]]:
        """Apps whose server answers now (from the hub's snapshot, cached a few seconds); None when unknown."""
        now = time.monotonic()
        cached = getattr(self, "_running_cache", None)
        if cached and now - cached[0] < 10:
            return cached[1]
        if not refresh:
            apps = self._cached_apps()
            return {a["id"] for a in apps if a.get("state") in ("running", "foreign", "starting", "unknown")} if apps else None
        try:
            snap = self.hub.snapshot()
            ids = {a["id"] for a in snap.get("apps", []) if a.get("state") in ("running", "foreign", "starting")}
        except Exception:  # noqa: BLE001
            ids = None
        self._running_cache = (now, ids)
        return ids

    def reset_cache(self) -> None:
        with self._lock:
            self._catalogue.clear()

    def manifests_changed(self, app_ids: list[str]) -> None:
        """A manifest was read again: forget that app's tool catalogue and the running set."""
        with self._lock:
            for app_id in app_ids:
                self._catalogue.pop(app_id, None)
        self._running_cache = None

    def _tools_of(self, app_id: str) -> tuple[list[dict[str, Any]], str]:
        now = time.monotonic()
        with self._lock:
            hit = self._catalogue.get(app_id)
        if hit and now - hit[0] < (CATALOGUE_TTL_S if not hit[2] else CATALOGUE_FAIL_TTL_S):
            return hit[1], hit[2]
        res = self.hub.app_tools(app_id)
        if res.get("ok") and isinstance(res.get("tools"), list):
            picked, err = pick_search_tools(res["tools"]), ""
        else:
            picked, err = [], str(res.get("error") or "not reachable")
        with self._lock:
            self._catalogue[app_id] = (now, picked, err)
        return picked, err

    # -- the hub's own stores ---------------------------------------------------------------
    def _own(self, q: str, limit: int, only: Optional[set[str]]) -> list[dict[str, Any]]:
        groups: list[dict[str, Any]] = []

        def add(gid: str, name: str, fn) -> None:
            if only is not None and gid not in only:
                return
            t0 = time.monotonic()
            try:
                results = fn()
                err = ""
            except Exception as exc:  # noqa: BLE001
                results, err = [], f"{type(exc).__name__}: {exc}"
            if results is None:
                return
            g = {"app": gid, "name": name, "tool": gid, "own": True, "ms": int((time.monotonic() - t0) * 1000),
                 "results": results[:limit]}
            if err:
                g["error"] = err
            groups.append(g)

        mail = self.hub.facet("mailgate")
        if mail is not None and callable(getattr(mail, "search", None)):
            def _mail() -> list[dict[str, Any]]:
                rows = mail.search(q, sphere=None, days=30, limit=limit) or []
                out = []
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    kind = r.get("kind") or "mail"
                    who = r.get("from_name") or r.get("from_addr") or r.get("from") or ""
                    out.append({"title": _clean(r.get("subject") or r.get("snippet") or who or "(sin asunto)", 160),
                                "snippet": _clean(" · ".join(x for x in (who, r.get("snippet") or r.get("text") or "") if x), 240),
                                "id": str(r.get("id") or r.get("mail_id") or ""), "url": "", "kind": kind,
                                **({"score": r["score"]} if isinstance(r.get("score"), (int, float)) else {})})
                return out
            add("mail", "Mail", _mail)
        refs = self.hub.facet("refs")
        if refs is not None and callable(getattr(refs, "search_labels", None)):
            add("refs", "Links", lambda: refs.search_labels(q, limit))
        notify = self.hub.facet("notify")
        if notify is not None:
            def _notify() -> Optional[list[dict[str, Any]]]:
                fn = getattr(notify, "search", None)
                rows: Any
                if callable(fn):
                    rows = fn(q, limit=limit)
                else:
                    hist = getattr(notify, "history", None)
                    if not callable(hist):
                        return None
                    rows = hist(limit=200)
                    rows = rows.get("items") if isinstance(rows, dict) else rows
                    words = [w for w in _fold(q).split() if w]
                    rows = [r for r in (rows or []) if isinstance(r, dict)
                            and all(w in _fold(f"{r.get('title', '')} {r.get('body', '')}") for w in words)]
                out = []
                for r in rows or []:
                    if isinstance(r, dict):
                        out.append({"title": _clean(r.get("title") or "", 160), "snippet": _clean(r.get("body") or "", 240),
                                    "id": str(r.get("id") or ""), "url": r.get("url") or ""})
                return out
            add("notify", "Notifications", _notify)
        return groups

    # -- Mopple ------------------------------------------------------------------------------
    def _mopple_args(self, q: str, limit: int, wanted: Optional[set[str]], running: Optional[set[str]],
                     skipped: list[dict[str, str]], passages: bool = False,
                     options: Optional[dict[str, Any]] = None) -> tuple[Optional[dict[str, Any]], str]:
        """The ``mopple_recall`` arguments and the memory's state: ``(args, "asked")``, or ``(None, state)`` when it is
        not to be asked: ``absent`` (not installed), ``skipped`` (only the hub's own stores were asked for) or ``down``
        (not running, also reported in ``skipped``). Mopple is never started from here."""
        options = options or {}
        app = self.hub.get(MOPPLE_APP)
        if app is None:
            return None, "absent"
        if wanted is not None and not (wanted - set(OWN_GROUPS)):
            return None, "skipped"                        # only the hub's own stores were asked for
        if (running is not None and app.id not in running) or not app.url:
            if not any(s["app"] == app.id for s in skipped):
                skipped.append({"app": app.id, "reason": "not running"})
            return None, "down"
        only = sorted(wanted - set(OWN_GROUPS)) if wanted is not None else []
        args: dict[str, Any] = {"query": q, "limit": limit}
        if len(only) == 1:
            args["source_app"] = only[0]
        elif only:
            args["source_app"] = only[:fam_know.MAX_SOURCE_APPS]      # several origin apps: the memory's own filter
        if passages:
            args["granularity"] = "passage"
        args.update(options)
        if limit == 0 and not any(name in args for name in fam_know._PAGED):
            args["offset"] = 0                            # the count alone needs the paged answer
        return args, "asked"

    def _mopple_call(self, args: dict[str, Any], limit: int, wanted: Optional[set[str]]) -> dict[str, Any]:
        """Retry when an older memory rejects annotations or scope expansion, and report what was left out."""
        out = self._mopple_once(args, limit, wanted)
        refused = out.get("unsupported") or []
        if not out["error"] or not refused or not set(refused) <= {*PRESENTATION_OPTIONS, "scope_mode"}:
            return out
        plain = {k: v for k, v in args.items() if k not in refused}
        if (limit == 0 or limit > fam_know.CLASSIC_LIMIT) and not any(name in plain for name in fam_know._PAGED):
            plain["offset"] = 0                           # the count alone, or a long page, needs the paged answer
        again = self._mopple_once(plain, limit, wanted)
        again["ms"] += out["ms"]
        if not again["error"]:
            again.update(unsupported=refused, hint=out["hint"])
        return again

    def scopes(self) -> dict[str, Any]:
        """List the memory's readable scopes without reading any item data."""
        app = self.hub.get(MOPPLE_APP)
        if app is None or not app.url:
            return {"ok": True, "available": False, "memory": "absent", "scopes": []}
        res = self.hub.call_app(MOPPLE_APP, SCOPES_TOOL, {}, caller="hub", timeout=SOURCE_TIMEOUT_S)
        inner = _unwrap(res.get("result")) if res.get("ok") else None
        rows = inner.get("scopes") if isinstance(inner, dict) else None
        if not isinstance(rows, list):
            return {"ok": True, "available": False, "memory": "unavailable", "scopes": []}
        scopes = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                scope = _scope({key: row.get(key) or None for key in _SCOPE_KEYS})
            except ValueError:
                continue
            if scope and scope.get("sphere"):
                if isinstance(row.get("count"), int) and row["count"] >= 0:
                    scopes.append({**scope, "count": row["count"]})
                else:
                    scopes.append(scope)
        return {"ok": True, "available": True, "scopes": scopes}

    def _mopple_once(self, args: dict[str, Any], limit: int, wanted: Optional[set[str]]) -> dict[str, Any]:
        t1 = time.monotonic()
        res = self.hub.call_app(MOPPLE_APP, MOPPLE_TOOL, args, caller="hub", timeout=self.mopple_timeout_s)
        out: dict[str, Any] = {"ms": int((time.monotonic() - t1) * 1000), "results": [], "error": ""}
        inner = _unwrap(res.get("result")) if res.get("ok") else _unwrap(res.get("body") or res.get("detail"))
        if not res.get("ok"):
            out["error"] = str(res.get("error") or f"HTTP {res.get('status')}")[:200]
        elif isinstance(inner, dict) and inner.get("ok") is False:
            out["error"] = str(inner.get("error") or "failed")[:200]
        else:
            only = {w for w in wanted if w not in OWN_GROUPS} if wanted is not None else None
            if limit:
                out["results"] = mopple_hits(inner, limit, only, passages="granularity" in args)
            raw = inner.get("hits") if isinstance(inner, dict) and isinstance(inner.get("hits"), list) else []
            dates = {str(h.get("uri") or ""): open_uri._hit_date(h) for h in raw if isinstance(h, dict)}
            for hit in out["results"]:
                if dates.get(hit["id"]):
                    hit["date"] = dates[hit["id"]]
            if isinstance(inner, dict):
                out["page"] = {k: inner[k] for k in ("total", "has_more", "offset", "match", "order") if k in inner}
                if isinstance(inner.get("terms"), dict):
                    out["terms"] = _terms(inner["terms"])
                if isinstance(inner.get("freshness"), dict):
                    out["freshness"] = freshness_view(inner["freshness"])
                if isinstance(inner.get("facets"), dict):
                    out["facets"] = inner["facets"]
        if out["error"] and args.get("match") == "substring" and _substring_not_ready(out["error"], inner):
            out["building"] = True
            retry = inner.get("retry_after_s") if isinstance(inner, dict) else None
            out["retry_after_s"] = retry if isinstance(retry, int) and 0 < retry <= 120 else fam_know.SUBSTRING_RETRY_S
            return out
        low = out["error"].lower()
        if low and any(w in low for w in ("extra", "not permitted", "unexpected", "unknown")):
            sent = [name for name in ("granularity", "facets", *MEMORY_OPTIONS) if name in args]
            refused = [name for name in sent if re.search(rf"(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])", low)]
            if refused:
                out["unsupported"] = refused
                out["hint"] = (f"{MOPPLE_APP} does not accept {', '.join(refused)} (an older version): "
                               "update it or search without them")
        return out

    def _facet_count(self, args: dict[str, Any], dimension: str, narrowed_by: str) -> Optional[dict[str, int]]:
        """The exact counts of one dimension (``origin_app`` or ``kind``) for the query without the filter that narrows
        that dimension (the other filters stay): one ``limit: 0`` recall with the memory's own ``facets``. None when
        it did not answer within :data:`FACET_TIMEOUT_S`."""
        ask = {k: v for k, v in args.items()
               if k not in (narrowed_by, "limit", "offset", "freshness", "dates", "matched_terms", "facets")}
        ask.update(offset=0, limit=0, freshness=False, facets=[dimension])
        res = self.hub.call_app(MOPPLE_APP, MOPPLE_TOOL, ask, caller="hub", timeout=self.facet_timeout_s)
        inner = _unwrap(res.get("result")) if res.get("ok") else None
        counts = inner.get("facets", {}).get(dimension) if isinstance(inner, dict) and isinstance(inner.get("facets"), dict) else None
        return _counts(counts) if isinstance(counts, dict) and inner.get("ok") is not False else None

    def _facet_block(self, args: dict[str, Any], m: dict[str, Any],
                     beside: dict[str, Optional[dict[str, int]]], ms: int) -> dict[str, Any]:
        """Hit counts per origin app and per type, exact: the memory's own ``facets`` of the page's call. A dimension
        that has a filter (``apps`` / ``kinds``) is counted without that filter (``beside``), so the chips of the
        other apps or types keep their numbers; when that count did not come back, the filtered counts stand in and
        the dimension is named in ``partial``."""
        native = m.get("facets")
        if not isinstance(native, dict):
            return {"ok": False, "ms": ms, "error": "unsupported" if "facets" in (m.get("unsupported") or []) else "no counts"}
        names = {a.id: a.name for a in getattr(self.hub, "apps", [])}
        out: dict[str, Any] = {"ok": True, "ms": ms, "exact": True, "complete": True}
        total = m.get("page", {}).get("total")
        if isinstance(total, int):
            out["total"] = total
        partial = []
        for dimension, narrowed_by, plural, key in FACET_DIMENSIONS:
            counts = _counts(native.get(dimension))
            selected = args.get(narrowed_by)
            selected = [selected] if isinstance(selected, str) else list(selected or [])
            if selected:
                wide = beside.get(dimension)
                if wide is None:
                    partial.append(plural)
                else:
                    counts = wide
            for s in selected:
                counts.setdefault(s, 0)                    # a selected filter shows even at zero
            rows = [{key: k, **({"name": names.get(k, k)} if key == "app" else {}), "count": n, "exact": True}
                    for k, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])) if n > 0 or k in selected]
            out[plural] = rows
        if partial:
            out["partial"] = partial
        return out

    # -- where each hit opens ----------------------------------------------------------------
    def _open_apps(self) -> list[dict[str, Any]]:
        facet = self.hub.facet("open_uri")
        if facet is not None and callable(getattr(facet, "_apps", None)):
            return facet._apps()
        try:
            return [a for a in self.hub.snapshot().get("apps") or [] if isinstance(a, dict)]
        except Exception:  # noqa: BLE001
            return []

    def _resolve(self, groups: list[dict[str, Any]], *, refresh: bool = True) -> None:
        """Each hit with a family URI gets ``open``: where it opens (:func:`open_uri.resolve`, one app snapshot)."""
        apps: Optional[list[dict[str, Any]]] = None
        preview = False
        for g in groups:
            for h in g["results"]:
                ref = h.get("ref")
                if not isinstance(ref, str) or not ref.startswith("hoard://"):
                    continue
                if apps is None:
                    apps = self._open_apps() if refresh else self._cached_apps()
                    if not apps:
                        preview = True
                        apps = [{**app.to_dict(check_icon=False), "state": "unknown"} for app in self.hub.apps]
                where = open_uri.resolve(ref, h.get("locator") or None, apps)
                if preview and where.get("ok") and where.get("url"):
                    # The manifest gives the destination. A status scan is only needed before opening it.
                    where.pop("action", None)
                    where.pop("note", None)
                h["open"] = {k: where[k] for k in OPEN_KEYS if k in where}

    # -- the search -------------------------------------------------------------------------
    def search(self, q: str, apps: Optional[list[str]] = None, limit: Any = 8, *, passages: bool = False,
               options: Optional[dict[str, Any]] = None, facets: bool = False,
               sources: str = "all") -> dict[str, Any]:
        """:meth:`_search`, at most :data:`MAX_SEARCHES` at once (and :data:`MAX_APP_SEARCHES` of those that ask only
        the apps, which the page sends one by one): somebody typing, several windows and an agent never pile up on the
        memory and the apps. One more waits its turn; after :data:`SEARCH_WAIT_S` it is told to come back."""
        gate = self._app_gate if sources == "apps" else self._gate
        if not gate.acquire(timeout=self.search_wait_s):
            return {"ok": False, "status": 503, "code": "busy", "error": "too many searches at once; try again in a moment",
                    "retry_after_s": 2}
        try:
            return self._search(q, apps, limit, passages=passages, options=options, facets=facets, sources=sources)
        finally:
            gate.release()

    def _search(self, q: str, apps: Optional[list[str]] = None, limit: Any = 8, *, passages: bool = False,
                options: Optional[dict[str, Any]] = None, facets: bool = False,
                sources: str = "all") -> dict[str, Any]:
        t0 = time.monotonic()
        q = str(q or "").strip()
        if not q:
            return {"ok": False, "status": 400, "error": "q is required"}
        try:
            if sources not in ("all", "memory", "apps"):
                raise ValueError("sources must be all, memory or apps")
            opts = memory_options(options)
            if isinstance(limit, bool) or not isinstance(limit, (int, str, type(None))):
                raise ValueError("limit must be an integer")
            limit = 8 if limit is None or limit == "" else int(limit)
            if not 0 <= limit <= MAX_LIMIT:
                raise ValueError(f"limit must be an integer from 0 to {MAX_LIMIT}")
            fam_know._limit(limit, limit == 0 or any(name in opts for name in fam_know._PAGED))
        except (TypeError, ValueError) as exc:
            return {"ok": False, "status": 400, "error": str(exc)}
        filtered = limit == 0 or bool(opts.get("offset")) or any(name in opts for name in MEMORY_ONLY_OPTIONS)
        memory_only = filtered or sources == "memory"
        app_limit = max(1, min(limit, APP_LIMIT))
        wanted = {str(a).strip() for a in (apps or []) if str(a).strip()} or None
        running = self._running_ids(refresh=sources == "all")
        available = [a for a in self.hub.apps if a.agent_contract and a.id != MOPPLE_APP
                     and (wanted is None or a.id in wanted)]
        candidates = [] if memory_only else available
        skipped_down = [a for a in candidates if running is not None and a.id not in running]
        candidates = [a for a in candidates if running is None or a.id in running]
        groups: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = [{"app": a.id, "reason": "not running"} for a in skipped_down]

        mopple_args, memory_state = (None, "skipped")
        apps_only = sources == "apps" and not filtered
        if not apps_only:
            mopple_args, memory_state = self._mopple_args(q, limit, wanted, running, skipped, passages=bool(passages),
                                                          options=opts)
        source_budget = min(self.call_timeout_s, SOURCE_TIMEOUT_S) if apps_only else self.call_timeout_s + 1.0
        source_deadline = time.monotonic() + source_budget
        mopple_group: Optional[dict[str, Any]] = None
        providers: dict[str, Any] = {}
        m: dict[str, Any] = {}
        facet_block: Optional[dict[str, Any]] = None
        own = {key for key in OWN_GROUPS if wanted is None or key in wanted}

        # 1. catalogues (parallel; cached)
        pool = ThreadPoolExecutor(max_workers=max(4, min(len(candidates) * 2 + 4, 32)), thread_name_prefix="hub-search")
        try:
            own_fut = pool.submit(self._own, q, app_limit, own) if apps_only and own else None
            want_facets = bool(facets) and mopple_args is not None and not opts.get("offset")
            if want_facets:
                mopple_args["facets"] = list(fam_know.FACETS)      # exact counts, in the page's own call
            mopple_fut = pool.submit(self._mopple_call, mopple_args, limit, wanted) if mopple_args is not None else None
            facet_futs = {dimension: pool.submit(self._facet_count, mopple_args, dimension, narrowed_by)
                          for dimension, narrowed_by, _plural, _key in FACET_DIMENSIONS
                          if want_facets and mopple_args.get(narrowed_by)}
            mopple_t0 = time.monotonic()
            cat_futs = {a.id: pool.submit(self._tools_of, a.id) for a in candidates}
            wait(list(cat_futs.values()), timeout=source_budget)
            jobs = []
            for a in candidates:
                fut = cat_futs[a.id]
                if not fut.done():
                    skipped.append({"app": a.id, "reason": "catalogue timeout"})
                    continue
                try:
                    picked, err = fut.result()
                except Exception as exc:  # noqa: BLE001
                    skipped.append({"app": a.id, "reason": str(exc)[:200] or "catalogue error"})
                    continue
                if err:
                    skipped.append({"app": a.id, "reason": err})
                elif not picked:
                    skipped.append({"app": a.id, "reason": "no search tool"})
                for tool in picked:
                    args: dict[str, Any] = {tool["prop"]: q}
                    if tool["limit"]:
                        args["limit"] = app_limit
                    jobs.append((a, tool, args))

            # 2. the searches (parallel)
            def run(a: Any, tool: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
                t1 = time.monotonic()
                g = {"app": a.id, "name": a.name, "tool": tool["name"], "ms": int((time.monotonic() - t1) * 1000), "results": []}
                timeout = min(self.call_timeout_s, source_deadline - t1) if apps_only else self.call_timeout_s
                if timeout <= 0:
                    return {**g, "error": "timeout"}
                res = self.hub.call_app(a.id, tool["name"], args, caller="hub", timeout=timeout)
                g["ms"] = int((time.monotonic() - t1) * 1000)
                if res.get("ok"):
                    g["results"] = normalise(res.get("result"), a.url, app_limit)
                else:
                    g["error"] = str(res.get("error") or f"HTTP {res.get('status')}")[:200]
                return g

            futs = {pool.submit(run, a, tool, args): (a, tool) for a, tool, args in jobs}
            wait(list(futs), timeout=max(0.0, source_deadline - time.monotonic()) if apps_only else source_budget)
            for fut, (a, tool) in futs.items():
                if fut.done():
                    try:
                        groups.append(fut.result())
                    except Exception as exc:  # noqa: BLE001
                        groups.append({"app": a.id, "name": a.name, "tool": tool["name"], "ms": 0, "results": [],
                                       "error": f"{type(exc).__name__}: {exc}"})
                else:
                    groups.append({"app": a.id, "name": a.name, "tool": tool["name"], "ms": int(source_budget * 1000),
                                   "results": [], "error": "timeout"})

            # 2b. Mopple, started with the rest: it has the same few seconds, counted from its start
            if mopple_fut is not None:
                wait([mopple_fut], timeout=max(0.0, self.mopple_timeout_s + 0.5 - (time.monotonic() - mopple_t0)))
                if mopple_fut.done():
                    try:
                        m = mopple_fut.result()
                    except Exception as exc:  # noqa: BLE001
                        m = {"ms": 0, "results": [], "error": f"{type(exc).__name__}: {exc}"}
                else:
                    m = {"ms": int(self.mopple_timeout_s * 1000), "results": [], "error": "timeout"}
                providers[MOPPLE_APP] = {"ok": not m["error"], "ms": m["ms"], "hits": len(m["results"]), "deduped": 0}
                if m.get("building"):
                    memory_state = "building"
                    providers[MOPPLE_APP].update(kind=fam_know.NOT_READY_KIND, reason=fam_know.SUBSTRING_NOT_READY,
                                                 retry_after_s=m["retry_after_s"])
                elif m["error"]:
                    # Slow is not down: the page says that it is still looking and asks again by itself.
                    memory_state = "slow" if timed_out(m["error"]) else "error"
                    if memory_state == "slow":
                        providers[MOPPLE_APP]["retry_after_s"] = SLOW_RETRY_S
                    providers[MOPPLE_APP]["error"] = m["error"]
                    entry = {"app": MOPPLE_APP, "reason": f"{MOPPLE_TOOL}: {m['error']}"}
                    if m.get("hint"):
                        providers[MOPPLE_APP].update(unsupported=m["unsupported"], hint=m["hint"])
                        entry["hint"] = m["hint"]
                    skipped.append(entry)
                else:
                    memory_state = "up"
                    mopple_group = {"app": MOPPLE_APP, "name": "Mopple's Hoard", "tool": MOPPLE_TOOL, "knowledge": True,
                                    "ms": m["ms"], "results": m["results"]}
            if want_facets and memory_state == "up":
                beside: dict[str, Optional[dict[str, int]]] = {}
                if facet_futs:
                    wait(list(facet_futs.values()), timeout=max(0.0, self.mopple_timeout_s + self.facet_timeout_s + 0.5
                                                                - (time.monotonic() - mopple_t0)))
                for dimension, fut in facet_futs.items():
                    try:
                        beside[dimension] = fut.result() if fut.done() else None
                    except Exception:  # noqa: BLE001
                        beside[dimension] = None
                facet_block = self._facet_block(mopple_args, m, beside, int((time.monotonic() - mopple_t0) * 1000))
            if m.get("unsupported") and not m.get("error"):
                providers[MOPPLE_APP].update(unsupported=m["unsupported"], hint=m["hint"])
            if own_fut is not None:
                wait([own_fut], timeout=max(0.0, source_deadline - time.monotonic()))
                if own_fut.done():
                    groups.extend(own_fut.result())
                else:
                    skipped.extend({"app": key, "reason": "timeout"} for key in sorted(own))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        # 3. the hub's own stores
        if not memory_only and not apps_only and own:
            groups.extend(self._own(q, app_limit, own))

        self._resolve(([mopple_group] if mopple_group else []) + groups, refresh=sources == "all")
        deduped = drop_known(groups, mopple_group["results"] if mopple_group else [])
        if mopple_group is not None:
            providers[MOPPLE_APP]["deduped"] = deduped
        groups.sort(key=lambda g: (0 if g["results"] else 1, 1 if g.get("error") else 0, -_best_score(g["results"]),
                                   -len(g["results"]), g["app"]))
        if mopple_group is not None:                     # Mopple's scores are on their own scale: it goes first, as it is
            groups.insert(0, mopple_group)
        if sources != "all":
            for group in groups:
                for hit in group["results"]:
                    hit["dedupe"] = _hit_keys(hit, hit.get("app") or group["app"])
        out = {"ok": True, "q": q, "groups": groups, "hits": sum(len(g["results"]) for g in groups),
               "skipped": skipped, "providers": providers, "memory": memory_state,
               "took_ms": int((time.monotonic() - t0) * 1000)}
        if passages:
            out["passages"] = True
        if opts:
            out["options"] = opts
        if memory_only:
            out["sources"] = "memory"
        elif apps_only:
            out["sources"] = "apps"
        if sources == "memory" and not filtered:
            out["other_sources"] = [{"app": a.id, "name": a.name} for a in available
                                    if a.url and (running is None or a.id in running)]
            out["other_sources"].extend({"app": key, "name": key} for key in OWN_GROUPS
                                        if wanted is None or key in wanted)
        if limit == 0:
            out["count_only"] = True
        for key in ("total", "has_more", "offset"):
            if key in m.get("page", {}):
                out[key] = m["page"][key]
        if "terms" in m:
            out["terms"] = m["terms"]
        if "freshness" in m:
            out["freshness"] = m["freshness"]
        if m.get("building"):
            out["retry_after_s"] = m["retry_after_s"]
        if facet_block is not None:
            out["facets"] = facet_block
        return out

    # -- HTTP / tools ---------------------------------------------------------------------------
    def _from_request(self, get: Any, body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """One search from a query string (``get(name)``) or a JSON body (``body``): the same names either way."""
        try:
            if body is not None:
                options = {name: body[name] for name in MEMORY_OPTIONS if body.get(name) is not None}
                if isinstance(body.get("options"), dict):
                    options.update(body["options"])
                apps = body.get("apps")
                limit = body.get("limit", 8)
                passages, facets = body.get("passages") is True, body.get("facets") is True
                q = body.get("q")
                sources = body.get("sources", "all")
            else:
                options = options_from_query(get)
                apps = get("apps")
                raw_limit = (get("limit") or "").strip()
                limit = int(raw_limit) if raw_limit else 8
                flag = lambda name: str(get(name) or "").strip().lower() in ("1", "true", "yes", "on")  # noqa: E731
                passages, facets = flag("passages"), flag("facets")
                q = get("q")
                sources = get("sources") or "all"
        except (TypeError, ValueError) as exc:
            return {"ok": False, "status": 400, "error": str(exc)}
        if isinstance(apps, str):
            apps = [x for x in apps.split(",") if x.strip()]
        if apps is not None and not isinstance(apps, list):
            return {"ok": False, "status": 400, "error": "apps must be a list of app ids"}
        return self.search(str(q or ""), apps or None, limit, passages=passages, options=options, facets=facets,
                           sources=sources)

    def get(self, req: Request) -> Optional[Any]:
        if req.path != "/api/search":
            return (deny_anonymous(req) or self.scopes()) if req.path == "/api/search/scopes" else None
        return deny_anonymous(req) or self._from_request(req.q)

    def post(self, req: Request) -> Optional[Any]:
        # The page searches with POST: the words travel in the body and never in a request line that a log may keep.
        if req.path != "/api/search":
            return None
        body = req.body if isinstance(req.body, dict) else {}
        return deny_anonymous(req) or self._from_request(None, body)

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        string_list = {"type": "array", "items": {"type": "string"}}
        return [{
            "name": "hub_search",
            "description": "Search every app and the hub's mail at once. Keywords: busca en todo, buscar, search everything, global.\n"
                           "Asks Mopple's memory first, then each running app's own search tool, and groups the hits by app: "
                           "title, snippet, id, url; each hit with a hoard:// URI also says where it opens (open: url, "
                           "exact, state, action; memory_page when the place is not exact and the memory can show the "
                           "item). The memory options (match, order, offset, filters) page its hits and add total, "
                           "has_more, terms and freshness; facets adds exact counts per origin app and type; dates and "
                           "matched_terms add each hit's dates and the words it matched. "
                           "To locate one thing from how one says it, hub_find is better; this one is for counts, filters and mail.",
            "inputSchema": {"type": "object", "properties": {
                "q": {"type": "string", "description": "What to look for."},
                "sources": {"type": "string", "enum": ["all", "memory", "apps"],
                            "description": "Read both, only the memory (returns the available other sources), or only the apps."},
                "apps": {"type": "array", "items": {"type": "string"}, "description": "Only these apps (ids); omit for all. "
                                                                                       "'mail', 'refs' and 'notify' are the hub's own. "
                                                                                       "The memory keeps the hits of those origin apps only "
                                                                                       "(one or several; its total stays exact)."},
                "limit": {"type": "integer", "default": 8, "minimum": 0, "maximum": MAX_LIMIT,
                          "description": "Hits per source (the apps' own searches get at most 50). Above 100 needs a "
                                         "paged option (match, order, offset...); 0 asks the memory for the count alone."},
                "passages": {"type": "boolean", "default": False,
                             "description": "Ask Mopple's memory for passages instead of documents: each of its hits "
                                            "cites the passage (snippet, locator, chunk_uri) and lists the other "
                                            "documents holding the same text (also_in)."},
                "match": {"type": "string", "enum": list(fam_know.MATCHES),
                          "description": "How the words must match in the memory: any word, all words, any content "
                                         "word (text), the exact phrase, or inside a word (substring; the first time "
                                         "it builds an index and answers memory: building with retry_after_s)."},
                "prefix": {"type": "boolean", "description": "Each word also matches the start of a longer word (match all, text or phrase)."},
                "with_title": {"type": "boolean", "description": "A document's title counts as part of each passage (match all, phrase or substring)."},
                "order": {"type": "string", "enum": list(fam_know.ORDERS), "description": "relevance (default) or recent (newest first)."},
                "order_by": {"type": "string", "description": "With order recent: valid_from, recorded_from or meta.<key>."},
                "offset": {"type": "integer", "minimum": 0, "description": "Skip this many memory hits (the next page). A page after the first asks the memory only."},
                "per_document": {"type": "integer", "minimum": 1, "maximum": fam_know.PER_DOCUMENT_MAX,
                                 "description": "With passages: at most this many passages of one document."},
                "kinds": {**string_list, "description": "Only these item types (memory only)."},
                "meta": {"type": "object", "description": "Equality on the items' meta keys: {key: value or [values]} (memory only)."},
                "locator_prefix": {**string_list, "description": "Only passages whose locator starts with one of these (memory only)."},
                "locator_prefix_not": {**string_list, "description": "Leave out passages whose locator starts with one of these (memory only)."},
                "scope": {"description": "A sphere name or {sphere, project, world}: only that part of the memory (memory only).",
                          "anyOf": [{"type": "string"}, {"type": "object"}]},
                "scope_mode": {"type": "string", "enum": ["all", "sphere", "project"],
                               "description": "All scopes, every project and world of a sphere, or all worlds of a project."
                                              " Omit to keep the exact scope or the memory's default."},
                "freshness": {"type": "boolean", "description": "Add (or leave out) how recently each app's items reached the memory."},
                "dates": {"type": "boolean", "description": "Add to each memory hit its dates (dates: valid_from, valid_to, recorded_from)."},
                "matched_terms": {"type": "boolean", "description": "Add to each memory hit matched_terms (the query words found) "
                                                                    "and matched_words (the words of its text they matched), to highlight."},
                "facets": {"type": "boolean", "default": False,
                           "description": "Add exact counts of the memory's hits per origin app and per type (facets: apps, "
                                          "kinds), counted by the memory in the same call. It gives the paged answer."}},
                "required": ["q"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {"name": "hub_search_scopes", "description": "List the spheres, projects and worlds available to search.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True}}]

    def handlers(self) -> dict[str, Any]:
        def hub_search(a: dict[str, Any]) -> dict[str, Any]:
            body = dict(a)
            for name in ("passages", "facets", *_FLAGS):
                if isinstance(body.get(name), str):
                    body[name] = body[name].strip().lower() in ("1", "true", "yes", "on")
            for name in _LISTS:
                if isinstance(body.get(name), str):
                    body[name] = [x.strip() for x in body[name].split(",") if x.strip()]
            res = self._from_request(None, body)
            res.pop("status", None)
            return res
        return {"hub_search": hub_search, "hub_search_scopes": lambda _args: self.scopes()}


__all__ = ["SearchFacet", "pick_search_tools", "normalise", "normalise_item", "find_list", "mopple_hits", "drop_known",
           "memory_options", "options_from_query", "freshness_view", "MEMORY_OPTIONS"]
