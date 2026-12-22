"""Where a fault is in the source of its app, without a model (``docs/commons/faults.md``).

:func:`locate` reads what a report says (the frames of an error, a request that failed, the element somebody pointed at,
the rules that draw it, what looks off) and gives the places of the source that explain it, the most likely first:
``[{file, line, text, why: {es, en}, score}]``. A build that lost its names is no obstacle: what survives in it (texts,
class names, routes, the words around the column of an error) is looked for in the source.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable, Optional

from .._process import run_hidden

SOURCE = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".html", ".css", ".scss", ".vue", ".svelte", ".json", ".j2"}
CODE = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".html", ".vue", ".svelte", ".j2", ".py"}
SKIP = re.compile(r"(^|/)(node_modules|\.venv|\.git|dist|build|vendor|tests?|__tests__|docs|examples|fixtures|hoard_link|hoard-commons|legacy_tests|storybook-static)(/|$)"
                  r"|\.min\.|\.test\.|\.spec\.|package-lock|faustus-plugin|hoard-link\.js$|hoard-copilot\.js$|hoard-theme\.css$|(^|/)test_[^/]*\.py$|/assets/[\w.-]+-[\w-]{8,}\.(js|css)$")
#: The property a thing that looks off usually depends on.
PROPS = {
    "cut": ("overflow", "text-overflow", "white-space", "width", "max-width", "height", "max-height", "line-clamp", "-webkit-line-clamp", "flex"),
    "contrast": ("color", "background", "background-color", "opacity"),
    "overlap": ("position", "margin", "margin-top", "margin-bottom", "margin-left", "top", "left", "right", "bottom", "transform", "line-height", "height", "translate"),
    "overflow": ("width", "min-width", "white-space", "flex", "flex-wrap", "grid-template-columns", "margin-right", "left", "right", "transform"),
    "covered": ("z-index", "position", "top", "left", "right", "bottom", "inset", "pointer-events"),
    "stretched": ("object-fit", "width", "height", "aspect-ratio"),
    "empty": ("display", "visibility", "color", "height"),
}
WHY = {
    "frame": ("ahí saltó el error", "the error was raised there"), "caller": ("lo llamó", "it was called from there"), "bundle": ("código alrededor del error", "code around the error"),
    "route": ("atiende la petición que falla", "answers the request that fails"), "call": ("hace la petición que falla", "makes the request that fails"),
    "rule": ("regla que lo dibuja", "rule that draws it"), "inline": ("estilo puesto en el elemento", "style set on the element"), "element": ("dibuja ese elemento", "draws that element"),
    "text": ("escribe ese texto", "writes that text"), "asset": ("pide ese fichero", "asks for that file"),
}
_cache: "OrderedDict[tuple[str, str], dict[str, str]]" = OrderedDict()
_lock = threading.Lock()


def _git(folder: Path, *args: str) -> str:
    try:
        done = run_hidden(["git", "-C", str(folder), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
        return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def sources(folder: Path) -> dict[str, str]:
    """``{path: text}`` of the app's own source, as it is on disk."""
    commit = _git(folder, "rev-parse", "HEAD").strip()
    stamp = (str(folder), commit + str(len(_git(folder, "status", "--porcelain", "-uno"))))
    with _lock:
        if stamp in _cache:
            _cache.move_to_end(stamp)
            return _cache[stamp]
    names = _git(folder, "ls-files").splitlines() or [p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()]
    out: dict[str, str] = {}
    for name in names:
        path = folder / name
        if Path(name).suffix not in SOURCE or SKIP.search(name):
            continue
        try:
            if path.stat().st_size < 900_000:
                out[name] = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        except (OSError, UnicodeDecodeError):
            continue
    with _lock:
        _cache[stamp] = out
        while len(_cache) > 3:
            _cache.popitem(last=False)
    return out


