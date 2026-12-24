"""What a shortcut is: its document, how a rule or a job reads as one, and the sentences that say what it does.

A shortcut is «when this happens, with these things, do this and this, and leave the result or propose it»::

    {"name": "Escuchar lo escrito", "on": false,
     "when": {"on": "time", "at": "22:00", "days": ["weekdays"]},
     "with": {"from": "things", "app": "writer", "kind": "writing", "since": "last", "as": "each"},
     "only": [{"field": "thing.title", "op": "lacks", "value": "borrador"}],
     "steps": [{"id": "s1", "do": "make", "to": "boltagon/reading", "chain": ["boltagon:listening_create"]},
               {"id": "s2", "do": "notify", "title": "${result.title}"}],
     "result": "do"}

``when.on``: ``thing`` (a thing of an app is new or has changed), ``event`` (something said on the bus), ``time`` or
``button``. ``with`` says which things a clock, an event or a button works on; a ``thing`` trigger brings its own.

``steps[].do``: ``make`` (a route of :mod:`materials_graph`: turn what is in hand into something else, or add it to a
thing), ``write`` (a text by the language model, from what is in hand), ``if``, ``notify``, ``faustus`` (left to Faustus,
now or tonight), ``procedure`` (one of Faustus's compiled ones), ``save`` (a copy in a folder), ``place`` (in a project of
the Desk), ``tray``, ``open`` and every action of :mod:`actions` with the same fields (``tool``, ``hub``, ``event``,
``start_app``...). So a rule and a job are shortcuts too: :func:`from_rule` and :func:`from_job` read them as this
document and :func:`to_rule` / :func:`to_job` write them back with everything they had.

Texts take ``${thing.title}``, ``${result.title}``, ``${event.data.x}``, ``${steps.s1.uri}``, ``${today}`` and the rest of
:func:`actions.render`.
"""

from __future__ import annotations

import calendar
import re
import secrets
import time
from datetime import datetime
from typing import Any, Callable, Iterable, Optional

from .. import fam_materials as fm
from ..money import parse_amount
from . import actions, jobs
from .shortcuts_names import DATA_WORDS, TOOL_WORDS, VALUE_WORDS, kept_name, named

TRIGGERS = ("thing", "event", "time", "button")
OWN_STEPS = ("make", "write", "if", "notify", "faustus", "procedure", "order", "save", "place", "tray", "open")
STEP_KINDS = OWN_STEPS + actions.KINDS
OPS = ("is", "not", "contains", "lacks", "over", "under", "exists")
PLACES = ("home", "palette", "phone")
FIELDS = ("name", "on", "when", "with", "only", "steps", "result", "places", "cooldown_s", "note", "icon")
MAX_STEPS = 20
_RULE_KEEPS = ("type", "source", "where", "unless_recent")

