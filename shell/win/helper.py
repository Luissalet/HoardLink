"""What the window shell cannot ask Windows by itself: which window is in front and what is chosen in it, giving the focus
back, and whether something is being dragged towards an edge.

The shell starts it with the Hub's own interpreter (no console) and talks to it in lines of JSON: orders on stdin, answers
and events on stdout. It ends when the shell does, because its input closes. Standard library only; run as a file.

Orders ``{"id": 1, "do": …}``:

* ``grab`` ``{limit?, shell?}``: two answers with that id. ``{front: {window, pid, exe, title, kind, rect}}`` as soon as the shell may
  take the focus, then ``{chosen: {paths?, text?, more?, url?, title?, program?}, ms}``. An address without text or files is
  the page that a browser shows. ``shell`` is the number of the process that asks, whose own window may have the focus by then.
* ``back``: give the focus back to the window of the last ``grab``. ``{ok}``
* ``bring`` ``{window, kin?}``: put that window in front, for a program that may not do it by itself; with ``kin``, only when what
  is in front belongs to the same program (one window of the family opens another). ``{ok}``
* ``clip``: what was copied last, if any program may read it. ``{clip: {paths?, text?, image?, age}}``
* ``allow``: let the next program that opens a window put it in front.
* ``dress`` ``{window}``: that window appears and goes without the system's animation.
* ``watch`` ``{zones: [{id, rect: [left, top, right, bottom], dwell}], full, own?}``: from then on ``{event: "near", zone, x, y}`` when
  something dragged stays in a zone (real pixels), ``{event: "far"}`` when it leaves, ``{event: "free"}`` when the button is let go, and
  ``{event: "full", on}`` when a game takes the whole screen or leaves it. From a window of the program ``own`` to
  another of them nothing is said: its pages have their own tray.

:class:`Desk` is all it knows of the system; ``win32.py`` is the one of Windows, and a test brings its own (``HOARD_DESK``).
"""

from __future__ import annotations

import importlib.util
import json
import os
import queue
import sys
import threading
import time
from typing import Any, Optional

HELD_S = 0.12           # a click is not a drag
MOVED_PX = 10
IDLE_S, DRAG_S, FULL_S = 0.09, 0.03, 1.5
TEXT_LIMIT = 20_000


class Desk:
    """A computer that says nothing."""

    def prepare(self) -> None:
        """Called once in the thread that asks what is chosen."""

    def front(self) -> dict[str, Any]:
        return {}

    def focus(self, front: dict[str, Any]) -> Any:
        """Take hold of what has the focus, before it loses it."""

    def chosen(self, front: dict[str, Any], focused: Any, limit: int) -> dict[str, Any]:
        return {}

    def back(self, front: dict[str, Any]) -> bool:
        return False

    def bring(self, window: int) -> bool:
        return False

    def kin(self, window: int) -> bool:
        """What is in front is another window of the same program."""
        return False

    def allow(self) -> None:
        pass

    def dress(self, window: int) -> None:
        pass

    def pointer(self) -> tuple[int, int, bool]:
        return 0, 0, False

    def moving(self) -> bool:
        """A window is being moved or sized."""
        return False

    def over(self, x: int, y: int, program: str) -> bool:
        """The window under that point belongs to ``program``."""
        return False

    def full(self) -> bool:
        return False

    def copies(self) -> int:
        """A number that changes when something is copied."""
        return 0

    def clip(self) -> dict[str, Any]:
        return {}


def system() -> Desk:
    own = os.environ.get("HOARD_DESK")
    path = own or (os.path.join(os.path.dirname(os.path.abspath(__file__)), "win32.py") if os.name == "nt" else "")
    if not path:
        return Desk()
    spec = importlib.util.spec_from_file_location("hoard_desk_system", path)
    module = importlib.util.module_from_spec(spec)          # type: ignore[arg-type]
    spec.loader.exec_module(module)                         # type: ignore[union-attr]
    return module.desk(Desk)