class _Finds:
    def __init__(self, texts: dict[str, str]):
        self.texts = texts
        self.rows: dict[tuple[str, int], dict[str, Any]] = {}
        self._starts: dict[str, list[int]] = {}
        self.pages = any(name.endswith((".jsx", ".tsx", ".vue", ".svelte")) for name in texts)

    def line_of(self, name: str, at: int) -> int:
        return self.texts[name].count("\n", 0, at) + 1

    def add(self, name: str, line: int, why: str, score: float) -> None:
        if name not in self.texts or line < 1:
            return
        if self.pages and why in ("element", "text") and name.endswith(".py"):
            score *= 0.4                                              # it is drawn by the page: the server only has the words
        near = next((key for key in self.rows if key[0] == name and abs(key[1] - line) <= 2), (name, line))
        row = self.rows.setdefault(near, {"file": name, "line": near[1], "why": why, "score": 0.0, "best": 0.0})
        row["score"] += score if row["score"] == 0 else score * 0.4
        if score > row["best"]:
            row["best"], row["why"], row["line"] = score, why, line

    def spots(self, needle: str, kinds: Iterable[str] = CODE, limit: int = 12, word: bool = False) -> list[tuple[str, int]]:
        found: list[tuple[str, int]] = []
        pattern = re.compile((r"(?<![\w-])" if word else "") + re.escape(needle) + (r"(?![\w-])" if word else ""))
        for name, text in self.texts.items():
            if Path(name).suffix in kinds and needle in text:
                found += [(name, m.start()) for m in list(pattern.finditer(text))[:limit]]
        return found

    def result(self, limit: int = 8) -> list[dict[str, Any]]:
        out = []
        for row in sorted(self.rows.values(), key=lambda r: -r["score"])[:limit]:
            lines = self.texts[row["file"]].split("\n")
            text = lines[row["line"] - 1].strip()[:200] if row["line"] <= len(lines) else ""
            out.append({"file": row["file"], "line": row["line"], "text": text, "why": dict(zip(("es", "en"), WHY[row["why"]])), "kind": row["why"], "score": round(row["score"], 1)})
        return out


# -- an error ----------------------------------------------------------------------------------------------------------

_FRAME = re.compile(r"(?:https?://[^/\s)]+)?(/[^\s():?]+|[\w./-]+\.(?:js|jsx|ts|tsx|mjs|html))(?:\?[^\s:)]*)?:(\d+):(\d+)")


def _bundle(folder: Path, url: str) -> Optional[str]:
    """The text of a served script that is not in git (a build), found by its name."""
    name = url.rsplit("/", 1)[-1]
    for base in ("dist", "client/dist", "web/dist", "static", "public", "apps/web/dist", "frontend/dist", "ui/dist", "build", "."):
        root = folder / base
        if not root.is_dir():
            continue
        direct = root / url.lstrip("/")
        found = direct if direct.is_file() else next((p for p in root.glob(f"assets/{name}")), None)
        if base == "." and not found:                                 # a package that carries its page: app/static/assets
            for top in (p for p in folder.iterdir() if p.is_dir() and p.name not in ("node_modules", ".venv", ".git")):
                found = found or next((p for depth in ("", "*/", "*/*/") for p in top.glob(f"{depth}assets/{name}") if "node_modules" not in p.parts), None)
        if found:
            try:
                return found.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return None
    return None


_WORDS = re.compile(r"\"((?:[^\"\\\n]|\\.){3,90})\"|'((?:[^'\\\n]|\\.){3,90})'|`((?:[^`\\$]|\\.){3,120})[`$]|\.([a-zA-Z_]\w{4,})\b|([a-zA-Z_]\w{4,}):")
_COMMON = {"className", "children", "onClick", "onChange", "length", "button", "value", "style", "string", "object", "function", "number", "undefined", "default", "current", "target",
           "forEach", "filter", "createElement", "preventDefault", "toString", "replace", "includes", "concat", "disabled", "title", "label", "aria-label", "placeholder", "slice", "return"}


