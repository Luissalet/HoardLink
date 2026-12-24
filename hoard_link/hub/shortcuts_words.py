"""A shortcut from a sentence: «cuando grabe una reunión, transcríbela y avísame» → its document, ready to look at.

The language model writes it when it answers: it is given what the installed apps hold, take and give, and its answer is
checked against that. Without it, :class:`Reader` takes the sentence apart: when (a time, something said on the bus, a
kind of thing, a button), with which things, and each thing to do, matched against the steps that are possible from what
is in hand at that point (:meth:`shortcuts_look.Looker.options`). No app is named here: the words come from their
declarations and from :data:`ALSO`, how people call each type of material.

What could not be placed is given back in ``missing``, in the person's own words, instead of being guessed. What no app says that
happens leaves the shortcut without a when, and ``notes`` says so (:mod:`shortcuts_events` has how people say each event).
"""

from __future__ import annotations

import difflib
import json
import re
import time
from typing import Any, Optional

from .. import fam_materials as fm
from ..dates import parse_when
from .live_map_moves import HOUSE
from . import shortcuts_events as said_events
from .shortcuts_model import EVENTS, Words, once_at, tidy

MODEL_WAIT_S = 60.0
#: How people call each type, in both languages.
ALSO: dict[str, str] = {
    "text": "texto escrito nota text note writing", "document": "documento papel pdf archivo fichero document paper file", "deck": "presentacion diapositivas powerpoint slides presentation deck",
    "table": "tabla hoja excel csv datos spreadsheet table", "image": "foto imagen dibujo captura picture photo image", "audio": "audio sonido grabacion podcast escuchar oir leeme leelo leer voz listen read aloud sound recording",
    "video": "video clip animacion pelicula grabacion", "mesh": "pieza figura modelo 3d stl maqueta escultura imprimir model print piece figure", "print": "gcode laminado sliced",
    "page": "pagina articulo enlace web lectura page article link", "link": "enlace direccion url link address", "quote": "cita pasaje subrayado quote highlight", "design": "diseno pantalla silueta design",
    "style": "paleta colores tema palette style", "character": "personaje character", "place": "lugar viaje mapa ruta place trip map", "task": "tarea compromiso pendiente task commitment promise",
    "deadline": "plazo fecha cita recordatorio agenda calendario vencimiento deadline date reminder calendar", "contact": "persona contacto cliente contact person", "expense": "gasto factura recibo pago movimiento ticket expense invoice receipt payment",
    "product": "producto pedido envio compra paquete product order parcel", "item": "objeto cosa casa item object", "recipe": "receta recetario cocina recipe cookbook", "game": "juego partida game", "card": "tarjetas repasar estudiar examen asignatura cards study exam",
}
_ONE_DAY = re.compile(r"\b(hoy|manana|pasado manana|esta (?:tarde|noche)|(?:el|este|proximo) (?:lunes|martes|miercoles|jueves|viernes|sabado|domingo)|dia \d+|\d+ de [a-z]+|\d+/\d+|today|tomorrow|tonight"
                      r"|(?:on|this|next) (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|\d+(?:st|nd|rd|th))\b")
_WRITES = re.compile(r"\b(resum|traduc|correg|corrig|reescrib|guion)")
_EVERY = re.compile(r"\b(cada|every|each|todos los|todas las|daily|diario|(?:por|de|una) (?:la|las) mananas?|una vez)\b|\b(?:de|por|en) la manana\b(?!.*\b(?:el|este) )")
#: What people say of the events of the bus: ``(words, event)``. The first that fits wins.
_EVENT_WORDS = (
    (r"vuelva a haber|vuelve a haber|reposici|restock|de nuevo en stock|haya stock|back in stock", "tantalus.event.restock"),
    (r"baj\w+ de precio|baj\w+ el precio|price drop|gets? cheaper", "tantalus.event.price_drop"),
    (r"se agot|sells? out|sold out", "tantalus.event.sold_out"),
    (r"entreg\w+ (un |el )?(paquete|envio|pedido)|lleg\w* (un |el )?(paquete|envio|pedido)|parcel (is delivered|arrives)|delivered", "phileas.shipment.delivered"),
    (r"(llegue|llega|entre|reciba|recibo) (un |el )?(correo|mail|email)|(a |new )?(mail|email) arrives|get an? (e-?mail)", "mail.received"),
    (r"fall\w+ un pago|payment fails", "ledger.payment.failed"),
    (r"(cambi|sub)\w+ (el precio de )?una suscripcion|subscription (price )?changes", "ledger.subscription.price"),
    (r"suscripcion nueva|nueva suscripcion|new subscription", "ledger.subscription.new"),
    (r"toque (un )?mantenimiento|maintenance is due", "homehoard.maintenance.due"),
    (r"(una |alguna )?app (se )?(caiga|tenga problemas|falle)|an app (fails|goes down|has problems)", "cassandra.incident.opened"),
    (r"acab\w+ (el )?turno de noche|night (turn|shift) ends", "night.ready"),
    (r"fall\w+ una copia|backup fails", "hub.backup.failed"),
    (r"cambi\w+ de modo|change the mode|mode changes", "hub.mode.changed"),
)
#: An event said better as something that happens to a thing, when an app keeps such things: then there is something in hand.
_AS_THING = {"phileas.shipment.delivered": ("shipment", {"field": "thing.summary", "op": "contains", "value": "entregado, delivered"})}
_PATH = re.compile(r"(?:[A-Za-z]:\\|~/|/)[^\s,;«»\"]+(?: [A-ZÁÉÍÓÚÑ][^\s,;«»\"]*)*")
_HOURS = {w: n for n, pair in enumerate((("una", "one"), ("dos", "two"), ("tres", "three"), ("cuatro", "four"), ("cinco", "five"), ("seis", "six"), ("siete", "seven"), ("ocho", "eight"), ("nueve", "nine"),
                                         ("diez", "ten"), ("once", "eleven"), ("doce", "twelve")), 1) for w in pair}
_SPELLED = re.compile(rf"\b(a las?|sobre las?|at) (half past |quarter past |quarter to )?({'|'.join(_HOURS)}|\d{{1,2}})\b(?![:.]\d)( y media| y cuarto| menos cuarto| en punto| thirty)?", re.I)
#: A day of the month: «el día 5 de cada mes», «a primeros de mes», «the last day of the month».
_MONTH = (r"(?:(?:el |on )?(?:dia (?:\d{1,2}|uno|primero) de cada mes|(?:primer|ultimo) dia (?:de |del )(?:cada )?mes|(?:the )?(?:\d{1,2}(?:st|nd|rd|th)|first|last)(?: day)? of (?:every|each|the) month)|"
          r"a (?:primeros|principios|final|finales) de (?:cada )?mes|cada mes|todos los meses|una vez al mes|mensualmente|every month|once a month|monthly)")
_EXTENSION = re.compile(r"\b(pdf|docx|word|epub|pptx|powerpoint|mp3|wav|m4a|mp4|stl|3mf|glb|obj|csv|xlsx|excel|markdown|png|jpe?g|ics|srt)\b")
_NAMED_FORMAT = {"word": "docx", "powerpoint": "pptx", "excel": "xlsx", "markdown": "md"}
_DAYS = {"lunes": "mon", "martes": "tue", "miercoles": "wed", "jueves": "thu", "viernes": "fri", "sabado": "sat", "domingo": "sun",
         "monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu", "friday": "fri", "saturday": "sat", "sunday": "sun"}