class Watch:
    """Whether something is being dragged towards a zone. Pure: :meth:`look` is told the pointer and the time."""

    def __init__(self) -> None:
        self.zones: list[dict[str, Any]] = []
        self.down_at: Optional[float] = None
        self.start = (0, 0)
        self.moved = False
        self.entered: Optional[tuple[str, float]] = None
        self.told: Optional[str] = None

    @staticmethod
    def _inside(zone: dict[str, Any], x: int, y: int) -> bool:
        left, top, right, bottom = zone["rect"]
        return left <= x < right and top <= y < bottom

    def look(self, x: int, y: int, down: bool, now: float, moving: Any = lambda: False) -> Optional[dict[str, Any]]:
        if not down:
            was, self.down_at, self.entered, told, self.told, self.moved = self.down_at, None, None, self.told, None, False
            return {"event": "free"} if was is not None and told else None
        if self.down_at is None:
            self.down_at, self.start = now, (x, y)
            return None
        if abs(x - self.start[0]) + abs(y - self.start[1]) >= MOVED_PX:
            self.moved = True
        zone = next((z for z in self.zones if self._inside(z, x, y)), None)
        if zone is None:
            self.entered = None
            if self.told:
                self.told = None
                return {"event": "far"}
            return None
        if self.told == zone["id"]:
            return None
        if self.entered is None or self.entered[0] != zone["id"]:
            self.entered = (zone["id"], now)
        if not self.moved or now - self.down_at < HELD_S or now - self.entered[1] < float(zone.get("dwell") or 0):
            return None
        if self._inside(zone, *self.start) or moving():      # a press that began here, or a window on its way to the edge
            return None
        self.told = zone["id"]
        return {"event": "near", "zone": zone["id"], "x": x, "y": y}


