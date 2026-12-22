"""Say it and see it done (facet ``talk``): from the microphone of any page to the actions of the palette.

The page sends a spoken turn in pieces and sees the words grow; when the person stops, the answer carries what was
understood as a list of steps. What only looks (open, a glance, a question) is done at once. What changes something waits
on the screen until the person says yes, and everything done can be undone in one go.

Who does what: Boltagon turns sound into text and text into sound; ``can`` understands the sentence
(``hub.facet("can").say``); the owners of each thing carry the steps out (proposals, the night, the materials, the modes,
the tray, the capture door). This module only joins them, words them and remembers how to undo them.

* ``GET /api/talk`` can it listen and speak now;
* ``POST /api/talk/turn {selected, rows, app}`` opens a turn, ``POST /api/talk/turn/<id>/audio {seq, data_base64, final}``
  adds sound and answers ``{text}``; the last piece answers the plan as well; ``…/cancel`` forgets it;
* ``POST /api/talk/read {text, …}`` the plan of a sentence that was typed or corrected;
* ``POST /api/talk/do {plan, steps?, choose?}``, ``POST /api/talk/undo {plan?}``;
* ``POST /api/talk/speech {text, lang}`` a short answer as sound;
* ``POST /api/talk/later {pieces, said_at}`` a whole turn recorded without a connection. What only adds is done, what decides
  waits for a yes among what waits (``waiting()``), and a loose sentence goes to the door of the captures;
* ``POST /api/talk/remind {text, at, uri?}`` (in the calendar, with an alarm) and ``/shopping {items}``.

It also tells the alarms of the Hub's own calendar when their time comes.

Tools: ``hub_talk`` (understand, and do if asked), ``hub_talk_undo``.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional
from urllib.parse import quote

from .. import fam_offline
from ..atomic import write_text_atomic
from . import contract
from .facets import Facet, Reply, Request, deny_anonymous, dispatch

logger = logging.getLogger("hoard_hub.talk")

ROUTE = "/api/talk"
TURN = re.compile(ROUTE + r"/turn/([0-9a-f]{32})/(audio|cancel)")
VOICE_APPS = ("boltagon", "cyrano")
MAX_NAMES = 120
MAX_PLANS = 60
READ_ALOUD = 3
LATE_S = 45.0                    # older than this, nobody is in front of the window any more
#: What only adds something: said without a connection, it is done when the connection is back.
ADDS = frozenset({"note", "remind", "shopping", "tray"})
#: These only look, or put back with one tap what is not the person's work: they do not wait for a yes.
FREE = frozenset({"open", "look", "answer", "row", "ask", "tray", "mode"})
DAYS = {"es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
        "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")}
MONTHS = {"es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(),
          "en": "January February March April May June July August September October November December".split()}
EXAMPLES = {
    "es": ["Conserva lo del capítulo y descarta la carcasa", "Hazme una presentación con la reunión del viernes", "¿Qué me caduca esta semana?", "Abre la factura de la luz",
           "Termina esto esta noche", "Apunta que falta comprar filamento", "Recuérdame llamar al gestor el lunes a las diez"],
    "en": ["Keep the chapter and discard the case", "Make a presentation from Friday's meeting", "What is due this week?", "Open the electricity bill", "Finish this tonight",
           "Note that we need more filament", "Remind me to call the accountant on Monday at ten"],
}

#: What orders begin with and what they are about: with the names, the recogniser is told to expect them.
SPOKEN = {
    "es": ("Conserva", "Descarta", "Apunta", "Recuérdame", "Enséñame", "Resúmeme", "Léeme", "Conviértelo", "Llévame a", "Abre", "Deshaz", "caduca", "vence", "la bandeja", "la lista de la compra", "esta noche", "el modo"),
    "en": ("Keep", "Discard", "Note", "Remind me", "Show me", "Convert it", "Take me to", "Open", "Undo", "due", "the tray", "the shopping list", "tonight", "mode"),
}


#: What answers a question asked aloud: a word alone is the hardest thing to hear.
ANSWERS = {
    "es": ("Sí", "No", "Vale", "Hazlo", "Adelante", "Cancela", "Déjalo", "Termina"),
    "en": ("Yes", "No", "Do it", "Go ahead", "Cancel", "Leave it", "Stop listening"),
}
JOINS = {"de", "del", "la", "las", "los", "el", "y", "of", "the", "and"}


def names_in(title: str) -> list[str]:
    """What is worth recognising of a title: its names. A whole sentence would be heard again whenever another one begins like it,
    and the first word has its capital from where it is: «Carta al casero» would turn every «Kafka» into «carta»."""
    words = re.sub(r"[«»\"“”()\[\]/\\|_#]", " ", title).split()
    if len(words) < 3:
        return [" ".join(words).strip(" .,:;-")]
    out: list[str] = []
    run: list[str] = []
    if not any(c.isupper() for c in words[0][1:]) and not any(c.isdigit() for c in words[0]) and not words[1][:1].isupper():
        words = words[1:]
    for n, word in enumerate([*words, ""]):
        named = word[:1].isupper() or (any(c.isdigit() for c in word) and any(c.isalpha() for c in word))
        ahead = next((w for w in words[n + 1:] if w.lower() not in JOINS), "")
        if named or (run and word.lower() in JOINS and ahead[:1].isupper()):
            run.append(word)
        elif run:
            while run and run[0].lower() in JOINS:
                run.pop(0)
            out.append(" ".join(run[:5]).strip(" .,:;-"))
            run = []
        if word.endswith((".", ":", ";", ",")) and run:
            out.append(" ".join(run[:5]).strip(" .,:;-"))
            run = []
    return [name for name in out if len(name) > 2]


def two(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


ICONS = {"keep": "ok", "discard": "x", "continue": "moon", "night": "moon", "undo": "previous", "open": "open", "look": "eye", "tray": "tray", "tray_clear": "trash",
         "mode": "app", "note": "note", "remind": "deadline", "shopping": "plus", "row": "ok", "ask": "faustus", "answer": "search", "missing": "search"}
TIMES = {"seconds": two("segundos", "seconds"), "minutes": two("minutos", "minutes"), "hours": two("horas", "hours")}
#: How each thing done is taken back: its address, and the call that undoes it, from what was sent and what was answered.
BACK: tuple[tuple[re.Pattern[str], Callable[[re.Match[str], dict[str, Any], dict[str, Any]], Optional[tuple[str, dict[str, Any]]]]], ...] = (
    (re.compile(r"/api/proposals/([^/]+)/([^/]+)/decide"), lambda m, sent, got: (f"/api/proposals/{m[1]}/{m[2]}/undo", {})),
    (re.compile(r"/api/night/deliveries/([^/]+)/decide"), lambda m, sent, got: (f"/api/night/deliveries/{m[1]}/decide", {"decision": "undo"})),
    (re.compile(r"/api/night/queue"), lambda m, sent, got: (f"/api/night/queue/{got['mark']['id']}/remove", {}) if (got.get("mark") or {}).get("id") else None),
    (re.compile(r"/api/tray/add"), lambda m, sent, got: ("/api/tray/remove", {"uri": sent["items"][0]["uri"]}) if (sent.get("items") or [{}])[0].get("uri") else None),
    (re.compile(r"/api/tray/clear"), lambda m, sent, got: ("/api/tray/undo", {}) if got.get("removed") else None),
    (re.compile(r"/api/modes/set"), lambda m, sent, got: ("/api/modes/set", {"id": got.get("from") or "todo"}) if got.get("changed") else None),
    (re.compile(r"/api/capture/add"), lambda m, sent, got: ("/api/talk/take_back", {"capture": got["ids"][0]}) if got.get("ids") else None),
    (re.compile(r"/api/miniapps/tell"), lambda m, sent, got: (got["undo"]["path"], got["undo"]["body"]) if got.get("undo") else None),
    (re.compile(r"/api/talk/shopping"), lambda m, sent, got: ("/api/talk/take_back", got["back"]) if got.get("back") else None),
    (re.compile(r"/api/(?:talk/remind|agenda/(?:add|change|place))"), lambda m, sent, got: ("/api/agenda/undo", {"undo": got["undo"]}) if got.get("undo") else None),
)


def day_name(day: date, today: date, lang: str) -> str:
    """«hoy», «mañana», «el jueves», «el 3 de enero»."""
    ahead = (day - today).days
    if ahead in (-1, 0, 1):
        return {"es": ("ayer", "hoy", "mañana"), "en": ("yesterday", "today", "tomorrow")}[lang][ahead + 1]
    if 1 < ahead < 7:
        return ("el " if lang == "es" else "on ") + DAYS[lang][day.weekday()]
    if lang == "es":
        return f"el {day.day} de {MONTHS['es'][day.month - 1]}" + (f" de {day.year}" if day.year != today.year else "")
    return f"on {day.day} {MONTHS['en'][day.month - 1]}" + (f" {day.year}" if day.year != today.year else "")


def _amount(value: Any) -> Any:
    """«6» and 6 are six; what is not an amount is nothing."""
    try:
        n = float(str(value).replace(",", "."))
    except ValueError:
        return None
    return None if not 0 < n < 1e6 else int(n) if n == int(n) else n


def listed(names: list[str], lang: str) -> str:
    if len(names) < 2:
        return "".join(names)
    joint = " y " if lang == "es" else " and "
    if lang == "es" and re.match(r"h?i(?!e)", names[-1].lower()):
        joint = " e "
    return ", ".join(names[:-1]) + joint + names[-1]


class TalkFacet(Facet):
    id = "talk"

    def __init__(self, hub: Any, *, now: Callable[[], datetime] = datetime.now):
        super().__init__(hub)
        self.now = now
        self._lock = threading.RLock()
        self._turns: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        self._plans: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        self._path = os.path.join(hub.config.data_dir, "talk.json")
        self._learnt = False                                      # that the button of Faustus talks when it is held: said once in a lifetime
        self._said: list[dict[str, Any]] = self._load()         # said without a connection, waiting for a yes
        self._next = 0.0
        self._stop = threading.Event()
        self._woken = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- what waits for a yes, and the alarms ----------------------------------------------------------
    def _load(self) -> list[dict[str, Any]]:
        try:
            with open(self._path, encoding="utf-8") as fh:
                kept = json.load(fh)
            self._learnt, rows = kept.get("told") is True, kept.get("said")
            return [r for r in rows if isinstance(r, dict) and r.get("id") and r.get("steps")] if isinstance(rows, list) else []
        except (OSError, ValueError, AttributeError):
            return []

    def _save(self) -> None:
        write_text_atomic(self._path, json.dumps({"told": self._learnt, "said": self._said[-100:]}, ensure_ascii=False, indent=1))

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="hub-talk", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._woken.set()
        if self._thread is not None:
            self._thread.join(3)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - one bad date does not silence the next ones
                logger.exception("an alarm could not be told")
            self._woken.wait(max(0.5, min(30.0, self._next - time.time())))
            self._woken.clear()

    def tick(self) -> int:
        """Tell the alarms of the Hub's calendar whose time has come, also those that passed while the Hub was off."""
        agenda, notify = self.hub.facet("agenda"), self.hub.facet("notify")
        now, told, self._next = self.now(), 0, time.time() + 30.0
        if agenda is None or notify is None:
            return 0
        for item in agenda.book.events_between(now.date() - timedelta(days=1), now.date() + timedelta(days=1)):
            if item["all_day"] or item.get("done"):
                continue
            start = datetime.fromisoformat(item["start"])
            for minutes in item.get("alarms") or ():
                ahead = start.timestamp() - 60.0 * minutes - now.timestamp()
                if ahead > 0:
                    self._next = min(self._next, time.time() + ahead)
                    continue
                key = f"alarm:{item['id']}:{item['start']}:{minutes}"
                if ahead < -86400.0 or not agenda.book.once(key, again_after_s=80 * 86400.0):
                    continue
                thing, es = str(item.get("thing") or ""), agenda.today.lang() == "es"
                late = f"Era para las {start:%H:%M}" if es else f"It was for {start:%H:%M}"
                body = (f"A las {start:%H:%M}" if es else f"At {start:%H:%M}") if minutes else late if ahead < -600 else ""
                notify.send(item["title"], body, app="hub", group="reminder", topic="reminder", priority="high", dedupe_key=key, thing=thing,
                            url=thing or self.hub.config.url.rstrip("/") + "/#hub/today")
                told += 1
        return told

    def waiting(self) -> list[dict[str, Any]]:
        """What was said without a connection and decides something: for the list of what waits."""
        with self._lock:
            return [{"id": f"said:{p['id']}", "kind": "said", "app": "hub", "title": p["text"], "at": p["at"], "n": len(p["steps"]), "ref": {"plan": p["id"]},
                     "text": {lang: ". ".join(s["title"][lang] for s in p["steps"]) for lang in ("es", "en")},
                     "actions": [{"id": "do", "label": two("Hacerlo", "Do it"), "path": ROUTE + "/do", "body": {"plan": p["id"]}},
                                 {"id": "discard", "label": two("Descartar", "Discard"), "path": ROUTE + "/forget", "body": {"plan": p["id"]}}]} for p in self._said]

    def forget(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            before = len(self._said)
            self._said = [p for p in self._said if p["id"] != body.get("plan")]
            if len(self._said) == before:
                return {"ok": False, "status": 404, "error": two("Eso ya no espera", "That no longer waits")}
            self._save()
        self.hub.events.emit("talk.said", {"waiting": len(self._said)}, source="hub")
        return {"ok": True}

    def later(self, body: dict[str, Any], said_at: Optional[datetime]) -> dict[str, Any]:
        """A turn recorded without a connection: all its sound at once, maybe hours after it was said."""
        pieces = [p for p in body.get("pieces") or [] if isinstance(p, str) and p][:60]
        if not pieces:
            return {"ok": False, "status": 400, "error": two("Falta el sonido", "The sound is missing")}
        got = self.open_turn({**body, "rows": [], "dictate": False}, at=said_at)
        turn = got.get("turn")
        for seq, piece in enumerate(pieces):
            if not got.get("ok"):
                return got
            got = self.audio(turn, {"seq": seq, "data_base64": piece, "final": seq == len(pieces) - 1})
        if not got.get("ok") or said_at is None or self.now() - said_at < timedelta(seconds=LATE_S) or not got["text"]:
            return got                                    # the connection came back at once: the person is still looking
        plan, text = got["plan"], got["text"]
        able = [s for s in plan["steps"] if s["ok"] and s["changes_data"]]
        adds, decides = [s for s in able if s["do"] in ADDS], [s for s in able if s["do"] not in ADDS]
        done = self.do({"plan": plan["id"], "steps": [s["n"] for s in adds]}) if adds else None
        lang = "es" if (agenda := self.hub.facet("agenda")) is None or agenda.today.lang() == "es" else "en"
        title, detail = (done["said"][lang] if done else ""), text
        if decides:
            row = {**{k: v for k, v in plan.items() if k not in ("done", "doing")}, "id": "s_" + uuid.uuid4().hex[:12], "steps": decides, "at": said_at.timestamp()}
            with self._lock:
                self._said = [*self._said, row][-100:]
                self._save()
            self.hub.events.emit("talk.said", {"waiting": len(self._said)}, source="hub")
            title = ". ".join(x for x in (title, "Espera tu sí" if lang == "es" else "Waiting for your yes") if x)
        elif not adds and all(s["do"] in ("open", "look", "row", "mode") for s in plan["steps"]):
            return {"ok": True, "text": text, "late": True, "done": None, "waits": 0}          # to be seen then, not hours later
        elif not adds and all(s["do"] == "answer" and s.get("about") != "alike" for s in plan["steps"]):
            title = " ".join(s["title"][lang] for s in plan["steps"])
        elif not adds:
            kept = self._call("/api/capture/add", {"text": text, "source": "voice"})
            title = ("Guardado en Capturar" if lang == "es" else "Kept in Capture") if kept.get("ok") else ("Dicho sin conexión" if lang == "es" else "Said without a connection")
        notify = self.hub.facet("notify")
        if notify is not None:
            notify.send(title, detail, app="hub", group="talk", topic="reminder", dedupe_key=f"talk:{plan['id']}", url=self.hub.config.url.rstrip("/") + "/#mesa")
        return {"ok": True, "text": text, "late": True, "done": done, "waits": len(decides)}

    # -- Boltagon -----------------------------------------------------------------------------------
    def _voice_app(self) -> Any:
        return next((app for name in VOICE_APPS if (app := self.hub.get(name)) is not None and app.url), None)

    def _voice(self, method: str, path: str, body: Any = None, timeout: float = 30.0) -> dict[str, Any]:
        app = self._voice_app()
        if app is None:
            return {"ok": False, "status": 503, "code": "no_voice", "error": two("Boltagon no está instalado", "Boltagon is not installed")}
        status, data = contract.app_request(self.hub.reachable(app), method, path, body, timeout=timeout)
        if status is None:
            return {"ok": False, "status": 503, "code": "voice_off", "error": two("Boltagon está apagado", "Boltagon is off")}
        if status >= 400 or not isinstance(data, dict):
            detail = data.get("detail") if isinstance(data, dict) else None
            detail = detail if isinstance(detail, dict) else {}
            inner = detail.get("details") if isinstance(detail.get("details"), dict) else {}
            english = str(detail.get("message") or f"HTTP {status}")
            return {"ok": False, "status": status, "code": detail.get("code") or "voice_error", "error": two(str(inner.get("message_es") or english), english)}
        return {"ok": True, **data}

    def _wake(self) -> bool:
        """Boltagon answers, starting it if the person had not stopped it. True when it is worth trying."""
        app = self._voice_app()
        if app is None:
            return False
        if self.hub._listening(app):
            return True
        try:
            self.hub.start(app.id)
        except Exception as exc:  # noqa: BLE001 - said to the person as «off»
            logger.warning("Boltagon could not be started: %s", exc)
            return False
        for _ in range(40):
            if self.hub._listening(app):
                return True
            time.sleep(0.25)
        return False

    def told(self) -> dict[str, Any]:
        """Somebody has read it, or has held the button: no page of any app says it again."""
        with self._lock:
            if not self._learnt:
                self._learnt = True
                self._save()
        return {"ok": True}

    def status(self) -> dict[str, Any]:
        return {**self._status(), "told": self._learnt}

    def _status(self) -> dict[str, Any]:
        app = self._voice_app()
        if app is None:
            return {"ok": True, "listen": {"ready": False, "state": "no_voice"}, "speak": {"ready": False}}
        if not self.hub._listening(app):
            return {"ok": True, "listen": {"ready": True, "state": "asleep"}, "speak": {"ready": True, "state": "asleep"}}
        status, health = contract.app_request(self.hub.reachable(app), "GET", "/api/health", timeout=4)
        health = health if status == 200 and isinstance(health, dict) else {}
        engines = [e for e in (health.get("stt"), health.get("stt_processor")) if isinstance(e, dict)]
        able = [e for e in engines if e.get("state") in ("ready", "cold", "warming", "loading", "degraded")]
        return {"ok": True, "listen": {"ready": bool(able), "state": "ready" if any(e.get("warm") for e in able) else "cold" if able else "not_installed",
                                       "model": next((e.get("model") for e in able), None)},
                "speak": {"ready": (health.get("tts") or {}).get("state") not in (None, "disabled")}}

    # -- a spoken turn ------------------------------------------------------------------------------------
    def names(self, context: dict[str, Any]) -> list[str]:
        """The names worth recognising: what waits for a decision, what is on the page, the apps and what was touched last."""
        found: list[str] = []
        try:
            found += [str(t.get("title") or "") for t in self._waiting()]
        except Exception:  # noqa: BLE001 - the names only help
            logger.debug("the names of what waits could not be read", exc_info=True)
        found += [str(t.get("title") or "") for t in context.get("selected") or [] if isinstance(t, dict)]
        materials = self.hub.facet("materials")
        if materials is not None:
            try:
                people = materials.things(type_="character,contact,place", limit=40)["things"]
                found += [str(t.get("title") or "") for t in [*people, *materials.things(limit=60)["things"]]]
            except Exception:  # noqa: BLE001
                logger.debug("the names of the things could not be read", exc_info=True)
        apps = [re.sub(r"['’]s? Hoard$| Hoard$", "", str(a.name)) for a in self.hub.apps]
        out: list[str] = []
        first, rest = ([name for title in some for name in names_in(title)] for some in (found[:40], found[40:]))
        for short in [*first, *SPOKEN["en" if context.get("lang") == "en" else "es"], *apps, *rest]:
            if len(short) > 2 and not short.isdigit() and short.lower() not in {o.lower() for o in out}:
                out.append(short[:128])
        return out[:MAX_NAMES]

    def open_turn(self, body: dict[str, Any], *, at: Optional[datetime] = None) -> dict[str, Any]:
        if not self._wake():
            return {"ok": False, "status": 503, "code": "voice_off", "error": two("Boltagon está apagado", "Boltagon is off")}
        encoding = "adpcm" if body.get("encoding") == "adpcm" else "pcm_s16le"
        got = self._voice("POST", "/api/speech/turns", {"language": "en-GB" if body.get("lang") == "en" else "es-ES",
                                                       "vocabulary": [*(ANSWERS["en" if body.get("lang") == "en" else "es"] if body.get("answer") else ()), *self.names(body)][:MAX_NAMES],
                                                       "encoding": encoding}, timeout=10)
        if not got.get("ok"):
            return got
        with self._lock:
            self._turns[got["turn_id"]] = {"context": {**self._context(body), "at": at}, "dictate": bool(body.get("dictate")), "at": time.time()}
            while len(self._turns) > 30:
                self._turns.popitem(last=False)
        return {"ok": True, "turn": got["turn_id"], "encoding": got["encoding"], "max_seconds": got["max_seconds"]}

    def audio(self, turn: str, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            held = self._turns.get(turn)
        if held is None:
            return {"ok": False, "status": 404, "code": "gone", "error": two("Este turno ha caducado", "This turn has expired")}
        final = bool(body.get("final"))
        got = self._voice("POST", f"/api/speech/turns/{turn}/audio", {"seq": int(body.get("seq") or 0), "data_base64": str(body.get("data_base64") or ""), "final": final},
                          timeout=40 if final else 12)
        if not got.get("ok"):
            return got
        out = {"ok": True, "text": got["text"], "final": final, "heard_ms": got.get("ms"), "audio_ms": got.get("audio_ms")}
        if final and not held["dictate"]:
            # The same last piece sent twice, after a lost answer, is one plan.
            with self._lock:
                known = held.get("plan")
            plan = known or self.read(got["text"], held["context"], spoken=True)
            with self._lock:
                held["plan"] = plan
            out["plan"] = plan
        return out

    # -- understanding ---------------------------------------------------------------------------------------
    @staticmethod
    def _context(body: dict[str, Any]) -> dict[str, Any]:
        selected = [{"uri": t} if isinstance(t, str) else {k: t.get(k) for k in ("uri", "title", "type")} for t in (body.get("selected") or [])[:20]
                    if isinstance(t, str) or (isinstance(t, dict) and t.get("uri"))]
        rows = [{k: r.get(k) for k in ("id", "title", "keywords", "group")} for r in (body.get("rows") or [])[:120] if isinstance(r, dict) and r.get("id") and r.get("title")]
        return {"selected": selected, "rows": rows, "app": str(body.get("app") or "")[:60], "lang": "en" if body.get("lang") == "en" else "es"}

    def read(self, text: Any, context: dict[str, Any], *, spoken: bool = False) -> dict[str, Any]:
        started = time.perf_counter()
        text = " ".join(str(text or "").split())[:4000]
        lang = context.get("lang") or "es"
        plan: dict[str, Any] = {"id": "t_" + uuid.uuid4().hex[:12], "text": text, "lang": lang, "steps": [], "spoken": spoken}
        if text:
            say = getattr(self.hub.facet("can"), "say", None)
            # «mañana», said yesterday without a connection, is today.
            then = {"now": context["at"]} if context.get("at") and callable(say) and "now" in inspect.signature(say).parameters else {}
            got = say(text, selected=context.get("selected") or [], rows=context.get("rows") or [], **then) if callable(say) else {}
            steps = got.get("steps") or [{"do": "ask", "text": text}]
            plan["steps"] = [self._worded(n, dict(step), context) for n, step in enumerate(steps, 1)]
        else:
            plan["steps"] = [self._worded(1, {"do": "missing", "why": "silence"}, context)]
        steps = plan["steps"]
        plan["confirm"] = any(s["waits"] and s["ok"] for s in steps)
        plan["ready"] = bool(steps) and all(s["ok"] for s in steps)
        plan["say"] = self._spoken_plan(plan)
        plan["ms"] = round((time.perf_counter() - started) * 1000, 1)
        with self._lock:
            self._plans[plan["id"]] = plan
            while len(self._plans) > MAX_PLANS:
                self._plans.popitem(last=False)
        return plan

    @staticmethod
    def _named(thing: Optional[dict[str, Any]]) -> str:
        return str((thing or {}).get("title") or (thing or {}).get("app_name") or "")

    def _worded(self, n: int, step: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        """A step as the person reads it: ``title`` says what will happen (``does``, from who understood it), ``detail`` where."""
        do, thing = str(step.get("do") or "ask"), step.get("with") or {}
        name, app = self._named(thing), str(thing.get("app_name") or "")
        does = step.get("does") if isinstance(step.get("does"), dict) else None
        out = {**step, "n": n, "do": do, "ok": True, "changes_data": do not in FREE and do != "missing", "icon": ICONS.get(do, "go"), "detail": two(app, app)}
        out["title"] = does or two(name or do, name or do)
        if do == "row":
            out["row"] = step.get("row") or step.get("id") or thing.get("id")
        if do in ("keep", "discard"):
            why = str(step.get("reason") or "")
            if why:
                out["detail"] = two(", ".join(x for x in (app, f"porque {why}") if x), ", ".join(x for x in (app, f"because {why}") if x))
        elif do == "convert":
            out["icon"] = str(step.get("to") or step.get("gives") or "go")
            way = ", ".join(dict.fromkeys(str(a.get("name") or "") for a in step.get("apps") or [] if isinstance(a, dict)))
            time_ = TIMES.get(str(step.get("time") or ""), two("", ""))
            out["detail"] = {lang: ", ".join(x for x in (way or app, time_[lang]) if x) for lang in ("es", "en")}
        elif do == "undo":
            last = self._last_done()
            out["ok"], out["detail"] = last is not None, last["said"] if last else two("", "")
            out["title"] = two("Deshacer lo último", "Undo the last thing") if last else two("No hay nada que deshacer", "There is nothing to undo")
        elif do in ("note", "ask"):
            words = str(step.get("text") or "")
            out["detail"] = two(words, words)
            out["title"] = (two(f"Apuntar en {name}", f"Note down in {name}") if name else two("Apuntar", "Note down")) if do == "note" else does or two("Preguntar a Faustus", "Ask Faustus")
        elif do == "remind":
            at = self._moment(step.get("at")) or self._before(str(thing.get("uri") or ""), step.get("before"))
            if at and not step.get("at") and step.get("start"):
                out["start"] = {**step["start"], "body": {**(step["start"].get("body") or {}), "at": at.isoformat(timespec="minutes")}}
            words = str(step.get("text") or "")
            out["title"] = two(f"Recordar: {words}", f"Remind me: {words}")
            out["detail"] = {lang: f"{day_name(at.date(), self.now().date(), lang)}, {at:%H:%M}" for lang in ("es", "en")} if at else two("Falta cuándo", "When is missing")
            out["ok"] = at is not None
        elif do == "shopping":
            goods = [f"{g['qty']} {g['name']}" if g.get("qty") else str(g["name"]) for g in step.get("items") or (step.get("start") or {}).get("body", {}).get("items") or []]
            out["title"], out["detail"] = two("Añadir a la compra", "Add to the shopping list"), two(listed(goods, "es"), listed(goods, "en"))
        elif do == "answer":
            found = self.answer(step, context)
            out.update(title=found["text"], detail=two("", ""), lines=found.get("lines") or [])
        elif do == "missing":
            what = str(step.get("name") or "")
            out["ok"], out["detail"] = False, two("", "")
            out["title"] = (two("No he oído nada", "I heard nothing") if step.get("why") == "silence"
                            else two(f"No encuentro «{what}»", f"I cannot find “{what}”") if what and step.get("why") == "nowhere"
                            else two(f"No encuentro «{what}» entre lo que espera", f"“{what}” is not among what waits") if what else two("¿Qué cosa?", "Which one?"))
            if step.get("why") == "nowhere" and what and (near := self._alike(what)):
                out.update(do="answer", about="alike", ok=True, title=two(f"No encuentro «{what}». Se parecen:", f"I cannot find “{what}”. These look alike:"), lines=near)
        if out["changes_data"] and do != "undo" and not (step.get("start") or {}).get("path"):
            out["ok"] = False if do not in ("remind",) else out["ok"]
        # What changes something waits for a yes, and so does what could be another thing.
        out["waits"] = out["changes_data"] or (step.get("sure") is False and bool(step.get("others")) and do != "answer")
        return out

    def _before(self, uri: str, ahead: Any) -> Optional[datetime]:
        """«Dos días antes»: of the date the thing has in the calendar."""
        if not uri or not isinstance(ahead, dict):
            return None
        today = self.now().date()
        item = next((i for i in self._items(today, today + timedelta(days=400)) if uri in (i.get("uri"), i.get("url"), i.get("thing"))), None)
        if item is None:
            return None
        day, hour = self._when_of(item)
        at = datetime.combine(day, datetime.strptime(hour or "09:00", "%H:%M").time()) - timedelta(days=float(ahead.get("days") or 0), hours=float(ahead.get("hours") or 0))
        return at if at > self.now() else None

    @staticmethod
    def _moment(value: Any) -> Optional[datetime]:
        try:
            return datetime.fromisoformat(str(value)) if value else None
        except ValueError:
            return None

    def _spoken_plan(self, plan: dict[str, Any]) -> str:
        """What is said back in hands-free mode: the answer, or what is about to be done as a question."""
        lang = plan["lang"]
        parts = []
        for s in plan["steps"]:
            if s["do"] == "answer":
                parts.append(s["title"][lang])
            elif not s["ok"]:
                parts.append(s["title"][lang] + (f". {s['detail'][lang]}" if s["detail"][lang] else ""))
        waiting = [s for s in plan["steps"] if s["waits"] and s["ok"]]
        if waiting:
            named = [re.sub(r"[«»“”]", "", s["title"][lang]) + (f": {s['detail'][lang]}" if s["do"] in ("note", "shopping", "night") and s["detail"][lang] else f", {s['detail'][lang]}" if s["do"] == "remind" else "")
                     for s in waiting[:4]]
            named = [n if i == 0 else n[:1].lower() + n[1:] for i, n in enumerate(named)]
            more = len(waiting) - len(named)
            text = listed(named, lang) + ((f" y {more} más" if lang == "es" else f" and {more} more") if more > 0 else "")
            parts.append(f"{text}. ¿Lo hago?" if lang == "es" else f"{text}. Shall I?")
        return " ".join(p.rstrip(".") + "." if p[-1:] not in "?!" else p for p in parts if p)

    # -- answers without a model ---------------------------------------------------------------------------------
    def _waiting(self) -> list[dict[str, Any]]:
        """What waits for a decision: ``{key, title, app, app_name, uri, count, ref}``."""
        waiting = self.hub.facet("waiting")
        if waiting is not None:
            return [{"key": r["id"], "title": r["title"] if isinstance(r["title"], str) else str(r["title"].get("es") or ""), "app": r["app"], "app_name": r["app_name"], "uri": r["uri"] or "", "count": r["n"],
                     "group": r["kind"], "ref": r["ref"], "at": r["at"], "text": r["text"], "expires": r["expires"]} for r in waiting.rows()]
        out: list[dict[str, Any]] = []
        proposals = self.hub.facet("proposals")
        if proposals is not None:
            for p in proposals.list({"limit": 200})["proposals"]:
                pending = int((p.get("counts") or {}).get("pending") or 0)
                if pending:
                    out.append({"key": f"proposal:{p['app']}:{p['id']}", "title": p.get("title") or p.get("uri") or "", "app": p["app"], "app_name": p.get("app_name") or p["app"],
                                "uri": p.get("uri") or "", "count": pending, "group": "proposal", "ref": {"app": p["app"], "id": p["id"]}, "at": p.get("ready_at")})
        night = self.hub.facet("night")
        if night is not None:
            got = night.deliveries()
            for piece in got.get("pieces") or [] if got.get("ok") else []:
                if piece.get("state") == "ready":
                    thing = piece.get("thing") or {}
                    out.append({"key": f"night:{piece['id']}", "title": piece.get("title") or "", "app": thing.get("app") or "faustus", "app_name": thing.get("app_name") or "Faustus",
                                "uri": thing.get("uri") or "", "count": len(piece.get("changes") or []), "group": "night", "ref": {"id": piece["id"]}, "at": piece.get("finished")})
        return out

    def answer(self, step: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        topic = str(step.get("about") or "")
        fn = getattr(self, "_answer_" + topic, None)
        if fn is None:
            return {"text": two("No lo sé", "I do not know")}
        try:
            return fn(step, context)
        except Exception:  # noqa: BLE001 - a source that fails is said, not thrown at the page
            logger.exception("the answer about %s failed", topic)
            return {"text": two("No he podido mirarlo", "I could not look it up")}

    def _items(self, a: date, b: date) -> list[dict[str, Any]]:
        today = self.hub.facet("today")
        return today.agenda(a, b)["items"] if today is not None else []

    def _when_of(self, item: dict[str, Any]) -> tuple[date, str]:
        start = str(item.get("start") or "")
        try:
            day = date.fromisoformat(start[:10])
        except ValueError:
            day = self.now().date()
        hour = start[11:16] if len(start) > 10 and not item.get("all_day") else ""
        return day, hour

    def _told(self, items: list[dict[str, Any]], *, none: dict[str, str], head: Callable[[int, str], str], days: bool = True) -> dict[str, Any]:
        """A short answer over agenda items: how many, the first ones with their day, and the lines to look at."""
        today = self.now().date()
        lines = []
        for item in items[:30]:
            day, hour = self._when_of(item)
            lines.append({"title": str(item.get("title") or ""), "uri": item["url"] if str(item.get("url") or "").startswith("hoard://") else "", "url": str(item.get("url") or ""),
                          "app": item.get("app") or "", "detail": {lang: " ".join(x for x in (day_name(day, today, lang), hour) if x) for lang in ("es", "en")}, "late": day < today and item.get("kind") != "birthday"})
        if not items:
            return {"text": none, "lines": []}
        text = {}
        for lang in ("es", "en"):
            said = []
            for item in items[:READ_ALOUD]:
                day, hour = self._when_of(item)
                when = " ".join(x for x in (day_name(day, today, lang) if days else "", (f"a las {hour}" if lang == "es" else f"at {hour}") if hour else "") if x)
                said.append(f"{item.get('title') or ''}{', ' + when if when else ''}")
            more = len(items) - len(said)
            tail = (f"; y {more} más" if lang == "es" else f"; and {more} more") if more > 0 else ""
            text[lang] = f"{head(len(items), lang)}: {'; '.join(said)}{tail}."
        return {"text": text, "lines": lines}

    def _span(self, step: dict[str, Any], default: int = 0) -> tuple[date, date, str]:
        span = step.get("when") if isinstance(step.get("when"), dict) else {}
        today = self.now().date()
        try:
            return date.fromisoformat(span["from"]), date.fromisoformat(span["to"]), str(span.get("name") or "")
        except (KeyError, TypeError, ValueError):
            return today, today + timedelta(days=default), ""

    def _part(self, items: list[dict[str, Any]], part: str) -> list[dict[str, Any]]:
        bounds = {"morning": ("00:00", "13:59"), "afternoon": ("14:00", "20:30"), "evening": ("20:00", "23:59")}.get(part)
        if not bounds:
            return items
        return [i for i in items if (hour := self._when_of(i)[1]) and bounds[0] <= hour <= bounds[1]]

    def _answer_due(self, step: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        a, b, name = self._span(step, 14)
        late = 30 if name in ("", "urgent", "week", "until", "month") else 0
        items = [i for i in self._items(a - timedelta(days=late), b) if i.get("kind") in ("deadline", "renewal", "exam", "maintenance") or i.get("priority") == "urgent" or i.get("kind") == "task" and i.get("all_day") and not i.get("done")]
        if name == "urgent":
            items = [i for i in items if self._when_of(i)[0] <= b or i.get("priority") in ("urgent", "high")]
        return self._told(items, none=two("No caduca nada en esos días.", "Nothing is due in those days."),
                          head=lambda n, lang: (f"Caduca{'n' if n > 1 else ''} {n} cosa{'s' if n > 1 else ''}" if lang == "es" else f"{n} thing{'s' if n > 1 else ''} due"))

    def _answer_agenda(self, step: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        a, b, _name = self._span(step)
        items = [i for i in self._part(self._items(a, b), str((step.get("when") if isinstance(step.get("when"), dict) else {}).get("part") or "")) if i.get("kind") != "incident"]
        today = self.now().date()
        if a == b:
            when = {lang: day_name(a, today, lang) for lang in ("es", "en")}
            return self._told(items, none={"es": f"No tienes nada {when['es']}.", "en": f"You have nothing {when['en']}."}, days=False,
                              head=lambda n, lang: (when[lang][:1].upper() + when[lang][1:]) + (f" tienes {n} cosa{'s' if n > 1 else ''}" if lang == "es" else f" you have {n} thing{'s' if n > 1 else ''}"))
        return self._told(items, none=two("No tienes nada en esos días.", "You have nothing in those days."),
                          head=lambda n, lang: f"Tienes {n} cosa{'s' if n > 1 else ''}" if lang == "es" else f"You have {n} thing{'s' if n > 1 else ''}")

    def _answer_parcels(self, step: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        a, b, _name = self._span(step, 14)
        items = [i for i in self._items(a, b) if i.get("kind") == "delivery"]
        return self._told(items, none=two("No espero ningún paquete en esos días.", "No parcel is expected in those days."),
                          head=lambda n, lang: f"Llega{'n' if n > 1 else ''} {n} paquete{'s' if n > 1 else ''}" if lang == "es" else f"{n} parcel{'s' if n > 1 else ''} on the way")

    def _answer_when(self, step: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        subject = str(step.get("subject") or step.get("name") or "")
        today = self.now().date()
        items = self._items(today - timedelta(days=30), today + timedelta(days=360))
        can = self.hub.facet("can")
        rank = getattr(can, "rank", None)
        thing = step.get("with") or {}
        words = " ".join(x for x in (subject, self._named(thing)) if x)
        if items and words and callable(rank):
            scores = rank(words, [{"title": two(str(i.get("title") or ""), str(i.get("title") or "")), "does": two(str(i.get("detail") or ""), str(i.get("detail") or "")),
                                   "type": i.get("kind") or "", "app": i.get("app") or ""} for i in items])
            best = max(range(len(items)), key=lambda n: scores[n])
            if scores[best] >= 0.5:
                item = items[best]
                day, hour = self._when_of(item)
                text = {lang: f"{item.get('title')}: {day_name(day, today, lang)}" + ((f" a las {hour}" if lang == "es" else f" at {hour}") if hour else "") + "." for lang in ("es", "en")}
                return {"text": text, "lines": self._told([item], none=two("", ""), head=lambda *_: "")["lines"]}
        lines = [{"title": self._named(thing), "uri": thing.get("uri") or "", "app": thing.get("app") or "", "detail": two(str(thing.get("app_name") or ""), str(thing.get("app_name") or ""))}] if thing else []
        return {"text": two(f"No encuentro la fecha de «{subject}».", f"I cannot find the date of “{subject}”."), "lines": lines}

    def _alike(self, what: str) -> list[dict[str, Any]]:
        """The nearest things to a name that nothing has: one word heard wrong is enough to lose it."""
        find = self.hub.facet("find")
        try:
            rows = find.find(what, limit=4).get("things") or [] if find is not None else []
        except Exception:  # noqa: BLE001 - without the search it only says that it was not found
            logger.debug("nothing alike could be looked up", exc_info=True)
            return []
        return [{"title": str(r.get("title") or ""), "uri": r["uri"], "app": r.get("app") or "", "detail": two(*[str(r.get("app_name") or r.get("app") or "")] * 2)}
                for r in rows if r.get("uri") and float(r.get("score") or 0) >= 0.4]

    def _answer_pending(self, _step: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        rows = [r for r in self._waiting() if r.get("group") != "notice"]      # a notice tells; it asks for nothing
        lines = [{"title": r["title"], "uri": r["uri"], "app": r["app"], "detail": two(f"{r['app_name']}" + (f", {r['count']} cambios" if r["count"] > 1 else ""),
                                                                                     f"{r['app_name']}" + (f", {r['count']} changes" if r["count"] > 1 else ""))} for r in rows[:30]]
        if not rows:
            return {"text": two("No hay nada por decidir.", "Nothing is waiting for you."), "lines": []}
        names, more, n = [r["title"] for r in rows[:READ_ALOUD]], len(rows) - READ_ALOUD, len(rows)
        return {"text": two(f"Hay {n} cosa{'s' if n > 1 else ''} por decidir: " + ("; ".join(names) + f"; y {more} más." if more > 0 else listed(names, "es") + "."),
                            f"{n} thing{'s' if n > 1 else ''} waiting: " + ("; ".join(names) + f"; and {more} more." if more > 0 else listed(names, "en") + ".")), "lines": lines}

    def _answer_night(self, step: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        rows = [r for r in self._waiting() if r["group"] == "night"]
        if not rows:
            return {"text": two("Esta noche no ha dejado nada preparado.", "Nothing was prepared overnight."), "lines": []}
        n, names = len(rows), [r["title"] for r in rows[:READ_ALOUD]]
        return {"text": two(f"Ha{'n' if n > 1 else ''} quedado {n} cosa{'s' if n > 1 else ''}: {listed(names, 'es')}.", f"{n} thing{'s' if n > 1 else ''} ready: {listed(names, 'en')}."),
                "lines": [{"title": r["title"], "uri": r["uri"], "app": r["app"], "detail": two(r["app_name"], r["app_name"])} for r in rows]}

    def _answer_changes(self, step: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        thing = step.get("with") or {}
        row = next((r for r in self._waiting() if thing.get("uri") and r["uri"] == thing["uri"]), None) or next((r for r in self._waiting() if r["title"] == thing.get("title")), None)
        if row is None:
            return self._answer_pending(step, context)
        if row["group"] == "proposal":
            got = self.hub.facet("proposals").one(row["ref"]["app"], row["ref"]["id"])
            changes = [c for c in (got.get("proposal") or got).get("changes") or [] if c.get("status") == "pending"]
            parts = [str(c.get("reason") or c.get("label") or "") for c in changes]
            lines = [{"title": f"{c.get('n')}. {c.get('label') or ''}", "uri": row["uri"], "app": row["app"], "detail": two(str(c.get("reason") or ""), str(c.get("reason") or ""))} for c in changes[:30]]
        else:
            got = self.hub.facet("night")._json("GET", f"/deliveries/{row['ref']['id']}")
            changes = (got.get("piece") or got).get("changes") or []
            parts = [str(c.get("why") or c.get("where") or "") for c in changes]
            lines = [{"title": f"{c.get('n')}. {c.get('where') or ''}", "uri": row["uri"], "app": row["app"], "detail": two(str(c.get("why") or ""), str(c.get("why") or ""))} for c in changes[:30]]
        n, parts = len(changes), [p for p in parts if p][:READ_ALOUD]
        said = "; ".join(parts)
        return {"text": two(f"{n} cambio{'s' if n != 1 else ''} en «{row['title']}»" + (f": {said}." if said else "."), f"{n} change{'s' if n != 1 else ''} in “{row['title']}”" + (f": {said}." if said else ".")), "lines": lines}

    def _answer_working(self, _step: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        work = self.hub.facet("worktrack")
        rows = [r for r in ((work.active() if work is not None else []) or []) if isinstance(r, dict)]
        lines = [{"title": str(r.get("title") or r.get("kind") or r.get("id") or ""), "uri": "", "app": str(r.get("app") or ""), "detail": two(str(r.get("app") or ""), str(r.get("app") or ""))} for r in rows[:20]]
        if not rows:
            return {"text": two("No hay nada en marcha.", "Nothing is running."), "lines": []}
        names, n = [line["title"] for line in lines[:READ_ALOUD]], len(rows)
        return {"text": two(f"Hay {n} en marcha: {listed(names, 'es')}.", f"{n} running: {listed(names, 'en')}."), "lines": lines}

    def _answer_tray(self, _step: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        tray = self.hub.facet("tray")
        items = tray.items()["items"] if tray is not None else []
        if not items:
            return {"text": two("La bandeja está vacía.", "The tray is empty."), "lines": []}
        names, more = [str(i.get("title") or i.get("type") or "") for i in items[:READ_ALOUD]], len(items) - READ_ALOUD
        return {"text": two("En la bandeja: " + ("; ".join(names) + f"; y {more} más." if more > 0 else listed(names, "es") + "."), "In the tray: " + ("; ".join(names) + f"; and {more} more." if more > 0 else listed(names, "en") + ".")),
                "lines": [{"title": str(i.get("title") or ""), "uri": i.get("uri") or "", "app": i.get("app") or "", "detail": two("", "")} for i in items[:30]]}

    def _answer_comeback(self, step: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        facet = self.hub.facet("comeback")
        say = getattr(facet, "say", None)
        if callable(say):
            return say(context.get("lang") or "es")
        return self._answer_pending(step, context)

    def _answer_help(self, _step: dict[str, Any], _context: dict[str, Any]) -> dict[str, Any]:
        return {"text": two("Por ejemplo: " + "; ".join(EXAMPLES["es"][:3]) + ".", "For instance: " + "; ".join(EXAMPLES["en"][:3]) + "."),
                "lines": [{"title": "", "titles": two(es, en), "uri": "", "app": "", "try": True, "detail": two("", "")} for es, en in zip(EXAMPLES["es"], EXAMPLES["en"])]}

    # -- doing ---------------------------------------------------------------------------------------------------------
    def _last_done(self) -> Optional[dict[str, Any]]:
        with self._lock:
            return next((p["done"] for p in reversed(self._plans.values()) if p.get("done") and p["done"]["undo"] and not p["done"].get("undone")), None)

    def do(self, body: dict[str, Any], *, by: str = "person") -> dict[str, Any]:
        """Carry out a plan, or some of its steps. ``choose``: ``{step: 0..n}``, another of the things it could be."""
        with self._lock:
            wanted_id = str(body.get("plan") or "")
            plan = self._plans.get(wanted_id)
            if plan is None and (kept := next((p for p in self._said if p["id"] == wanted_id), None)) is not None:
                plan = self._plans[wanted_id] = dict(kept)
        if plan is None:
            return {"ok": False, "status": 404, "code": "gone", "error": two("Eso ya ha caducado: dilo otra vez", "That has expired: say it again")}
        with self._lock:
            if plan.get("done"):
                return plan["done"]["answer"]
            if plan.get("doing"):
                return {"ok": False, "status": 409, "code": "doing", "error": two("Ya se está haciendo", "It is already being done")}
            plan["doing"] = True
        try:
            wanted = {int(n) for n in body["steps"]} if isinstance(body.get("steps"), list) else None
            choose = body.get("choose") if isinstance(body.get("choose"), dict) else {}
            results, undo = [], []
            for step in plan["steps"]:
                if (wanted is not None and step["n"] not in wanted) or not step["ok"]:
                    continue
                pick = choose.get(str(step["n"]))
                if isinstance(pick, int) and 0 <= pick < len(step.get("others") or []):
                    step = self._other(step, step["others"][pick])
                try:
                    got = self._carry_out(step, plan, by)
                except Exception as exc:  # noqa: BLE001 - the other steps still go
                    logger.exception("step %s of %s failed", step["n"], plan["id"])
                    got = {"ok": False, "error": two("No se pudo", "It could not be done"), "detail": type(exc).__name__}
                undo += got.pop("undo", None) or []
                results.append({"n": step["n"], "do": step["do"], **got})
            said = {lang: self._told_done(plan, results, lang) for lang in ("es", "en")}
            answer = {"ok": all(r["ok"] for r in results), "plan": plan["id"], "results": results, "said": said, "undo": bool(undo)}
            with self._lock:
                plan["done"] = {"plan": plan["id"], "undo": undo, "said": said, "answer": answer, "at": time.time()}
            if plan["id"].startswith("s_"):
                self.forget({"plan": plan["id"]})
            return answer
        finally:
            plan["doing"] = False

    @staticmethod
    def _told_done(plan: dict[str, Any], results: list[dict[str, Any]], lang: str) -> str:
        done = [r["said"][lang] for r in results if r["ok"] and r.get("said")]
        failed = [r for r in results if not r["ok"]]
        steps = {s["n"]: s for s in plan["steps"]}
        parts = [". ".join(done)] if done else []
        for r in failed:
            why = r["error"][lang] if isinstance(r.get("error"), dict) else str(r.get("error") or "")
            parts.append((f"No se pudo: {steps[r['n']]['title'][lang]}" if lang == "es" else f"It could not be done: {steps[r['n']]['title'][lang]}") + (f" ({why})" if why else ""))
        return ". ".join(parts)

    @staticmethod
    def _checked(got: dict[str, Any]) -> dict[str, Any]:
        if got.get("ok"):
            return {"ok": True}
        error = got.get("error") or got.get("detail") or ""
        if isinstance(error, str) and error.count(" / ") == 1:
            es, en = error.split(" / ")
            error = two(es, en)
        return {"ok": False, "error": error if isinstance(error, dict) else two(str(error), str(error))}

    def _call(self, path: str, body: dict[str, Any], *, by: str = "person") -> dict[str, Any]:
        """One of the Hub's own routes, from inside: whoever owns the thing does it."""
        got = dispatch(self.hub.facets, Request("POST", path, {}, body, lambda: "hub" if by == "agent" else "ui", lambda: by == "agent", {}))
        if isinstance(got, Reply):
            got = got.payload if isinstance(got.payload, dict) else {"ok": got.status < 400}
        return got if isinstance(got, dict) else {"ok": False, "status": 404, "error": two("El Hub no sabe hacer eso", "The Hub cannot do that")}

    @staticmethod
    def _other(step: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
        """The same step on another of the things it could be. Whoever understood it may say how (``start`` in the other)."""
        if isinstance(other.get("start"), dict):
            return {**step, "with": other, "start": other["start"]}
        before, after = str((step.get("with") or {}).get("uri") or ""), str(other.get("uri") or "")
        said = json.dumps(step.get("start") or {})
        start = json.loads(said.replace(json.dumps(before)[1:-1], json.dumps(after)[1:-1])) if before and after else {}
        if step.get("start") and json.dumps(start) == said:
            start = {}                                   # nothing in it names the thing: better not done than done to the first one
        return {**step, "with": other, "start": start, "lost": bool(step.get("start")) and not start}

    def _carry_out(self, step: dict[str, Any], plan: dict[str, Any], by: str) -> dict[str, Any]:
        do, name = step["do"], self._named(step.get("with"))
        if do == "undo":
            got = self.undo({})
            return {**self._checked(got), "said": two("Deshecho", "Undone")}
        start = step.get("start") if isinstance(step.get("start"), dict) else {}
        if step.get("lost"):
            return {"ok": False, "error": two("no sé hacerlo con esa", "I cannot do it with that one")}
        if do in ("open", "look", "row", "ask", "answer") or not start.get("path"):
            return {"ok": True, "page": True, "said": None}          # done by the page itself: it has the window and the thing in front
        body = dict(start.get("body") or {})
        if start["path"] in ("/api/capture/add", "/api/night/queue"):
            body.setdefault("source", "voice" if start["path"] == "/api/capture/add" else "talk")
        got = self._call(start["path"], body, by=by)
        if not got.get("ok"):
            return self._checked(got)
        if do == "keep" and not (got.get("kept") or got.get("also_kept")) and (got.get("stale") or got.get("failed")):
            return {"ok": False, "error": two("lo de debajo ha cambiado", "what was underneath has changed")}
        back = next((made for pattern, how in BACK if (m := pattern.fullmatch(start["path"])) and (made := how(m, body, got))), None)
        out: dict[str, Any] = {"ok": True, "undo": [{"path": back[0], "body": back[1]}] if back else []}
        if start["path"] in ("/api/materials/convert", "/api/can/start"):
            if got.get("act") == "ask":                  # Faustus does it: the page opens the conversation
                return {"ok": True, "page": True, "said": None, "ask": got.get("text") or step["title"][plan["lang"]]}
            out.update(job=got.get("id"), state=got.get("state"), asks=got.get("asks"), title=got.get("title"))
        detail = step["detail"]
        out["said"] = {
            "keep": two(f"Conservado: {name}", f"Kept: {name}"), "discard": two(f"Descartado: {name}", f"Discarded: {name}"), "continue": two(f"Seguirá con: {name}", f"Carrying on with: {name}"),
            "convert": two(f"En marcha: {step['title']['es']}", f"Under way: {step['title']['en']}"), "night": two(f"Se hará esta noche: {name}", f"It will be done tonight: {name}"),
            "tray": two(f"En la bandeja: {name}", f"In the tray: {name}"), "tray_clear": two("Bandeja vacía", "Tray emptied"), "note": two(f"Apuntado en {name}", f"Noted in {name}") if name else two("Apuntado", "Noted"),
            "remind": two(f"Te lo recuerdo {detail['es']}", f"I will remind you {detail['en']}"), "shopping": two("Añadido a la compra", "Added to the shopping list"),
        }.get(do, step["title"])
        return out

    # -- what has no other owner --------------------------------------------------------------------------------------
    def remind(self, body: dict[str, Any]) -> dict[str, Any]:
        at, text = self._moment(body.get("at")), " ".join(str(body.get("text") or "").split())[:300]
        if at is None or not text:
            return {"ok": False, "status": 400, "error": two("Falta qué recordar o cuándo", "What to remind or when is missing")}
        agenda = self.hub.facet("agenda")
        if agenda is None:
            return {"ok": False, "status": 503, "error": two("El calendario no está", "The calendar is not there")}
        event, steps = agenda.book.create({"title": text[:1].upper() + text[1:], "start": at.isoformat(timespec="minutes"), "kind": "task", "busy": False, "alarms": [0], "thing": str(body.get("uri") or "")})
        self.hub.events.emit("hub.agenda.changed", {"what": "added", "id": f"hub:event:{event['id']}"}, source="hub")
        self._woken.set()
        return {"ok": True, "id": f"hub:event:{event['id']}", "undo": agenda.book.keep_undo(steps)}

    def ask(self, body: dict[str, Any]) -> dict[str, Any]:
        """A question for Faustus from somebody who is not looking at the screen: he works on it now and it waits with the rest."""
        text = " ".join(str(body.get("text") or "").split())[:4000]
        if not text:
            return {"ok": False, "status": 400, "error": two("Falta la pregunta", "The question is missing")}
        thing = next(iter(self._context(body)["selected"]), {})
        got = self._call("/api/night/queue", {"instruction": text, "when": "now", "source": "talk", **({"uri": thing["uri"], "title": thing.get("title") or ""} if thing.get("uri") else {})})
        if not got.get("ok"):
            return {"ok": False, "status": int(got.get("status") or 502), "error": self._checked(got)["error"], "said": two("Faustus no contesta ahora", "Faustus does not answer now")}
        return {"ok": True, "said": two("Se lo dejo a Faustus. Te aviso cuando esté", "Faustus is on it. I will tell you when it is ready"), "mark": got.get("mark")}

    def shopping(self, body: dict[str, Any]) -> dict[str, Any]:
        app = self.hub.get("cookhoard") or self.hub.get("cook")
        if app is None:
            return {"ok": False, "status": 404, "error": two("Cook no está instalado", "Cook is not installed")}
        items = [{"name": str(g["name"])[:100], **({"qty": n} if (n := _amount(g.get("qty"))) else {})} for g in body.get("items") or [] if isinstance(g, dict) and str(g.get("name") or "").strip()]
        if not items:
            return {"ok": False, "status": 400, "error": two("No se ha dicho qué comprar", "What to buy is missing")}
        got = self.hub.call_app(app.id, "shopping_add_lines", {"items": items}, caller="hub", agent="talk", timeout=40, reason="Lo ha dicho la persona en voz alta")
        if not got.get("ok"):
            return {"ok": False, "status": got.get("status") or 502, "error": got.get("error") or two("Cook no contesta", "Cook does not answer")}
        lines = (got.get("result") or {}).get("items") or (got.get("result") or {}).get("lines") or [] if isinstance(got.get("result"), dict) else []
        ids = [str(x.get("ingredient_id") or x.get("ingredientId") or "") for x in lines if isinstance(x, dict) and not x.get("existing")]
        return {"ok": True, "items": items, "back": {"app": app.id, "remove": [i for i in ids if i]} if any(ids) else None}

    def take_back(self, body: dict[str, Any]) -> dict[str, Any]:
        """Undo what has no undo of its own: a note, the lines of the shopping list."""
        if body.get("capture"):
            capture = self.hub.facet("capture")
            if capture is None:
                return {"ok": False, "error": two("No se encuentra lo apuntado", "The note was not found")}
            if capture.view(body["capture"]).get("state") == "placed":
                got = capture.undo({"id": body["capture"]})
                if not got.get("ok"):
                    return got
            return capture.discard({"id": body["capture"]})
        if body.get("remove"):
            answers = [self.hub.call_app(str(body.get("app") or ""), "shopping_remove", {"ingredient_id": str(i)}, caller="hub", agent="talk", timeout=30, reason="Deshace lo dicho en voz alta") for i in body["remove"][:50]]
            return next((a for a in answers if not a.get("ok")), {"ok": True})
        return {"ok": False, "status": 400, "error": two("No sé deshacer eso", "I cannot undo that")}

    def undo(self, body: dict[str, Any]) -> dict[str, Any]:
        """Take back what a plan did, the last thing first. Without ``plan``, the last one that did something."""
        with self._lock:
            plan = self._plans.get(str(body.get("plan") or "")) if body.get("plan") else None
            done = (plan or {}).get("done") if body.get("plan") else self._last_done()
            if not done or not done["undo"] or done.get("undone"):
                return {"ok": False, "status": 404, "code": "nothing", "error": two("No hay nada que deshacer", "There is nothing to undo")}
            done["undone"] = True
        failed = []
        for back in reversed(done["undo"]):
            try:
                got = self._call(back["path"], back["body"])
            except Exception:  # noqa: BLE001
                logger.exception("could not take back %s", back)
                got = {"ok": False, "error": ""}
            if not got.get("ok"):
                failed.append(self._checked(got)["error"])
        if failed and len(failed) == len(done["undo"]):
            with self._lock:
                done["undone"] = False
        why = next((f for f in failed if f.get("es")), two("", ""))
        return {"ok": not failed, "undone": len(done["undo"]) - len(failed), "failed": len(failed), **({"error": two(f"No todo se pudo deshacer. {why['es']}".strip(), f"Not everything could be undone. {why['en']}".strip()), "status": 409} if failed else {}),
                "said": two("Deshecho", "Undone")}

    # -- speaking ------------------------------------------------------------------------------------------------------------
    def speech(self, body: dict[str, Any]) -> Any:
        text = " ".join(str(body.get("text") or "").split())[:600]
        if not text:
            return {"ok": False, "status": 400, "error": two("No hay nada que decir", "There is nothing to say")}
        if not self._wake():
            return {"ok": False, "status": 503, "code": "voice_off", "error": two("Boltagon está apagado", "Boltagon is off")}
        got = self._voice("POST", "/api/reading/prepare", {"session": "talk-" + uuid.uuid4().hex[:8], "urgent": 1, "lines": [
            {"text": text, "voice": str(body.get("voice") or "clara"), "lang": "en-GB" if body.get("lang") == "en" else "es-ES"}]}, timeout=15)
        lines = got.get("lines") or got.get("clips") or []
        clip = lines[0].get("clip") if lines and isinstance(lines[0], dict) else None
        if not got.get("ok") or not clip:
            return got if not got.get("ok") else {"ok": False, "status": 502, "error": two("Boltagon no ha podido decirlo", "Boltagon could not say it")}
        app = self._voice_app()
        status, headers, sound = self.hub.facet("materials").fetch(app.id, f"/api/reading/clips/{quote(str(clip))}?wait_ms=20000", timeout=30)
        if status != 200 or not sound:
            return {"ok": False, "status": 504, "error": two("Boltagon no ha podido decirlo", "Boltagon could not say it")}
        return Reply(body=sound, content_type=headers.get("content-type") or "audio/wav", headers={"Cache-Control": "no-store"})

    # -- routes and tools --------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == ROUTE:
            return self.status()
        return {"ok": False, "status": 404, "error": "no such page"}

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        body = req.body or {}
        turn = TURN.fullmatch(req.path)
        if turn:
            if turn.group(2) == "cancel":
                with self._lock:
                    self._turns.pop(turn.group(1), None)
                self._voice("DELETE", f"/api/speech/turns/{turn.group(1)}", timeout=5)
                return {"ok": True}
            return self.audio(turn.group(1), body)
        action: dict[str, Callable[[], Any]] = {
            "/turn": lambda: self.open_turn(body), "/told": self.told, "/do": lambda: self.do(body), "/undo": lambda: self.undo(body), "/speech": lambda: self.speech(body),
            "/read": lambda: {"ok": True, "plan": self.read(body.get("text"), self._context(body))},
            "/ask": lambda: self.ask(body), "/later": lambda: self.later(body, self._said_at(req)), "/forget": lambda: self.forget(body), "/remind": lambda: self.remind(body), "/shopping": lambda: self.shopping(body), "/take_back": lambda: self.take_back(body)}
        fn = action.get(req.path[len(ROUTE):])
        return fn() if fn else {"ok": False, "status": 404, "error": "no such action"}

    @staticmethod
    def _said_at(req: Request) -> Optional[datetime]:
        """When it was said, on this clock: from the page, or from the header of what waited for a connection."""
        said = fam_offline.did_at({fam_offline.DID_AT_HEADER: str((req.body or {}).get("said_at") or "")}) or fam_offline.did_at(req.headers or {})
        return said.astimezone().replace(tzinfo=None) if said else None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        return [{
            "name": "hub_talk",
            "description": "Understand a sentence the way the microphone does, and carry it out if asked / entender una frase dicha o escrita y, si se pide, hacerla.\n"
                           "Keep or discard what waits by its name, convert, tonight, open, modes, tray, notes, reminders, shopping, what is due or on the agenda. "
                           "Returns the plan with each step in words; do=true carries it out and answers how to undo it. Only do what the person said.",
            "inputSchema": {"type": "object", "properties": {"text": text, "do": {"type": "boolean"}, "lang": {"type": "string", "enum": ["es", "en"]},
                                                             "selected": {"type": "array", "items": text, "description": "hoard:// addresses «this» stands for"}}, "required": ["text"], "additionalProperties": False},
        }, {
            "name": "hub_talk_undo",
            "description": "Undo what a spoken plan did / deshacer lo que hizo un plan. Without plan, the last one.",
            "inputSchema": {"type": "object", "properties": {"plan": text}, "additionalProperties": False},
        }]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        def talk(args: dict[str, Any]) -> dict[str, Any]:
            plan = self.read(args.get("text"), self._context(args))
            return {"ok": True, "plan": plan, **({"done": self.do({"plan": plan["id"]}, by="agent")} if args.get("do") else {})}
        return {"hub_talk": talk, "hub_talk_undo": self.undo}


__all__ = ["TalkFacet"]