def _around(finds: _Finds, text: str, line: int, column: int, score: float) -> None:
    """The place of the source that has the same words as a build has around one column."""
    rows = text.split("\n")
    if line > len(rows):
        return
    row = rows[line - 1]
    if len(row) < 400:                                                # not a minified line: take its neighbours too
        row = "\n".join(rows[max(0, line - 6):line + 5])
        column = sum(len(r) + 1 for r in rows[max(0, line - 6):line - 1]) + column
    # What is read there keeps its names in a build: «n.value.id» is «uri.value.id» in the source.
    read = next((m for m in re.finditer(r"[\w$]+((?:\??\.[A-Za-z_$][\w$]*)+)", row[max(0, column - 160):column + 80]) if m.start() <= min(column, 160) <= m.end()), None)
    if read:
        reach = min(column, 160) - read.start(1)
        names = [m.group(0) for m in re.finditer(r"[A-Za-z_$][\w$]*", read.group(1)) if m.start() <= reach]
        if len(names) > 1 and sum(map(len, names)) > 5:
            chain = re.compile(r"\??\." + r"\??\.".join(map(re.escape, names)) + r"(?![\w$])")
            spots = [(name, m.start()) for name, body in finds.texts.items() if Path(name).suffix in CODE - {".py"} and names[-1] in body for m in chain.finditer(body)]
            for name, where in spots if len(spots) < 5 else []:
                finds.add(name, finds.line_of(name, where), "bundle", score * 1.4 / len(spots))
    at = max(0, column - 420)
    votes: dict[tuple[str, int], float] = {}
    for m in _WORDS.finditer(row, at, min(len(row), column + 420)):
        word = next(g for g in m.groups() if g)
        if word in _COMMON:
            continue
        spots = finds.spots(word, CODE - {".py"}, 8)
        if not spots or len(spots) > 24:
            continue
        near = 1.0 / (1 + abs(m.start() - column) / 90)
        for name, where in spots:
            block = finds.line_of(name, where) // 12
            for side in (block, block + 1):
                votes[(name, side)] = votes.get((name, side), 0) + near / len(spots) ** 0.7
    best = sorted(votes.items(), key=lambda kv: -kv[1])[:2]
    for rank, ((name, block), weight) in enumerate(best):
        if weight < 0.12:
            continue
        lines = finds.texts[name].split("\n")
        first = max(0, (block - 1) * 12)
        words = [next(g for g in m.groups() if g) for m in _WORDS.finditer(row, max(0, column - 90), min(len(row), column + 90))]
        chosen = max(range(first, min(len(lines), first + 26)), key=lambda i: sum(w in lines[i] for w in words if w not in _COMMON), default=first)
        finds.add(name, chosen + 1, "bundle", score * (1 if rank == 0 else 0.5) * min(1.0, 0.45 + weight))


def _errors(finds: _Finds, folder: Path, events: list[dict[str, Any]]) -> None:
    for event in events[:3]:
        own = event.get("frames") or []
        for depth, frame in enumerate(reversed(own)):
            finds.add(frame["file"], int(frame["line"]), "frame" if depth == 0 else "caller", 100 if depth == 0 else max(12, 45 - depth * 10))
        if own:
            continue
        weight = 95.0
        quoted = re.findall(r"['\"`](\w[\w.-]{2,60})['\"`]", event.get("message") or "")
        for m in list(_FRAME.finditer(event.get("stack") or ""))[:6]:
            url, line, column = m.group(1), int(m.group(2)), int(m.group(3))
            if "/api/family/" in url:
                continue
            served = next((name for name in sorted(finds.texts, key=len) if name.endswith(url.lstrip("/")) or name.endswith("/" + url.rsplit("/", 1)[-1])), None)
            if served:
                finds.add(served, line, "frame" if weight == 95 else "caller", weight)
            else:
                text = _bundle(folder, url)
                if text:
                    _around(finds, text, line, column, weight)
            weight *= 0.45
        for word in quoted[:2]:                                       # «reading 'draft'»: whoever reads that name, near what was found
            for name, where in finds.spots("." + word, CODE - {".py"}, 6):
                line = finds.line_of(name, where)
                near = any(row["file"] == name and abs(row["line"] - line) < 30 for row in finds.rows.values())
                finds.add(name, line, "bundle", 40 if near else 8)