class Helper:
    def __init__(self, desk: Desk, out: Any = None) -> None:
        self.desk, self.out = desk, out or sys.stdout
        self.lock = threading.Lock()
        self.work: queue.Queue[Optional[dict[str, Any]]] = queue.Queue()
        self.last: dict[str, Any] = {}
        self.watch = Watch()
        self.full = False
        self.ends = threading.Event()
        self.copied = (0, 0.0)

    def say(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=True, separators=(",", ":")) + "\n"
        with self.lock:
            try:
                self.out.write(line)
                self.out.flush()
            except (OSError, ValueError):
                self.ends.set()

    def fails(self, where: str, exc: BaseException) -> None:
        self.say({"event": "log", "text": f"{where}: {type(exc).__name__}: {exc}"[:300]})

    def order(self, message: dict[str, Any]) -> None:
        do, key = message.get("do"), message.get("id")
        if do in ("grab", "clip"):
            self.work.put(message)                           # these ask other programs, which may take their time
        elif do == "back":
            self.say({"id": key, "ok": self.desk.back(self.last)})
        elif do == "bring":
            window = int(message.get("window") or 0)
            self.say({"id": key, "ok": (not message.get("kin") or self.desk.kin(window)) and self.desk.bring(window)})
        elif do == "allow":
            self.desk.allow()
        elif do == "dress":
            self.desk.dress(int(message.get("window") or 0))
        elif do == "watch":
            self.watch.zones = [z for z in message.get("zones") or [] if len(z.get("rect") or []) == 4]
            self.watch_full = bool(message.get("full"))
            self.own = str(message.get("own") or "")
        elif do == "ping":
            self.say({"id": key, "ok": True})

    watch_full = False
    own = ""

    def _grab(self, message: dict[str, Any]) -> None:
        began = time.perf_counter()
        front: dict[str, Any] = {}
        focused = None
        try:
            front = self.last = self.desk.front()
            if front and message.get("shell"):
                front["shell"] = int(message["shell"])
            focused = self.desk.focus(front)
        except Exception as exc:  # noqa: BLE001 - whatever that program does, the palette opens
            self.fails("focus", exc)
        self.say({"id": message.get("id"), "front": front})
        chosen: dict[str, Any] = {}
        try:
            chosen = self.desk.chosen(front, focused, int(message.get("limit") or TEXT_LIMIT))
        except Exception as exc:  # noqa: BLE001
            self.fails("chosen", exc)
        self.say({"id": message.get("id"), "chosen": chosen, "ms": round((time.perf_counter() - began) * 1000, 1)})

    def _clip(self, message: dict[str, Any]) -> None:
        clip: dict[str, Any] = {}
        try:
            clip = self.desk.clip()
            if clip:
                clip["age"] = round(time.monotonic() - self.copied[1], 1) if self.copied[1] else None
        except Exception as exc:  # noqa: BLE001
            self.fails("clip", exc)
        self.say({"id": message.get("id"), "clip": clip})

    def _worker(self) -> None:
        try:
            self.desk.prepare()
        except Exception as exc:  # noqa: BLE001
            self.fails("prepare", exc)
        while (message := self.work.get()) is not None:
            (self._grab if message["do"] == "grab" else self._clip)(message)

    def _watcher(self) -> None:
        look_full, began_own = 0.0, False
        self.copied = (self.desk.copies(), 0.0)
        while not self.ends.is_set():
            now, pause = time.monotonic(), IDLE_S
            try:
                x, y, down = self.desk.pointer()
                if down and self.watch.down_at is None:
                    began_own = bool(self.own) and bool(self.watch.zones) and self.desk.over(x, y, self.own)
                event = self.watch.look(x, y, down and bool(self.watch.zones), now, lambda: self.desk.moving() or began_own and self.desk.over(x, y, self.own))
                if event:
                    self.say(event)
                if down and self.watch.zones:
                    pause = DRAG_S
                copies = self.desk.copies()
                if copies != self.copied[0]:
                    self.copied = (copies, now)
                if self.watch_full and now >= look_full:
                    look_full = now + FULL_S
                    full = self.desk.full()
                    if full != self.full:
                        self.full = full
                        self.say({"event": "full", "on": full})
            except Exception as exc:  # noqa: BLE001
                self.fails("watch", exc)
                pause = 2.0
            self.ends.wait(pause)

    def run(self, lines: Any = None) -> int:
        for name in ("_worker", "_watcher"):
            threading.Thread(target=getattr(self, name), name="hoard" + name, daemon=True).start()
        self.say({"event": "ready"})
        for line in lines or sys.stdin:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("do") == "quit":
                break
            try:
                self.order(message)
            except Exception as exc:  # noqa: BLE001
                self.fails(str(message.get("do")), exc)
        self.ends.set()
        self.work.put(None)
        return 0


def check(seconds: float = 5.0) -> int:
    """``python helper.py --check``: what is seen of the program in front, five seconds later, to try it by hand."""
    desk = system()
    began = time.perf_counter()
    desk.prepare()
    print(f"ready in {(time.perf_counter() - began) * 1000:.0f} ms; choose files or a text somewhere ({seconds:.0f} s)")
    time.sleep(seconds)
    began = time.perf_counter()
    front = desk.front()
    focused = desk.focus(front)
    known = (time.perf_counter() - began) * 1000
    try:
        chosen: Any = desk.chosen(front, focused, TEXT_LIMIT)
    except Exception as exc:  # noqa: BLE001
        chosen = f"{type(exc).__name__}: {exc}"
    print(f"front in {known:.1f} ms:", json.dumps(front, ensure_ascii=False))
    print(f"chosen in {(time.perf_counter() - began) * 1000:.1f} ms:", json.dumps(chosen, ensure_ascii=False)[:1500])
    print("copied:", json.dumps(desk.clip(), ensure_ascii=False)[:300])
    print("whole screen:", desk.full(), " pointer:", desk.pointer())
    return 0


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(check())
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    code = Helper(system()).run()
    sys.stdout.flush()
    os._exit(code)                                           # a program that does not answer must not hold this one
