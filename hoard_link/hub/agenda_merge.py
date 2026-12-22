"""One thing, one line: the same date told by several apps becomes a single item that names all its sources.

First what the apps say themselves: the mirror's ``dedupe_key``, an address (``uri``, ``same``), the ``origin`` of a copied date,
the ``uid`` of a calendar event. Two dates of one app are never one, however much they share: the four deadlines of a trip name the
same trip and are four lines. Then what is plainly the same without anybody saying it: the same flight number on the same
day, or the same words at the same time in two different apps. Those are marked ``sure: false`` and the person can say they are
two (``apart``). Nothing is hidden: every source is in ``sources``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterable, Optional

from ..text import fold

#: What a title may carry around the name of the thing: it does not make two dates different.
_NOISE = frozenset("""a al con de del el en la las los para por y o un una the of to at in on for with and my mi mis tu su sus
cita reunion examen vuelo tren hotel plazo entrega recoger devolver pagar pago renovar renovacion revision cumpleanos cumple aniversario
appointment meeting exam flight train deadline delivery birthday payment renewal due vence llamar hablar call""".split())
_FLIGHT = re.compile(r"\b([a-z][a-z0-9]|[0-9][a-z])\s?([0-9]{2,4})\b")
_TRAVEL = re.compile(r"\b(?:vuelo|flight|fly|avion|embarque|boarding|tren|train|ave)\b")
#: Kinds that say the same thing from two sides. Two of different groups are never joined by their words alone.
_GROUPS = ({"deadline", "renewal", "maintenance", "exam", "task", "followup", "appointment", "review", "other", "publish"}, {"delivery"}, {"birthday", "other", "appointment"},
           {"travel", "appointment", "other"}, {"trip", "stay", "appointment", "other"}, {"release"}, {"play", "appointment", "followup"}, {"meal", "appointment"}, {"print"}, {"block"})


def _address(value: Any) -> str:
    return str(value or "").strip().lower().replace("%2f", "/").rstrip("/")


def keys_of(item: dict[str, Any]) -> set[str]:
    """Everything that names the thing behind an item."""
    day = str(item["start"])[:10]
    out = {f"id:{item['app']}:{item['id']}"}
    if item.get("dedupe_key"):
        out.add("key:" + str(item["dedupe_key"]))
    if item.get("uri"):
        out.add(f"uri:{_address(item['uri'])}|{day}")
    for same in item.get("same") or ():
        out.add(f"uri:{_address(same)}|{day}" if str(same).lower().startswith("hoard://") else "key:" + str(same))
    origin = item.get("origin")
    if origin:
        address = _address(origin["uri"])
        out.add(f"from:{address}#{origin.get('key', '')}")
        out.add(f"uri:{address}|{day}")
    return out


def _words(item: dict[str, Any]) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", fold(item["title"])) if w not in _NOISE and (len(w) > 1 or w.isdigit())}


def _flight(item: dict[str, Any]) -> str:
    text = fold(item["title"])
    if item["kind"] != "travel" and not _TRAVEL.search(text):
        return ""
    m = _FLIGHT.search(text)
    return f"{m.group(1)}{int(m.group(2))}|{str(item['start'])[:10]}" if m else ""


def _moment(item: dict[str, Any]) -> Optional[float]:
    if item["all_day"]:
        return None
    try:
        return datetime.fromisoformat(item["start"]).timestamp()
    except ValueError:
        return None


def same_words(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two dates of different apps that a person would read as one."""
    if str(a["start"])[:10] != str(b["start"])[:10] or a["all_day"] and str(a.get("end") or "") != str(b.get("end") or "") and b["all_day"]:
        return False
    if not any(a["kind"] in g and b["kind"] in g for g in _GROUPS):
        return False
    ta, tb = _moment(a), _moment(b)
    if ta is not None and tb is not None and abs(ta - tb) > 60:
        return False
    fa, fb = _flight(a), _flight(b)
    if fa or fb:
        return fa == fb
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return fold(a["title"]) == fold(b["title"])
    common = wa & wb
    if wa == wb:
        return True
    small, large = sorted((wa, wb), key=len)
    if common != small:
        return False
    # «Dentista» inside «Dentista, limpieza» says little on its own; with the same hour, or with two words, it is enough
    return len(common) >= 2 or (ta is not None and tb is not None and len(large) <= 3)


def _copy(a: dict[str, Any], b: dict[str, Any], key: str) -> int:
    """How surely two dates of different apps that share a key are one, 0 when they are not. A key says where a date comes from,
    and a trip or a meeting gives several: its payment and its documents are two dates, and neither may hide the other."""
    wa, wb = _words(a), _words(b)
    common = wa & wb
    alike = fold(a["title"]) == fold(b["title"]) or bool(common) and (2 * len(common) >= max(len(wa), len(wb)) or len(common) >= 2 and common in (wa, wb))
    if alike:
        return 3 if str(a["start"])[:10] == str(b["start"])[:10] else 2          # with the same words, the copy of a date that has moved
    return int(key.startswith(("uri:", "key:uid:")) or key.startswith("from:") and not key.endswith("#"))


