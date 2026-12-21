"""What the screens facet decides, without a system behind: which monitor is which, how a person calls it, what lives in
each one in each mode, where that is in pixels, how big a letter has to be there and how much light it gives at this hour."""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime
from typing import Any, Iterable, Optional

from .screens_layer import Monitor, Rect, overlap

AMBIENT, WINDOW = "ambient", "window"
#: Parts of a monitor by name, as fractions of what the taskbar leaves free.
AREAS: dict[str, tuple[float, float, float, float]] = {
    "full": (0, 0, 1, 1), "left": (0, 0, .5, 1), "right": (.5, 0, .5, 1), "top": (0, 0, 1, .5), "bottom": (0, .5, 1, .5),
    "left-third": (0, 0, 1 / 3, 1), "center-third": (1 / 3, 0, 1 / 3, 1), "right-third": (2 / 3, 0, 1 / 3, 1),
    "left-two-thirds": (0, 0, 2 / 3, 1), "right-two-thirds": (1 / 3, 0, 2 / 3, 1),
    "top-third": (0, 0, 1, 1 / 3), "middle-third": (0, 1 / 3, 1, 1 / 3), "bottom-third": (0, 2 / 3, 1, 1 / 3),
    "top-left": (0, 0, .5, .5), "top-right": (.5, 0, .5, .5), "bottom-left": (0, .5, .5, .5), "bottom-right": (.5, .5, .5, .5)}
AREA_NAMES = {"full": ("Entera", "Whole"), "left": ("Mitad izquierda", "Left half"), "right": ("Mitad derecha", "Right half"), "top": ("Mitad de arriba", "Top half"),
              "bottom": ("Mitad de abajo", "Bottom half"), "top-third": ("Tercio de arriba", "Top third"), "middle-third": ("Tercio del medio", "Middle third"),
              "bottom-third": ("Tercio de abajo", "Bottom third"), "left-third": ("Tercio izquierdo", "Left third"), "center-third": ("Tercio central", "Centre third"),
              "right-third": ("Tercio derecho", "Right third")}
#: What the Hub itself can put on a monitor: name and how it can be shown (the first is the usual one).
VIEWS: dict[str, dict[str, Any]] = {
    "mesa": {"name": {"es": "La Mesa", "en": "The Desk"}, "as": (AMBIENT, WINDOW)},
    "mapa": {"name": {"es": "Mapa vivo", "en": "Live map"}, "as": (AMBIENT, WINDOW)},
    "faustus": {"name": {"es": "Faustus", "en": "Faustus"}, "as": (AMBIENT, WINDOW)},
    "dia": {"name": {"es": "El día", "en": "The day"}, "as": (AMBIENT,)},
    "sparks": {"name": {"es": "Sparks", "en": "Sparks"}, "as": (AMBIENT, WINDOW)},
    "camara": {"name": {"es": "Cámara o equipo", "en": "Camera or computer"}, "as": (AMBIENT, WINDOW)},
    "negro": {"name": {"es": "Apagada", "en": "Off"}, "as": (AMBIENT,)}}
KINDS = ("app", "cosa", "programa")
DEFAULTS: dict[str, Any] = {
    "auto": {"start": True, "mode": True, "plug": True},
    "distance_cm": 200,
    "night": {"on": True, "start": "22:30", "end": "07:30", "level": 0.35, "off_after_min": 10},
    "away": {"after_min": 20, "level": 0.5},
    "shortcuts": {"place": "Ctrl+Alt+P", "undo": "Ctrl+Alt+Shift+P", "dark": "Ctrl+Alt+N"}}
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "")) if not unicodedata.combining(c)).lower().strip()


# -- which monitor is which ----------------------------------------------------------------------------------------------
def signature(monitors: Iterable[Monitor]) -> tuple[Any, ...]:
    """Two equal ones: nothing has been plugged, unplugged, turned or moved."""
    return tuple(sorted((m.edid, m.port, m.rect, m.scale, m.primary) for m in monitors))