#: What the events of the bus mean, as the end of «Cuando …» / «When …».
EVENTS: dict[str, tuple[str, str]] = {
    "links.watch.new": ("aparezca algo nuevo en una página que sigues", "something new shows up on a page you follow"),
    "links.job.done": ("termine una descarga de Links", "a download of Links ends"),
    "links.highlight.added": ("subrayes algo en una lectura", "you highlight something you read"),
    "tantalus.alert": ("salte un aviso de tienda", "a shop alert goes off"),
    "tantalus.event.restock": ("vuelva a haber un producto que vigilas", "a product you watch is back in stock"),
    "tantalus.event.sold_out": ("se agote un producto que vigilas", "a product you watch sells out"),
    "tantalus.event.price_drop": ("baje de precio algo que vigilas", "something you watch gets cheaper"),
    "tantalus.event.preorder": ("se abra una reserva que esperas", "a pre-order you wait for opens"),
    "phileas.update": ("cambie el estado de un envío", "a parcel moves"),
    "phileas.shipment.new": ("salga un envío nuevo", "a new parcel is on its way"),
    "phileas.shipment.delivered": ("te entreguen un paquete", "a parcel is delivered"),
    "purchases.stage": ("una compra cambie de estado", "a purchase moves on"),
    "mail.received": ("llegue un correo", "a mail arrives"),
    "ledger.payment.failed": ("falle un pago", "a payment fails"),
    "ledger.subscription.price": ("cambie el precio de una suscripción", "a subscription changes its price"),
    "ledger.subscription.new": ("aparezca una suscripción nueva", "a new subscription shows up"),
    "ledger.subscription.upcoming": ("vayan a cobrar una suscripción", "a subscription is about to be charged"),
    "ledger.subscription.trial": ("esté a punto de acabar una prueba gratuita", "a free trial is about to end"),
    "ledger.subscription.cancelled": ("se cancele una suscripción", "a subscription is cancelled"),
    "ledger.budget.warning": ("quede poco de un presupuesto", "a budget is nearly used up"),
    "ledger.budget.over": ("te pases de un presupuesto", "you go over a budget"),
    "ledger.mail.bill": ("llegue un recibo por correo", "a bill arrives by mail"),
    "ledger.receivables.payment_found": ("aparezca el pago de una factura tuya", "the payment of one of your invoices shows up"),
    "homehoard.fault.opened": ("se apunte una avería en casa", "a fault is noted at home"),
    "homehoard.fault.fixed": ("se arregle una avería de casa", "a fault at home is fixed"),
    "homehoard.maintenance.due": ("toque un mantenimiento de la casa", "a home maintenance is due"),
    "kafka.deadline.created": ("se apunte un plazo", "a deadline is added"),
    "kafka.deadline.soon": ("quede poco para un plazo", "a deadline is close"),
    "kafka.deadline.overdue": ("se pase un plazo", "a deadline is overdue"),
    "kafka.document.archived": ("se archive un papel en Kafka", "a document is filed in Kafka"),
    "kafka.warranty.created": ("se guarde una garantía", "a warranty is saved"),
    "people.commitment.added": ("apuntes un compromiso con alguien", "you note a commitment to someone"),
    "people.commitment.noted": ("apuntes un compromiso con alguien", "you note a commitment to someone"),
    "people.commitment.done": ("se cumpla un compromiso", "a commitment is kept"),
    "people.commitment.overdue": ("se pase un compromiso", "a commitment is overdue"),
    "cookhoard.pantry.expiring": ("algo de la despensa esté a punto de caducar", "something in the pantry is about to expire"),
    "cookhoard.menu.planned": ("se planifique el menú", "the menu is planned"),
    "links.watch.changed": ("cambie una página que sigues", "a page you follow changes"),
    "links.page.changed": ("cambie una página guardada", "a saved page changes"),
    "links.listen.ready": ("esté lista una lectura para escuchar", "a reading is ready to listen to"),
    "phileas.trip.changed": ("cambie un viaje", "a trip changes"),
    "phileas.checkin.open": ("se abra la facturación de un vuelo", "check-in opens for a flight"),
    "tantalus.secondhand.found": ("aparezca algo de segunda mano que buscas", "something second-hand you look for shows up"),
    "mercator.post.scheduled": ("se programe una publicación", "a post is scheduled"),
    "mercator.post.published": ("se publique algo en Mercator", "something is published in Mercator"),
    "cicero.deck.exported": ("se exporte una presentación", "a presentation is exported"),
    "vulcan.print.started": ("empiece una impresión", "a print starts"),
    "vulcan.print.finished": ("termine una impresión", "a print finishes"),
    "vulcan.print.failed": ("falle una impresión", "a print fails"),
    "silver.battle.ended": ("acabe un combate", "a battle ends"),
    "silver.cup.won": ("alguien gane una copa", "someone wins a cup"),
    "cassandra.site.down": ("se caiga una web que vigilas", "a site you watch goes down"),
    "cassandra.site.cert_expiring": ("vaya a caducar el certificado de una web", "the certificate of a site is about to expire"),
    "funes.minutes.ready": ("esté lista el acta de una reunión", "the minutes of a meeting are ready"),
    "pygmalion.job.done": ("acabe un entrenamiento de Pygmalion", "a training job of Pygmalion ends"),
    "lumiere.job.done": ("termine un vídeo", "a video is finished"),
    "mercator.sales.imported": ("entren ventas nuevas", "new sales come in"),
    "gulliver.export.done": ("se exporte una maqueta", "a terrain model is exported"),
    "vitruvius.job.done": ("acabe un trabajo de Vitruvius", "a job of Vitruvius ends"),
    "midas.job.done": ("acabe un trabajo de Coase", "a job of Coase ends"),
    "cassandra.incident.opened": ("una app tenga problemas", "an app has problems"),
    "hub.app.started": ("se abra una app", "an app starts"),
    "hub.app.stopped": ("se cierre una app", "an app stops"),
    "hub.mode.changed": ("cambies de modo", "you change the mode"),
    "hub.repos.issue": ("un repositorio tenga un problema", "a repository has a problem"),
    "hub.backup.done": ("acabe una copia de seguridad", "a backup ends"),
    "hub.backup.failed": ("falle una copia de seguridad", "a backup fails"),
    "materials.converted": ("acabe una conversión", "a conversion ends"),
    "materials.failed": ("falle una conversión", "a conversion fails"),
    "materials.stale": ("algo hecho a partir de otra cosa se quede viejo", "something made from another thing falls behind"),
    "proposal.ready": ("un agente tenga cambios que enseñarte", "an agent has changes to show you"),
    "night.ready": ("acabe el turno de noche", "the night turn ends"),
    "night.piece.ready": ("Faustus acabe algo que le encargaste", "Faustus finishes something you ordered"),
    "digest.item": ("algo entre en el resumen del día", "something goes into the digest of the day"),
    "order.done": ("acabe un encargo", "an order ends"),
    "order.piece.ready": ("esté lista una pieza de un encargo", "a piece of an order is ready"),
    "order.piece.stopped": ("se pare una pieza de un encargo", "a piece of an order stops"),
    "capture.placed": ("se guarde en su sitio algo que has capturado", "something you captured reaches its place"),
    "capture.waiting": ("algo que has capturado espere un sitio", "something you captured waits for a place"),
    "world.changed": ("cambie algo de tu mundo", "something in your world changes"),
    "fault.reported": ("señales un fallo de una app", "you point at something wrong in an app"),
    "chat.received": ("llegue un mensaje de un chat", "a chat message arrives"),
    "agora.task.added": ("se cree una tarea en el Ágora", "a task is added to the Agora"),
    "agora.task.done": ("se termine una tarea del Ágora", "a task of the Agora is finished"),
    "agora.task.claimed": ("alguien coja una tarea del Ágora", "someone takes a task of the Agora"),
}
#: Machinery nobody would start a shortcut from; it can still be typed by its name.
QUIET_EVENTS = ("trace.", "hub.call", "agent.call", "web.", "hub.lease.", "hub.lane.", "agora.usage.", "agora.agent.", "hub.rule.", "hub.job.",
                "shortcut.", "hub.link.", "hub.keepalive.", "refs.", "tray.", "hub.calls.", "hub.repos.scan", "hub.manifest.", "faustus.turn.", "things.changed", "waiting.", "desk.", "faults.changed", "comeback.", "matters.", "hub.agenda.", "hub.summary.", "hub.fleet.", "hub.workshop.",
                "changes.", "talk.", "order.started", "order.changed", "order.piece.started", "embeds.", "outside.", "model.")

DAY_NAMES = {"es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos"),
             "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")}
SINCE = {"last": ("desde la última vez", "since the last time"), "1d": ("del último día", "of the last day"),
         "7d": ("de los últimos 7 días", "of the last 7 days"), "30d": ("de los últimos 30 días", "of the last 30 days"),
         "": ("", "")}
OP_WORDS = {"is": ("es", "is"), "not": ("no es", "is not"), "contains": ("contiene", "contains"), "lacks": ("no contiene", "does not contain"),
            "over": ("pasa de", "is over"), "under": ("no llega a", "is under"), "exists": ("tiene", "has")}
