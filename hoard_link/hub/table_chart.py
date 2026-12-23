"""A small chart of a table, as an SVG that prints: bars, a line, areas or a pie of the first text column and the numeric ones.

Plain attributes carry the colours of paper, so the drawing is right in a PDF, a slide or a book; its classes (``eje``, ``txt``,
``s1``…``s8``) let a page repaint it with its own theme."""

from __future__ import annotations

import html
import math
import re
from typing import Any, Mapping, Optional, Sequence

PALETTE = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
INK, SOFT, HAIR, PAPER = "#191919", "#666666", "#dcdcd8", "#ffffff"
FONT = "Source Sans 3, Segoe UI, Helvetica, Arial, sans-serif"
WIDE, HIGH = 720, 400
MAX_POINTS = {"bars": 40, "pie": 6, "line": 400, "area": 400}


def _bare(value: Any) -> str:
    return re.sub(r"[\s\u00a0\u202f%€$£']|[A-Za-zµ°²³]+$", "", str(value)).replace("−", "-")


def dots_group(values: Sequence[Any]) -> bool:
    """Whether the dots of a column part thousands (``1.720 €`` beside ``1.284,50 €``) and do not mark decimals."""
    texts = [_bare(v) for v in values if isinstance(v, str)]
    dotted = [t for t in texts if "." in t]
    if not dotted or any(not re.fullmatch(r"[-+]?\d{1,3}(\.\d{3})+(,\d+)?", t) for t in dotted):
        return False
    return any("," in t or t.count(".") > 1 for t in texts) or any("€" in str(v) for v in values)