def _score(item: dict[str, Any]) -> tuple:
    origin = item.get("origin") or {}
    # the first address that names an app says whose the date is: a copy names the one it was taken from
    owner = next((m.group(1) for ref in (origin.get("uri"), item.get("dedupe_key"), item.get("url"), item.get("uri")) if (m := re.match(r"hoard://([^/]+)/", _address(ref)))), "")
    return (int(not item["all_day"]), int(owner == item["app"]),
            int("move" in (item.get("can") or ())), int(not item["app"].startswith("cal:")), int(not origin), len(item.get("detail") or ""))


def _join(group: list[dict[str, Any]], sure: dict[int, bool]) -> dict[str, Any]:
    if len(group) == 1:
        item = dict(group[0])
        item["sources"] = [_source(item, True)]
        return item
    order = sorted(group, key=_score, reverse=True)
    out = dict(order[0])
    for other in order[1:]:
        for key in ("place", "person", "tz", "end_tz", "uri", "detail", "url", "minutes", "dedupe_key", "origin", "alarms"):
            if other.get(key) and not out.get(key):
                out[key] = other[key]
        if not out["all_day"] and not out.get("end") and other.get("end") and not other["all_day"] and _moment(out) == _moment(other):
            out["end"] = other["end"]
    rank = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
    out["priority"] = min((i.get("priority", "normal") for i in group), key=lambda p: rank.get(p, 2))
    can: list[str] = []
    for item in order:                                   # what any of them can do can be done
        can += [c for c in item.get("can") or () if c not in can]
    if can:
        out["can"] = can
    if "move" in can:
        out.pop("fixed", None)
    if any(i["kind"] not in ("other", "appointment") for i in group) and out["kind"] in ("other", "appointment"):
        out["kind"] = next(i["kind"] for i in order if i["kind"] not in ("other", "appointment"))
    out["sources"] = [_source(i, sure.get(id(i), True)) for i in order]
    return out


def _source(item: dict[str, Any], sure: bool) -> dict[str, Any]:
    out = {"id": item["id"], "app": item["app"], "app_name": item.get("app_name") or item["app"], "start": item["start"], "title": item["title"],
           "url": item.get("url") or "", "can": list(item.get("can") or ())}
    for key in ("uri", "origin", "saved_at"):
        if item.get(key):
            out[key] = item[key]
    if not sure:
        out["sure"] = False
    return out


def merge(items: Iterable[dict[str, Any]], apart: Iterable[tuple[str, str]] = ()) -> list[dict[str, Any]]:
    """The items with each thing once. ``apart`` are pairs of ids (without their day) that the person said are two."""
    rows = list(items)
    two = {frozenset(p) for p in apart}

    def split(a: dict[str, Any], b: dict[str, Any]) -> bool:
        return frozenset((a["id"].split("@")[0], b["id"].split("@")[0])) in two
    parent = list(range(len(rows)))
    joined: dict[int, list[int]] = {i: [i] for i in parent}

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    named: dict[str, list[int]] = {}
    for i, item in enumerate(rows):
        for key in keys_of(item):
            named.setdefault(key, []).append(i)
    pairs: set[tuple[int, int, int]] = set()
    for key, found in named.items():
        if len(found) < 2:
            continue
        apps: dict[str, dict[tuple[str, str], int]] = {}
        for i in found:
            told = apps.setdefault(rows[i]["app"], {})
            first = told.setdefault((rows[i]["start"], fold(rows[i]["title"])), i)
            if first != i:                               # the same row twice in one app
                pairs.add((-3, first, i))
        lists = [list(told.values()) for told in apps.values()]
        for n, mine in enumerate(lists):
            for i, j in ((i, j) for other in lists[:n] for j in other for i in mine):
                how = _copy(rows[i], rows[j], key)
                if how:
                    pairs.add((-how, min(i, j), max(i, j)))

    def fits(a: int, b: int) -> bool:
        """A line has one date of each app: what an app keeps apart stays apart, whatever another one says of both."""
        told = {rows[i]["app"]: (rows[i]["start"], fold(rows[i]["title"])) for i in joined[a]}
        return all(told.get(rows[j]["app"], (rows[j]["start"], fold(rows[j]["title"]))) == (rows[j]["start"], fold(rows[j]["title"])) for j in joined[b])
    for _, i, j in sorted(pairs):                        # the surest first
        a, b = sorted((root(i), root(j)))
        if a != b and not split(rows[i], rows[j]) and fits(a, b):
            parent[b] = a
            joined[a] += joined.pop(b)
    groups: dict[int, list[int]] = {}
    for i in range(len(rows)):
        groups.setdefault(root(i), []).append(i)
    by_day: dict[str, list[int]] = {}
    sure: dict[int, bool] = {}
    for g, members in list(groups.items()):
        head = rows[members[0]]
        day = str(head["start"])[:10]
        for other in by_day.get(day, []):
            if other not in groups:
                continue
            apps = {rows[i]["app"] for i in members} & {rows[i]["app"] for i in groups[other]}
            if apps or any(split(rows[i], rows[j]) for i in members for j in groups[other]):
                continue
            if any(same_words(rows[i], rows[j]) for i in members for j in groups[other]):
                for i in members:
                    sure[id(rows[i])] = False
                groups[other] += members
                del groups[g]
                break
        else:
            by_day.setdefault(day, []).append(g)
    return [_join([rows[i] for i in members], sure) for members in groups.values()]