# -- a request ---------------------------------------------------------------------------------------------------------

def _requests(finds: _Finds, asked: list[dict[str, Any]], score: float) -> None:
    for row in asked[:3]:
        path = str(row.get("route") or row.get("path") or "").split("?")[0]
        verb = str(row.get("method") or "GET").lower()
        parts = [p for p in path.strip("/").split("/") if p]
        fixed = [p for p in parts if not re.search(r"\d|[{}:…]|^.{25,}$", p)]
        if not fixed:
            continue
        # The longest run of fixed parts that somebody writes in the source, from the most of the path to the least.
        # A router with a prefix writes less of it than whoever calls it: after the callers, whoever answers.
        called = False
        for size in range(len(parts), 0, -1):
            if called and size < max(1, len(parts) - 2):
                break
            runs = ["/".join(parts[i:i + size]) for i in range(len(parts) - size + 1) if all(p in fixed for p in parts[i:i + size])]
            hits = [(run, name, at) for run in runs for name, at in finds.spots(run, CODE, 6)]
            if not hits:
                continue
            answered = False
            for run, name, at in hits if called else hits[:14]:
                text = finds.texts[name]
                start = text.rfind("\n", 0, at) + 1
                around = text[max(0, start - 90):text.find("\n", at) if text.find("\n", at) > 0 else at + 120].lower()
                serves = re.search(r"@\w+\.(get|post|put|patch|delete|api_route)|\b(app|router|r|api)\.(get|post|put|patch|delete|all)\(|add_route|route\(", around)
                if called and not (serves and path.endswith("/" + run)):
                    continue
                answered = answered or bool(serves)
                same = verb in around
                end = path.endswith(run) or path.rstrip("/").endswith(run)
                worth = score * (0.35 + 0.65 * len(run.split("/")) / len(parts)) * (1 if serves else 0.55) * (1 if same else 0.55) * (1 if end else 0.7)
                finds.add(name, finds.line_of(name, at), "route" if serves else "call", worth)
            if answered:
                break
            called = True


# -- something somebody pointed at -------------------------------------------------------------------------------------

def _squeeze(selector: str) -> str:
    return re.sub(r"\s*([>+~,:])\s*", r"\1", re.sub(r"\s+", " ", selector.replace("\"", "").replace("'", ""))).strip()


_RULE = re.compile(r"([^{}@;/]+)\{([^{}]*)\}")


def _styles(finds: _Finds, place: dict[str, Any], wrong: list[dict[str, Any]]) -> None:
    props: list[str] = []
    for w in wrong:
        if w["kind"] == "odd":
            props += list((w.get("differs") or {}).keys())
        props += PROPS.get(w["kind"], ())
    base = {p.split("-")[0] for p in props}
    rules = place.get("rules") or []
    sheets = {name: [(m.start(1) + len(m.group(1)) - len(m.group(1).lstrip()), _squeeze(m.group(1)), m.group(2)) for m in _RULE.finditer(text)]
              for name, text in finds.texts.items() if Path(name).suffix in {".css", ".scss"} or (Path(name).suffix in {".html", ".vue", ".svelte", ".js", ".py", ".j2"} and "{" in text and ("<style" in text or ".replaceSync" in text or "css" in name.lower()))}
    for rank, rule in enumerate(reversed(rules)):                     # the last one that applies wins
        if rule.get("above"):                                         # the colour an element takes from around it
            if "color" not in props:
                continue
            rank = 0
        wanted = _squeeze(rule["selector"])
        named = [p for p in re.findall(r"(?:^|;)\s*([\w-]+)\s*:", rule.get("css") or "")]
        hit = [p for p in named if p in props] or [p for p in named if p.split("-")[0] in base]
        worth = (92 if hit else 22) * (0.9 ** rank)
        if not props and not hit:
            worth = 34 * (0.85 ** rank)
        for name, found in sheets.items():
            for at, selector, body in found:
                if selector != wanted and wanted not in selector.split(","):
                    continue
                inside = [p for p in (hit or named) if re.search(rf"(?:^|[;\s{{]){re.escape(p)}\s*:", body)]
                line = finds.line_of(name, at)
                if hit and inside:                                    # the very declaration, not the top of the rule
                    where = re.search(rf"(?:^|[;\s]){re.escape(inside[0])}\s*:", body)
                    line += finds.texts[name][at:].split("{", 1)[1][:where.start() + 1].count("\n") if where else 0
                    line += finds.texts[name][at:].split("{", 1)[0].count("\n")
                finds.add(name, line, "rule", worth * (1 if inside or not hit else 0.4))