_TRIGGER = r"cuando|cada vez que|siempre que|si|al|en cuanto|when|whenever|every time|if|as soon as"
#: The ones that can come after what to do. «si» and «al» there are nearly always something else.
_SAID_AFTER = r"cuando|cada vez que|siempre que|en cuanto|when|whenever|every time|as soon as"
#: How an order starts, for a sentence with no comma: «si cambia un capítulo apunta el plazo».
_DO = (r"(?:apunt|convi[er]|cre|resum|transcrib|traduc|prepar|avis|orden|imprim|public|archiv|anot|genera|busc|revis|orden|corrig)[a-z]*(?:me|lo|la|los|las|melo|mela)?|"
       r"(?:haz|pon|deja|manda|envia|pasa|saca|lee|guarda|anade|mete|abre|dime|dimelo|lleva|junta|llama|sube|entra|cambia)(?:me|lo|la|los|las|melo|mela)?|"
       r"make|turn|read|tell|save|send|add|put|create|write|summari[sz]e|transcribe|translate|open|print|note")
_HOUR = r"(?:a las?|at|sobre las?)\s+\d{1,2}(?:[:.h]\d{2})?\s*(?:am\b|pm\b|horas\b|h\b|de la manana|de la tarde|de la noche|del mediodia)?"
_DAY = r"(?:lunes|martes|miercoles|jueves|viernes|sabados?|domingos?|(?:mon|tues|wednes|thurs|fri|satur|sun)days?)"
_CLOCK = (rf"\b(?:{_MONTH}\b|(?:cada|every)\s+\d{{1,3}}\s*(?:minutos?|min|horas?|h|dias?|minutes?|hours?|days?)\b|de lunes a viernes|monday to friday|entre semana|(?:los |at |on )?(?:fines? de semana|weekends?|weekdays)|"
          rf"(?:cada|todos los|todas las|los|every|each|on)\s+{_DAY}(?:(?:\s*,\s*|\s+y\s+|\s+and\s+){_DAY})*|(?:cada|todos los|todas las|every|each)\s+(?:dia|dias|noche|noches|manana|mananas|tarde|tardes|semana|semanas|hora|day|night|morning|evening|week|hour)\b|"
          rf"\bdaily\b|a primera hora|(?:a|al) mediodia|a medianoche|first thing(?: in the morning)?|at noon|at midnight|por las? (?:manana|tarde|noche)s?\b|una vez a la semana|once a week|{_HOUR})")
_HAPPENS = re.compile(r"(?:termin|acab|empiec|empiez|empez|pas[ae]|ocurr|haya|hay|sal[eg]|este|esta|finish|end|start|happen)")
_ASKS = r"(?:dime|cuentame|explicame|tell me|explain)\s+(?:de que|que|cuant[oa]s?|como|si|cual(?:es)?|quien(?:es)?|what|how|which|who|whether)\b"
_ASK_FIRST = re.compile(r"\b(pregunt\w*(me)?( antes| primero)?|propon\w*|pide(me)? permiso|(sin hacerlo|antes de hacerlo)|ask me( first| before)?|propose( it)?|let me decide|dejame decidir|que yo decida)\b")
_STOP = set("""semana semanas mes meses hoy ayer dia dias week month today yesterday archive archives a al algo alguna alguno alguien and antes aquello aqui as at cada como con cosas cuando cuanto da dame de del desde el ella ello en entonces es esa ese eso esta este esto every for from ha haga hagas
 haz hazme hazlo hacer he i if in into is it item la las le lo los luego make me mi mis my new nueva nuevo nuevas nuevos o of on or para pasa pasala pasalo pero por que quiero se si sin sobre su sus tenga tengo that the them then this to todo
 todos todas tu un una unas uno unos us vez veces want when whenever which with y ya yo haya hayan guarde guardo guardado guardada entre entra llegue llega aparezca termine acabe terminar acabar save saved arrives added gets una""".split())


def fold(text: Any) -> str:
    return fm._fold(text)


def words_of(text: Any) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", fold(text)) if len(w) > 1 and w not in _STOP]


def stem(word: str) -> str:
    """Enough of a word to match its plural, its gender and most of its forms."""
    if len(word) <= 4:
        return word.rstrip("s") if len(word) > 3 else word
    word = re.sub(r"(ciones|cion|tions?)$", "c", word)
    return re.sub(r"(mente|andola|andolo|iendola|iendolo|ando|iendo|arlas?|arlos?|erlas?|erlos?|irlas?|irlos?|elas?|elos?|alas?|alos?|elo|ela|ar|er|ir|ing|ed|es|as|os|a|e|o|s)$", "", word) or word


def overlap(asked: list[str], offered: str) -> float:
    """How many of the words asked are in the offer, the longer ones worth more."""
    have = {stem(w) for w in words_of(offered)}
    return sum((1.0 if stem(w) in have else 0.8) * (1.0 + min(0.5, len(w) / 20)) for w in dict.fromkeys(asked) if stem(w) in have or any(len(stem(w)) > 4 and h.startswith(stem(w)[:6]) for h in have))


