"""The small apps Faustus makes from a sentence, among the things of the family (facet ``miniapps``).

A mini app lives in Faustus (its ``src/miniapps``): it is written, tried and kept there, with its data and its versions.
Faustus is not one of the Hub's apps and has no manifest, so this facet answers for it where an app would:

* it is a guest of the family (``Facet.guest``) that also lists: ``materials`` asks here for its things, their views and
  their files. With that the kept ones are on the Desk, in the search and in the routes to other apps like anything else,
  and any thing can become a mini app;
* ``POST /api/open`` shows each one in a window of its own, with its size, its name and its icon (:meth:`window`);
* asking for one is one more thing that can be done (:meth:`can_do`): a window opens and says how it goes;
* and so is writing something in one that is closed: «apunta una lavadora de color» (:meth:`tell`).

``GET /api/miniapps`` the apps and the ones being made · ``GET /api/miniapps/jobs/<id>`` · ``POST /api/miniapps/make
{request, context?, uris?, open?}`` · ``POST /api/miniapps/tell {uri, text}`` and ``/untell {id, ops}``, its way back
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from typing import Any, Optional
from urllib.parse import quote

from .facets import Facet, Request, deny_anonymous
from .open_uri import FAUSTUS_APP

logger = logging.getLogger("hoard_hub.miniapps")
ROUTE = "/api/miniapps"
KIND = "miniapp"
LOOK_S = 15.0
AWAY = {"es": "Faustus no contesta", "en": "Faustus does not answer"}
_JOB = re.compile(r"m[0-9a-f]{6,20}")
_KINDS = (r"(?:mini\s?-?app|app|apli?caci[oó]n(?:cita)?|contador|marcador|ruleta|tablero|cuenta\s+atr[aá]s|temporizador|cron[oó]metro|calculadora|checklist|lista\s+de\s+comprobaci[oó]n|"
          r"counter|score\s?board|wheel|countdown|timer|stopwatch|calculator|tracker|picker|packing\s+list)")
#: A sentence that asks for an app and says which: a verb of asking and one of the things it can be, near each other.
_ASKED = re.compile(r"^\W*(?:(?:hazme|haz|h[aá]game|cr[eé]ame|crea|m[oó]ntame|monta|prep[aá]rame|necesito|quiero|querr[ií]a|me\s+hace\s+falta|make(?:\s+me)?|build(?:\s+me)?|create|i\s+need|i\s+want)\s+)?"
                    rf"(?:una?|otra?|an?|another|el|la|the)\s+(?:\w+\s+)?{_KINDS}s?\b\s+\S", re.I)
#: An order to write something down, and the words that say nothing in it.
_NOTED = re.compile(r"^\W*(?:(?:por favor|oye|venga|faustus|please)\W+)*(?:ap[uú]nta(?:me|r|lo)?|an[oó]ta(?:me|r|lo)?|a[ñn][aá]de(?:me|le|r)?|agr[eé]ga(?:me|r)?|s[uú]ma(?:me|le|r)?|reg[ií]stra(?:me|r)?|"
                    r"m[eé]te(?:me|r)?|pon(?:me|le|er)?|log|add|note(?:\s+down)?|record|put)\s+", re.I)
_SMALL = frozenset("un una uno unos unas el la los las lo de del al a en y e con por para mi mis tu ya hoy ahora mas otra otro que qué app miniapp lista the an of in to on into and my for with one another more now today list "
                   "dos tres cuatro cinco seis siete ocho nueve diez two three four five six seven eight nine ten".split())
_TO = frozenset("en a al in to on into".split())
#: What Faustus holds and takes, as its manifest would say it (docs/commons/materials.md).
MATERIALS = {
    "v": 1,
    "things": [{"kind": KIND, "type": KIND, "label": {"es": "Miniapp", "en": "Mini app"}, "formats": ["miniapp/html", "table/csv", "data/json"]}],
    "accepts": [{
        "type": ["table", "data/json", "item/json", "recipe/json", "game/json", "character/json", "place/json", "task/json", "expense/json", "product/json", "text/markdown", "text/plain"],
        "id": "miniapp", "tool": "hub_miniapp_make", "args": {"uris": ["$uri?"], "context": "$text"},
        "asks": [{"arg": "request", "label": {"es": "Qué quieres poder hacer", "en": "What you want to be able to do"}, "required": True}],
        "gives": {"kind": KIND, "id": "result.id", "title": "result.name"},
        "does": {"es": "Hace una app pequeña con esto", "en": "Makes a mini app with this"}, "time": "minutes", "needs": ["model"], "quality": "guess",
        "wait": {"job": "id", "tool": "hub_miniapps", "args": {"job": "$job"}, "state": "state", "done": ["done"], "failed": ["failed", "stopped"], "every_s": 3},
    }],
}


def _words(text: Any) -> list[str]:
    """The words, without accents and in the singular, more or less: «Lavadoras» and «lavadora» are the same."""
    plain = "".join(c for c in unicodedata.normalize("NFD", str(text or "").lower()) if not unicodedata.combining(c))
    return [re.sub(r"(?<=[lrndzj])es$|(?<=[aeiou])s$", "", w) if len(w) > 3 else w for w in re.findall(r"[^\W_]+", plain)]


def named_in(text: str, titles: dict[str, str]) -> str:
    """The key of the app a sentence writes in: it says where («… en gastos») or what it notes is what the app is called by
    («apunta una lavadora»). Nothing when it is not plain."""
    text = str(text or "")
    order = _NOTED.match(text)
    if not order or re.match(r"(?:de\s+)?(?:que|qué|that|to)\b", text[order.end():], re.I):             # «apunta que…» is a note
        return ""
    words, found = _words(text[order.end():]), {}
    noun = next((w for w in words if w not in _SMALL and not w[0].isdigit()), "")
    places = {next((w for w in words[i + 1:] if w not in _SMALL), "") for i, w in enumerate(words) if w in _TO}
    for key, title in titles.items():
        called = [w for w in _words(title) if w not in _SMALL]
        if called and (called[0] in places or called[0] == noun):
            found[key] = (called[0] in places, sum(w in words for w in called) / len(called))
    best = sorted(found, key=lambda k: found[k], reverse=True)
    return best[0] if best and (len(best) == 1 or found[best[0]] > found[best[1]]) else ""


class MiniappsFacet(Facet):
    id = "miniapps"
    guest = {"id": FAUSTUS_APP, "name": "Faustus", "icon": "faustus-mark.svg", "lists": True, "materials": MATERIALS}

    def __init__(self, hub: Any):
        super().__init__(hub)
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._seen: tuple[float, str] = (0.0, "")
        self._looking = threading.Lock()

    # -- Faustus ----------------------------------------------------------------------------------------------------------
    def _look(self) -> str:
        """Where Faustus is now, asked (its health probe is short, but it is a probe)."""
        from .dojo import _url
        try:
            found = _url(self.hub) or ""
        except Exception:  # noqa: BLE001 - a Hub without placement: as if it were not there
            found = ""
        self._seen = (time.monotonic(), found.rstrip("/"))
        return self._seen[1]

    def base(self, *, wait: bool = True) -> str:
        """Its address, at most some seconds old. Without ``wait`` it is asked for behind the answer."""
        when, found = self._seen
        if when and time.monotonic() - when < (LOOK_S if found or not wait else 2.0):      # not there a moment ago: whoever waits asks again
            return found
        if wait:
            return self._look()
        if self._looking.acquire(blocking=False):
            def behind() -> None:
                try:
                    self._look()
                finally:
                    self._looking.release()
            threading.Thread(target=behind, name="hub-miniapps", daemon=True).start()
        return found

    def fetch(self, path: str, headers: Optional[dict[str, str]] = None, timeout: float = 60.0, *, body: Any = None) -> tuple[Optional[int], dict[str, str], bytes]:
        """``(status, headers, bytes)`` of Faustus, with the Hub's token; status None when it does not answer."""
        base = self.base()
        if not base or not path.startswith("/") or path.startswith("//"):
            return None, {}, b""
        request = urllib.request.Request(base + path, method="POST" if body is not None else "GET", data=None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                         headers={"Authorization": "Bearer " + self.hub.token, "User-Agent": "hoard-hub", "Content-Type": "application/json", **(headers or {})})
        try:
            with self._opener.open(request, timeout=timeout) as answer:
                return answer.status, {k.lower(): v for k, v in answer.headers.items()}, answer.read()
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()
        except (OSError, ValueError):
            self._seen = (0.0, "")
            return None, {}, b""

    def ask(self, path: str, timeout: float = 8.0, *, body: Any = None) -> tuple[Optional[int], Any]:
        """``(status, JSON)``, the shape ``contract.app_request`` gives for an app."""
        status, _, raw = self.fetch(path, timeout=timeout, body=body)
        if status is None:
            return None, {"ok": False, "error": AWAY["en"]}
        try:
            return status, json.loads(raw.decode("utf-8"))
        except ValueError:
            return status, None

    def _json(self, path: str, timeout: float = 15.0, *, body: Any = None) -> dict[str, Any]:
        status, said = self.ask(path, timeout, body=body)
        if status is None:
            return {"ok": False, "status": 503, "code": "faustus_unavailable", "error": AWAY}
        if not isinstance(said, dict):
            return {"ok": False, "status": 502, "error": f"HTTP {status}"}
        return said if status < 400 else {**said, "ok": False, "status": status, "error": said.get("error") or said.get("detail") or f"HTTP {status}"}

    # -- a guest of the family (facets.Facet.guest) -----------------------------------------------------------------------------
    def guest_status(self) -> dict[str, Any]:
        up = bool(self.base(wait=False))
        return {"running": up, "can_start": False, "reason": "" if up else "faustus_unavailable"}

    def guest_ask(self, path: str, timeout: float = 8.0) -> tuple[Optional[int], Any]:
        return self.ask(path, timeout)

    def guest_fetch(self, src: str, headers: Optional[dict[str, str]] = None, timeout: float = 60.0) -> tuple[Optional[int], dict[str, str], bytes]:
        return self.fetch(src, headers, timeout)

    # -- making one -----------------------------------------------------------------------------------------------------------
    def job(self, job_id: Any) -> dict[str, Any]:
        if not _JOB.fullmatch(str(job_id or "")):
            return {"ok": False, "status": 400, "error": "bad job"}
        found = self._json(f"{ROUTE}/jobs/{job_id}")
        if found.get("state") == "done" and isinstance(found.get("result"), dict):
            found["result"] = {**found["result"], "uri": f"hoard://{FAUSTUS_APP}/{KIND}/{found['result'].get('id')}"}
        return found

    def make(self, body: dict[str, Any], *, timeout: float = 30.0, show: bool = False) -> dict[str, Any]:
        """Ask Faustus for an app; it answers with a job at once. ``show``: open the window that follows it."""
        request = " ".join(str(body.get("request") or "").split())
        if not request:
            return {"ok": False, "status": 400, "error": {"es": "Di qué app quieres", "en": "Say which app you want"}}
        uris = [str(u) for u in body.get("uris") or [] if str(u).startswith("hoard://")][:6]
        made = self._json(f"{ROUTE}/make", timeout, body={"request": request[:4000], "context": str(body.get("context") or "")[:6000], "uris": uris, "state": "saved"})
        if made.get("ok") and show:
            made["window"] = self.show(f"/apps/?job={made['id']}", KIND + "s", "Miniapps", (560, 720))
        return made

    # -- writing in one that is closed ----------------------------------------------------------------------------------------
    def _named(self, text: str) -> str:
        """The address of the kept app a sentence writes in."""
        rows = self.hub.facet("materials").rows("SELECT uri, title FROM things WHERE app=? AND kind=?", (FAUSTUS_APP, KIND))
        return named_in(text, {r["uri"]: r["title"] for r in rows})

    def tell(self, body: dict[str, Any], *, timeout: float = 240.0) -> dict[str, Any]:
        """``{uri?, text}``: Faustus writes it as the app would. ``{said, undo: {path, body}}``."""
        text = " ".join(str(body.get("text") or "").split())[:2000]
        given = str(body.get("uri") or body.get("id") or "")
        app = re.fullmatch(rf"(?:hoard://{FAUSTUS_APP}/{KIND}/)?([a-z0-9][a-z0-9-]{{0,47}})", given or self._named(text))
        if not text or not app:
            return {"ok": False, "status": 400, "error": {"es": "Di qué apunto y en qué miniapp", "en": "Say what to note and in which mini app"}}
        done = self._json(f"{ROUTE}/{quote(app[1])}/tell", timeout, body={"text": text})
        if done.get("ok") is False:
            return done
        name, said = str(done.get("name") or ""), str(done.get("said") or "")
        return {"ok": True, "id": app[1], "uri": f"hoard://{FAUSTUS_APP}/{KIND}/{app[1]}", "name": name, "said": {"es": f"{name}: {said}" if said else f"Apuntado en {name}", "en": f"{name}: {said}" if said else f"Noted in {name}"},
                "undo": {"path": ROUTE + "/untell", "body": {"id": app[1], "ops": done.get("undo") or []}}}

    def untell(self, body: dict[str, Any]) -> dict[str, Any]:
        app, ops = str(body.get("id") or ""), body.get("ops")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", app) or not isinstance(ops, list) or not ops:
            return {"ok": False, "status": 400, "error": "id and ops are required"}
        done = self._json(f"{ROUTE}/{quote(app)}/data", body={"ops": ops})
        return done if done.get("ok") is False else {"ok": True, "id": app}

    # -- windows ----------------------------------------------------------------------------------------------------------------
    def show(self, path: str, key: str, name: str, size: tuple[int, int], icon: Optional[str] = None) -> dict[str, Any]:
        opener = self.hub.facet("open_uri")
        if opener is None or getattr(self.hub.config, "isolated", False):
            return {"ok": True, "opened": False, "mode": "headless", "url": self.base() + path}
        if opener._elsewhere():                                       # asked from the phone: its page goes there, and nothing opens on the computer
            return {"ok": True, "opened": False, "mode": "url", "url": self.base() + path}
        shown = opener.show_small(self.base() + path, FAUSTUS_APP, {"window": key, "name": name, "size": size, "icon": icon})
        return {"ok": bool(shown.get("ok")), "opened": bool(shown.get("ok")), "mode": shown.get("mode"), "url": self.base() + path}

    def window(self, uri: Any) -> Optional[dict[str, Any]]:
        """``{window, name, size, icon}`` of the window of an app; None when the address is of something else."""
        found = re.fullmatch(rf"hoard://{FAUSTUS_APP}/{KIND}/([a-z0-9][a-z0-9-]{{0,47}})", str(uri or "").partition("#")[0])
        if not found:
            return None
        app = found.group(1)
        said = self._json(f"{ROUTE}/{quote(app)}", 4.0)
        size = said.get("size") if isinstance(said.get("size"), list) and len(said.get("size")) == 2 else [480, 720]
        return {"window": f"{KIND}-{app}", "name": str(said.get("name") or "Miniapp"), "size": (int(size[0]), int(size[1])), "icon": self._icon(app, str(said.get("icon") or "")),
                "uri": f"hoard://{FAUSTUS_APP}/{KIND}/{app}"}

    def _icon(self, app: str, name: str) -> Optional[str]:
        folder = os.path.join(self.hub.config.data_dir, "miniapps")
        path = os.path.join(folder, f"{app}-{re.sub(r'[^a-z0-9-]', '', name) or 'icon'}.png")
        if os.path.isfile(path):
            return path
        status, headers, body = self.fetch(f"{ROUTE}/{quote(app)}/icon.png", timeout=6.0)
        if status != 200 or not body.startswith(b"\x89PNG"):
            return None
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(body)
        except OSError:
            return None
        return path

    # -- «Qué puedo hacer» -----------------------------------------------------------------------------------------------------
    def can_do(self) -> list[dict[str, Any]]:
        return [{"id": "make", "app": FAUSTUS_APP, "does": {"es": "Hacer una app pequeña", "en": "Make a mini app"}, "time": "minutes",
                 "words": "hazme una app aplicacion miniapp contador marcador ruleta tablero lista temporizador cronometro calculadora herramienta para apuntar make me an app counter scoreboard wheel tracker",
                 "asks": [{"arg": "request", "label": {"es": "Qué tiene que hacer", "en": "What it has to do"}, "required": True}]},
                {"id": "tell", "app": FAUSTUS_APP, "does": {"es": "Apuntar en la miniapp", "en": "Note it in the mini app"}, "time": "seconds", "heard": True,
                 "asks": [{"arg": "text", "label": {"es": "Qué apunto", "en": "What to note"}, "required": True}]}]

    def can_hear(self, text: str) -> dict[str, dict[str, Any]]:
        """«Hazme un contador de vueltas» asks for one and says which; «apunta una lavadora» writes in the one of that name."""
        text = str(text or "")
        if not self.guest_status()["running"]:
            return {}
        if _ASKED.search(text):
            return {"make": {"request": text}}
        uri = self._named(text) if _NOTED.match(text) else ""
        return {"tell": {"uri": uri, "text": text}} if uri else {}

    def can_start(self, id_: str, args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        args = args or {}
        if id_ == "tell":
            return self.tell(args)
        made = self.make({**args, "uris": args.get("uris") or [u for u in (args.get("uri"),) if u]}, show=True)
        shown = made.get("window") or {}
        return made if shown.get("opened") or not shown.get("url") else {**made, "url": shown["url"]}      # with no window of its own, the page that asks opens it

    # -- routes and tools --------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/jobs/"):
            return None
        return deny_anonymous(req) or (self._json(ROUTE) if req.path == ROUTE else self.job(req.path.rsplit("/", 1)[1]))

    def post(self, req: Request) -> Optional[Any]:
        does = {ROUTE + "/make": lambda body: self.make(body, show=body.get("open") is not False), ROUTE + "/tell": self.tell, ROUTE + "/untell": self.untell}.get(req.path)
        if does is None:
            return None
        return deny_anonymous(req) or does(req.body or {})

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        return [{
            "name": "hub_miniapp_make",
            "description": "Make a small app for the person from a sentence / hazme una app pequeña: a counter, a scoreboard, a wheel, a checklist, a tracker.\n"
                           "Faustus writes it, tries it and keeps it on the Desk, with its data; it works on the phone too. Pass the person's words. uris: "
                           "hoard:// things it is about. Answers with a job: hub_miniapps {job} says how it goes. Keywords: miniapp, herramienta, contador, marcador.",
            "inputSchema": {"type": "object", "properties": {"request": {**text, "description": "What it has to do, in the person's words"}, "context": {**text, "description": "Facts it needs"},
                                                             "uris": {"type": "array", "items": text}, "open": {"type": "boolean", "description": "Open the window that follows it (default false)"}},
                            "required": ["request"], "additionalProperties": False},
        }, {
            "name": "hub_miniapp_tell",
            "description": "Write something down in one of the person's mini apps without opening it / apuntar en una miniapp: «apunta una lavadora de color», «añade leche a la compra».\n"
                           "Pass the person's words; uri is the app when it is known (hub_miniapps lists them), else it is found by its name. Answers what was written and how to undo it, or what is missing.",
            "inputSchema": {"type": "object", "properties": {"text": {**text, "description": "What to note, in the person's words"}, "uri": {**text, "description": "hoard://faustus/miniapp/… (optional)"}},
                            "required": ["text"], "additionalProperties": False},
        }, {
            "name": "hub_miniapps",
            "description": "The person's mini apps with what each one says now / qué miniapps hay, or how the making of one goes (job). Read only.",
            "inputSchema": {"type": "object", "properties": {"job": text}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]

    def handlers(self) -> dict[str, Any]:
        def rows(args: dict[str, Any]) -> dict[str, Any]:
            if args.get("job"):
                return self.job(args["job"])
            found = self._json(ROUTE)
            if found.get("ok") is False:
                return found
            keep = ("id", "name", "summary", "description", "changed", "request")
            return {"ok": True, "apps": [{**{k: a.get(k) for k in keep}, "uri": f"hoard://{FAUSTUS_APP}/{KIND}/{a.get('id')}"} for a in found.get("apps") or []], "running": found.get("running") or []}
        return {"hub_miniapp_make": lambda args: self.make(args, show=args.get("open") is True), "hub_miniapp_tell": self.tell, "hub_miniapps": rows}