FIELD_WORDS = {"thing.title": ("el título", "the title"), "thing.summary": ("el resumen", "the summary"), "thing.project": ("el proyecto", "the project"),
               "thing.app": ("la app", "the app"), "result.title": ("el título", "the title"), "result.text": ("el texto", "the text"),
               "thing.type": ("el tipo", "the type"), "event.source": ("la app", "the app")}
HUB_TOOLS = {"hub_backup_run": ("Hace una copia de seguridad", "Makes a backup"), "hub_backup_prune": ("Borra las copias de seguridad más viejas", "Removes the oldest backups"),
             "hub_notify": ("Te avisa", "Tells you"), "hub_today_digest": ("Te envía el resumen", "Sends you the digest"), "hub_mode_set": ("Cambia de modo", "Changes the mode"),
             "hub_repos_refresh": ("Mira cómo están los repositorios", "Checks the repositories"), "hub_media_import": ("Transcribe la descarga y la indexa", "Transcribes the download and indexes it"),
             "hub_redo": ("Lo vuelve a hacer con lo de ahora", "Makes it again from what there is now"), "hub_night_queue": ("Lo deja para esta noche", "Leaves it for tonight")}


def new_id(taken: Iterable[str] = ()) -> str:
    taken = set(taken)
    while True:
        found = "sc-" + secrets.token_hex(3)
        if found not in taken:
            return found


def both(value: Any) -> dict[str, str]:
    """A name as ``{es, en}`` whatever way it was written."""
    if isinstance(value, dict):
        es, en = str(value.get("es") or value.get("en") or ""), str(value.get("en") or value.get("es") or "")
        return {"es": es, "en": en}
    return {"es": str(value or ""), "en": str(value or "")}


# ---------------------------------------------------------------------------------------------------------------------
# conditions
# ---------------------------------------------------------------------------------------------------------------------

def _number(value: Any) -> Optional[float]:
    found = None if isinstance(value, bool) else parse_amount(value)
    return float(found) if found is not None else None


def holds(cond: dict[str, Any], ctx: dict[str, Any]) -> bool:
    """Whether one condition ``{field, op, value}`` is met. Texts are compared without accents or capitals; in a text
    the commas mean «any of these»."""
    have = actions._lookup(ctx, str(cond.get("field") or ""))
    op, wanted = str(cond.get("op") or "contains"), cond.get("value")
    if op == "exists":
        return have not in (None, "", [], {}) if wanted in (None, "", True) else have in (None, "", [], {})
    if op in ("over", "under"):
        a, b = _number(have), _number(wanted)
        return a is not None and b is not None and (a > b if op == "over" else a < b)
    if isinstance(have, dict):
        have = have.get("title") or have.get("name") or ""
    text = fm._fold(have)
    options = [fm._fold(w).strip() for w in (wanted if isinstance(wanted, list) else str(wanted if wanted is not None else "").split(","))]
    options = [o for o in options if o]
    if op in ("is", "not"):
        met = text.strip() in options if options else not text.strip()
        return met if op == "is" else not met
    met = any(o in text for o in options)
    return met if op == "contains" else not met


def data_word(path: str, lang: str, whole: bool = False) -> str:
    """How a piece of data is called: «el precio» (``whole``), «precio»; a name nobody put into words, as it is written."""
    last = str(path).split(".")[-1]
    said = DATA_WORDS.get(last) or DATA_WORDS.get(last.removesuffix("_id"))
    if not said:
        plain = last.replace("_", " ")
        return plain if not whole else f"«{plain}»" if lang == "es" else f"“{plain}”"
    if not whole:
        return said[0 if lang == "es" else 1]
    if lang != "es":
        return "the " + said[1]
    many = said[0].split()[0].endswith("s")
    one = said[0].split()[0].removesuffix("s") if many else said[0]
    return (("las " if many else "la ") if feminine(one) else "los " if many else "el ") + said[0]


def first_unmet(conds: Any, ctx: dict[str, Any]) -> Optional[dict[str, Any]]:
    return next((c for c in conds or [] if isinstance(c, dict) and not holds(c, ctx)), None)


# ---------------------------------------------------------------------------------------------------------------------
# the document
# ---------------------------------------------------------------------------------------------------------------------

def _problem(at: str, es: str, en: str) -> dict[str, Any]:
    return {"at": at, "es": es, "en": en}