def _alike(monitor: Monitor, known: dict[str, Any]) -> int:
    same_port = bool(monitor.port) and monitor.port == known.get("port")
    if monitor.edid and known.get("edid"):
        if monitor.edid != known["edid"]:
            return 0
        return 100 + (10 if same_port else 0) + (3 if list(monitor.rect) == list(known.get("rect") or []) else 0)
    # One of the two did not say who it was (a cable through an adapter): the connector and the size have to do.
    return 20 if same_port and list(monitor.rect[2:]) == list(known.get("rect") or [0, 0, 0, 0])[2:] else 0


def identify(monitors: list[Monitor], known: dict[str, dict[str, Any]]) -> dict[str, str]:
    """``{handle: id}``: the monitor it is by what it says of itself. Two equal ones without a serial are told apart by
    their connector, and by where they stood. A new one gets a new id."""
    pairs = sorted(((_alike(m, k), m.handle, i) for m in monitors for i, k in known.items()), key=lambda p: (-p[0], p[1], p[2]))
    out: dict[str, str] = {}
    for score, handle, mid in pairs:
        if score and handle not in out and mid not in out.values():
            out[handle] = mid
    n = max([int(i[1:]) for i in known if re.fullmatch(r"m\d+", i)] or [0])
    for m in sorted(monitors, key=lambda m: (m.rect[0], m.rect[1])):
        if m.handle not in out:
            n += 1
            out[m.handle] = f"m{n}"
    return out


def _ranks(values: list[float], near: float) -> list[tuple[int, int]]:
    """``(which group, how many groups)`` of each value; values closer than ``near`` are one group."""
    order, groups = sorted(set(values)), []
    for v in order:
        if groups and v - groups[-1][-1] <= near:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [(next(i for i, g in enumerate(groups) if v in g), len(groups)) for v in values]


_ACROSS = {2: (("izquierda", "left"), ("derecha", "right")), 3: (("izquierda", "left"), ("centro", "centre"), ("derecha", "right"))}
_DOWN = {2: (("arriba", "top"), ("abajo", "bottom")), 3: (("arriba", "top"), ("medio", "middle"), ("abajo", "bottom"))}