def number(value: Any, grouped: bool = False) -> Optional[float]:
    """The figure in a cell: ``1.284,50 €``, ``12 %``, ``-3.5``; None when it is not one. ``grouped``: see :func:`dots_group`."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    text = _bare(value)
    if not re.fullmatch(r"[-+]?\d[\d.,]*", text):
        return None
    comma, dot = text.rfind(","), text.rfind(".")
    if comma >= 0 and dot >= 0:                                  # the last one is the decimal mark
        text = text.replace("." if comma > dot else ",", "").replace(",", ".")
    elif comma >= 0:
        text = text.replace(",", "") if text.count(",") > 1 else text.replace(",", ".")
    elif grouped or text.count(".") > 1:
        text = text.replace(".", "")
    try:
        return float(text)
    except ValueError:
        return None


def series_of(columns: Sequence[Any], rows: Sequence[Sequence[Any]]) -> tuple[str, list[str], list[tuple[str, list[Optional[float]]]]]:
    """``(name of the axis, categories, [(name, values)])``: the first column that is not figures names the points."""
    names = [str(c if not isinstance(c, Mapping) else c.get("es") or "") for c in columns]
    values = []
    for i in range(len(names)):
        column = [r[i] if i < len(r) else None for r in rows]
        grouped = dots_group(column)
        values.append([number(v, grouped) for v in column])
    filled = [sum(1 for r in rows if i < len(r) and r[i] not in (None, "")) for i in range(len(names))]
    figures = [i for i in range(len(names)) if filled[i] and sum(v is not None for v in values[i]) >= filled[i] * 0.6]
    label = next((i for i in range(len(names)) if i not in figures), None)
    if label is None and len(figures) > 1:
        label = figures.pop(0)                                   # all figures: the first one is the axis (a year, a dose)
    points = [str(r[label]) if label is not None and label < len(r) and r[label] is not None else str(n + 1) for n, r in enumerate(rows)]
    return (names[label] if label is not None else ""), points, [(names[i], values[i]) for i in figures if i != label][:len(PALETTE)]


def ticks(low: float, high: float, target: int = 5) -> list[float]:
    span = (high - low) or abs(high) or 1.0
    raw = span / target
    base = 10 ** math.floor(math.log10(raw))
    step = next(m * base for m in (1, 2, 2.5, 5, 10) if m * base >= raw * 0.999)
    first = math.floor(low / step + 1e-9) * step
    out = []
    while True:
        out.append(round(first + len(out) * step, 10))
        if out[-1] >= high - step * 1e-6 or len(out) > 14:
            return out


def said(value: float, lang: str = "es", short: bool = False) -> str:
    text, unit = "", ""
    if short and abs(value) >= 1e6:
        value, unit = value / 1e6, " M"
    elif short and abs(value) >= 1e4:
        value, unit = value / 1e3, " mil" if lang != "en" else "k"
    text = f"{value:,.2f}".rstrip("0").rstrip(".") if value % 1 else f"{value:,.0f}"
    return (text.replace(",", "\u0000").replace(".", ",").replace("\u0000", ".") if lang != "en" else text) + unit


def _wide(text: str, size: float = 12) -> float:
    return sum(0.3 if c in "iljt.,:;'| " else 0.86 if c in "MWmw@%" else 0.62 if c.isupper() else 0.53 for c in text) * size


def _cut(text: str, room: float, size: float = 12) -> str:
    if _wide(text, size) <= room:
        return text
    while text and _wide(text + "…", size) > room:
        text = text[:-1]
    return text.rstrip() + "…"


def chart_svg(columns: Sequence[Any], rows: Sequence[Sequence[Any]], kind: str = "bars", *, lang: str = "es") -> str:
    """The SVG, or ``ValueError`` when the table has no figures to draw."""
    axis, points, series = series_of(columns, rows)
    series = [(n, v[:MAX_POINTS.get(kind, 400)]) for n, v in series]
    points = points[:MAX_POINTS.get(kind, 400)]
    if not series or not points:
        raise ValueError("no figures to draw")
    out: list[str] = []

    def text(x: float, y: float, words: str, *, anchor: str = "start", cls: str = "txt", size: float = 12, weight: int = 400) -> None:
        out.append(f'<text class="{cls}" x="{x:.1f}" y="{y:.1f}" fill="{INK if cls == "fuerte" else SOFT}" font-size="{size:g}"'
                   f'{f" text-anchor={chr(34)}{anchor}{chr(34)}" if anchor != "start" else ""}{f" font-weight={chr(34)}{weight}{chr(34)}" if weight != 400 else ""}>{html.escape(words)}</text>')
    if kind == "pie":
        _pie(out, text, points, series[0], lang)
        return _wrap(out, points, series, axis)
    top, bottom, right = 14.0, 34.0, 16.0
    if len(series) > 1:                                          # one name per colour, in the order of the columns
        x, row = 0.0, 0
        for i, (name, _v) in enumerate(series):
            name = _cut(name, 180)
            long = 14 + _wide(name) + 18
            if x + long > WIDE and x:
                x, row = 0.0, row + 1
            out.append(f'<rect class="s{i + 1}" x="{x:.1f}" y="{4 + row * 18}" width="9" height="9" rx="2" fill="{PALETTE[i]}"/>')
            text(x + 14, 13 + row * 18, name)
            x += long
        top += 14 + row * 18
    flat = [v for _n, vs in series for v in vs if v is not None]
    zero = kind != "line" or min(flat) >= 0 and min(flat) < (max(flat) - min(flat)) * 1.5
    low, high = min([*flat, 0] if zero else flat), max([*flat, 0] if zero else flat)
    marks = ticks(low, high if high > low else low + 1)
    low, high = marks[0], marks[-1]
    left = max(_wide(said(m, lang, True)) for m in marks) + 12
    wide, deep = WIDE - left - right, HIGH - top - bottom

    def up(v: float) -> float:
        return top + deep * (1 - (v - low) / (high - low))
    for m in marks:
        out.append(f'<line class="eje" x1="{left:.1f}" x2="{WIDE - right}" y1="{up(m):.1f}" y2="{up(m):.1f}" stroke="{SOFT if m == 0 else HAIR}" stroke-width="1"/>')
        text(left - 8, up(m) + 4, said(m, lang, True), anchor="end")
    band = wide / len(points)
    centre = (lambda i: left + band * (i + 0.5)) if kind == "bars" or len(points) == 1 else (lambda i: left + wide * i / (len(points) - 1))
    room = max(band - 8, 26.0)                                   # a name under each point, or under as many as fit
    edge = -1e9
    for i, p in enumerate(points):
        words = _cut(p, max(room, 84.0) if len(points) > 1 else wide)
        half = _wide(words) / 2
        x = min(max(centre(i), half + 2), WIDE - half - 2)
        if x - half < edge + 8:
            continue
        edge = x + half
        text(x, HIGH - bottom + 20, words, anchor="middle")
    if kind == "bars":
        thick = min(24.0, max(1.5, (band * 0.72 - 2 * (len(series) - 1)) / len(series)))
        group = thick * len(series) + 2 * (len(series) - 1)
        for s, (name, values) in enumerate(series):
            for i, v in enumerate(values):
                if v is None:
                    continue
                x, y0, y1 = centre(i) - group / 2 + s * (thick + 2), up(0), up(v)
                r = min(4.0, thick / 2, abs(y1 - y0))
                d = f"M{x:.1f} {y0:.1f}V{y1 + (r if v >= 0 else -r):.1f}q0 {-r if v >= 0 else r:.1f} {r:.1f} {-r if v >= 0 else r:.1f}h{thick - 2 * r:.1f}q{r:.1f} 0 {r:.1f} {r if v >= 0 else -r:.1f}V{y0:.1f}z"
                out.append(f'<path class="s{s + 1}" d="{d}" fill="{PALETTE[s]}"><title>{html.escape(points[i])}, {html.escape(name)}: {said(v, lang)}</title></path>')
        if len(series) == 1 and len(points) <= 12:               # few bars: the figure is written on each
            for i, v in enumerate(series[0][1]):
                if v is not None:
                    text(centre(i), up(v) + (-6 if v >= 0 else 15), said(v, lang, abs(v) >= 1e5), anchor="middle", cls="fuerte")
    else:
        for s, (name, values) in enumerate(series):
            runs: list[list[tuple[float, float]]] = [[]]
            for i, v in enumerate(values):
                if v is None:
                    runs.append([])
                else:
                    runs[-1].append((centre(i), up(v)))
            for run in runs:
                if not run:
                    continue
                line = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in run)
                if kind == "area":
                    out.append(f'<path class="s{s + 1}" d="{line}L{run[-1][0]:.1f} {up(max(low, 0)):.1f}L{run[0][0]:.1f} {up(max(low, 0)):.1f}z" fill="{PALETTE[s]}" fill-opacity="0.18"/>')
                out.append(f'<path class="l{s + 1}" d="{line}" fill="none" stroke="{PALETTE[s]}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
                if len(run) == 1 or len(points) <= 12:
                    out += [f'<circle class="s{s + 1} punto" cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{PALETTE[s]}" stroke="{PAPER}" stroke-width="2"/>' for x, y in run]
    return _wrap(out, points, series, axis)


def _pie(out: list[str], text: Any, points: Sequence[str], one: tuple[str, Sequence[Optional[float]]], lang: str) -> None:
    pairs = [(p, v) for p, v in zip(points, one[1]) if v and v > 0]
    whole = sum(v for _p, v in pairs) or 1
    turn, cx, cy, r = -math.pi / 2, 190.0, HIGH / 2, 168.0
    for i, (name, v) in enumerate(pairs):
        end = turn + v / whole * 2 * math.pi
        at = lambda a: f"{cx + r * math.cos(a):.1f} {cy + r * math.sin(a):.1f}"  # noqa: E731
        d = f"M{cx} {cy}L{at(turn)}A{r} {r} 0 {int(end - turn > math.pi)} 1 {at(end)}z" if len(pairs) > 1 else f"M{cx - r} {cy}a{r} {r} 0 1 0 {2 * r} 0a{r} {r} 0 1 0 {-2 * r} 0z"
        out.append(f'<path class="s{i + 1} porcion" d="{d}" fill="{PALETTE[i]}" stroke="{PAPER}" stroke-width="2"/>')
        y = cy - (len(pairs) - 1) * 14 + i * 28
        out.append(f'<rect class="s{i + 1}" x="410" y="{y - 9:.1f}" width="10" height="10" rx="2" fill="{PALETTE[i]}"/>')
        text(428, y, _cut(name, 170, 13), cls="fuerte", size=13)
        text(WIDE - 4, y, f"{said(v, lang)} ({said(round(v / whole * 100, 1), lang)} %)", anchor="end", size=13)
        turn = end


def _wrap(out: Sequence[str], points: Sequence[str], series: Sequence[tuple[str, Any]], axis: str) -> str:
    about = html.escape(f"{', '.join(n for n, _ in series)}{' / ' + axis if axis else ''} ({len(points)})")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDE} {HIGH}" width="{WIDE}" height="{HIGH}" role="img" aria-label="{about}" font-family="{FONT}">'
            + "".join(out) + "</svg>")


__all__ = ["chart_svg", "series_of", "number", "PALETTE", "WIDE", "HIGH"]
