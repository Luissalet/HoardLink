"""``hub_call_many``: the steps of an errand in one call, each using what an earlier one answered.

Putting an order in the pantry was one call per egg. Here the calls go in a list, in order, and an argument may be
``"$1.id"`` (what call 1 answered at ``id``), ``"$bill.items.*.name"`` (from the call named ``bill``) or text with
``${1.id}`` inside. ``each`` repeats a call over a list. A call that fails does not stop the others: only what needed it is
left undone, and it is said. The answers come trimmed, because the agent reads them all; ``keep`` asks for some fields and
``full`` for everything.

Every call goes through :func:`tools.call`, as if it had been made alone: same permissions, same reasons, same undo.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Optional

NAME = "hub_call_many"
MAX_CALLS = 40
MAX_RUNS = 200
ROOM = 16_000                     # characters of all the answers together, unless ``full``
FULL_ROOM = 200_000
_ALL = 1 << 40
_NEVER = frozenset((NAME, "hub_lifecycle"))
_WHOLE = re.compile(r"^\$([A-Za-z0-9_-]+)((?:\.[^.\s${}]+)*)$")
_INSIDE = re.compile(r"\$\{([A-Za-z0-9_-]+)((?:\.[^.\s${}]+)*)\}")

TOOL: dict[str, Any] = {
    "name": NAME,
    "description": "Several calls in one, in order, each using what an earlier one answered / varias llamadas en una.\n"
                   "calls: [{app, tool, arguments}]; without app, a tool of the hub. In the arguments \"$1.id\" is what call 1 answered at id (also "
                   "\"$last.id\", \"$name.id\" with id: \"name\", \"$1.items.*.id\" for a list and \"${1.id}\" inside a text). each: [{…}, {…}] or \"$1.items\" repeats "
                   "the call once per element, added to its arguments or placed with \"$each.field\". A call that fails does not stop the rest, only "
                   "what needed it. Answers come trimmed: keep: [\"id\", \"items.*.name\"] picks fields, full: true gives all. "
                   "Use it whenever you know two or more steps. Keywords: lote, batch, encadenar, todo de una vez, repetir para cada uno.",
    "inputSchema": {"type": "object", "properties": {
        "calls": {"type": "array", "minItems": 1, "maxItems": MAX_CALLS, "items": {"type": "object", "properties": {
            "app": {"type": "string", "description": "App id; leave it out for a tool of the hub."},
            "tool": {"type": "string"},
            "arguments": {"type": "object"},
            "each": {"description": "A list, or a reference to one: the call is made once per element."},
            "id": {"type": "string", "description": "A name for later references."},
            "keep": {"type": "array", "items": {"type": "string"}, "description": "Only these fields of its answer."},
            "reason": {"type": "string", "description": "Why, when it is not the common one."}},
            "required": ["tool"], "additionalProperties": False}},
        "reason": {"type": "string", "minLength": 3, "maxLength": 300, "description": "Why, for the history of every app written to."},
        "stop": {"type": "boolean", "description": "Stop at the first call that fails."},
        "full": {"type": "boolean", "description": "Whole answers."},
        "mode": {"type": "string", "enum": ["propose", "apply"], "description": "propose: keep every change apart for the person to decide."},
        "proposal": {"type": "string", "description": "The proposal the changes go to."},
        "timeout_s": {"type": "number", "default": 300, "description": "For all of them together, up to 900."}},
        "required": ["calls"], "additionalProperties": False},
}


class Missing(Exception):
    """A reference to something that is not there. ``needs`` is the call it waited for, when that one was not done."""

    def __init__(self, text: str, needs: str = "") -> None:
        super().__init__(text)
        self.needs = needs


def budget(args: Any) -> float:
    """Seconds the whole batch may take."""
    try:
        return max(5.0, min(float((args or {}).get("timeout_s") or 300.0), 900.0))
    except (TypeError, ValueError, OverflowError):
        return 300.0


# ---- references ----------------------------------------------------------------------------------------------------------

def walk(value: Any, path: list[str], said: str) -> Any:
    """``value`` at ``path``; ``*`` goes through a list. Raises :class:`Missing` saying what there was."""
    for n, step in enumerate(path):
        if step == "*":
            rows = list(value.values()) if isinstance(value, dict) else value
            if not isinstance(rows, list):
                raise Missing(f"{said}: there is no list at {'.'.join(path[:n]) or 'the answer'}")
            return [walk(row, path[n + 1:], said) for row in rows]
        if isinstance(value, list) and re.fullmatch(r"-?\d+", step) and -len(value) <= int(step) < len(value):
            value = value[int(step)]
        elif isinstance(value, dict) and step in value:
            value = value[step]
        elif n == 0 and step == "result" and isinstance(value, dict):          # the answer of an app is its result
            continue
        else:
            has = ", ".join(list(value)[:12]) if isinstance(value, dict) else f"a list of {len(value)}" if isinstance(value, list) else type(value).__name__
            raise Missing(f"{said}: there is no {step}; there is {has or 'nothing'}")
    return value


class _Answers:
    def __init__(self) -> None:
        self.by: dict[str, Any] = {}
        self.undone: dict[str, str] = {}

    def add(self, names: list[str], value: Any, undone: str = "") -> None:
        for name in names:
            self.by.pop(name, None)
            self.undone.pop(name, None)
            if undone:
                self.undone[name] = undone
            else:
                self.by[name] = value

    def at(self, name: str, path: str, each: Any) -> Any:
        steps = [p for p in path.split(".") if p]
        said = f"${name}{path}"
        if name == "each":
            if each is _NONE:
                raise Missing(f"{said}: this call has no each")
            return walk(each, steps, said)
        if name in self.undone:
            raise Missing(f"it uses call {name}, which was not done", needs=name)
        if name not in self.by:
            raise Missing(f"{said}: no earlier call is called {name}")
        return walk(self.by[name], steps, said)

    def fill(self, value: Any, each: Any) -> Any:
        """``value`` with every reference replaced."""
        if isinstance(value, dict):
            return {k: self.fill(v, each) for k, v in value.items()}
        if isinstance(value, list):
            return [self.fill(v, each) for v in value]
        if not isinstance(value, str) or "$" not in value:
            return value
        whole = _WHOLE.match(value)
        if whole and self._known(whole[1], whole[2]):
            return self.at(whole[1], whole[2], each)

        def put(m: "re.Match[str]") -> str:
            found = self.at(m[1], m[2], each)
            return found if isinstance(found, str) else json.dumps(found, ensure_ascii=False, default=str)
        return _INSIDE.sub(put, value)

    def _known(self, name: str, path: str) -> bool:
        """«$12» and «$5.99» are prices, unless there is a call 12, or call 5 answered a list."""
        if not name.isdigit():
            return True
        if re.fullmatch(r"\.\d\d", path) and not isinstance(self.by.get(name), list):
            return False
        return name in self.by or name in self.undone


_NONE = object()


def _uses_each(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_uses_each(v) for v in value.values())
    if isinstance(value, list):
        return any(_uses_each(v) for v in value)
    return isinstance(value, str) and ("$each" in value or "${each" in value)


# ---- short answers ---------------------------------------------------------------------------------------------------------

def _trim(value: Any, text: int, rows: int, depth: int) -> tuple[Any, bool]:
    if isinstance(value, dict):
        out, cut = {}, False
        for k, v in value.items():
            if v is None or v == "" or v == [] or v == {}:
                continue
            if depth <= 0 and isinstance(v, (dict, list)):
                out[k], cut = f"… {len(v)}", True
                continue
            out[k], less = _trim(v, text, rows, depth - 1)
            cut = cut or less
        return out, cut
    if isinstance(value, list):
        done = [_trim(v, text, rows, depth - 1) for v in value[:rows]]
        out = [v for v, _ in done]
        if len(value) > rows:
            out.append(f"… +{len(value) - rows}")
        return out, len(value) > rows or any(less for _, less in done)
    if isinstance(value, str) and len(value) > text:
        return value[:text].rstrip() + f"… (+{len(value) - text})", True
    return value, False


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


def shares(sizes: list[int], room: int) -> list[int]:
    """The room of each answer: the short ones whole, and what they leave for the long ones."""
    out = [0] * len(sizes)
    for n, i in enumerate(sorted(range(len(sizes)), key=sizes.__getitem__)):
        out[i] = min(sizes[i], room // (len(sizes) - n))
        room -= out[i]
    return out


def short(value: Any, room: int) -> tuple[Any, bool]:
    """``value`` in about ``room`` characters, and whether something was left out. What fits only loses its empty fields; then go the
    long texts, then the long lists, and only at the end what is inside."""
    for text, rows, depth in ((_ALL, _ALL, 60), (2000, 200, 60), (900, 100, 60), (400, 60, 60), (200, 40, 60), (160, 20, 12), (120, 10, 7), (90, 5, 5), (60, 3, 3), (60, 2, 2)):
        out, cut = _trim(value, text, rows, depth)
        if _size(out) <= room:
            return out, cut
    return out, True


def pick(value: Any, paths: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for path in paths[:20]:
        try:
            out[path] = walk(value, [p for p in str(path).split(".") if p], str(path))
        except Missing as exc:
            out.setdefault("missing", []).append(str(exc))
    return out if any(path in out for path in paths) else {**out, "answer": value}         # a wrong name is not worth another call


# ---- the calls ---------------------------------------------------------------------------------------------------------------

def _outcome(answer: Any, app: str) -> tuple[bool, Any]:
    """Whether it was done, and what a later call reads: the result of the app, or the whole answer of the hub's own tool."""
    if not isinstance(answer, dict):
        return True, answer
    done = answer.get("ok") is not False
    return done, answer.get("result") if app and "result" in answer else answer


