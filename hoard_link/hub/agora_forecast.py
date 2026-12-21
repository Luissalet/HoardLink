"""A note on the deliveries that will probably come back with changes.

When a delivery reaches the board the Hub asks the family's reviewer (``reviews_predict`` of Pygmalion's Hoard, a small predictor
learned from past reviews) how likely it is that the review asks for changes. If the reviewer flags it, one line goes to the task's
thread with the probability and the reasons, so whoever reviews knows where to look first and whoever delivered can fix it before.

It is a note. The delivery is stored and announced before anything is asked, the answer is never waited for, and neither the state
of the task nor any verdict depends on it. Nothing is asked while Pygmalion is not running (the Hub does not start it for this), nor
when its reviewer is turned off (``reviews_serve`` or the Reviewer screen): that is the switch.
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Any, Callable, Optional

log = logging.getLogger("hoard_link.hub.agora_forecast")
APP, TOOL, AUTHOR = "pygmalion", "reviews_predict", "revisor"
TIMEOUT_S = 90.0
WAITING = 200                   # deliveries that may wait; beyond that the oldest questions are not worth asking
REASONS = {
    "why_no_tests": "cambia código y no toca pruebas",
    "why_sent_back": "ya volvió con cambios antes",
    "why_no_commit": "no cita ningún commit",
    "why_unread": "los commits que cita no están en los repositorios",
    "why_pending": "dice que queda algo pendiente",
    "why_big": "el cambio es grande",
    "why_big_file": "concentra mucho cambio en un fichero",
    "why_ui": "toca la interfaz",
    "why_author": "al autor le suelen pedir cambios",
    "why_reviewer": "quien revisa suele pedir cambios",
    "why_repo": "en este repositorio se suelen pedir cambios",
}


def percent(value: Any) -> str:
    return f"{round(float(value) * 100)} %"


def note(said: dict[str, Any]) -> str:
    """The line for the thread. The usual share is given beside the probability, so that 45 % can be read for what it is."""
    why = [REASONS[w["key"]] for w in said.get("why") or [] if isinstance(w, dict) and w.get("key") in REASONS]
    text = f"Probable cambio, {percent(said['probability'])} (lo habitual es {percent(said['usual'])})" + (f": {'; '.join(why)}." if why else ".")
    if said.get("reason"):
        text += f" {str(said['reason']).strip()[:300]}"
    return text + " Nota automática del revisor, no es un veredicto."


class Forecaster:
    """One worker thread, started with the first delivery: a burst of deliveries is a queue, not a burst of calls."""

    def __init__(self, agora: Any, call: Callable[[int, int], Optional[dict[str, Any]]]):
        self.agora, self.call = agora, call
        self._queue: "queue.Queue[Optional[tuple[int, int, str]]]" = queue.Queue(maxsize=WAITING)
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._closed = False

    def delivered(self, task: dict[str, Any]) -> bool:
        if self._closed or not task.get("id") or not task.get("submission_revision"):
            return False
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="hoard-agora-forecast", daemon=True)
                self._thread.start()
        try:
            self._queue.put_nowait((int(task["id"]), int(task["submission_revision"]), str(task.get("space_id") or "")))
        except queue.Full:
            return False
        return True

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                if not self._closed:
                    self.ask(*item)
            except Exception as exc:  # noqa: BLE001 - a note is a courtesy: whatever fails here stays here
                log.info("no forecast for task %s: %s", item and item[0], exc)
            finally:
                self._queue.task_done()

    def ask(self, task_id: int, revision: int, space_id: str = "") -> Optional[int]:
        """Ask about one delivery and leave the note when it is flagged. Returns the id of the message written."""
        said = self.call(task_id, revision)
        if not said or not said.get("enabled") or not said.get("changes"):
            return None
        store = self.agora.for_space(space_id) if space_id else self.agora
        with store.db.tx():
            task = store.db.one("SELECT id, thread_id, status, submission_revision FROM tasks WHERE id=?", (task_id,))
            if task is None or not task["thread_id"] or task["status"] != "review" or int(task["submission_revision"] or 0) != revision:
                return None                                 # reviewed or delivered again in the meantime
            message = store._msg(int(task["thread_id"]), AUTHOR, "system", note(said))
        store._bump("agora.task.forecast", {"task_id": task_id, "submission_revision": revision, "probability": said["probability"]})
        return message

    def close(self, timeout: float = 2.0) -> None:
        self._closed = True
        thread = self._thread
        if thread is None:
            return
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        thread.join(timeout)


def ask_family(hub: Any) -> Callable[[int, int], Optional[dict[str, Any]]]:
    """The question through the Hub's own proxy, only while the app is listening."""
    def call(task_id: int, revision: int) -> Optional[dict[str, Any]]:
        app = hub.get(APP)
        if app is None:
            return None
        here = hub.reachable(app)
        if here is app and hub._listening(app) is False:
            return None
        got = hub.call_app(APP, TOOL, {"task": task_id, "revision": revision}, caller="hub", timeout=TIMEOUT_S)
        result = got.get("result") if got.get("ok") else None
        return result if isinstance(result, dict) and "probability" in result else None
    return call