def places(monitors: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """How a person would point at each one: «Vertical izquierda», «Arriba derecha». The upright ones are told apart among
    themselves, because nobody says «the third column»."""
    out: dict[str, dict[str, str]] = {}
    groups = [[m for m in monitors if (m["rect"][3] > m["rect"][2]) == upright] for upright in (False, True)]
    for upright, group in enumerate(groups):
        if not group:
            continue
        xs = _ranks([m["rect"][0] + m["rect"][2] / 2 for m in group], min(m["rect"][2] for m in group) * .5)
        ys = _ranks([m["rect"][1] + m["rect"][3] / 2 for m in group], min(m["rect"][3] for m in group) * .4)
        for m, (x, across), (y, down) in zip(group, xs, ys):
            words = []
            if upright and groups[0]:
                words.append(("vertical", "upright"))
            if down > 1:
                words.append(_DOWN[down][y] if down in _DOWN else (f"fila {y + 1}", f"row {y + 1}"))
            if across > 1:
                words.append(_ACROSS[across][x] if across in _ACROSS else (f"columna {x + 1}", f"column {x + 1}"))
            if not words:
                words.append(("única", "only one") if len(monitors) == 1 else ("horizontal", "flat"))
            out[m["id"]] = {"es": " ".join(p[0] for p in words).capitalize(), "en": " ".join(p[1] for p in words).capitalize()}
    return out


_WORDS = {"izquierda": "left", "izda": "left", "izq": "left", "left": "left", "derecha": "right", "dcha": "right", "right": "right", "arriba": "top", "superior": "top",
          "top": "top", "above": "top", "abajo": "bottom", "inferior": "bottom", "bottom": "bottom", "below": "bottom", "vertical": "upright", "vertical.": "upright",
          "upright": "upright", "portrait": "upright", "centro": "centre", "centre": "centre", "center": "centre", "medio": "middle", "middle": "middle",
          "horizontal": "flat", "flat": "flat"}
_MAIN = {"principal", "main", "primary", "primaria"}
_EMPTY = {"la", "el", "de", "del", "en", "a", "al", "pantalla", "monitor", "the", "on", "screen", "display", "one", "in", "at", "mi", "my", "of"}


def find(text: Any, monitors: list[dict[str, Any]]) -> list[str]:
    """The monitors a person may mean with ``text`` (id, name, position or model); empty when none."""
    want = fold(text)
    if not want:
        return []
    for key in ("id", "name", "label"):
        hits = [m["id"] for m in monitors if want == fold(m.get(key))]
        if hits:
            return hits
    words = [w.strip(".,") for w in re.split(r"\s+", want)]
    words = [w for w in words if w and w not in _EMPTY]
    if words and all(w in _MAIN for w in words):
        return [m["id"] for m in monitors if m.get("primary")]
    if words and all(w in _WORDS for w in words):
        named = {m["id"]: set(m["place"]["en"].lower().split()) for m in monitors if m.get("place")}
        asked = {_WORDS[w] for w in words}
        hits = [i for i, says in named.items() if asked <= says]
        if len(hits) > 1:                              # «the left one» is not the upright one when there are both
            exact = [i for i in hits if named[i] == asked]
            hits = exact or hits
        return hits
    return [m["id"] for m in monitors if words and all(w in fold(f"{m.get('name')} {m.get('label')}") for w in words)]


# -- what lives in each one ------------------------------------------------------------------------------------------------
def clean_item(raw: Any) -> tuple[Optional[dict[str, Any]], str]:
    """One thing on a monitor: ``({what, as, area, params}, error)``."""
    if isinstance(raw, str):
        raw = {"what": raw}
    if not isinstance(raw, dict):
        return None, "an item is {what, as?, area?, params?}"
    what = str(raw.get("what") or "").strip()
    kind, _, rest = what.partition(":")
    if what in VIEWS:
        ways = VIEWS[what]["as"]
    elif kind == "app" and _ID.match(rest.lower()):
        what, ways = "app:" + rest.lower(), (WINDOW,)
    elif kind == "programa" and rest.strip():
        what, ways = "programa:" + rest.strip().lower(), (WINDOW,)
    elif kind == "cosa" and rest.startswith("hoard://"):
        ways = (AMBIENT, WINDOW)
    else:
        return None, f"what: unknown {what or '(empty)'}; one of {', '.join(VIEWS)}, app:<id>, cosa:hoard://…, programa:<exe>"
    way = str(raw.get("as") or ways[0])
    if way not in ways:
        return None, f"as: {what} can only be shown as {' or '.join(ways)}"
    area = raw.get("area") or "full"
    if isinstance(area, str):
        if area not in AREAS:
            return None, f"area: one of {', '.join(AREAS)} or [x, y, width, height] from 0 to 1"
    else:
        try:
            x, y, w, h = (round(float(v), 4) for v in area)
        except (TypeError, ValueError):
            return None, "area: a name or [x, y, width, height] from 0 to 1"
        if not (-.5 <= x < 1 and -.5 <= y < 1 and .05 <= w <= 1.5 and .05 <= h <= 1.5):
            return None, "area: [x, y, width, height] from 0 to 1"
        area = [x, y, w, h]
    params = {str(k)[:32]: v for k, v in (raw.get("params") or {}).items() if isinstance(v, (str, int, float, bool))} if isinstance(raw.get("params"), dict) else {}
    return {"what": what, "as": way, "area": area, **({"params": params} if params else {})}, ""


def clean_items(raw: Any) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(raw, (list, tuple)):
        return [], "a list of items"
    out = []
    for one in list(raw)[:12]:
        item, error = clean_item(one)
        if item is None:
            return [], error
        out.append(item)
    return out, ""


def scene(scenes: dict[str, Any], mode: str, now: Optional[dict[str, Any]] = None, base: str = "todo") -> dict[str, list[dict[str, Any]]]:
    """What each monitor holds in ``mode``: its own, else what it holds without a mode; ``now`` is what was put for a while."""
    return {**(scenes.get(base) or {}), **(scenes.get(mode) or {} if mode != base else {}), **(now or {})}


def area_rect(work: Rect, area: Any) -> Rect:
    x, y, w, h = AREAS[area] if isinstance(area, str) else area
    left, top = work[0] + round(work[2] * x), work[1] + round(work[3] * y)
    return left, top, work[0] + round(work[2] * (x + w)) - left, work[1] + round(work[3] * (y + h)) - top


def rect_area(work: Rect, rect: Rect) -> Any:
    """The part of a monitor a window takes: by its name when it is one of ours, else its fractions."""
    for name in AREAS:
        if near(area_rect(work, name), rect, 12):
            return name
    return [round((rect[0] - work[0]) / work[2], 4), round((rect[1] - work[1]) / work[3], 4), round(rect[2] / work[2], 4), round(rect[3] / work[3], 4)]


def near(a: Rect, b: Rect, tolerance: int = 16) -> bool:
    return abs(a[0] - b[0]) <= tolerance and abs(a[1] - b[1]) <= tolerance and abs(a[0] + a[2] - b[0] - b[2]) <= tolerance and abs(a[1] + a[3] - b[1] - b[3]) <= tolerance


def monitor_of(rect: Rect, monitors: dict[str, Monitor]) -> Optional[str]:
    """The id of the monitor that shows most of ``rect``."""
    best = max(monitors, key=lambda i: overlap(rect, monitors[i].rect), default=None)
    return best if best is not None and overlap(rect, monitors[best].rect) else None


def into(rect: Rect, work: Rect) -> Rect:
    """``rect`` moved (and shrunk if it must) so that all of it is inside ``work``."""
    w, h = min(rect[2], work[2]), min(rect[3], work[3])
    return max(work[0], min(rect[0], work[0] + work[2] - w)), max(work[1], min(rect[1], work[1] + work[3] - h)), w, h


def suggest(monitors: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """A first arrangement: the main monitor and the one next to it stay free to work, an upright one holds the day (a list
    is tall), and the rest get what is worth seeing from the corner of the eye."""
    main = next((m for m in monitors if m.get("primary")), monitors[0] if monitors else None)
    if main is None or len(monitors) < 2:
        return {}

    def away(m: dict[str, Any]) -> float:
        return math.dist((m["rect"][0] + m["rect"][2] / 2, m["rect"][1] + m["rect"][3] / 2), (main["rect"][0] + main["rect"][2] / 2, main["rect"][1] + main["rect"][3] / 2))

    rest = sorted((m for m in monitors if m is not main), key=away)
    upright = [m for m in rest if m["rect"][3] > m["rect"][2]]
    flat = [m for m in rest if m not in upright]
    if len(rest) >= 4 and flat:                        # with room to spare, the flat one beside the main one is for windows
        level = [m for m in flat if abs(m["rect"][1] - main["rect"][1]) < main["rect"][3] / 2]
        flat.remove(level[0] if level else flat[0])
    out: dict[str, list[dict[str, Any]]] = {}
    for m, what in zip(upright, ("dia", "faustus")):
        out[m["id"]] = [clean_item(what)[0]]
    left = [w for w in ("mapa", "sparks", "dia", "mesa", "faustus") if w not in {i[0]["what"] for i in out.values()}]
    for m, what in zip([*flat, *upright[2:]], left):
        out[m["id"]] = [clean_item(what)[0]]
    return out


# -- how it is read ----------------------------------------------------------------------------------------------------------
def minute_of_arc(monitor: dict[str, Any], distance_cm: float) -> float:
    """Real pixels in one minute of arc seen from ``distance_cm``. A monitor that does not say its size is taken as a 24 inch."""
    width, mm = monitor["rect"][2], (monitor.get("mm") or (0, 0))[0]
    if mm < 100:
        diagonal = math.hypot(*monitor["rect"][2:])
        mm = 24 * 25.4 * width / diagonal if diagonal else 531
    return round(distance_cm * 10 * math.tan(math.radians(1 / 60)) * width / mm, 3)


def _minutes(text: str) -> int:
    hour, minute = text.split(":")
    return int(hour) * 60 + int(minute)


def night_part(moment: datetime, start: str, end: str, ramp: int = 30) -> float:
    """0 by day, 1 at night; it comes and goes over ``ramp`` minutes, so nobody sees a jump."""
    now, a, b = moment.hour * 60 + moment.minute + moment.second / 60, _minutes(start), _minutes(end)
    if a == b:
        return 0.0
    length, since = (b - a) % 1440, (now - a) % 1440
    if since < length:
        return min(1.0, since / ramp if ramp else 1.0)
    after = since - length
    return max(0.0, 1 - after / ramp) if ramp else 0.0


def light(moment: datetime, idle_s: float, settings: dict[str, Any], *, dark: bool = False) -> dict[str, Any]:
    """How much light the ambient views give: ``{level (0 to 1), night (0 to 1), why}``."""
    night, away = settings["night"], settings["away"]
    part = night_part(moment, night["start"], night["end"]) if night["on"] else 0.0
    if dark:
        return {"level": 0.0, "night": round(part, 2), "why": "dark"}
    level, why = 1 - part * (1 - night["level"]), "night" if part else "day"
    if part >= 1 and night["off_after_min"] and idle_s >= night["off_after_min"] * 60:
        return {"level": 0.0, "night": 1.0, "why": "nobody"}
    if away["after_min"] and idle_s >= away["after_min"] * 60 and part < 1:
        level, why = min(level, away["level"]), "away"
    return {"level": round(level, 2), "night": round(part, 2), "why": why}


def clean_settings(raw: Any, now: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """``raw`` over ``now``: ``(settings, errors)``."""
    out = {k: dict(v) if isinstance(v, dict) else v for k, v in now.items()}
    if not isinstance(raw, dict):
        return out, ["settings: an object"]
    errors = [f"unknown: {k}" for k in raw if k not in DEFAULTS]

    def number(part: str, key: str, low: float, high: float) -> None:
        value = (raw.get(part) or {}).get(key)
        if value is None:
            return
        if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high:
            out[part][key] = value
        else:
            errors.append(f"{part}.{key}: from {low} to {high}")

    for part in ("auto", "night", "away", "shortcuts"):
        value = raw.get(part)
        if value is None:
            continue
        if not isinstance(value, dict) or set(value) - set(DEFAULTS[part]):
            errors.append(f"{part}: {{{', '.join(DEFAULTS[part])}}}")
            raw = {**raw, part: {}}
    for key in DEFAULTS["auto"]:
        if (raw.get("auto") or {}).get(key) is not None:
            out["auto"][key] = bool(raw["auto"][key])
    if (raw.get("night") or {}).get("on") is not None:
        out["night"]["on"] = bool(raw["night"]["on"])
    for key in ("start", "end"):
        value = (raw.get("night") or {}).get(key)
        if value is not None:
            if _HHMM.match(str(value)):
                out["night"][key] = str(value).zfill(5)
            else:
                errors.append(f"night.{key}: HH:MM")
    number("night", "level", .05, 1)
    number("night", "off_after_min", 0, 600)
    number("away", "after_min", 0, 600)
    number("away", "level", 0, 1)
    if raw.get("distance_cm") is not None:
        if isinstance(raw["distance_cm"], (int, float)) and 40 <= raw["distance_cm"] <= 800:
            out["distance_cm"] = raw["distance_cm"]
        else:
            errors.append("distance_cm: from 40 to 800")
    from .screens_layer import parse_keys
    for key, value in (raw.get("shortcuts") or {}).items():
        if value in ("", None) or parse_keys(value):
            out["shortcuts"][key] = str(value or "")
        else:
            errors.append(f"shortcuts.{key}: like Ctrl+Alt+P")
    return out, errors
