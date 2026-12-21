"""What interrupts, what waits for the summary and what is only archived: the decision, read from the notice itself.

Pure functions, no hub and no database. :func:`read` takes a notice as :meth:`NotifyFacet.send` receives it and finds
what it is about (``topic``), which thing it speaks of (``thing``: five changes of one parcel are one thing), its type
(``kind``: what the person can silence), when it stops being useful (``expires``) and what can be done about it
(``action``). :func:`decide` runs the ordered rules over that; the first one that matches says the lane:

* ``now``     - it interrupts (the channels of its priority);
* ``summary`` - it waits for the next summary;
* ``silent``  - it is archived and searchable, nowhere else.

A rule is data the person can read and edit: ``{id, name, when, then, enabled}`` with ``when`` made of

=====================  ===========================================================================================
``topic``              any of :data:`TOPICS` (restock, parcel_today, deadline, outage...)
``app`` / ``kind``     any of these apps / of these types
``words``              any of these words in the title or the text
``priority``           any of urgent, high, normal, low
``expires_within_h``   it expires within this many hours (and has not expired)
``action``             there is something to do about it (true) or not (false)
``in_use``             what failed is being used right now
``repeats``            the same thing already said the same this many times in two weeks
=====================  ===========================================================================================

An app can state what these functions otherwise infer: ``expires`` (epoch or ISO date), ``action`` (a short verb),
``thing`` and ``topic`` travel in ``POST /api/notify``.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit

LANES = ("now", "summary", "silent")
REPEATS_WINDOW_S = 14 * 86400
TOLD_WINDOW_S = 24 * 3600

#: Words of a dedupe key that say in which state the thing is, not which thing it is.
STATES = frozenset("""eta new moving delivered out pickup stale first_scan problem failed_attempt exception soon overdue due
failed done closed opened review reminder returned customs""".split())

#: topic -> (name es, name en, section of the summary, verb es, verb en)
TOPICS: dict[str, tuple[str, str, str, str, str]] = {
    "reminder": ("un recordatorio", "a reminder", "waiting", "Ver", "See"),
    "restock": ("una reposición o preventa", "a restock or presale", "buys", "Comprar", "Buy"),
    "parcel_today": ("una entrega o recogida de hoy", "a delivery or pick-up today", "parcels", "Ver el envío", "See the parcel"),
    "flight": ("un registro de vuelo o embarque", "a flight check-in or boarding", "waiting", "Registrarse", "Check in"),
    "deadline": ("un plazo", "a deadline", "waiting", "Atender", "Handle"),
    "payment_failed": ("un pago fallido", "a failed payment", "waiting", "Revisar el pago", "Check the payment"),
    "decision": ("una decisión tuya", "a decision of yours", "waiting", "Decidir", "Decide"),
    "review": ("algo que revisar", "something to review", "waiting", "Revisar", "Review"),
    "store": ("una compra por guardar", "a purchase to put away", "waiting", "Guardar", "Put away"),
    "outage": ("una caída", "an outage", "system", "Ver la app", "See the app"),
    "parcel": ("un envío", "a parcel", "parcels", "", ""),
    "offer": ("una oferta o un anuncio", "an offer or a listing", "buys", "Ver la oferta", "See the offer"),
    "money": ("un movimiento de dinero", "a money movement", "money", "", ""),
    "job_failed": ("un trabajo fallido", "a failed job", "work", "Ver el fallo", "See the failure"),
    "finished": ("un trabajo terminado", "a finished job", "work", "", ""),
    "mention": ("una mención", "a mention", "work", "Responder", "Reply"),
    "news": ("una novedad", "news", "news", "", ""),
    "upkeep": ("el mantenimiento del Hub", "the Hub's upkeep", "system", "", ""),
    "machine": ("ruido de la máquina", "machine noise", "system", "", ""),
    "other": ("otra cosa", "something else", "other", "", ""),
}
#: Sections of a summary, in the order they are shown.
SECTIONS: dict[str, tuple[str, str]] = {
    "due": ("Caduca", "Expires"), "waiting": ("Te espera", "Waiting for you"), "parcels": ("Envíos", "Parcels"),
    "buys": ("Compras", "Shopping"), "money": ("Dinero", "Money"), "work": ("Trabajos", "Work"),
    "news": ("Novedades", "News"), "other": ("Lo demás", "Everything else"), "system": ("Sistema", "System"),
}
_GROUP_TOPIC = {
    "reminder": "reminder", "recordatorio": "reminder", "restock": "restock", "preorder_open": "restock",
    "back_in_stock": "restock", "deadline": "deadline", "maintenance": "deadline", "checkin": "flight",
    "check-in": "flight", "flight": "flight", "payment": "payment_failed", "purchase": "store", "incident": "outage",
    "outage": "outage", "disk": "outage", "parcel": "parcel", "mail_deal": "offer", "new_listing": "offer",
    "candidate_found": "offer", "price_drop": "offer", "ledger": "money", "subscription": "money", "price": "money",
    "render": "finished", "export": "finished", "agora-mentions": "mention", "info_change": "news",
    "darwin-watches": "news", "news": "news", "sold_out": "offer", "gone": "offer", "operations": "upkeep", "fleet": "machine", "agora-foreman": "machine",
    "rate-summary": "machine", "test": "machine",
}
_TODAY_STATES = frozenset({"out", "pickup", "failed_attempt"})
_FLIGHT = re.compile(r"\b(check-?in|facturacion|embarque|boarding|registro)\b.*\b(abiert\w*|open|vuelo|flight|puerta|gate)\b"
                     r"|\b(vuelo|flight)\b.*\b(check-?in|registro|embarque|boarding|puerta|gate)\b")

#: Known types with a name of their own; the others take the title's own heading.
KIND_NAMES: dict[str, tuple[str, str]] = {
    "phileas/parcel/eta": ("Retrasos de envíos", "Parcel delays"),
    "phileas/parcel/new": ("Envíos nuevos", "New parcels"),
    "phileas/parcel/moving": ("Envíos en camino", "Parcels on their way"),
    "phileas/parcel/delivered": ("Envíos entregados", "Delivered parcels"),
    "phileas/parcel/out": ("Entregas de hoy", "Deliveries today"),
    "phileas/parcel/pickup": ("Envíos por recoger", "Parcels to pick up"),
    "phileas/parcel/stale": ("Envíos sin noticias", "Parcels without news"),
    "hub/purchase/delivered": ("Compras por guardar", "Purchases to put away"),
    "hub/incident": ("Caídas de apps", "App outages"),
    "hub/operations": ("Mantenimiento del Hub", "Hub upkeep"),
    "hub/fleet": ("Vigilancia de automatismos", "Automation watch"),
    "hub/agora-foreman": ("Latidos del Ágora", "Agora heartbeats"),
    "tantalus/new_listing": ("Anuncios nuevos", "New listings"),
    "tantalus/candidate_found": ("Páginas candidatas", "Candidate pages"),
    "tantalus/mail_deal": ("Ofertas del correo", "Deals from the mail"),
    "tantalus/restock": ("Reposiciones", "Restocks"),
    "tantalus/preorder_open": ("Preventas", "Presales"),
    "kafka/deadline/soon": ("Plazos cercanos", "Coming deadlines"),
    "kafka/deadline/overdue": ("Plazos vencidos", "Overdue deadlines"),
    "ledger/ledger": ("Movimientos apuntados", "Recorded payments"),
    "darwin/darwin-watches": ("Vigilancias de Darwin", "Darwin watches"),
}


def fold(text: Any) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).lower().split())


# -- reading a notice ----------------------------------------------------------------------------------------------

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_TRACKING = re.compile(r"^(utm_\w+|ref|ref_|tag|clickref|gclid|fbclid|source|campaign)$", re.I)
_HEX = re.compile(r"^[0-9a-f]{12,64}$")
_WORD = re.compile(r"^[a-z][a-z_-]*$")


def _tokens(key: str) -> list[str]:
    return [t for t in re.split(r"[|:]", str(key or "")) if t]


def state_of(key: str) -> str:
    """The state named in the dedupe key (``phileas:s_1|eta|2026-12-16`` -> ``eta``), the last one when there are two."""
    known = [t.lower() for t in _tokens(key) if t.lower() in STATES]
    return known[-1] if known else ""


def group_of(group: str) -> str:
    """The group without a trailing number: ``agora-foreman-4631`` is one type, not one per thread."""
    return re.sub(r"[-_:]?\d+$", "", str(group or "").strip().lower())


def kind_of(app: str, group: str, key: str = "") -> str:
    parts = [str(app or "hub").lower(), group_of(group) or "aviso"]
    state = state_of(key)
    if state and state != parts[1]:
        parts.append(state)
    return "/".join(parts)


def kind_name(kind: str, title: str = "") -> dict[str, str]:
    known = KIND_NAMES.get(kind)
    if known:
        return {"es": known[0], "en": known[1]}
    head = str(title or "").split(":", 1)[0].strip() if ":" in str(title or "") else ""
    text = head if 0 < len(head) <= 40 else " · ".join(p.replace("_", " ").replace("-", " ") for p in kind.split("/"))
    return {"es": text, "en": text}


def _address(url: str) -> str:
    """The address without what only says where the visit came from: an affiliate link keeps the shop it goes to."""
    u = urlsplit(url)
    query = urlencode([(k, v) for k, v in parse_qsl(u.query) if not _TRACKING.match(k)])
    return f"{u.netloc}{u.path}".rstrip("/") + (f"?{query}" if query else "") + (f"#{u.fragment}" if u.fragment else "")


def thing_of(app: str, group: str, key: str, title: str, url: str = "") -> str:
    """Which thing the notice is about, so that its later states replace the earlier ones."""
    app = str(app or "hub").lower()
    if group_of(group) == "incident":
        return f"{app}/incident/{fold(str(title).split(':', 1)[-1])}"
    key = re.sub(r"-\d{6,}$", "", str(key or "").strip())
    if not key or _HEX.match(key):
        if group_of(group) == "candidate_found":     # one search that keeps finding pages, not one thing per page
            return f"{app}/{' '.join(re.sub(r'[0-9]+', ' ', fold(title)).split())}"
        return f"{app}/{_address(url) if url else fold(title)}"
    kept: list[str] = []
    before = ""
    for token in _tokens(key):
        low = token.lower()
        volatile = low in STATES or _DATE.match(token) or (
            token.isdigit() and not (kept and before == kept[-1] and _WORD.match(before)))
        if not volatile:
            kept.append(token)
        before = token
    if not kept or kept == [app]:
        return f"{app}/{fold(title)}"
    if kept[0].lower() == app and len(kept) > 1:
        kept = kept[1:]
    return f"{app}/{':'.join(kept)}"


def topic_of(app: str, group: str, key: str, title: str, body: str = "") -> str:
    group, state = group_of(group), state_of(key)
    text = fold(f"{title} {body[:200]}")
    if group == "parcel":
        return "parcel_today" if state in _TODAY_STATES else "parcel"
    if group in ("job", "generation") or (state == "failed" and group not in _GROUP_TOPIC):
        return "job_failed" if state == "failed" or "fall" in text or "fail" in text else "finished"
    if state == "review":
        return "review"
    if str(key).startswith("agora-escalation"):
        return "decision"
    if str(key).startswith("agora-mention"):
        return "mention"
    if _FLIGHT.search(text):
        return "flight"
    return _GROUP_TOPIC.get(group, "other")


_MONTHS = {m: i for i, names in enumerate((
    "ene jan enero january", "feb febrero february", "mar marzo march", "abr apr abril april", "may mayo",
    "jun junio june", "jul julio july", "ago aug agosto august", "sep sept septiembre september", "oct octubre october",
    "nov noviembre november", "dic dec diciembre december"), 1) for m in names.split()}
_UNTIL = re.compile(
    r"\b(?:hasta|until|caduca|expira|vence|termina|ends|expires|cierra|closes)(?: el| on| at| a las)?(?: (?:lunes|martes|"
    r"miercoles|jueves|viernes|sabado|domingo),?)?\s+(?:(hoy|today|manana|tomorrow)|(\d{4}-\d{2}-\d{2})|"
    r"(\d{1,2})(?: de|/)?\s?([a-z]{3,10}|\d{1,2})\b(?: (?:de )?(\d{4}))?)?(?:[ ,]*(?:a las |at )?(\d{1,2}:\d{2}))?")


def _day_end(day: datetime, clock: str = "") -> datetime:
    if clock:
        hour, minute = clock.split(":")
        if int(hour) < 24 and int(minute) < 60:
            return day.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    return day.replace(hour=23, minute=59, second=0, microsecond=0)


def _until(text: str, now: datetime) -> Optional[datetime]:
    for m in _UNTIL.finditer(fold(text)):
        rel, iso, day, month, year, clock = m.groups()
        try:
            if rel:
                return _day_end(now + timedelta(days=0 if rel in ("hoy", "today") else 1), clock or "")
            if iso:
                return _day_end(datetime.fromisoformat(iso), clock or "")
            if day and month:
                num = int(month) if month.isdigit() else _MONTHS.get(month)
                if not num:
                    continue
                when = _day_end(datetime(int(year) if year else now.year, num, int(day)), clock or "")
                if not year and when < now - timedelta(days=180):
                    when = when.replace(year=when.year + 1)
                return when
            if clock:
                return _day_end(now, clock)
        except ValueError:
            continue
    return None


def parse_expires(value: Any) -> Optional[float]:
    """What an app sends as ``expires``: epoch seconds or an ISO date (a date alone lasts to the end of that day)."""
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        pass
    try:
        text = str(value).strip()
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return (_day_end(when) if len(text) == 10 else when).timestamp()
    except ValueError:
        return None


def expires_of(note: dict[str, Any], topic: str, now: datetime) -> Optional[float]:
    explicit = parse_expires(note.get("expires"))
    if explicit is not None:
        return explicit
    key, title = str(note.get("dedupe_key") or ""), fold(note.get("title"))
    if topic in ("deadline", "parcel_today"):
        dates = [t for t in _tokens(key) if _DATE.match(t)]
        if state_of(key) == "overdue":
            return None                              # it is already late: nothing about it expires today
        if dates:
            return _day_end(datetime.fromisoformat(dates[-1][:10])).timestamp()
        if topic == "parcel_today" or title.startswith(("hoy:", "today:")):
            return _day_end(now).timestamp()
        if title.startswith(("manana:", "tomorrow:")):
            return _day_end(now + timedelta(days=1)).timestamp()
        if topic == "deadline" and _DATE.match(str(note.get("body") or "")):
            return _day_end(datetime.fromisoformat(str(note["body"])[:10])).timestamp()
    when = _until(f"{note.get('title') or ''}. {note.get('body') or ''}", now)
    return when.timestamp() if when else None


def read(note: dict[str, Any], now: Optional[datetime] = None) -> dict[str, Any]:
    """What the notice says about itself: ``{topic, kind, thing, expires, action: {es, en} | None, section}``."""
    now = now or datetime.now()
    app, group = str(note.get("app") or "hub"), str(note.get("group") or "")
    key, title, body = str(note.get("dedupe_key") or ""), str(note.get("title") or ""), str(note.get("body") or "")
    topic = str(note.get("topic") or "").strip().lower()
    if topic not in TOPICS:
        topic = topic_of(app, group, key, title, body)
    _, _, section, verb_es, verb_en = TOPICS[topic]
    action = note.get("action")
    if isinstance(action, dict):
        action = {"es": str(action.get("es") or action.get("en") or "")[:40], "en": str(action.get("en") or action.get("es") or "")[:40]}
    elif isinstance(action, str) and action.strip():
        action = {"es": action.strip()[:40], "en": action.strip()[:40]}
    else:
        action = {"es": verb_es, "en": verb_en} if verb_es else None
    kind = kind_of(app, group, key)
    return {"topic": topic, "kind": kind, "kind_name": kind_name(kind, title),
            "thing": str(note.get("thing") or "").strip()[:200] or thing_of(app, group, key, title, str(note.get("url") or "")),
            "expires": expires_of(note, topic, now), "action": action, "section": section}


# -- rules --------------------------------------------------------------------------------------------------------

def _t(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def default_rules() -> list[dict[str, Any]]:
    """The rules the Hub brings, in order. ``fixed``: what the person does with them never demotes it by itself."""
    return [
        {"id": "urgent", "name": _t("Lo urgente", "Urgent"), "when": {"priority": ["urgent"]}, "then": "now", "fixed": True},
        {"id": "reminder", "name": _t("Recordatorios", "Reminders"), "when": {"topic": ["reminder"]}, "then": "now", "fixed": True},
        {"id": "machine", "name": _t("Ruido de la máquina", "Machine noise"), "when": {"topic": ["machine"]}, "then": "silent"},
        {"id": "restock", "name": _t("Reposiciones", "Restocks"), "when": {"topic": ["restock"]}, "then": "now"},
        {"id": "parcel-today", "name": _t("Entregas y recogidas de hoy", "Deliveries and pick-ups today"),
         "when": {"topic": ["parcel_today"]}, "then": "now"},
        {"id": "flight", "name": _t("Registro de vuelo", "Flight check-in"), "when": {"topic": ["flight"]}, "then": "now", "fixed": True},
        {"id": "deadline", "name": _t("Plazos de hoy y de mañana", "Deadlines today and tomorrow"),
         "when": {"topic": ["deadline"], "expires_within_h": 40}, "then": "now", "fixed": True},
        {"id": "outage", "name": _t("Se cae algo que estás usando", "Something you are using goes down"),
         "when": {"topic": ["outage"], "in_use": True}, "then": "now"},
        {"id": "expiring", "name": _t("Caduca en pocas horas", "Expires in a few hours"),
         "when": {"expires_within_h": 12, "action": True}, "then": "now"},
        {"id": "repeats", "name": _t("Se repite sin novedad", "Repeats with nothing new"), "when": {"repeats": 3}, "then": "silent"},
    ]


_LISTS = ("topic", "app", "kind", "words", "priority")
PRIORITIES = ("urgent", "high", "normal", "low")
_RULE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def clean_rule(raw: Any) -> tuple[Optional[dict[str, Any]], list[str]]:
    """A rule as the page or an agent sends it, validated: ``(rule, errors)``."""
    if not isinstance(raw, dict):
        return None, ["a rule must be an object"]
    errors: list[str] = []
    rid = str(raw.get("id") or "").strip().lower()
    if not _RULE_ID.match(rid):
        errors.append("id: a-z, 0-9, '-' or '_'")
    then = str(raw.get("then") or "")
    if then not in LANES:
        errors.append("then: now, summary or silent")
    when_raw = raw.get("when") if isinstance(raw.get("when"), dict) else {}
    when: dict[str, Any] = {}
    for name in when_raw:
        value = when_raw[name]
        if value in (None, "", []):
            continue
        if name in _LISTS:
            items = [value] if isinstance(value, str) else value
            if not isinstance(items, (list, tuple)) or not all(isinstance(i, str) for i in items):
                errors.append(f"when.{name}: a list of texts")
                continue
            items = list(dict.fromkeys(i.strip() if name == "words" else i.strip().lower() for i in items if i.strip()))[:50]
            allowed = {"topic": TOPICS, "priority": PRIORITIES}.get(name)
            bad = [i for i in items if allowed is not None and i not in allowed]
            if bad:
                errors.append(f"when.{name}: unknown {', '.join(bad)}")
            when[name] = items
        elif name in ("expires_within_h", "repeats"):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 24 * 60:
                errors.append(f"when.{name}: a positive number")
            else:
                when[name] = value
        elif name in ("action", "in_use"):
            if not isinstance(value, bool):
                errors.append(f"when.{name}: true or false")
            else:
                when[name] = value
        else:
            errors.append(f"when.{name}: unknown condition")
    if not when and not errors:
        errors.append("when: at least one condition")
    name = raw.get("name")
    if isinstance(name, dict):
        name = {"es": str(name.get("es") or name.get("en") or rid)[:80], "en": str(name.get("en") or name.get("es") or rid)[:80]}
    else:
        name = {"es": str(name or rid)[:80], "en": str(name or rid)[:80]}
    rule = {"id": rid, "name": name, "when": when, "then": then, "enabled": raw.get("enabled") is not False}
    if raw.get("fixed") is True:
        rule["fixed"] = True
    return (None, errors) if errors else (rule, [])


def matches(rule: dict[str, Any], note: dict[str, Any], facts: dict[str, Any], now_ts: float) -> bool:
    when = rule.get("when") or {}
    if not when or rule.get("enabled") is False:
        return False
    if "topic" in when and facts["topic"] not in when["topic"]:
        return False
    if "app" in when and str(note.get("app") or "hub").lower() not in when["app"]:
        return False
    if "kind" in when and facts["kind"] not in when["kind"]:
        return False
    if "priority" in when and str(note.get("priority") or "normal") not in when["priority"]:
        return False
    if "words" in when:
        text = fold(f"{note.get('title') or ''} {note.get('body') or ''}")
        if not any(re.search(r"(?<!\w)" + re.escape(fold(w)) + r"(?!\w)", text) for w in when["words"] if fold(w)):
            return False
    if "expires_within_h" in when:
        exp = facts.get("expires")
        if exp is None or not now_ts <= exp <= now_ts + when["expires_within_h"] * 3600:
            return False
    if "action" in when and bool(facts.get("action")) != when["action"]:
        return False
    if "in_use" in when and bool(facts.get("in_use")) != when["in_use"]:
        return False
    if "repeats" in when and int(facts.get("repeats") or 0) < when["repeats"]:
        return False
    return True


def decide(note: dict[str, Any], facts: dict[str, Any], rules: list[dict[str, Any]], now_ts: float,
           learned: Optional[dict[str, dict[str, Any]]] = None) -> dict[str, Any]:
    """``{lane, rule, why: {es, en}, learned?}`` for a notice already read (``facts`` also carries ``in_use``,
    ``repeats`` and ``told``: the same thing already interrupted with the same news in the last day)."""
    rule = next((r for r in rules if matches(r, note, facts, now_ts)), None)
    lane = rule["then"] if rule else "summary"
    why = dict(rule["name"]) if rule else _t("No caduca: va al resumen", "Does not expire: goes to the summary")
    out: dict[str, Any] = {"lane": lane, "rule": rule["id"] if rule else "", "why": why}
    if lane == "now" and not (rule or {}).get("fixed"):
        if facts.get("told"):
            out.update(lane="summary", why=_t("Ya te lo dije hoy", "Already told today"))
        elif facts.get("expires") is not None and facts["expires"] < now_ts:
            out.update(lane="summary", why=_t("Ya ha caducado", "It has already expired"))
    habit = (learned or {}).get(facts["kind"])
    if habit and not (rule or {}).get("fixed") and not (rule or {}).get("user"):
        if out["lane"] == "now" and habit["lane"] in ("summary", "silent"):
            out.update(lane="summary", learned=True, why=_t("Sueles apartar este tipo", "You usually set this type aside"))
        elif out["lane"] == "summary" and habit["lane"] == "silent":
            out.update(lane="silent", learned=True, why=_t("Nunca abres este tipo", "You never open this type"))
        elif out["lane"] == "summary" and habit["lane"] == "now" and facts.get("expires") and facts["expires"] > now_ts:
            out.update(lane="now", learned=True, why=_t("Caduca y sueles abrirlo", "It expires and you usually open it"))
    return out


def habit_of(choices: list[str]) -> Optional[str]:
    """What the last choices about one type teach (newest first): ``summary`` (stop interrupting) after three set
    aside in a row, ``silent`` after six, ``now`` when four of the last five were opened. A mixed record teaches nothing."""
    run = 0
    for choice in choices:
        if choice != "dismiss":
            break
        run += 1
    if run >= 6:
        return "silent"
    if run >= 3:
        return "summary"
    last = choices[:5]
    return "now" if len(last) == 5 and sum(c in ("open", "done") for c in last) >= 4 and "dismiss" not in last[:2] else None


def _join(items: list[str], word: str) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {word} " + items[-1]


def sentence(rule: dict[str, Any], kind_names: Optional[dict[str, dict[str, str]]] = None) -> dict[str, str]:
    """The rule as a sentence, in both languages."""
    when, out = rule.get("when") or {}, {}
    for i, lang in enumerate(("es", "en")):
        es = lang == "es"
        word = "o" if es else "or"
        parts: list[str] = []
        if "topic" in when:
            parts.append(("es " if es else "it is ") + _join([TOPICS[t][i] for t in when["topic"]], word))
        if "kind" in when:
            names = [((kind_names or {}).get(k) or kind_name(k))[lang] for k in when["kind"]]
            parts.append(("es del tipo " if es else "its type is ") + _join([f"«{n}»" if es else f"“{n}”" for n in names], word))
        if "app" in when:
            parts.append(("viene de " if es else "it comes from ") + _join(when["app"], word))
        if "words" in when:
            parts.append(("dice " if es else "it says ") + _join([f"«{w}»" if es else f"“{w}”" for w in when["words"]], word))
        if "priority" in when:
            names = {"urgent": ("urgente", "urgent"), "high": ("alta", "high"), "normal": ("normal", "normal"), "low": ("baja", "low")}
            parts.append(("tiene prioridad " if es else "its priority is ") + _join([names[p][i] for p in when["priority"]], word))
        if "expires_within_h" in when:
            parts.append(f"caduca en menos de {when['expires_within_h']:g} h" if es else f"it expires within {when['expires_within_h']:g} h")
        if "action" in when:
            parts.append(("hay algo que hacer" if when["action"] else "no hay nada que hacer") if es
                         else ("there is something to do" if when["action"] else "there is nothing to do"))
        if "in_use" in when:
            parts.append(("lo estás usando" if when["in_use"] else "no lo estás usando") if es
                         else ("you are using it" if when["in_use"] else "you are not using it"))
        if "repeats" in when:
            parts.append(f"ya se ha dicho {when['repeats']:g} veces igual" if es else f"it was already said {when['repeats']:g} times")
        then = {"now": ("interrumpe", "it interrupts"), "summary": ("va al resumen", "it goes to the summary"),
                "silent": ("solo se archiva", "it is only archived")}[rule["then"]][i]
        out[lang] = f"Si {_join(parts, 'y')}, {then}." if es else f"If {_join(parts, 'and')}, {then}."
    return out