def tidy(raw: Any) -> dict[str, Any]:
    """The document with every part in its place; nothing it does not know is thrown away."""
    doc = dict(raw) if isinstance(raw, dict) else {}
    doc["name"] = both(doc.get("name")) if isinstance(doc.get("name"), dict) else " ".join(str(doc.get("name") or "").split())[:120]
    doc["on"] = doc.get("on") is True or doc.get("enabled") is True
    doc.pop("enabled", None)
    doc["when"] = dict(doc["when"]) if isinstance(doc.get("when"), dict) else {}
    doc["with"] = dict(doc["with"]) if isinstance(doc.get("with"), dict) and doc["with"].get("from") else None
    listed = {k: doc[k] if isinstance(doc.get(k), (list, tuple)) else [] for k in ("only", "steps")}
    doc["only"] = [dict(c) for c in listed["only"] if isinstance(c, dict) and c.get("field")]
    steps, seen = [], set()
    for step in listed["steps"]:
        if not isinstance(step, dict):
            continue
        step = dict(step)
        sid = str(step.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", sid) or sid in seen:
            n = 1
            while f"s{n}" in seen or any(isinstance(s, dict) and s.get("id") == f"s{n}" for s in listed["steps"]):
                n += 1
            sid = f"s{n}"
        seen.add(sid)
        step["id"] = sid
        steps.append(step)
    doc["steps"] = steps
    doc["result"] = "propose" if doc.get("result") == "propose" else "do"
    places = doc.get("places")
    doc["places"] = [p for p in PLACES if (p in places if isinstance(places, (list, tuple)) else isinstance(places, dict) and places.get(p))]
    try:
        doc["cooldown_s"] = max(0.0, float(doc.get("cooldown_s") or 0))
    except (TypeError, ValueError):
        doc["cooldown_s"] = 0.0
    doc["note"] = str(doc.get("note") or "")[:2000]
    return doc


def problems(doc: dict[str, Any], *, make: Optional[Callable[[dict[str, Any]], Optional[dict[str, str]]]] = None) -> list[dict[str, Any]]:
    """What keeps the shortcut from running, each with the part of it that is wrong (``when``, ``with``, a step id).
    ``make(step)`` looks at a ``make`` step against what the apps declare."""
    out: list[dict[str, Any]] = []
    when, on = doc["when"], doc["when"].get("on")
    if on not in TRIGGERS:
        out.append(_problem("when", "Elige cuándo", "Choose when"))
    elif on == "thing" and not (when.get("type") or when.get("kind")):
        out.append(_problem("when", "Elige qué clase de cosa", "Choose what kind of thing"))
    elif on == "event" and not when.get("type"):
        out.append(_problem("when", "Elige qué tiene que pasar", "Choose what has to happen"))
    elif on == "time" and when.get("date"):
        if not once_at(when):
            out.append(_problem("when", "Pon una fecha", "Give a date"))
        elif doc["on"] and once_at(when) < time.time():
            out.append(_problem("when", "Esa fecha ya ha pasado", "That date has gone by"))
    elif on == "time" and when.get("month_day") and month_day(when) is None:
        out.append(_problem("when", "Pon un día del mes, del 1 al 31", "Give a day of the month, from 1 to 31"))
    elif on == "time":
        bad = [p for p in jobs.validate_job({**when, "then": [{"kind": "event", "type": "x"}]})]
        if bad:
            out.append(_problem("when", "Pon una hora (18:30) o cada cuánto (6h)", "Give a time (18:30) or how often (6h)"))
    things = doc.get("with")
    if things and things.get("from") == "things" and not (things.get("type") or things.get("app") or things.get("kind")):
        out.append(_problem("with", "Elige con qué cosas", "Choose with which things"))
    if things and things.get("from") == "one" and fm.parse_uri(things.get("uri")) is None:
        out.append(_problem("with", "Elige la cosa", "Choose the thing"))
    if not doc["steps"]:
        out.append(_problem("steps", "Añade al menos un paso", "Add at least one step"))
    if len(doc["steps"]) > MAX_STEPS:
        out.append(_problem("steps", f"Como mucho {MAX_STEPS} pasos", f"At most {MAX_STEPS} steps"))
    for step in doc["steps"]:
        do, sid = step.get("do"), step["id"]
        if do not in STEP_KINDS:
            out.append(_problem(sid, "Elige qué hacer", "Choose what to do"))
        elif do in actions.KINDS:
            for text in actions.validate([to_action(step)]):
                out.append(_problem(sid, "Le falta un dato: " + text.split(": ", 1)[-1], text.split(": ", 1)[-1]))
        elif do == "make":
            if not step.get("to") and not step.get("into"):
                out.append(_problem(sid, "Elige qué sale", "Choose what comes out"))
            elif make is not None:
                said = make(step)
                if said:
                    out.append(_problem(sid, said["es"], said["en"]))
        elif do == "if" and not step.get("all"):
            out.append(_problem(sid, "Pon la condición", "Set the condition"))
        elif do in ("write", "faustus", "order") and not str(step.get("text") or "").strip():
            out.append(_problem(sid, "Di qué tiene que hacer", "Say what it has to do"))
        elif do == "procedure" and not step.get("procedure"):
            out.append(_problem(sid, "Elige el procedimiento", "Choose the procedure"))
        elif do == "save" and not str(step.get("folder") or "").strip():
            out.append(_problem(sid, "Elige la carpeta", "Choose the folder"))
        elif do == "place" and not step.get("project"):
            out.append(_problem(sid, "Elige el proyecto", "Choose the project"))
    return out


# ---------------------------------------------------------------------------------------------------------------------
# rules and jobs as shortcuts, and back
# ---------------------------------------------------------------------------------------------------------------------

def to_step(action: dict[str, Any], n: int) -> dict[str, Any]:
    rest = {k: v for k, v in action.items() if k not in ("kind", "id")}
    if "id" in action:                                                  # an action with a field of that name keeps it
        rest["_id"] = action["id"]
    return {"id": f"s{n}", "do": action.get("kind"), **rest}


def to_action(step: dict[str, Any]) -> dict[str, Any]:
    out = {"kind": step.get("do"), **{k: v for k, v in step.items() if k not in ("id", "do", "_id")}}
    if "_id" in step:
        out["id"] = step["_id"]
    return out


def _where_to_only(where: Any) -> list[dict[str, Any]]:
    return [{"field": "event." + (path if path.startswith(("data.", "type", "source")) else "data." + path), "op": "is", "value": wanted}
            for path, wanted in (where.items() if isinstance(where, dict) else ())]


def from_rule(rule: dict[str, Any]) -> dict[str, Any]:
    when = dict(rule.get("when") or {})
    only = _where_to_only(when.pop("where", None))
    return tidy({"id": rule["id"], "store": "rules", "name": named(rule.get("name") or rule["id"]), "on": bool(rule.get("enabled", True)),
                 "when": {"on": "event", **when}, "only": only, "steps": [to_step(a, i) for i, a in enumerate(rule.get("then") or [], 1) if isinstance(a, dict)],
                 "result": "do", "cooldown_s": rule.get("cooldown_s") or 0, "note": rule.get("note") or ""})


def from_job(job: dict[str, Any]) -> dict[str, Any]:
    when = {"on": "time", **{k: job[k] for k in ("at", "every", "days") if job.get(k)}}
    if job.get("catch_up") is False:
        when["catch_up"] = False
    return tidy({"id": job["id"], "store": "jobs", "name": named(job.get("name") or job["id"]), "on": bool(job.get("enabled", True)), "when": when,
                 "steps": [to_step(a, i) for i, a in enumerate(job.get("then") or [], 1) if isinstance(a, dict)], "result": "do", "note": job.get("note") or ""})


def _plain(doc: dict[str, Any]) -> bool:
    return doc["result"] == "do" and not doc.get("with") and bool(doc["steps"]) and all(s.get("do") in actions.KINDS for s in doc["steps"])


def to_rule(doc: dict[str, Any], before: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The rule this document is, with what ``before`` had and the document does not show; None when a rule cannot say it."""
    if not _plain(doc) or doc["when"].get("on") != "event" or any(c.get("op") != "is" or not str(c["field"]).startswith("event.") for c in doc["only"]):
        return None
    was = before.get("when") if isinstance(before.get("when"), dict) else {}
    when = {k: v for k, v in was.items() if k not in _RULE_KEEPS}
    when.update({k: v for k, v in doc["when"].items() if k != "on" and v not in (None, "")})
    old_where, where = was.get("where") if isinstance(was.get("where"), dict) else {}, {}
    for cond in doc["only"]:
        path = cond["field"][len("event."):]
        short = path[len("data."):] if path.startswith("data.") else path
        where[short if short in old_where and path not in old_where else path] = cond.get("value")
    if where:
        when["where"] = where
    return {"name": kept_name(both(doc["name"])["es"], before.get("name")), "when": when, "then": [to_action(s) for s in doc["steps"]],
            "enabled": doc["on"], "cooldown_s": doc["cooldown_s"], "note": doc["note"]}


def to_job(doc: dict[str, Any], before: dict[str, Any]) -> Optional[dict[str, Any]]:
    if not _plain(doc) or doc["when"].get("on") != "time" or doc["only"] or doc["when"].get("month_day"):
        return None
    when = doc["when"]
    return {"name": kept_name(both(doc["name"])["es"], before.get("name")), "at": when.get("at") or None, "every": when.get("every") or None,
            "days": when.get("days") or None, "catch_up": when.get("catch_up", True) is not False, "then": [to_action(s) for s in doc["steps"]],
            "enabled": doc["on"], "note": doc["note"]}


# ---------------------------------------------------------------------------------------------------------------------
# sentences
# ---------------------------------------------------------------------------------------------------------------------

_FEMININE = re.compile(r"(a|ión|dad|tud|umbre|triz)$")
_MASCULINE = {"mapa", "transportista", "día", "tema", "idioma", "problema", "programa", "sistema", "esquema", "clima", "diagrama"}
_ALSO_FEMININE = {"app", "clase", "foto", "imagen", "serie", "clave", "parte", "base", "red", "web", "voz", "luz", "skill", "fuente", "tesis"}


def feminine(label: str) -> bool:
    word = (label.split() or [""])[0].lower()
    return word in _ALSO_FEMININE or (bool(_FEMININE.search(word)) and word not in _MASCULINE)


def a_an(label: str) -> str:
    """The Spanish article: ``un papel``, ``una página``, ``un acta``."""
    return "una" if feminine(label) and (label.split() or [""])[0].lower() not in {"acta", "agua", "aula", "arma", "área", "alma", "ave"} else "un"


def lower(label: str) -> str:
    """The label inside a sentence: ``Página guardada`` → ``página guardada``, ``PDF`` stays."""
    return label[:1].lower() + label[1:] if label[1:2].islower() or len(label) == 1 else label


MONTHS = {"es": ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"),
          "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")}


def once_at(when: dict[str, Any]) -> float:
    """The moment of a ``date`` with its hour, as the person's clock has it; 0 when it is not one."""
    at = jobs.parse_at(when.get("at")) or (9, 0)
    try:
        return datetime.fromisoformat(str(when.get("date"))[:10]).replace(hour=at[0], minute=at[1]).timestamp()
    except ValueError:
        return 0.0


def month_day(when: dict[str, Any]) -> Any:
    """The day of the month a clock goes by: 1 to 31, ``"last"``, or None. A month without that day uses its last one."""
    said = when.get("month_day")
    if said == "last":
        return said
    try:
        return int(said) if 1 <= int(said) <= 31 else None
    except (TypeError, ValueError):
        return None


def month_times(when: dict[str, Any], since: float, until: float) -> list[float]:
    """Each time it comes round between two moments, both included."""
    day, at, out = month_day(when), jobs.parse_at(when.get("at")), []
    if day is None or not at:
        return out
    first = datetime.fromtimestamp(since).replace(day=1, hour=at[0], minute=at[1], second=0, microsecond=0)
    while first.timestamp() <= until:
        longest = calendar.monthrange(first.year, first.month)[1]
        moment = first.replace(day=longest if day == "last" else min(day, longest)).timestamp()
        if since <= moment <= until:
            out.append(moment)
        first = first.replace(year=first.year + first.month // 12, month=first.month % 12 + 1)
    return out


def month_due(when: dict[str, Any], now: float, last: float) -> bool:
    """Whether its day has come since ``last``. A computer that was off that day catches up within the week."""
    came = month_times(when, now - 7 * 86400, now)
    return bool(came) and came[-1] > last and (when.get("catch_up") is not False or datetime.fromtimestamp(came[-1]).date() == datetime.fromtimestamp(now).date())


def clock(when: dict[str, Any], lang: str) -> str:
    es = lang == "es"
    if when.get("date"):
        ts = once_at(when)
        if ts:
            day = datetime.fromtimestamp(ts)
            hour, name = f"{day.hour}:{day.minute:02d}", MONTHS[lang][day.month - 1]
            return f"El {day.day} de {name} a {'la' if day.hour == 1 else 'las'} {hour}" if es else f"On {day.day} {name} at {hour}"
    every = jobs.parse_every(when.get("every"))
    if every:
        for unit, one, many in ((86400, ("día", "day"), ("días", "days")), (3600, ("hora", "hour"), ("horas", "hours")), (60, ("minuto", "minute"), ("minutos", "minutes"))):
            if every % unit == 0:
                n = int(every // unit)
                return f"Cada {one[0]}" if es and n == 1 else f"Cada {n} {many[0]}" if es else f"Every {one[1]}" if n == 1 else f"Every {n} {many[1]}"
        return f"Cada {int(every)} segundos" if es else f"Every {int(every)} seconds"
    at = jobs.parse_at(when.get("at"))
    if not at:
        return "A una hora" if es else "At a time"
    hour = f"{at[0]}:{at[1]:02d}"
    article = "la" if at[0] == 1 else "las"
    if when.get("month_day"):
        day = month_day(when)
        if es:
            return f"{'El último día' if day == 'last' else f'El día {day}'} de cada mes a {article} {hour}"
        return f"On {'the last day' if day == 'last' else f'day {day}'} of every month at {hour}"
    days = jobs.parse_days(when.get("days"))
    names = DAY_NAMES[lang]
    if days is None or len(days) == 7:
        which = "Cada día" if es else "Every day"
    elif days == {0, 1, 2, 3, 4}:
        which = "De lunes a viernes" if es else "Monday to Friday"
    elif days == {5, 6}:
        which = "Los fines de semana" if es else "At weekends"
    else:
        listed = [names[d] for d in sorted(days)]
        joined = listed[0] if len(listed) == 1 else ", ".join(listed[:-1]) + (" y " if es else " and ") + listed[-1]
        which = f"Los {joined}" if es else f"On {joined}s" if len(listed) == 1 else f"On {joined}"
    return f"{which} a {article} {hour}" if es else f"{which} at {hour}"


class Words:
    """The sentences of a shortcut. ``registry`` names the apps and what they hold; ``extra`` gives the names only the Hub
    knows: ``{"modes": {id: name}, "projects": {id: title}, "titles": {uri: title}, "apps": {id: name}}``."""

    def __init__(self, registry: Any, extra: Optional[dict[str, dict[Any, Any]]] = None):
        self.reg = registry
        self.extra = extra or {}

    def app(self, app_id: Any) -> str:
        name = str(self.reg.names.get(str(app_id or "")) or self.extra.get("apps", {}).get(str(app_id or "")) or app_id or "")
        for tail in ("'s Hoard", "’s Hoard", " Hoard"):
            name = name.removesuffix(tail)
        return name

    def kind(self, app: str, kind: str, type_: str, lang: str) -> str:
        known = self.reg.kinds.get((app, kind)) if app and kind else None
        if known:
            return known["label"][lang]
        if kind and not app:
            found = next((t for (_a, k), t in self.reg.kinds.items() if k == kind), None)
            if found:
                return found["label"][lang]
        base = fm.split_type(type_)[0] if fm.is_type(type_) else ""
        return fm.label_of(type_)[lang] if "/" in str(type_) and base else fm.label_of(base)[lang] if base else kind or ("Cosa" if lang == "es" else "Thing")

    def when(self, doc: dict[str, Any], lang: str) -> str:
        when, es = doc["when"], lang == "es"
        on = when.get("on")
        if on == "time":
            return clock(when, lang)
        if on == "button":
            taking = (doc.get("with") or {}) if (doc.get("with") or {}).get("from") == "selected" else {}
            if not taking:
                return "Cuando lo pidas" if es else "When you ask"
            label = lower(self.kind(taking.get("app") or "", taking.get("kind") or "", taking.get("type") or "", lang))
            return f"Cuando lo pidas sobre {a_an(label)} {label}" if es else f"When you ask it on {_an(label)}"
        if on == "event":
            kind = str(when.get("type") or "")
            names = [EVENTS[p][0 if es else 1] for p in kind.split("|") if p in EVENTS]
            if names:
                said = " o ".join(dict.fromkeys(names)) if es else " or ".join(dict.fromkeys(names))
            else:
                said = f"pase «{kind or '…'}»" if es else f"“{kind or '…'}” happens"
            source = when.get("source")
            if source and source != "hub" and not kind.startswith(str(source) + "."):
                said += f" en {self.app(source)}" if es else f" in {self.app(source)}"
            return ("Cuando " if es else "When ") + said
        if on == "thing":
            label = lower(self.kind(when.get("app") or "", when.get("kind") or "", when.get("type") or "", lang))
            she, app, change = feminine(label), when.get("app"), when.get("change") or "new"
            if es:
                one, new = a_an(label), "nueva" if she else "nuevo"
                where = f" en {self.app(app)}" if app else ""
                return {"new": f"Cuando entre {one} {label} {new}{where}", "changed": f"Cuando cambie {one} {label}{where}"}.get(change, f"Cuando entre o cambie {one} {label}{where}")
            where = f" in {self.app(app)}" if app else ""
            if _many(label):
                return {"new": f"When new {label} arrive{where}", "changed": f"When {label} change{where}"}.get(change, f"When {label} arrive or change{where}")
            return {"new": f"When a new {label} arrives{where}", "changed": f"When {_an(label)} changes{where}"}.get(change, f"When {_an(label)} arrives or changes{where}")
        return "Cuando…" if es else "When…"

    def only(self, conds: Any, lang: str) -> str:
        parts = []
        for c in conds or []:
            field = str(c.get("field") or "")
            name = FIELD_WORDS.get(field, (None, None))[0 if lang == "es" else 1] or data_word(field, lang, True)
            value = c.get("value")
            value = value if isinstance(value, list) else [v.strip() for v in str(value if value is not None else "").split(",") if v.strip()] if c.get("op") not in ("over", "under") else [value]
            if c.get("op") in ("is", "not") and field.startswith("event."):
                value = [VALUE_WORDS.get(str(v).casefold(), (v, v))[0 if lang == "es" else 1] for v in value]
            if field == "event.data.app":
                value = [self.app(v) for v in value]
            value = ", ".join(str(v) for v in value[:-1]) + ((" o " if lang == "es" else " or ") if len(value) > 1 else "") + str(value[-1]) if value else "…"
            op = OP_WORDS.get(str(c.get("op") or "contains"), OP_WORDS["contains"])[0 if lang == "es" else 1]
            parts.append(f"{op} {name}" if c.get("op") == "exists" else f"{name} {op} {value}")
        return ("solo si " if lang == "es" else "only if ") + (" y " if lang == "es" else " and ").join(parts) if parts else ""

    def things(self, doc: dict[str, Any], lang: str) -> str:
        spec, es = doc.get("with"), lang == "es"
        if not spec or spec.get("from") == "selected":
            return ""
        if spec["from"] == "one":
            title = self.extra.get("titles", {}).get(spec.get("uri")) or spec.get("title") or ("una cosa" if es else "one thing")
            return f"con «{title}»" if es else f"with “{title}”"
        if spec["from"] == "text":
            return "con un texto" if es else "with a text"
        if spec["from"] == "event":
            return ""
        label = lower(self.kind(spec.get("app") or "", spec.get("kind") or "", spec.get("type") or "", lang))
        where = (f" de {self.app(spec['app'])}" if es else f" from {self.app(spec['app'])}") if spec.get("app") else ""
        since = SINCE.get(str(spec.get("since") or ""), ("", ""))[0 if es else 1]
        words = f" con «{spec['q']}»" if es and spec.get("q") else f" with “{spec['q']}”" if spec.get("q") else ""
        text = (f"cada {label}{where}{words} {since}" if es else f"each {label}{where}{words} {since}").strip()
        limit = spec.get("limit")
        one = limit == 1
        if one:
            text = (f"{'la última' if feminine(label) else 'el último'} {label}{where}{words}" if es else f"the latest {label}{where}{words}")
        if spec.get("as") == "together" and not one:
            return ("juntando " if es else "putting together ") + text
        return ("con " if es else "with ") + text

    def _text(self, text: Any, lang: str) -> str:
        names = {"thing.title": ("el título", "the title"), "result.title": ("el título", "the title"), "result.text": ("el texto", "the text"), "today": ("la fecha", "the date"),
                 "thing.summary": ("el resumen", "the summary"), "count": ("cuántas", "how many")}

        def say(m: Any) -> str:
            path = m.group(1)
            return "[" + (names[path][0 if lang == "es" else 1] if path in names else data_word(path, lang)) + "]"
        return re.sub(r"\$\{([a-zA-Z0-9_.\-]+)\}", say, str(text or ""))

    def _tool(self, app: str, tool: str, lang: str) -> str:
        for owner, entry in [*self.reg.accepts, *((a, e) for a, rows in self.reg.delivers.items() for e in rows)]:
            if owner == app and entry["tool"] == tool and not entry.get("handoff"):
                return entry["does"][lang]
        said = TOOL_WORDS.get(tool)
        if said:
            return said[0 if lang == "es" else 1]
        words = tool.replace("_", " ").strip()
        return words[:1].upper() + words[1:]

    def step(self, step: dict[str, Any], lang: str) -> dict[str, str]:
        """``{text, app}``: what a step does, in one sentence, and the app that does it."""
        es, do = lang == "es", step.get("do")
        if do == "make":
            does, apps = [], []
            for name in step.get("chain") or []:
                app, _, entry_id = str(name).partition(":")
                entry_id = entry_id.split("#")[0]
                pool = [e for a, e in self.reg.accepts if a == app] + list(self.reg.delivers.get(app, ()))
                entry = next((e for e in pool if e["id"] == entry_id), None)
                apps.append(app)
                does.append(entry["does"][lang] if entry else self._tool(app, entry_id, lang))
            export = step.get("export")
            if export:
                label = fm.label_of(export)[lang]
                does.append(f"Lo guarda como {label}" if es else f"Saves it as {label}")
            if not does:
                target = str(step.get("to") or "")
                app, _, kind = target.partition("/")
                label = self.kind(app, kind, "", lang) if (app, kind) in self.reg.kinds else fm.label_of(target)[lang] if fm.is_type(target) else self.app(target)
                does.append(f"Lo convierte en {lower(label)}" if es else f"Turns it into {lower(label)}")
            text = (", y luego " if es else ", then ").join([does[0], *(lower(d) for d in does[1:])])
            into = step.get("into")
            if isinstance(into, str) and into:
                title = self.extra.get("titles", {}).get(into) or step.get("into_title")
                if title:
                    text += f": «{title}»" if es else f": “{title}”"
            elif isinstance(into, dict) and into.get("latest"):
                app, _, kind = str(into["latest"]).partition("/")
                label = lower(self.kind(app, kind, "", lang))
                words = (f" con «{into['q']}»" if es else f" with “{into['q']}”") if into.get("q") else ""
                text += (f", en {'la última' if feminine(label) else 'el último'} {label}{words}" if es else f", in the latest {label}{words}")
            return {"text": text, "app": apps[-1] if apps else ""}
        if do == "write":
            return {"text": ("Escribe: " if es else "Writes: ") + _short(self._text(step.get("text"), lang)), "app": ""}
        if do == "if":
            said = self.only(step.get("all"), lang)
            return {"text": (said[:1].upper() + said[1:]) or ("Solo si…" if es else "Only if…"), "app": ""}
        if do == "notify":
            title = "" if re.fullmatch(r"\$\{[\w.\-]+\}|", str(step.get("title") or "").strip()) else self._text(step.get("title"), lang)
            return {"text": (f"Te avisa: «{_short(title)}»" if es else f"Tells you: “{_short(title)}”") if title else ("Te avisa" if es else "Tells you"), "app": ""}
        if do == "faustus":
            tonight = step.get("at") == "tonight"
            lead = ("Se lo deja a Faustus para esta noche: " if tonight else "Se lo encarga a Faustus: ") if es else ("Leaves it to Faustus for tonight: " if tonight else "Asks Faustus: ")
            return {"text": lead + _short(self._text(step.get("text"), lang)), "app": "faustus"}
        if do == "order":
            return {"text": ("Encarga: " if es else "Orders: ") + _short(self._text(step.get("text"), lang)), "app": ""}
        if do == "procedure":
            name = step.get("title") or step.get("procedure") or "…"
            return {"text": f"Ejecuta «{name}»" if es else f"Runs “{name}”", "app": "faustus"}
        if do == "save":
            return {"text": (f"Guarda una copia en {step.get('folder') or '…'}" if es else f"Saves a copy in {step.get('folder') or '…'}"), "app": ""}
        if do == "place":
            title = self.extra.get("projects", {}).get(step.get("project")) or step.get("title") or step.get("project") or "…"
            return {"text": f"Lo pone en el proyecto «{title}»" if es else f"Puts it in the project “{title}”", "app": ""}
        if do == "tray":
            return {"text": "Lo deja en la bandeja" if es else "Leaves it in the tray", "app": ""}
        if do == "open":
            return {"text": "Lo abre" if es else "Opens it", "app": ""}
        if do == "tool":
            return {"text": self._tool(str(step.get("app") or ""), str(step.get("tool") or ""), lang), "app": str(step.get("app") or "")}
        if do == "hub":
            tool, args = str(step.get("tool") or ""), step.get("args") if isinstance(step.get("args"), dict) else {}
            if tool == "hub_mode_set":
                mode = str(args.get("mode") or "")
                name = both(self.extra.get("modes", {}).get(mode) or mode)[lang]
                return {"text": ("Sale del modo" if es else "Leaves the mode") if mode == "todo" else f"Entra en el modo {name}" if es else f"Enters the {name} mode", "app": ""}
            if tool == "hub_notify" and args.get("title"):
                title = _short(self._text(args["title"], lang))
                return {"text": f"Te avisa: «{title}»" if es else f"Tells you: “{title}”", "app": ""}
            if tool in HUB_TOOLS:
                return {"text": HUB_TOOLS[tool][0 if es else 1], "app": ""}
            words = tool.removeprefix("hub_").replace("_", " ")
            return {"text": words[:1].upper() + words[1:], "app": ""}
        if do == "event":
            kind = str(step.get("type") or "")
            if kind == "digest.item":
                return {"text": "Lo apunta para el resumen del día" if es else "Notes it for the digest of the day", "app": ""}
            return {"text": f"Avisa a las demás apps: {kind}" if es else f"Tells the other apps: {kind}", "app": ""}
        if do in ("start_app", "stop_app", "restart_app"):
            app = str(step.get("app") or "")
            name = ("esa app" if es else "that app") if "${" in app else self.app(app)
            verb = {"start_app": ("Abre", "Opens"), "stop_app": ("Cierra", "Closes"), "restart_app": ("Reinicia", "Restarts")}[do][0 if es else 1]
            return {"text": f"{verb} {name}", "app": "" if "${" in app else app}
        if do in ("profile_start", "profile_stop"):
            verb = ("Abre el grupo" if do == "profile_start" else "Cierra el grupo") if es else ("Opens the group" if do == "profile_start" else "Closes the group")
            return {"text": f"{verb} «{step.get('name') or ''}»" if es else f"{verb} “{step.get('name') or ''}”", "app": ""}
        if do == "brain":
            return {"text": "Lo apunta en la memoria de Faustus" if es else "Notes it in Faustus's memory", "app": "faustus"}
        return {"text": "Elige qué hacer" if es else "Choose what to do", "app": ""}

    def sentence(self, doc: dict[str, Any], lang: str) -> str:
        """The whole shortcut in one line."""
        es = lang == "es"
        head = self.when(doc, lang)
        only = self.only(doc["only"], lang)
        if only:
            head += ", " + only
        things = self.things(doc, lang)
        steps = [lower(self.step(s, lang)["text"]) + (f" ({self.app(self.step(s, lang)['app'])})" if s.get("do") in ("make", "tool") and self.step(s, lang)["app"] else "")
                 for s in doc["steps"]]
        body = ", ".join(steps[:-1]) + (" y " if es else " and ") + steps[-1] if len(steps) > 1 else "".join(steps)
        tail = ("; te lo propone antes" if es else "; it asks you first") if doc["result"] == "propose" else ""
        return head + ((", " + things) if things else "") + (": " + body if body else "") + tail + "."

    def parts(self, doc: dict[str, Any]) -> dict[str, Any]:
        """Every part on its own, in both languages, for a page that lays them out."""
        langs = ("es", "en")
        return {"when": {x: self.when(doc, x) for x in langs}, "only": {x: self.only(doc["only"], x) for x in langs}, "with": {x: self.things(doc, x) for x in langs},
                "steps": [{"id": s["id"], "app": self.step(s, "es")["app"], **{x: self.step(s, x)["text"] for x in langs}} for s in doc["steps"]],
                "whole": {x: self.sentence(doc, x) for x in langs}}


def _many(label: str) -> bool:
    """An English name that is already plural («minutes»)."""
    return bool(re.search(r"[^siu]s$", label.split("(")[0].strip().lower()))


def _an(label: str) -> str:
    return "" + label if _many(label) else ("an " if label[:1].lower() in "aeiou" else "a ") + label


def _short(text: str, limit: int = 90) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def when_text(ts: float, lang: str = "es") -> str:
    moment = datetime.fromtimestamp(ts)
    return f"{moment:%d/%m %H:%M}" if lang == "es" else f"{moment:%d %b %H:%M}"


__all__ = ["TRIGGERS", "STEP_KINDS", "OWN_STEPS", "OPS", "PLACES", "FIELDS", "EVENTS", "QUIET_EVENTS", "Words", "both", "clock", "data_word", "first_unmet", "from_job", "from_rule",
           "holds", "month_day", "month_due", "month_times", "new_id", "problems", "tidy", "to_action", "to_job", "to_rule", "to_step"]