def _tokens(place: dict[str, Any]) -> list[tuple[str, float, bool]]:
    """What the source would say of an element: ``(text, weight, whole word)``."""
    attrs = place.get("attrs") or {}
    out: list[tuple[str, float, bool]] = []
    for key, weight in (("data-testid", 9), ("id", 7), ("aria-label", 6), ("placeholder", 6), ("title", 5), ("name", 4), ("alt", 4), ("href", 2.5), ("for", 3)):
        value = str(attrs.get(key) or "")
        if 2 < len(value) < 90 and not re.search(r"\d{4,}|^radix|_r_", value):
            out.append((value, weight, False))
    cls = str(attrs.get("class") or "").strip()
    if cls:
        if " " in cls:
            out.append((cls, 8, False))
            words = cls.split()
            for size in range(len(words) - 1, 1, -1):                 # the fixed part of a class list with a condition at the end
                out.append((" ".join(words[:size]), 5.5 * size / len(words), False))
        for word in cls.split()[:8]:
            if re.search(r"[a-z]{3}", word) and not re.search(r"\d{4,}", word):
                out.append((word, 2.2 if "-" in word or len(word) > 7 else 1.2, True))
    for n, text in enumerate([place.get("name") or "", *(place.get("texts") or [])]):
        text = text.rstrip("…").strip()
        if 2 < len(text) < 120:
            out.append((text, 6 if n < 3 else 3, False))
    return out