def run(args: dict[str, Any], send: Callable[[str, dict[str, Any]], Any], clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """The calls of ``args`` in order. ``send(tool, arguments)`` makes one, as :func:`tools.call` does."""
    calls = args.get("calls")
    if not isinstance(calls, list) or not calls or len(calls) > MAX_CALLS or not all(isinstance(c, dict) and str(c.get("tool") or "").strip() for c in calls):
        return {"ok": False, "code": "bad_calls", "error": f"calls is a list of 1 to {MAX_CALLS} with their tool: [{{\"app\": …, \"tool\": …, \"arguments\": {{…}}}}]"}
    common = {k: args[k] for k in ("reason", "mode", "proposal") if isinstance(args.get(k), str) and args[k].strip()}
    for key, reserved in (("mode", "_mode"), ("proposal", "_proposal")):                 # what the caller's headers asked for
        if isinstance(args.get(reserved), str) and key not in common:
            common[key] = args[reserved]
    until = clock() + budget(args)
    answers, seen = _Answers(), []
    counts = {"done": 0, "failed": 0, "skipped": 0}
    stopped = ""
    runs = 0

    def one(call: dict[str, Any], app: str, each: Any) -> dict[str, Any]:
        nonlocal runs
        tool = str(call["tool"]).strip()
        if tool in _NEVER or app == "hub":
            return {"ok": False, "error": f"{tool} cannot go inside {NAME}" if tool in _NEVER else "leave app out for a tool of the hub"}
        given = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        filled = answers.fill(given, each)
        if each is not _NONE and not _uses_each(given):
            if not isinstance(each, dict):
                raise Missing("each has plain values: say where they go with \"$each\"")
            filled = {**filled, **each}
        left = until - clock()
        if left < 1.0:
            raise Missing("there was no time left")
        if runs >= MAX_RUNS:
            raise Missing(f"{MAX_RUNS} calls at most")
        runs += 1
        extra = dict(common)
        if isinstance(call.get("reason"), str) and call["reason"].strip():
            extra["reason"] = call["reason"].strip()
        if app:
            return send("hub_call_app", {"app": app, "tool": tool, "arguments": filled, "timeout_s": min(left, 900.0), **extra})
        return send(tool, filled)

    for n, call in enumerate(calls, 1):
        app = str(call.get("app") or "").strip()
        names = [str(n), "last"] + ([str(call["id"])] if str(call.get("id") or "").strip() else [])
        row: dict[str, Any] = {"n": n, **({"id": call["id"]} if len(names) == 3 else {}), "tool": f"{app}.{call['tool']}" if app else str(call["tool"])}
        seen.append(row)
        if stopped:
            row["skipped"] = f"stopped at call {stopped}"
            counts["skipped"] += 1
            answers.add(names, None, undone="skipped")
            continue
        try:
            over = answers.fill(call["each"], _NONE) if "each" in call else None
            if "each" in call and not isinstance(over, list):
                raise Missing("each is not a list")
            if over is None:
                done, value = _outcome(raw := one(call, app, _NONE), app)
                row["ok"] = done
                row["value"] = value if done else _why(raw, value)
                if isinstance(raw, dict) and raw.get("notes"):
                    row["notes"] = raw["notes"]
                counts["done" if done else "failed"] += 1
                answers.add(names, value, undone="" if done else "failed")
            else:
                values, wrong, notes = [], [], []
                for m, element in enumerate(over):
                    try:
                        done, value = _outcome(raw := one(call, app, element), app)
                    except Missing as exc:
                        done, value, raw = False, None, {"error": str(exc)}
                    if isinstance(raw, dict) and raw.get("notes"):
                        notes += [t for t in raw["notes"] if t not in notes]
                    counts["done" if done else "failed"] += 1
                    if done:
                        values.append(value)
                    else:
                        wrong.append({"element": m, **_why(raw, value)})
                        if args.get("stop") is True:
                            break
                row["ok"] = not wrong
                row["times"] = len(over)
                row["value"] = values
                if wrong:
                    row["failed"] = wrong
                if notes:
                    row["notes"] = notes
                answers.add(names, values, undone="" if values or not over else "failed")
        except Missing as exc:
            row["skipped"] = str(exc)
            counts["skipped"] += 1
            answers.add(names, None, undone="skipped")
        if args.get("stop") is True and row.get("ok") is not True:
            stopped = str(n)
    return _reply(calls, seen, counts, full=args.get("full") is True)


def _why(raw: Any, value: Any) -> dict[str, Any]:
    """What an agent needs to put a failed call right."""
    rows = [r for r in (raw, value) if isinstance(r, dict)]
    out: dict[str, Any] = {}
    for key in ("error", "code", "did_you_mean", "missing", "takes", "hint", "hints"):
        found = next((r[key] for r in rows if r.get(key)), None)
        if found:
            out[key] = found
    return out or {"error": "it failed and did not say why"}


def _reply(calls: list[dict[str, Any]], seen: list[dict[str, Any]], counts: dict[str, int], *, full: bool) -> dict[str, Any]:
    told: list[tuple[dict[str, Any], Any]] = []
    for call, row in zip(calls, seen):
        if "value" not in row:
            continue
        value = row.pop("value")
        if row["ok"] is False and "times" not in row:
            row.update(short(value, 1500)[0])
            continue
        if isinstance(call.get("keep"), list) and call["keep"]:
            value = [pick(v, call["keep"]) for v in value] if "times" in row else pick(value, call["keep"])
        told.append((row, value if full else _trim(value, _ALL, _ALL, 60)[0]))
    trimmed = False
    for (row, value), room in zip(told, shares([_size(value) for _, value in told], FULL_ROOM if full else ROOM)):
        if _size(value) > room:
            value, cut = short(value, max(400, room))
            trimmed = trimmed or cut
        if value not in ({}, [], None, ""):
            row["result"] = value
    out: dict[str, Any] = {"ok": True, **{k: v for k, v in counts.items() if v or k == "done"}}
    if counts["failed"] or counts["skipped"]:
        out["note"] = "What says ok is done: repeat only the rest. / Lo que pone ok ya está hecho: repite solo lo demás."
    if trimmed:
        out["trimmed"] = "Some answers are cut (…): keep picks fields, full: true gives all."
    return {**out, "calls": seen}


def handler(hub: Any, agent: Optional[str], session: str) -> Callable[[dict[str, Any]], Any]:
    def call_many(a: dict[str, Any]) -> Any:
        from . import tools

        return run(a, lambda tool, arguments: tools.call(hub, tool, arguments, agent=agent, session=session))
    return call_many
