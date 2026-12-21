"""When there is time: the free stretches between what is already there, and where a piece of work fits before its date.

Pure functions over wall times of the person's own zone; ``agenda.py`` brings the dates, the hours and the modes.

* **Hours**: when the person does things of each sphere (``{"work": [{"days": "weekdays", "start": "09:00", "end": "18:00"}]}``).
* **Modes with hours** (``modes.py``): while «Escribir» is on from ten to midnight, that time is for its own apps and closed to the
  rest; what belongs to one of its apps goes there first.
* **Trips**: a day away is only offered when nothing else is left, and says where.
* What does not fit in one go is cut in pieces; what does not fit at all says how much is missing, the first gap after the
  date and which reserved stretch could move out of the way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, Callable, Iterable, Optional

from .spheres import parse_days

STEP = 15                 # minutes: slots start on a quarter
GAP = 10                  # minutes kept around something already there
PIECE = 30                # the shortest piece worth sitting down for
LOOK_AHEAD_DAYS = 45

Span = tuple[datetime, datetime]


@dataclass
class ModeTime:
    """A stretch in which a mode is on by its hours."""
    start: datetime
    end: datetime
    id: str
    name: Any
    apps: frozenset[str]
    alone: bool = True                    # nothing else goes in it


@dataclass
class Ground:
    """Everything the search needs to know."""
    now: datetime
    busy: list[tuple[datetime, datetime, dict[str, Any]]] = field(default_factory=list)
    hours: Callable[[date, str], list[Span]] = lambda day, sphere: [(at(day, "09:00"), at(day, "22:00"))]
    modes: list[ModeTime] = field(default_factory=list)
    away: Callable[[date], str] = lambda day: ""
    rest: Callable[[date], int] = lambda day: 0          # how much a holiday or an eve weighs against sitting down to work


def at(day: date, clock: str) -> datetime:
    hour, minute = (int(x) for x in clock.split(":"))
    return datetime.combine(day, dtime()) + timedelta(hours=hour, minutes=minute)


def round_up(moment: datetime, step: int = STEP) -> datetime:
    base = moment.replace(second=0, microsecond=0)
    if base < moment:
        base += timedelta(minutes=1)
    return base + timedelta(minutes=-base.minute % step)


def cut(spans: Iterable[Span], holes: Iterable[Span]) -> list[Span]:
    """``spans`` without ``holes``."""
    out = sorted((a, b) for a, b in spans if b > a)
    for lo, hi in sorted(holes):
        nxt: list[Span] = []
        for a, b in out:
            if hi <= a or lo >= b:
                nxt.append((a, b))
                continue
            if a < lo:
                nxt.append((a, lo))
            if hi < b:
                nxt.append((hi, b))
        out = nxt
    return out


def join(spans: Iterable[Span]) -> list[Span]:
    out: list[Span] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def read_hours(rows: Any) -> list[dict[str, str]]:
    """``[{days, start, end}]`` checked; a stretch that crosses midnight is kept as such."""
    out = []
    for row in rows if isinstance(rows, (list, tuple)) else []:
        try:
            start, end = (f"{int(str(row[k]).split(':')[0]):02d}:{int(str(row[k]).split(':')[1]):02d}" for k in ("start", "end"))
            at(date.today(), start), at(date.today(), end)
            days = row.get("days") or "daily"
            if start == end or not parse_days(days) or not (start < "24:00" and end <= "24:00"):
                continue
        except (KeyError, IndexError, ValueError, TypeError, AttributeError):
            continue
        out.append({"days": days, "start": start, "end": end})
    return out


def on_day(rows: list[dict[str, str]], day: date) -> list[Span]:
    out = []
    for row in rows:
        if day.weekday() in parse_days(row["days"]):
            a, b = at(day, row["start"]), at(day, row["end"])
            out.append((a, b if b > a else b + timedelta(days=1)))
    return join(out)


def free(ground: Ground, d0: date, d1: date, *, sphere: str = "", app: str = "", own_mode_only: bool = False) -> list[tuple[datetime, datetime, Optional[ModeTime]]]:
    """The free stretches between two days for something of ``sphere`` and ``app``, each with the mode it falls in."""
    soon = round_up(ground.now + timedelta(minutes=5))
    holes = [(a - timedelta(minutes=GAP), b + timedelta(minutes=GAP)) for a, b, _ in ground.busy]
    mine = [m for m in ground.modes if app and app in m.apps]
    closed = [(m.start, m.end) for m in ground.modes if m.alone and m not in mine]
    out: list[tuple[datetime, datetime, Optional[ModeTime]]] = []
    for m in mine:                                       # its own hours count even outside the usual ones
        for a, b in cut([(m.start, m.end)], holes):
            if b.date() >= d0 and a.date() <= d1 and b > soon:
                out.append((max(a, soon), b, m))
    if not own_mode_only:
        days = [d0 + timedelta(days=k) for k in range((d1 - d0).days + 1)]
        usual = [span for day in days for span in ground.hours(day, sphere)]
        for a, b in cut(join(usual), [*holes, *closed, *[(m.start, m.end) for m in mine]]):
            if b > soon:
                out.append((max(a, soon), b, None))
    result = []
    for a, b, m in out:
        a = round_up(a)
        if (b - a) >= timedelta(minutes=PIECE if (b - a) >= timedelta(minutes=PIECE) else STEP):
            result.append((a, b, m))
    return sorted(result, key=lambda x: x[0])


def _minutes(a: datetime, b: datetime) -> int:
    return int((b - a).total_seconds() // 60)


def _slot(ground: Ground, a: datetime, minutes: int, mode: Optional[ModeTime]) -> dict[str, Any]:
    out: dict[str, Any] = {"start": a.isoformat(timespec="minutes"), "end": (a + timedelta(minutes=minutes)).isoformat(timespec="minutes"), "minutes": minutes}
    if mode is not None:
        out["mode"] = {"id": mode.id, "name": mode.name}
    if ground.away(a.date()):
        out["away"] = ground.away(a.date())
    return out


def _load(ground: Ground, day: date) -> int:
    return sum(_minutes(max(a, at(day, "00:00")), min(b, at(day, "24:00"))) for a, b, _ in ground.busy if a.date() <= day <= b.date() and b > at(day, "00:00"))


def _worth(ground: Ground, a: datetime, minutes: int, room: int, mode: Optional[ModeTime], limit: Optional[datetime]) -> float:
    days = (a.date() - ground.now.date()).days
    value = 100.0 - 4.0 * min(days, 12) - _load(ground, a.date()) / 12.0
    value += 40 if mode is not None else 0
    value -= 60 if ground.away(a.date()) else 0
    value -= ground.rest(a.date())
    if limit is not None and a.date() == limit.date() and days > 0:
        value -= 12                                      # the last day is for what goes wrong
    if a.hour >= 21:
        value -= 10
    if 0 < room - minutes < PIECE:
        value -= 4                                       # leaves a scrap nobody can use
    return value


def find(ground: Ground, minutes: int, *, due: Optional[datetime] = None, not_before: Optional[datetime] = None, sphere: str = "", app: str = "",
         limit: int = 6) -> dict[str, Any]:
    """Where ``minutes`` fit before ``due`` (a moment; a whole day counts until its end). ``{slots, pieces, free, short, after, could_move}``."""
    minutes = max(STEP, int(minutes))
    first = max(ground.now, not_before) if not_before else ground.now
    far = (due or ground.now + timedelta(days=14))
    look = Ground(first, ground.busy, ground.hours, ground.modes, ground.away, ground.rest)
    stretches = [(a, min(b, far), m) for a, b, m in free(look, first.date(), far.date(), sphere=sphere, app=app) if min(b, far) > a]
    out: dict[str, Any] = {"minutes": minutes, "due": due.isoformat(timespec="minutes") if due else None, "slots": [], "pieces": [],
                           "free": sum(_minutes(a, b) for a, b, _ in stretches), "short": 0, "after": None, "could_move": []}
    options: list[tuple[float, datetime, Optional[ModeTime]]] = []
    for a, b, m in stretches:
        room = _minutes(a, b)
        if room < minutes:
            continue
        starts = [a]
        for clock in ("10:00", "16:00", "19:00"):        # a whole free day offers more than its first minute
            alt = at(a.date(), clock)
            if alt > a + timedelta(minutes=minutes + 30) and alt + timedelta(minutes=minutes) <= b:
                starts.append(alt)
        options += [(_worth(ground, s, minutes, room if s == a else minutes, m, due) - (3 if s != a else 0), s, m) for s in starts]
    options.sort(key=lambda o: (-o[0], o[1]))
    chosen: list[tuple[float, datetime, Optional[ModeTime]]] = []
    for option in options:
        if sum(1 for c in chosen if c[1].date() == option[1].date()) < 2 and len(chosen) < limit:
            chosen.append(option)
    if chosen:
        best = chosen[0][1]
        out["slots"] = [{**_slot(ground, s, minutes, m), **({"best": True} if s == best else {})} for _, s, m in sorted(chosen, key=lambda c: c[1])]
        return out
    if out["free"] >= minutes:                           # in several goes
        left = minutes
        for a, b, m in stretches:
            room = min(left, _minutes(a, b))
            if left - room and left - room < STEP:
                room -= STEP
            if room < min(PIECE, left):
                continue
            out["pieces"].append(_slot(ground, a, room, m))
            left -= room
            if left <= 0:
                return out
        out["pieces"] = []
    out["short"] = max(STEP, minutes - out["free"])
    if due is not None:
        for a, b, m in free(look, due.date(), due.date() + timedelta(days=LOOK_AHEAD_DAYS), sphere=sphere, app=app):
            a = max(a, round_up(due))
            if _minutes(a, b) >= minutes:
                out["after"] = _slot(ground, a, minutes, m)
                break
        out["could_move"] = _movable(ground, minutes, due, first, sphere, app)
    return out


def _movable(ground: Ground, minutes: int, due: datetime, first: datetime, sphere: str, app: str) -> list[dict[str, Any]]:
    """Reserved stretches of other work, due later or never, that would leave enough room and have somewhere to go."""
    out = []
    for i, (a, b, item) in enumerate(ground.busy):
        if item.get("kind") != "block" or a < ground.now or a >= due:
            continue
        others = ground.busy[:i] + ground.busy[i + 1:]
        without = Ground(first, others, ground.hours, ground.modes, ground.away, ground.rest)
        if not any(_minutes(x, min(y, due)) >= minutes for x, y, _ in free(without, first.date(), due.date(), sphere=sphere, app=app) if min(y, due) > x):
            continue
        its_due = item.get("limit")
        room = find(Ground(max(due, ground.now), others, ground.hours, ground.modes, ground.away, ground.rest), _minutes(a, b), due=its_due, sphere=item.get("sphere") or "",
                    app=item.get("work_app") or "", limit=1) if its_due is None or its_due > due else {"slots": []}
        if room["slots"]:
            out.append({"id": item.get("id"), "title": item.get("title"), "start": a.isoformat(timespec="minutes"), "to": room["slots"][0]})
        if len(out) == 3:
            break
    return out


def fits(ground: Ground, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The tasks that will not be done by their date at this pace. Each ``{key, title, minutes, due, sphere, app}``; what is
    due first is served first. Returns them with ``short`` (minutes missing) and ``free`` (minutes there were)."""
    taken: list[Span] = []
    late = []
    for task in sorted(tasks, key=lambda t: (t["due"], -t["minutes"])):
        spans = [(a, min(b, task["due"])) for a, b, _ in free(ground, ground.now.date(), min(task["due"].date(), ground.now.date() + timedelta(days=LOOK_AHEAD_DAYS)),
                                                             sphere=task.get("sphere", ""), app=task.get("app", "")) if min(b, task["due"]) > a]
        room = [(a, b) for a, b in cut(spans, taken) if _minutes(a, b) >= STEP]
        left = task["minutes"]
        used: list[Span] = []
        for a, b in room:
            if left <= 0:
                break
            n = min(left, _minutes(a, b))
            used.append((a, a + timedelta(minutes=n)))
            left -= n
        if left > 0:
            late.append({**task, "short": left, "free": task["minutes"] - left})
        else:
            taken = join([*taken, *used])
    return late