def _element(finds: _Finds, place: dict[str, Any], score: float) -> None:
    votes: dict[tuple[str, int], float] = {}
    lines: dict[tuple[str, int], tuple[float, int]] = {}
    seen: set[str] = set()

    def vote(name: str, at: int, weight: float) -> None:
        line = finds.line_of(name, at)
        for block in (line // 14, line // 14 + 1):
            key = (name, block)
            votes[key] = votes.get(key, 0) + weight
            if weight > lines.get(key, (0, 0))[0]:
                lines[key] = (weight, line)

    def look(text: str, weight: float, word: bool) -> None:
        if text in seen:
            return
        seen.add(text)
        spots = finds.spots(text, CODE | {".json"}, 6, word)
        part = text
        while not spots and " " in part:                              # the text has a value inside: most of it is fixed
            part = part.rsplit(" ", 1)[0]
            if len(part) < max(8, 0.55 * len(text)):
                break
            spots = finds.spots(part, CODE | {".json"}, 6)
            weight *= 0.75
        if not spots or len(spots) > 60:
            return
        rare = weight / len(spots) ** 0.6
        for name, at in spots:
            table = re.search(r"['\"]?([\w.$-]{2,60})['\"]?\s*:\s*[\[{('\"`]*$", finds.texts[name][max(0, at - 90):at])
            i18n = table and re.search(r"i18n|locale|lang|text|strings|messages|(^|/)(es|en)\.", name, re.I)
            vote(name, at, rare * (0.35 if i18n or name.endswith(".json") else 1))
            if table and (i18n or len(text) > 6) and len(table.group(1)) > 2:   # the text lives in a table: follow its key
                key = table.group(1).split(".")[-1]
                used = [s for form in (f"'{table.group(1)}'", f'"{table.group(1)}"', f".{key}") for s in finds.spots(form, CODE, 6) if s[1] != at]
                if used and len(used) < 30:
                    for where, spot in used:
                        vote(where, spot, rare * 1.1 / len(used) ** 0.5)

    for text, weight, word in _tokens(place):
        look(text, weight, word)
    for depth, parent in enumerate((place.get("line") or [])[:5]):
        for key, weight in (("testid", 4), ("id", 3), ("label", 3)):
            if parent.get(key):
                look(str(parent[key]), weight * 0.7 ** depth, False)
        if parent.get("class"):
            look(str(parent["class"]), 2.4 * 0.7 ** depth, False)
    if place.get("heading"):
        look(str(place["heading"]), 1.6, False)
    for name in (place.get("components") or [])[:3]:
        look(name, 3, True)
    top = sorted(votes.items(), key=lambda kv: -kv[1])
    if not top:
        return
    best = top[0][1]
    done: list[tuple[str, int]] = []
    for (name, block), weight in top[:8]:
        line = lines[(name, block)][1]
        if any(n == name and abs(other - line) < 16 for n, other in done):
            continue
        done.append((name, line))
        finds.add(name, line, "element", score * weight / best * min(1.0, 0.4 + best / 9))


def locate(folder: str | Path, detail: dict[str, Any], limit: int = 8) -> list[dict[str, Any]]:
    """The places of the source of ``folder`` that explain a fault (``detail``: a report, or the last event of a cause)."""
    base = Path(folder)
    finds = _Finds(sources(base))
    if not finds.texts:
        return []
    place = detail.get("place") or {}
    wrong = [w for w in place.get("wrong") or [] if isinstance(w, dict)]
    events = [e for e in [detail.get("event"), *(detail.get("causes") or []), *reversed(detail.get("errors") or [])] if isinstance(e, dict)]
    _errors(finds, base, [e for e in events if e.get("kind") in ("page", "server")])
    asked = [e["request"] for e in events if e.get("request")] or [r for r in reversed(detail.get("requests") or []) if r.get("status", 0) >= 400 and (r.get("ago") or 0) < 60000]
    have = max((r["score"] for r in finds.rows.values()), default=0)
    _requests(finds, asked, 60 if have < 60 else 25)
    for event in events:
        if event.get("kind") == "asset" or (event.get("request") or {}).get("status") == 0:
            name = str((event.get("request") or {}).get("path") or "").split("?")[0].rsplit("/", 1)[-1]
            for file, at in finds.spots(name, SOURCE, 5) if len(name) > 3 else []:
                finds.add(file, finds.line_of(file, at), "asset", 80)
    if place:
        _styles(finds, place, wrong)
        for w in wrong:
            if w["kind"] == "image" and w.get("src"):
                name = str(w["src"]).split("?")[0].rsplit("/", 1)[-1]
                for file, at in finds.spots(name, SOURCE, 5) if len(name) > 3 else []:
                    finds.add(file, finds.line_of(file, at), "asset", 85)
            if w["kind"] in ("leak", "language", "format") and len(str(w.get("value") or w.get("text") or "")) > 2:
                for file, at in finds.spots(str(w.get("value") or w["text"]).rstrip("…"), CODE | {".json"}, 5):
                    finds.add(file, finds.line_of(file, at), "text", 70)
        have = max((r["score"] for r in finds.rows.values()), default=0)
        drawn = any(r["why"] == "rule" and r["best"] > 40 for r in finds.rows.values())
        _element(finds, place, 78 if have < 40 else 46 if have < 60 or not drawn else 36)
    step = next((s for s in reversed(detail.get("steps") or []) if s.get("do") in ("click", "double", "choose", "key") and s.get("on")), None)
    if step and not place:
        on = step["on"]
        _element(finds, {"name": on.get("name"), "attrs": {}, "texts": []}, 30)
    elif not place and (detail.get("event") or {}).get("step", {}):
        _element(finds, {"name": detail["event"]["step"].get("name"), "attrs": {}, "texts": []}, 26)
    return finds.result(limit)


def main() -> int:                                                    # python -m hoard_link.hub.fault_where <folder> <report.json>
    import sys
    print(json.dumps(locate(sys.argv[1], json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