class Reader:
    def __init__(self, facet: Any):
        self.facet, self.look = facet, facet.look
        self._folders: list[str] = []

    # -- the way in -----------------------------------------------------------------------------------------------------------
    def write(self, text: str, lang: str = "es", *, model: bool = True) -> dict[str, Any]:
        """``{ok, doc, how: "model" | "words", missing}``."""
        text = " ".join(str(text or "").split())[:1500]
        if len(text) < 4:
            return {"ok": False, "status": 400, "error": "Escribe qué quieres que haga / write what it should do"}
        got = self._by_model(text, lang) if model else None
        if got is None:
            got = {**self.read(text, lang), "how": "words"}
        doc = tidy(got["doc"])
        doc["on"] = False
        doc["asked"] = text
        return {"ok": True, "doc": doc, "how": got["how"], "missing": got["missing"], "notes": got.get("notes") or []}

    # -- without a model ----------------------------------------------------------------------------------------------------------
    def read(self, text: str, lang: str = "es") -> dict[str, Any]:
        text = _SPELLED.sub(self._digits, text)
        folders = _PATH.findall(text)
        for n, path in enumerate(folders):                               # a path has the dots and bars a sentence is cut by
            text = text.replace(path, f"ruta{n}x", 1)
        self._folders = folders
        missing: list[str] = []
        self._notes: list[dict[str, str]] = []
        here = {a.id for a in self.facet.hub.apps}
        for app in (a for floor in HOUSE for _w, _n, apps in floor for a in apps if a not in here):       # an app of the family this Hub does not have
            said = re.search(rf"\s(?:en|de|desde|a|con|in|from|to|with)\s+({app})\b", text, re.I)
            if said:
                missing.append(said[1])
                text = (text[:said.start()] + text[said.end():]).strip()
        plain, self._text = fold(text), text
        doc: dict[str, Any] = {"when": {}, "only": [], "steps": [], "result": "do", "asked": text}
        quoted = re.findall(r"[«\"“']([^»\"”']{2,80})[»\"”']", text)
        if _ASK_FIRST.search(plain):
            doc["result"] = "propose"
        self._day: Optional[dict[str, Any]] = None
        head, rest = self._split(" ".join(_ASK_FIRST.sub(" ", plain).split()))
        self._when(head, rest, doc, quoted)
        clauses = [c for c in re.split(r"\s*(?:[,;.:]|\by (?:luego|despues|tambien|ademas)\b|\band (?:then|also)\b|\b(?:luego|despues|then)\b|\by\b|\band\b)\s*", rest) if c.strip()]
        ordered = re.search(r"(?:^|[,;.:]|\by\b|\band\b)\s*(encarg\w*|order)\b\s*(.+)$", rest) if self.facet.hub.facet("orders") is not None else None
        if ordered:                                                      # «encárgame su retrato, un modelo 3D y una figura»: the pieces go together
            told = re.search(r"[,;.]?\s*(?:\by\b|\band\b|,)\s*(?:que )?(?:me )?(avis\w*|tell me|let me know)[^,]*$", ordered[2])
            words = ordered[2][:told.start()] if told else ordered[2]
            clauses = [c for c in clauses if rest.find(c) < ordered.start(1)] + ([told[1]] if told else [])
        for clause in clauses:
            raw = clause
            clause = " ".join(re.sub(r"\b(pero|but|por favor|please|que)\b", " ", clause).split())
            if not clause or _ASK_FIRST.fullmatch(clause) or not words_of(_ASK_FIRST.sub(" ", clause)):
                continue
            if self._about_things(clause, doc):
                continue
            step = self._step(clause, raw, text, doc)
            if step == "said":
                continue
            if step is None:
                missing.append(self._own_words(raw, text, False))
                continue
            told = step.pop("told", False)
            step["id"] = f"s{len(doc['steps']) + 1}"
            doc["steps"].append(step)
            if told and not re.search(r"\b(avis\w*|bandeja|tray|notif\w*)\b", rest):
                doc["steps"].append({"do": "notify", "title": "${result.title}", "body": "${result.text}", "id": f"s{len(doc['steps']) + 1}"})
        if ordered and words.strip():
            doc["steps"].append({"do": "order", "text": self._own_words(words.strip(" ,.;"), text, False), "id": f"s{len(doc['steps']) + 1}"})
        self._order(doc)
        doc["name"] = self._name(doc, lang)
        return {"doc": doc, "missing": missing, "notes": self._notes}

    def _split(self, plain: str) -> tuple[str, str]:
        """The part that says when, and the part that says what to do."""
        each = re.search(r"^(.*?)\b(cada|every|each) (?!vez|time|mes\b|month|dia|noche|manana|tarde|semana|hora|lunes|martes|miercoles|jueves|viernes|sabado|domingo|day|night|week|hour|\d)(\w+(?: \w+)?) (que|i|we) (\w+)(.*)$", plain)
        if each:                                                         # «transcribe cada vídeo que grabe»
            return f"cuando {each[5]} {each[3]}", f"{each[1].strip()} {each[6].strip(' ,;')}".strip()
        lead = re.search(rf"(?:^|[,;.] *|\b(?:y|and|pero|but) )(?:quiero que |i want (?:you )?to |que )?({_TRIGGER})\b", plain)
        behind = re.search(rf"^(.*?\w.*?)\b({_SAID_AFTER})\b", plain) or re.search(r"^((?:me )?(?:avisame|let me know|tell me|notify me|warn me)\W+)(si|if)\b", plain)
        if behind and (lead is None or behind.start(2) < lead.start(1)):    # «avísame cuando…», «haz una copia cada vez que…»: what to do is said first
            start, after = behind.start(2), plain[behind.end(2):]
            stop = re.search(rf"[,;:]|\b(?:y|and)\s+(?:{_DO})\b", after)
            cut = stop.start() if stop else len(after)
            rest = plain[:start].rstrip(" ,;.") + " , " + re.sub(r"^(?:y|and)\s+", "", after[cut:].lstrip(" ,:;"))
            return f"{behind[2]}{after[:cut]}".strip(), rest.strip(" ,")
        if lead:
            start, after = lead.start(1), plain[lead.end(1):]
            stop = re.search(r"[,:;]|\bentonces\b|\bthen\b", after)
            verb = next((m for m in re.finditer(rf"(?<!\bse )(?<!\bme )(?<!\bla )(?<!\bel )(?<!\buna )(?<!\bun )\b(?:{_DO})\b", after[8:])
                         if not (stop and re.search(r"[aei]r(?:se)?$", m[0]))), None)          # «cuando toque revisar la caldera, …»: that is still what happens
            cut = min([m for m in (stop.start() if stop else None, verb.start() + 8 if verb else None) if m is not None], default=len(after))
            rest = plain[:start].rstrip(" ,;.") + " , " + after[cut:].lstrip(" ,:;")
            return f"{lead[1]}{after[:cut]}".strip(), rest.strip(" ,")
        self._day = self._date(plain)
        if self._day:
            return "", self._day["rest"]
        spans = [m for m in re.finditer(_CLOCK, plain)]
        if spans:
            rest, at = [], 0
            for m in spans:
                rest.append(plain[at:m.start()])
                at = m.end()
            return " ".join(m[0].strip() for m in spans), " ".join("".join([*rest, plain[at:]]).split()).strip(" ,;:")
        button = re.match(r"^((?:un |una |a )?(?:boton|button|atajo|shortcut)(?: que| para| to| that)?)\s+(.*)$", plain)
        return (button[1], button[2]) if button else ("", plain)

    def _when(self, head: str, rest: str, doc: dict[str, Any], quoted: list[str]) -> None:
        clock = self._day["when"] if self._day else self._clock(head)
        if clock:
            doc["when"] = {"on": "time", **clock}
            things = self._things(rest)
            if things and clock.get("month_day") and things.get("since") == "last":
                things["since"] = "30d"
            if things:
                doc["with"] = things
            return
        if not head or re.search(r"\b(boton|button|atajo|shortcut)\b|(cuando|when) (te )?(lo )?(pida|diga|i ask|pulse|toque\b(?! \w+[aei]r\b| un))", head):
            doc["when"] = {"on": "button"}
            kind = self._kind(rest if not head else rest, first=True)
            for name in quoted if kind else ():                          # «un botón que convierta «Consejo de enero» en PDF»
                one = self._named(name, kind.get("app") or "")
                if one:
                    doc["with"] = {"from": "one", **one}
                    return
            if kind:
                doc["with"] = {"from": "selected", **kind}
            return
        for pattern, event in _EVENT_WORDS:
            matched = re.search(pattern, head)
            if matched:
                kept, cond = _AS_THING.get(event, ("", None))
                holder = next(((a, k, t) for (a, k), t in self.look.materials.registry().kinds.items() if k == kept), None) if kept and self.look.materials else None
                if holder and doc["steps"] == [] and re.search(r"\w", re.sub(r"\b(avis\w*|dimelo|tell me|let me know)\b", "", rest)):
                    doc["when"] = {"on": "thing", "app": holder[0], "kind": holder[1], "type": holder[2]["type"], "change": "changed"}
                    doc["only"] = [dict(cond)]
                    return
                doc["when"] = {"on": "event", "type": event}
                self._saying(head, doc, quoted, "event.data.title")
                self._unsure(head, [matched[0], *EVENTS.get(event, ()), *(str(c["value"]) for c in doc["only"]), "stock precio price producto product"])
                return
        named = self._apps_in(head)
        found = said_events.opened(re.sub(rf"^(?:{_TRIGGER})\s+", "", head), {a: [w for w in words_of(self.facet.words().app(a))] or [fold(a)] for a in named}) \
            or said_events.read(head, here={a.id for a in self.facet.hub.apps}, named=named)
        if found:
            doc["when"], doc["only"] = {"on": "event", "type": found["type"]}, [{**c, "value": self._own_words(c["value"], self._text, False)} if c["op"] == "contains" else c for c in found["only"]]
            self._unsure(head, [found["words"], *(said for name in found["type"].split("|") for said in EVENTS.get(name, ()))])
            return
        changes = said_events.CHANGES.search(head)
        kind = self._kind(head, elsewhere=rest) if changes or said_events.ARRIVES.search(head) and not said_events.WRITTEN.search(head) else None
        if kind and not overlap(words_of(head), self._called(kind)) and not changes and not said_events.STORES.search(head):
            kind = None                                                    # only the app was understood, not what happens in it
        if kind:
            doc["when"] = {"on": "thing", **kind, "change": "changed" if changes else "new"}
            self._saying(head, doc, quoted, "thing.title", kind)
            self._unsure(head, [*(str(c["value"]) for c in doc["only"]), self._called(kind)])
            return
        best = max(((overlap(words_of(head), es + " " + en + " " + name.replace(".", " ")), name) for name, (es, en) in EVENTS.items()), default=(0.0, ""))
        said = [w for w in words_of(head) if not _HAPPENS.match(w)]             # «cuando termine un entrenamiento»: only the noun tells which
        if best[1] and said_events.left_over(head, [*EVENTS[best[1]], best[1].replace(".", " "), *(self.facet.words().app(a) for a in self._apps_in(head))], stem, words_of):
            best = (0.0, "")                                                    # «cuando borre un papel» is not «cuando se archive un papel»
        if best[0] >= 2.0 or said and best[0] >= 1.3 and overlap(said, " ".join([*EVENTS[best[1]], best[1].replace(".", " ")])) >= 1.2 * len(said):
            doc["when"] = {"on": "event", "type": best[1]}
        else:
            self._notes.append(said_events.nobody_says(self._own_words(re.sub(rf"^(?:{_TRIGGER})\s+", "", head).strip(), self._text, False)))

    def _apps_in(self, text: str) -> set[str]:
        """The apps a piece of text names."""
        said = {stem(w) for w in words_of(text)}
        named = {a.id: self.facet.words().app(a.id) for a in self.facet.hub.apps}
        own = {a for a, name in named.items() if any(stem(p) in said for p in [*words_of(name.split(" · ")[0]), fold(a)])}
        return own or {a for a, name in named.items() if any(stem(p) in said for p in words_of(name))}        # «Borges's Hoard · Writer» is not the one meant by Writer

    def _called(self, kind: dict[str, str]) -> str:
        """Every way of calling a kind of thing: its name in both languages and how people say its type."""
        words = Words(self.look.materials.registry())
        own = " ".join(words.kind(kind.get("app", ""), kind.get("kind", ""), kind.get("type", ""), lang) for lang in ("es", "en"))
        return f"{own} {kind.get('kind', '')} {ALSO.get(fm.split_type(kind['type'])[0], '') if fm.is_type(kind.get('type')) else ''}"

    def _unsure(self, head: str, known: list[str]) -> None:
        """What was said of it that nothing can check («de Marta») is told, so that it does not look understood."""
        left = said_events.left_over(re.sub(rf"^(?:{_TRIGGER})\b", "", head), [*known, *(self.facet.words().app(a) + " " + a for a in self._apps_in(head))], stem, words_of)
        if left:
            at, end = head.find(left[0]), head.rfind(left[-1]) + len(left[-1])
            self._notes.append(said_events.any_of_them(self._own_words(head[at:end], self._text, False)))

    def _saying(self, head: str, doc: dict[str, Any], quoted: list[str], field: str, kind: Optional[dict[str, str]] = None) -> None:
        said = re.search(r"\b(?:con la palabra|que (?:diga|ponga|contenga|lleve|se llame|incluya|mencione)|llamad[oa]s?|titulad[oa]s?|sobre|que hablen? de|containing|called|named|about|that says?)\s+[«\"“']?([a-z0-9 ]{3,60})", head)
        value = next((q for q in quoted if fold(q) in head), None) or (said[1].strip() if said else "")
        value = re.sub(r"\s+(en|in|a|de|of)\s+\S+$", "", value) if value and value not in quoted else value
        page = bool(kind) and str(kind.get("type") or "").split("/")[0] == "page" and field == "thing.title"      # what a page is about is not in its title
        if page and not re.search(r"\b(llamad|titulad|se llame|called|named)", head):
            field = "thing.text"
        if not value and kind and kind.get("kind"):
            # «cuando guarde una receta en Links»: a recipe is not a kind of Links, so it is what the page has to be about.
            own = {stem(w) for w in words_of(self._called(kind) if self.look.materials else "")} | {stem(w) for w in words_of(self.facet.words().app(kind.get("app")))}
            noun = re.search(r"\b(?:un|una|el|la|a|an|the)\s+(?:nuev[oa]\s+|new\s+)?([a-z]{4,})\b(?! de (?:un|una|el|la|los|las|mi)\b| of (?:a|an|the|my)\b)", head)
            if noun and stem(noun[1]) not in own and not any(h.startswith(stem(noun[1])[:5]) for h in own):
                value = noun[1]
        if value:
            doc["only"] = [{"field": field, "op": "contains", "value": self._own_words(value, self._text, False) if value not in quoted else value}]

    @staticmethod
    def _date(plain: str) -> Optional[dict[str, Any]]:
        """One day to come and not every week: «mañana a las 8», «el viernes a las 6», «el 7 de enero». With what is left of the sentence."""
        if not _ONE_DAY.search(plain) or _EVERY.search(plain):
            return None
        said = parse_when(plain, lang="en" if re.search(r"\b(on|at|tomorrow|next|me|my|the)\b", plain) else "es")
        if not said or said.get("rule") or said.get("span") or not said.get("at"):
            return None
        day, _, hour = str(said["at"]).partition("T")
        when = {"date": day, "at": hour[:5] or "09:00"}
        return {"when": when, "rest": str(said.get("rest") or "").strip(" ,;.")} if once_at(when) > time.time() else None

    @staticmethod
    def _digits(said: "re.Match[str]") -> str:
        """An hour as people say it, in figures: «a las seis y media», «at quarter past nine»."""
        hour, before, after = _HOURS.get(said[3].lower()) or int(said[3]), (said[2] or "").strip().lower(), (said[4] or "").strip().lower()
        minutes = {"half past": 30, "quarter past": 15, "quarter to": -15, "y media": 30, "thirty": 30, "y cuarto": 15, "menos cuarto": -15, "en punto": 0}.get(before or after)
        if minutes is None:
            return f"{said[1]} {hour}"
        hour, minutes = ((hour - 1) or 12, 45) if minutes < 0 else (hour, minutes)
        return f"{said[1]} {hour}:{minutes:02d}"

    @staticmethod
    def _clock(head: str) -> Optional[dict[str, Any]]:
        every = re.search(r"\b(?:cada|every)\s+(\d{1,3})\s*(minutos?|min|horas?|h|dias?|minutes?|hours?|days?)\b", head)
        if every:
            unit = every[2][0] if not every[2].startswith("min") else "m"
            return {"every": f"{int(every[1])}{ {'h': 'h', 'd': 'd', 'm': 'm'}[unit] }"}
        if re.search(r"\b(cada|every) (hora|hour)\b", head):
            return {"every": "1h"}
        days = [code for name, code in _DAYS.items() if re.search(rf"\b{name}s?\b", head)]
        if re.search(r"lunes a viernes|laborables|entre semana|weekdays|monday to friday", head):
            days = ["weekdays"]
        elif re.search(r"fines? de semana|weekends?", head):
            days = ["sat", "sun"]
        daily = re.search(r"\b(cada|todos los|todas las|every|each) (dia|dias|noche|noches|manana|mananas|tarde|tardes|day|night|morning|evening)\b|\bdaily\b|\bdiario\b|\bcada dia\b", head)
        weekly = re.search(r"\b(cada|una vez a la|every|once a) (semana|week)\b", head)
        hour = re.search(r"\b(?:a las?|at|sobre las?)\s+(\d{1,2})(?:[:.h](\d{2}))?\s*(am|pm|de la manana|de la tarde|de la noche|del mediodia)?", head) or re.search(r"\b(\d{1,2}):(\d{2})\b()", head)
        monthly = re.search(rf"\b{_MONTH}\b", head)
        named = next((at for words, at in ((r"a primera hora|first thing", (9, 0)), (r"al? mediodia|at noon", (13, 0) if "mediodia" in head else (12, 0)), (r"medianoche|midnight", (0, 0))) if re.search(words, head)), None)
        if not (days or daily or weekly or hour or monthly or named):
            return None
        if named and not hour:
            h, m = named
        elif hour:
            h, m, part = int(hour[1]), int(hour[2] or 0), hour[3] or ""
            if part in ("pm", "de la tarde", "de la noche") and h < 12:
                h += 12
            elif not part and h < 12 and (re.search(r"\b(noche|noches|night|evening|tarde|tardes)\b", head) or h < 7 and not hour[1].startswith("0") and not re.search(r"\b(mananas?|madrugada|morning|mornings)\b", head)):
                h += 12                                                  # «a las seis» is said of the afternoon
        else:
            h, m = (22, 0) if re.search(r"noche|night", head) else (8, 30) if re.search(r"manana|morning", head) else (18, 0) if days or weekly or re.search(r"tarde|evening", head) else (9, 0)
        out: dict[str, Any] = {"at": f"{h % 24:02d}:{m:02d}"}
        if monthly:
            day = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)? (?:de|of)\b", monthly[0])
            return {**out, "month_day": int(day[1]) if day and 1 <= int(day[1]) <= 31 else "last" if re.search(r"ultimo|last|final", monthly[0]) else 1}
        if weekly and not days:
            days = ["fri"]
        if days:
            out["days"] = list(dict.fromkeys(days))
        return out

    # .. which things
    def _kind(self, text: str, first: bool = False, elsewhere: str = "") -> Optional[dict[str, str]]:
        """The kind of thing a piece of text speaks of: ``{app, kind, type}``, or only ``{type}`` when no app is meant. The apps named in
        ``elsewhere`` are where it goes, not where it comes from. What the things there are called counts too: if the invoices are among
        the documents of an app, «una factura» is one of those."""
        if self.look.materials is None:
            return None
        reg, words = self.look.materials.registry(), words_of(text)
        if first:                                                       # «convertir una foto en figura 3D»: what goes in is said first
            words = words_of(re.split(r"\b(?:en|a|into|to|para|como|as)\b", re.sub(r"^(?:que |para |to )?\S+ ", "", text, count=1))[0]) or words[:3]
        if not words:
            return None
        counts = {(r["app"], r["kind"]): r["n"] for r in self.look.materials.rows("SELECT app, kind, count(*) AS n FROM things GROUP BY app, kind")}
        named = {a for a in reg.names if any(stem(w) == stem(p) for p in words_of(self.facet.words().app(a)) + [fold(a)] for w in words)}
        there = {a for a in reg.names if any(stem(w) == stem(p) for p in words_of(self.facet.words().app(a)) + [fold(a)] for w in words_of(elsewhere))} - named
        titled: dict[tuple[str, str], int] = {}
        noun = re.search(r"\b(?:un|una|el|la|los|las|a|an|the|my|mis)\s+(?:nuev[oa]s?\s+|new\s+)?([a-z]{5,})", text)
        if noun and not first:
            for r in self.look.materials.rows("SELECT app, kind, title FROM things WHERE folded LIKE ? LIMIT 400", (f"%{stem(noun[1])}%",)):
                if any(stem(w) == stem(noun[1]) for w in words_of(r["title"])):
                    titled[(r["app"], r["kind"])] = titled.get((r["app"], r["kind"]), 0) + 1
        best: tuple[float, float, Optional[tuple[str, str]]] = (0.0, 0.0, None)
        for (app, kind), thing in reg.kinds.items():
            base = fm.split_type(thing["type"])[0]
            label = overlap(words, f"{thing['label']['es']} {thing['label']['en']} {kind}")
            score = 1.5 * label + 0.8 * overlap(words, ALSO.get(base, "")) + (2.5 if app in named else 0.0) - (3.0 if named and app not in named or app in there else 0.0)
            score += min(1.8, 0.6 * (titled.get((app, kind), 0) + 1 if titled.get((app, kind)) else 0)) if not label else 0.0
            if score > 0 and (label or app in named or titled.get((app, kind)) or overlap(words, ALSO.get(base, ""))):
                best = max(best, (round(score, 3), min(counts.get((app, kind), 0), 500) / 500 + (0.01 if label else 0), (app, kind)), key=lambda b: b[:2])
        if best[2] is None or best[0] < 0.8:
            return None
        app, kind = best[2]
        thing = reg.kinds[(app, kind)]
        base = fm.split_type(thing["type"])[0]
        others = [k for k, t in reg.kinds.items() if fm.split_type(t["type"])[0] == base]
        if app not in named and len(others) > 1 and not titled.get((app, kind)) and not overlap(words, f"{thing['label']['es']} {thing['label']['en']}"):
            return {"type": base}                                        # «una foto»: any picture, of any app
        said = overlap(words, f"{thing['label']['es']} {thing['label']['en']}")
        if app not in named and not titled and said and any(k[0] != app and overlap(words, " ".join(reg.kinds[k]["label"].values())) == said and bool(counts.get(k)) == bool(counts.get((app, kind))) for k in others):
            return {"type": base}                                        # «un personaje», and two apps keep them
        return {"app": app, "kind": kind, "type": thing["type"]}

    def _things(self, rest: str) -> Optional[dict[str, Any]]:
        """The things a clock works on: «lo que haya guardado en Links esta semana», «los capítulos que he cambiado»."""
        since = "7d" if re.search(r"semana|week", rest) else "30d" if re.search(r"\bmes\b|month", rest) else "1d" if re.search(r"\bhoy\b|today|del dia|\bayer\b|yesterday", rest) else "last"
        if re.match(r"(?:me |que )*(?:avisame|recuerdame|remind me|tell me)\b(?! (?:de )?lo que| what)", rest):
            return None
        latest = re.search(r"\b(?:el|la|mi|the|my) (?:ultim[oa]|latest|last) (.*)$", rest)
        if latest:                                                       # «el último capítulo»
            kind = self._kind(re.split(r"[,;:]| y | and ", latest[1])[0])
            return {"from": "things", **kind, "limit": 1, "as": "each"} if kind else None
        asks = re.search(rf"\b{_ASKS}\s+(.*)$", rest)
        if asks and not re.search(r"\b(he|hemos|haya|i|we)\b", asks[1]):            # «dime qué plazos tengo», «dime cuánto gasté»
            kind = self._kind(re.split(r"[,;:]| y | and ", asks[1])[0])
            if kind:
                return {"from": "things", **kind, "since": "" if re.search(r"\b(tengo|hay|quedan?|falta\w*|pendientes?|have|are|left)\b", asks[1]) else since if since != "last" else "7d", "as": "together"}
        about = re.search(r"\b(lo que|los|las|mis|todo lo que|todos los|todas las|what|the|my|everything|all)\b(.*)$", rest) or re.search(r"\b(que )(?=he |hemos |haya )(.*)$", rest)
        if not about:
            return None
        piece = re.split(r"[,;:]| y | and ", about[2])[0]
        kind = self._kind(piece) or ({"type": "page"} if re.search(r"\b(guard\w*|leid\w*|leo|save\w*|read)\b", piece) else None)
        if not kind:
            return None
        together = bool(re.search(r"\b(junt|reun|un solo|una sola|resum|recopil|dime|cuentame|explicame|tell me|together|digest|summar|combine)", rest))
        return {"from": "things", **kind, "since": since, "as": "together" if together else "each"}

    def _about_things(self, clause: str, doc: dict[str, Any]) -> bool:
        """A clause that only says which things («junta lo que he guardado en Links») and nothing to do with them."""
        spec = doc.get("with")
        if not spec or spec.get("from") != "things":
            return False
        return bool(re.search(r"^\s*(junta\w*|reune\w*|recopila\w*|coge\w*|mira\w*|toma\w*|gather|take|collect|put together|combine)\b", clause)) and not re.search(r"\b(haz|hazme|convierte|make|turn)\b", clause)

    # .. what to do
    def _step(self, clause: str, raw: str, text: str, doc: dict[str, Any]) -> Any:
        if re.search(rf"^\W*{_ASKS}", raw) and (doc.get("with") or doc["when"].get("on") == "thing"):          # «dime qué he escrito hoy»: written, and told
            return {"do": "write", "text": self._own_words(raw, text), "told": True}
        if re.search(r"\b(avis\w*|dimelo|notific\w*|recuerdame|tell me|let me know|notify|remind)\b", clause) and not re.search(r"\bavisa a\b", clause):
            about = re.sub(r"^.*?\b(avisame|recuerdame|remind me|tell me|let me know|notify me)\b\s*(?:de que|de|que|to|that|about)?\s*", "", raw).strip()
            if len(words_of(about)) and doc["when"].get("on") in ("time", "button") and not doc.get("with"):      # «recuérdame pagar el seguro»
                return {"do": "notify", "title": self._own_words(about, text)}
            wrote = bool(doc["steps"]) and doc["steps"][-1]["do"] == "write"                                          # what was written fits in the notice
            return {"do": "notify", "title": "${result.title}", **({"body": "${result.text}"} if wrote else {})} if not any(s["do"] == "notify" for s in doc["steps"]) else "said"
        if re.search(r"\b(bandeja|tray)\b", clause):
            return {"do": "tray"}
        mode = re.search(r"\b(?:modo|mode)\s+(?:de\s+)?([a-z]+)|\b([a-z]+) mode\b", clause)
        if mode:
            wanted = mode[1] or mode[2]
            found = next((m for m in self.facet.modes() if fold(m["id"]) == wanted or any(fold(n).startswith(wanted[:6]) for n in m["name"].values())), None)
            if found:
                return {"do": "hub", "tool": "hub_mode_set", "args": {"mode": found["id"]}}
        if re.search(r"\bfaustus\b", clause):
            task = re.sub(r"^.*?\bfaustus\b\s*(?:que\s+|to\s+)?", "", raw).strip() or raw
            return {"do": "faustus", "text": self._own_words(task, text), "at": "tonight" if re.search(r"esta noche|tonight", clause) else "now"}
        if re.search(r"\b(copia de seguridad|backup)\b", clause):
            return {"do": "hub", "tool": "hub_backup_run", "args": {}}
        folder = re.search(r"\bruta(\d+)x\b", clause)
        if folder and int(folder[1]) < len(self._folders):
            return {"do": "save", "folder": self._folders[int(folder[1])]}
        after = doc["steps"][-1]["id"] if doc["steps"] else ""
        found = self.look.options(doc, after)
        groups = {g["id"]: g["options"] for g in found["groups"]}
        told = {stem(w) for w in words_of(" ".join((found.get("holds") or {}).get("label", {}).values()))}
        asked = [w for w in words_of(clause) if stem(w) not in told] or words_of(clause)
        asked = [w for w in asked if not re.match(r"(?:busca|buscar|mira|mirar|search|find|look)", w)] or asked          # it says how, not what
        adding = bool(re.search(r"\b(anad\w*|mete\w*|ponl\w* en|incluy\w*|adjunt\w*|add|attach|put (it|them) in)\b", clause))
        textual = str((found.get("holds") or {}).get("type") or "").split("/")[0] in ("text", "page", "document", "quote")
        reading = textual and bool(re.search(r"\b(audio|podcast)\b", clause)) or bool(re.search(r"\b(leeme\w*|leemelo|lee\w*lo|leelo|leer\w* en voz|en voz alta|escuch\w*|read (it|them)( aloud)?|listen)\b", clause))
        transcribe = bool(re.search(r"\btranscri", clause))
        ranked = []
        pool = [(group, option) for group in ("make", "add") for option in groups.get(group, [])]
        for (group, option), said in zip(pool, self._ranks(" ".join(w for w in raw.split() if stem(fold(w).strip(",.;:")) not in told) or raw, [option for _group, option in pool])):
            target = option["type"]
            score = overlap(asked, " ".join([option["title"]["es"], option["title"]["en"]])) * 1.6 + overlap(asked, f"{option['detail']['es']} {option['detail']['en']}") * 0.7 \
                + overlap(asked, ALSO.get(target, "")) + (2.5 if any(stem(w) in {stem(x) for x in words_of(self.facet.words().app(option["app"])) + [fold(option["app"])]} for w in asked) else 0.0)
            detail = fold(f"{option['detail']['es']} {option['detail']['en']}")
            score += 3.0 if reading and target == "audio" and ("voz alta" in detail or "aloud" in detail) else 0.0
            offered = {stem(w) for w in words_of(f"{option['title']['es']} {option['title']['en']} {detail}")}
            score += 0.6 * sum(1 for w in asked if stem(w) in offered) / max(1, len(asked))
            score += 3.0 if transcribe and "transcri" in fold(option["detail"]["es"]) else 0.0
            score += 2.4 * said
            if option.get("outside") and not re.search(r"\b(public\w*|envia\w*|manda\w*|publish|send|post)\b", clause):
                continue
            score -= 0.35 * (len(option["step"]["chain"]) - 1) + ((0.0 if adding else 1.4) if group == "add" else 0.0) + 0.003 * min(len(ranked), 60)
            ranked.append((round(score, 3), -len(ranked), option))
        named = _EXTENSION.search(clause)
        if named:
            step = self._as_format(doc, _NAMED_FORMAT.get(named[1], named[1]))
            if step:
                ranked.append((3.2, 0, {"step": step}))
        best = max(ranked, default=(0.0, 0, None), key=lambda r: r[:2])
        if re.search(r"\b(resum\w*|traduc\w*|corrig\w*|reescrib\w*|guion|summar\w*|translat\w*|rewrite|proofread|script)\b", clause) and (best[0] < 3.0 or not adding and not _WRITES.search(fold(best[2]["detail"]["es"] if best[2] and "detail" in best[2] else ""))) and "write" in groups:
            return {"do": "write", "text": self._own_words(raw, text)}
        if best[2] is not None and "detail" in best[2] and best[0] < 2.0:       # a word in common is not what was asked
            offered = " ".join([*best[2]["title"].values(), *best[2]["detail"].values(), ALSO.get(best[2].get("type") or "", "")])
            if len(asked) > 1 and sum(1 for w in asked if overlap([w], offered)) / len(asked) < 0.45:
                best = (0.0, 0, None)
        if best[2] is not None and best[0] >= 0.85:
            step = dict(best[2]["step"])
            if isinstance(step.get("into"), dict):                       # «añádelo a la presentación del consejo»
                app, _, _kind = str(step["into"]["latest"]).partition("/")
                there = self._named(re.sub(r"^.*?\b(?:a|al|en|to|in|into)\b\s*", "", clause), app)
                if there:
                    step.update(into=there["uri"], into_title=there["title"])
            return step
        if re.search(r"\b(abre\w*|abrir\w*|open)\b", clause):
            app = next((a.id for a in self.facet.hub.apps if any(stem(w) == stem(p) for p in words_of(self.facet.words().app(a.id)) for w in asked)), "")
            return {"do": "start_app", "app": app} if app else {"do": "open"}
        return None

    def _as_format(self, doc: dict[str, Any], extension: str) -> Optional[dict[str, Any]]:
        """«a PDF»: what is in hand saved as that, or the shortest way to it."""
        wanted, holder = fm.type_of_file("x." + extension), self._holder_before(doc)
        if holder is None or self.look.materials is None:
            return None
        route = next((r for r in self.look.materials.registry().routes(holder, wanted, status=self.look.status(), trust=self.look.materials.trust(), limit=2) if not r.blocked), None)
        return {"do": "make", "to": wanted, "chain": [s.id for s in route.steps], **({"export": route.export} if route.export else {})} if route else None

    def _ranks(self, clause: str, options: list[dict[str, Any]]) -> list[float]:
        """How well each step answers a clause, by the one reader of sentences the Hub has (facet ``can``); 0 without it."""
        reader = self.facet.hub.facet("can")
        try:
            found = reader.rank(clause, [{"title": o["title"], "does": o["detail"], "type": o.get("type") or "", "app": o["app"]} for o in options]) if reader is not None and options else []
        except Exception:  # noqa: BLE001 - its own words are enough
            found = []
        return found if len(found) == len(options) else [0.0] * len(options)

    def _named(self, phrase: str, app: str = "", types: Any = ()) -> Optional[dict[str, Any]]:
        """The one thing a phrase names, when it is clear which (the search of the Hub says so)."""
        finder = self.facet.hub.facet("find")
        if finder is None or len(words_of(phrase)) < 2:
            return None
        try:
            found = finder.which(phrase, types=types, apps=(app,) if app else ())
        except Exception:  # noqa: BLE001 - without it the latest one is offered
            return None
        thing = found.get("thing") if found.get("sure") else None
        return {"uri": thing["uri"], "title": str(thing.get("title") or "")} if thing and thing.get("uri") else None

    @staticmethod
    def _own_words(piece: str, text: str, capital: bool = True) -> str:
        """The clause as the person wrote it, with its accents and capitals."""
        plain = fold(text)
        at = plain.find(piece) if len(plain) == len(text) else -1
        found = text[at:at + len(piece)] if at >= 0 else piece
        return (found[:1].upper() if capital else found[:1]) + found[1:]

    @staticmethod
    def _order(doc: dict[str, Any]) -> None:
        """Telling the person comes last, whatever the order it was said in."""
        last = [s for s in doc["steps"] if s["do"] in ("notify",)]
        doc["steps"] = [s for s in doc["steps"] if s not in last] + last

    def _name(self, doc: dict[str, Any], lang: str) -> str:
        words, asked = self.facet.words(), " ".join(str(doc.get("asked") or "").split()).rstrip(" .")
        if asked:                                                          # the person's own words name it best
            cut = asked if len(asked) <= 64 else asked[:61].rsplit(" ", 1)[0]
            cut = re.sub(r"(\s+(y|o|e|de|del|la|el|los|las|un|una|su|a|en|con|que|and|or|the|of|to|in|with|an?))+$", "", cut.strip(" ,.;:"), flags=re.I)
            cut += "…" if len(asked) > 64 else ""
            if len(cut) >= 8:
                return cut[:1].upper() + cut[1:]
        made = next((words.step(s, lang)["text"] for s in doc["steps"] if s["do"] not in ("if", "notify")), "") or (words.step(doc["steps"][0], lang)["text"] if doc["steps"] else "")
        first = made.split(", y luego")[0].split(", then")[0]
        name = first if len(first) <= 60 else first[:58].rsplit(" ", 1)[0]
        return name.rstrip(" ,.;:") or ("Atajo nuevo" if lang == "es" else "New shortcut")

    # -- with the model ---------------------------------------------------------------------------------------------------------------
    def brief(self) -> str:
        """What the installed apps hold and can do, one line each."""
        lines = []
        if self.look.materials is not None:
            reg = self.look.materials.registry()
            lines.append("THINGS (app/kind | type | name):")
            lines += [f"{a}/{k} | {t['type']} | {t['label']['es']}" for (a, k), t in sorted(reg.kinds.items())]
            lines.append("CAN DO (id | takes → gives | what it does). «+ app/kind» adds to an existing thing:")
            for app, e in reg.accepts:
                if not e["outside"]:
                    gives = "+ " + f"{app}/{e['into']}" if e["into"] else ", ".join(f"{app}/{g['kind']}" if g.get("kind") else g["type"] for g in e["gives"])
                    lines.append(f"{app}:{e['id']} | {','.join([*e['types'], *e['kinds']])[:90]} → {gives} | {e['does']['es'][:90]}")
            for app, rows in reg.delivers.items():
                lines += [f"{app}:{e['id']} | {','.join(app + '/' + k for k in e['from'])} → {', '.join(app + '/' + g['kind'] if g.get('kind') else g['type'] for g in e['gives'])} | {e['does']['es'][:90]}" for e in rows if not e["outside"]]
        lines.append("EVENTS (id | when):")
        lines += [f"{e['type']} | cuando {e['label']['es']}" + (f" | event.data.kind: {', '.join(kind for kind, _words in said_events.PAPERS if kind)}; event.data.merchant: who sends it" if e["type"] == "kafka.document.archived" else "") for e in self.look.catalogue()["events"] if e["known"]]
        lines.append("MODES: " + ", ".join(m["id"] for m in self.facet.modes()))
        return "\n".join(lines)

    def _by_model(self, text: str, lang: str) -> Optional[dict[str, Any]]:
        link = getattr(self.facet.hub, "link", None)
        if link is None:
            return None
        system = f"""You turn a person's request into an automation, as JSON. Use only the ids listed below; never invent one.
Shape: {{"name": short name in {'Spanish' if lang == 'es' else 'English'},
 "when": {{"on":"thing","app":..,"kind":..,"change":"new"|"changed"}} | {{"on":"event","type":event id}} | {{"on":"time","at":"HH:MM","days":["mon".."sun"|"weekdays"]}} | {{"on":"time","at":"HH:MM","month_day":1..31|"last"}} | {{"on":"time","every":"6h"}} | {{"on":"button"}},
 "with": null | {{"from":"things","app":..,"kind":..,"since":"last"|"1d"|"7d"|"30d","as":"each"|"together","limit":10}} (for time and event) | {{"from":"selected","type":material type or "app","kind"}} (a button used on a thing),
 "only": [{{"field":"thing.title"|"thing.summary"|"thing.text"|"event.data.<name>","op":"contains"|"lacks"|"is"|"over"|"under","value":..}}],
 "steps": [{{"do":"make","chain":[ids of CAN DO, in order],"export":"document/pdf" only to save as a format}} | {{"do":"make","chain":[one id with +],"into":{{"latest":"app/kind"}}}} | {{"do":"write","text":what the language model has to write from it}} |
   {{"do":"notify","title":"${{result.title}}"}} | {{"do":"order","text":several pieces to make from it, in the person's words}} | {{"do":"tray"}} | {{"do":"open"}} | {{"do":"faustus","text":task,"at":"now"|"tonight"}} | {{"do":"hub","tool":"hub_mode_set","args":{{"mode":id}}}} | {{"do":"if","all":[conditions on result.title]}}],
 "result": "do", or "propose" when the person wants to be asked first,
 "missing": [parts of the request that nothing here can do, in the person's words]}}
Each step takes what the previous one gives. Do not add steps that were not asked for. "today" or "this week" on a schedule is "since".

{self.brief()}"""
        status, answer = link.chat("hub-shortcuts", {"task": "shortcut-from-sentence", "need": "person", "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}], "json": True, "max_tokens": 1500, "effort": "low", "timeout_s": MODEL_WAIT_S, "idle_timeout_s": 30})
        found = answer.get("json") if status == 200 and answer.get("ok") else None
        if found is None and status == 200:
            try:
                found = json.loads(re.search(r"\{.*\}", str(answer.get("text") or ""), re.S)[0])
            except (TypeError, ValueError):
                found = None
        return self.ground(found, text, lang) if isinstance(found, dict) and isinstance(found.get("steps"), list) else None

    def ground(self, found: dict[str, Any], text: str, lang: str) -> Optional[dict[str, Any]]:
        """The model's answer against what is really there: what does not exist is dropped and said."""
        missing = [str(m) for m in found.get("missing") or [] if m][:6]
        doc = tidy({k: found.get(k) for k in ("name", "when", "with", "only", "result", "steps") if found.get(k)})
        reg = self.look.materials.registry() if self.look.materials else None
        for part in (doc["when"], doc.get("with") or {}):
            if part.get("kind") and reg is not None:
                known = reg.kinds.get((str(part.get("app") or ""), str(part["kind"]).split("/")[-1]))
                if known is None and "/" in str(part["kind"]):
                    known = reg.kinds.get(tuple(str(part["kind"]).split("/", 1)))
                    part["app"] = str(part["kind"]).split("/", 1)[0]
                if known is None:
                    return None
                part.update(kind=str(part["kind"]).split("/")[-1], type=known["type"])
            if part.get("type") and part.get("on") != "event" and not fm.is_type(part["type"]):
                return None
        if doc["when"].get("on") not in ("thing", "event", "time", "button"):
            return None
        if doc["when"]["on"] == "event" and not all(kind in EVENTS or any(e["type"] == kind for e in self.look.catalogue()["events"]) for kind in str(doc["when"].get("type") or "").split("|")):
            return None                                                     # an event nobody publishes
        steps, doc["steps"] = doc["steps"], []
        for step in steps:
            if step.get("do") == "make":
                into = step.get("into")
                if isinstance(into, str) and fm.parse_uri(into) is None:
                    step["into"] = {"latest": into}
                chain = [str(c) for c in step.get("chain") or []]
                step["chain"] = chain
                last = chain[-1].split(":", 1) if chain else ["", ""]
                entry = next((e for a, e in (reg.accepts if reg else []) if a == last[0] and e["id"] == last[-1].split("#")[0]), None) or \
                    next((e for e in (reg.delivers.get(last[0], ()) if reg else ()) if e["id"] == last[-1].split("#")[0]), None)
                if chain and entry is None:                               # an id that does not exist: the one it most likely meant
                    entry = self._meant(last[0], last[-1], str(step.get("to") or ""), reg)
                    if entry is None:
                        missing.append(self.facet.words().app(last[0]))
                        continue
                    chain[-1] = f"{last[0]}:{entry['id']}"
                if entry is not None and not step.get("to"):
                    give = entry["gives"][0] if entry["gives"] else {}
                    step["to"] = step.get("export") or (f"{last[0]}/{give['kind']}" if give.get("kind") else give.get("type") or "")
                elif not chain and step.get("export"):
                    step["to"] = step["export"]
                if self.look.after(self._holder_before(doc), step) is None:
                    said = Words(reg).step(step, lang)["text"] if reg else str(step)
                    missing.append(said)
                    continue
            doc["steps"].append(step)
        if not doc["steps"]:
            return None
        if not doc["name"]:
            doc["name"] = self._name(doc, lang)
        return {"doc": doc, "missing": missing, "how": "model"}

    @staticmethod
    def _meant(app: str, wrong: str, to: str, reg: Any) -> Optional[dict[str, Any]]:
        """The entry of ``app`` an id that does not exist most likely meant: one that gives what was said, or the closest name."""
        if reg is None:
            return None
        plain = wrong.split("#")[0].replace("-", "_").casefold()
        rows = [(difflib.SequenceMatcher(None, plain, str(e["id"]).replace("-", "_").casefold()).ratio(), e) for e in [*(e for a, e in reg.accepts if a == app), *reg.delivers.get(app, ())] if not e["outside"]]
        same = [r for r in rows if to and any(to in (f"{app}/{g.get('kind')}", g.get("type")) for g in r[1]["gives"])]
        best = max(same or [r for r in rows if r[0] >= 0.6], key=lambda r: r[0], default=None)
        return best[1] if best else None

    def _holder_before(self, doc: dict[str, Any]) -> Any:
        holder = self.look._start(doc)
        for step in doc["steps"]:
            holder = self.look.after(holder, step)
        return holder


__all__ = ["Reader", "ALSO", "overlap", "words_of", "stem"]
