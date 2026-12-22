"""What a sentence said out loud asks for: one step per thing, understood and nothing done (``POST /api/can/say``).

«Conserva lo del capítulo y descarta la carcasa», «mándalo a la bandeja y conviértelo en presentación», «¿qué me caduca
esta semana?», «recuérdame llamar al gestor el lunes a las diez». A sentence becomes steps in the order they were said:

``{do, does {es, en}, with, others, sure, changes_data, start}``

``do`` is one of ``keep``, ``discard``, ``continue``, ``undo``, ``convert``, ``night``, ``tray``, ``tray_clear``, ``look``,
``open``, ``mode``, ``answer``, ``note``, ``remind``, ``shopping``, ``ask`` and ``missing`` (something named that does not
wait for anything). ``start`` is the route and the body that do it, for whoever asked to call or to show.

:func:`understand` is pure: it is given what is around (:class:`Around`: what waits for a decision, the things, the apps,
the modes, what is selected, the search of :mod:`can_plans`) and only reads. Names are compared as they are heard
(:mod:`say_words`): a recogniser writes «Fidias» and «la cacasa».
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable, Optional

from ..dates import parse_when
from .say_words import ORDINALS, STOP, Item, Names, Tok, alike, fold, name_words, tokens

DECISIONS = ("keep", "discard", "continue")
CHANGE = frozenset(("keep", "discard", "continue", "undo", "convert", "night", "tray", "tray_clear", "note", "remind", "shopping"))
SEEN, SURE, CLEAR = 0.5, 0.62, 0.1      # a name below SEEN is not it; above SURE and CLEAR ahead of the next, it is


@dataclass
class Waits:
    """Something that waits for a decision, with how each one is made: ``ways[decision] -> (path, body)``."""
    id: str
    kind: str
    title: str
    app: str = ""
    app_name: str = ""
    uri: str = ""
    type: str = ""
    label: str = ""                                 # the word for what it is: carta, memoria, portada
    changes: int = 0
    at: float = 0.0
    ways: dict[str, tuple[str, dict[str, Any]]] = field(default_factory=dict)

    def card(self) -> dict[str, Any]:
        return {"uri": self.uri, "title": self.title, "app": self.app, "app_name": self.app_name, "type": self.type, "id": self.id, "kind": self.kind}


@dataclass
class Around:
    now: datetime
    waits: list[Waits] = field(default_factory=list)
    selected: list[dict[str, Any]] = field(default_factory=list)          # cards
    apps: list[dict[str, Any]] = field(default_factory=list)              # {id, name, also: [other names]}
    modes: list[dict[str, Any]] = field(default_factory=list)             # {id, names, words}
    names: Optional[Names] = None                                         # the things, by what they are called
    plans: Callable[[str, str], list[dict[str, Any]]] = lambda _text, _uri: []
    rows: list[dict[str, Any]] = field(default_factory=list)              # what the page in front offers: {id, does | label}
    rank: Callable[[str, list[dict[str, Any]]], list[float]] = lambda _text, _rows: []
    place: Callable[[str], str] = lambda _words: ""                       # the app that is for that: «el correo»


# ---------------------------------------------------------------------------------------------------------- what is said
#: What starts a sentence and asks for nothing.
_FILLER = re.compile(r"^(?:(?:y|e|pero|luego|despues|entonces|ahora|ademas|tambien|venga|bueno|oye|hola|hey|okey|ok|please|and|then|but|por favor|porfa|vale(?= (?:y|pues))|pues|faustus|hub|anda|mira(?= (?:y|que)))\s+)+")
_CLIT = r"(?:me|nos|te|se)?(?:lo|la|los|las|le|les)?"
_V = lambda *stems: r"(?:" + "|".join(stems) + r")"                       # noqa: E731

#: ``(do, pattern)`` at the start of a clause, on folded text. The rest of the clause is what it is about.
_VERBS: tuple[tuple[str, re.Pattern[str]], ...] = tuple((do, re.compile("^" + p + r"(?=\s|$)")) for do, p in (
    ("note", r"(?:apunt(?:a|ar|ame|alo|amelo|es)|anot(?:a|ar|ame|alo|amelo)|toma(?:r)? nota|nueva nota|una nota|escribe una nota|nota|take a note|note(?: down)?|write down)(?:\s+(?:de\s+que|que|de|that|a(?=\s+\w+r\s)))?"),
    ("remind", r"(?:recuerda(?:me|nos)?|recordar(?:me|nos)?|recordadme|acuerdame|avisa(?:me|nos)|que no se me (?:olvide|pase|escape)|no me dejes olvidar|ponme un (?:aviso|recordatorio|alarma)|remind me|don't let me forget)(?:\s+(?:que|de|para|to|that|about))?"),
    ("undo", r"(?:deshaz(?:lo|la|los|las|me)?|deshacer|desaz(?:lo)?|deshago|vuelve atras|dejalo como estaba|undo|revert)"),
    ("keep", _V(r"conserv(?:a|ar|o|en|e|amos)" + _CLIT, r"guard(?:a|ar|o|en|e)" + _CLIT, r"qued(?:a|ar|o)(?:te|me)?(?:lo|la|los|las)?(?=\s+con)", r"me (?:lo |la |los |las )?quedo", r"quedarme", r"nos quedamos",
                r"acept(?:a|ar|o|en|e)" + _CLIT, r"aprueb(?:a|o|en|e)" + _CLIT, r"aprobar" + _CLIT, r"dale? el visto bueno a", r"vale", "keep", "accept", "approve", "save")),
    ("discard", _V(r"descart(?:a|ar|o|en|e)" + _CLIT, r"rechaz(?:a|ar|o|an|en|e)" + _CLIT, r"rechac(?:e|en)" + _CLIT, r"tir(?:a|ar|o|en|e)" + _CLIT, r"elimin(?:a|ar|o|en|e)" + _CLIT, r"desech(?:a|ar|o|en|e)" + _CLIT,
                   r"borr(?:a|ar|o|en|e)" + _CLIT, r"no (?:me quedo con|quiero|conserves|guardes|me gusta)", "discard", "reject", "drop", "throw away", "delete")),
    ("continue", _V(r"(?:sigue|siga|sigas|seguid?|continua|continue|acaba|acabalo|prosigue)(?: tu| tu mismo| trabajando)?(?= con| por)", r"(?:sigue|continua|acabalo|terminalo|acaba|termina) tu(?: mismo)?", r"(?:keep going|go on|carry on|continue|finish it yourself)(?= with|$)")),
    ("mode", _V(r"(?:pon|ponme|pone|ponte|activa|activar|entra|entrar|cambia|cambiar|pasa|pasar|vamos|usa|quiero|dame|enciende|con|switch|turn on|go|enter|start)(?: (?:en|a|al|el|to|into|the))* modo", r"modo", r"(?:switch to|turn on|enter|start) (?:the )?(?=\w+ mode)")),
    ("mode_off", _V(r"(?:quita|quitar|quitame|sal|salir|apaga|desactiva|fuera|termina|deja|sin)(?: (?:de|del|el))* modo", r"(?:leave|exit|turn off|stop)(?: the)?(?: \w+)? mode")),
    ("tray_clear", _V(r"(?:vaci(?:a|ar|ame|da|lla)|vaci?lla|limpia|limpiar|despeja|quita todo de|empty|clear)(?: (?:la|the))? (?:bandeja|tray)")),
    ("look", _V(r"(?:ensen(?:a|e|ar)(?:me|nos)?(?:lo|la|los|las)?|muestra(?:me|nos)?(?:lo|la|los|las)?|mostrar(?:me)?(?:lo|la|los|las)?|quiero ver|dejame ver|ver|mira|mirar|a ver|vistazo(?: a)?|echa(?:r)? un vistazo a|show(?: me)?|let me see|look at)")),
    ("open", _V(r"(?:abre(?:me|nos)?(?:lo|la|los|las)?|abrir(?:lo|la|los|las)?|lleva(?:me|nos)? (?:a|al|hasta)|ve(?:te)? (?:a|al)|vamos (?:a|al)|ir (?:a|al)|entra(?:r)? en|open(?: up)?|go to|take me to)")),
))
#: Verbs that ask for something to be made out of something: the search of what can be done decides what.
_MAKES = re.compile(r"^(?:que\s+)?(?:me\s+)?(?:haz|hazme|hacer|hacerme|haga|hazlo|hazmelo|hagas|prepara(?:me|n|nos)?|preparame(?:lo)?|convierte(?:n|lo|la|los|las|melo|mela)?|convertir(?:lo|la)?|pasa(?:r)?(?:me)?(?:lo|la|los|las)?|transforma(?:lo|la)?|imprim(?:e|ir|eme|elo|ela|irlo|irla)|"
                    r"pon(?:me|lo|la|er)?(?:lo|la)?|saca(?:me|r)?(?:lo|la)?|extrae|manda(?:me|r)?(?:lo|la)?|envia(?:lo|la)?|lleva(?:lo|la)|quiero|necesito|querria|me gustaria|crea(?:me|r)?|genera(?:me)?|monta(?:me)?|escuchar|lee(?:me)?(?:lo|la)?|traduce(?:lo|la|me)?|resume(?:lo|la|me)?|"
                    r"transcribe(?:lo|la|me)?|comprime(?:lo|la)?|reduce(?:lo|la)?|esculpe(?:lo|la)?|anima(?:lo|la)?|subtitula(?:lo|la)?|recorta(?:lo|la)?|exporta(?:lo|la)?|importa(?:lo|la)?|archiva(?:lo|la)?|"
                    r"dibuja(?:me)?|pinta(?:me|lo|la)?|anade(?:lo|la)?|mete(?:lo|la)?|graba(?:lo|la)?|publica(?:lo|la)?|vende(?:lo|la)?|cocina(?:r)?|estudiar|corta(?:lo|la)?|aligera(?:lo|la)?|une|junta|vigila(?:lo|la)?|termina(?:me|lo|la)?|acaba(?:me|lo|la)?|completa(?:lo|la)?|escribe(?:me)?|"
                    r"una?|unos|unas|tarjetas|make(?: me)?|turn|convert|print|build|create|prepare|send|get|export|read|extract|finish|write|draw|i want|i need|give me)(?=\s|$)")
_SELECTED = re.compile(r"\b(?:esto|esta|este|estos|estas|eso|this|that|these|those|it|them|lo (?:seleccionado|elegido|que tengo elegido)|the selected (?:one|thing)s?)\b(?!\s+(?:noche|manana|tarde|semana|mes|ano|fin|night|morning|week|month|year|afternoon|evening|weekend)\b)")
_CLITIC_END = re.compile(r"(?:[aeiou]r?|nd?o)(?:me|nos|te|se)?(?:lo|la|los|las)$")
_NIGHT = re.compile(r"\b(?:esta noche|por la noche|de noche|durante la noche|para manana(?: (?:por la (?:manana|tarde|noche)|a primera hora))?|tonight|overnight|for tomorrow(?: morning)?|by tomorrow)\b")
_WANTED_TONIGHT = re.compile(r"\bpara esta noche\b|\bfor tonight\b")
_CONJ = frozenset(("y", "e", "luego", "despues", "pero", "and", "then", "but"))
_QUESTION = re.compile(r"^(?:que|q|cuando|cuanto|cuanta|cuantos|cuantas|cual|cuales|donde|quien|hay|tengo|tenemos|queda|quedan|dime|cuentame|leeme|leer|lemelo|resumeme|resumen|resume el dia|what|what's|whats|when|which|how many|how much|is there|are there|do i|am i|tell me|read me)\b")
#: «Léeme lo que hay pendiente» is a question; «léeme el capítulo siete» asks for its voice.
_TELL = re.compile(r"^(?:dime|cuentame|leeme|leer|lemelo|lee|resumeme|resumen|resume|tell me|read me|sum up)\b")
#: «Que lo haga esta noche», «que esta noche acabe la presentación».
_LET_IT = re.compile(r"^que\s+(?:(?:esta noche|manana|luego|me|se|lo|la|los|las|faustus|el)\s+)*(?:haga|hagas|acabe|termine|complete|prepare|convierta|pase|imprima|escriba|saque|siga|mande|deje|ponga|revise|corrija|resuma|traduzca|monte)\b")
_OPINION = re.compile(r"\b(?:opinas?|piensas?|crees|parece|recomiendas?|think|suggest|recommend)\b")
_REASON = re.compile(r"\b(?:porque|ya que|pues|que ya|es que|puesto que|because|since|as it)\b")
_TAIL_YES = re.compile(r"^(.+?)\s+(?:si|vale|tambien|adelante|yes|ok|okay|too)$")
_TAIL_NO = re.compile(r"^(.+?)\s+(?:no|tampoco|fuera)$")
_REST = re.compile(r"^(?:(?:lo|los|las|la|el|the)\s+)?(?:demas|otros|otras|resto|rest|others)(?:\s+(?:de\s+)?(?:los\s+)?cambios)?$")
_LIST = re.compile(r"\b(?:a|en|to|on|de|for)\s+(?:mi\s+|la\s+|the\s+|my\s+)?(?:(?:lista\s+(?:de\s+(?:la\s+)?)?)?compra|shopping(?:\s+list)?|groceries|lista\s+del\s+super|super)\b")
_ADDS = re.compile(r"^(?:anade(?:me|r|lo|la)?|agrega(?:r)?|pon(?:me|er)?|apunta(?:me|r)?|anota(?:me|r)?|mete(?:r)?|echa|suma|add|put)\s+")

#: Kinds of answer: ``(about, pattern)``, the first that fits. ``when`` needs something named.
_ABOUT: tuple[tuple[str, re.Pattern[str]], ...] = tuple((a, re.compile(p)) for a, p in (
    ("help", r"\bque (?:te )?(?:puedo|podria) (?:decir(?:te|me)?|pedir(?:te)?|hacer aqui)\b|\bque sabes hacer\b|\bcomo funcionas\b|\bwhat can (?:i|you) (?:say|ask|do)\b"),
    ("tray", r"\b(?:bandeja|tray)\b"),
    ("night", r"\b(?:prepar\w+|hecho|hizo|trabaj\w+|dejado|terminado|made|done|prepared|worked)\b.*\b(?:esta noche|anoche|la noche|last night|tonight|overnight)\b|\b(?:esta noche|anoche|last night)\b.*\b(?:prepar\w+|hecho|hizo|made|done)\b|^que hay de (?:esta|la) noche"),
    ("changes", r"\b(?:cambios?|cambiado|propuest[oa]s?|proposed|changes?|changed)\b"),
    ("pending", r"\b(?:por decidir|sin decidir|pendientes?|por revisar|me esperan?|esperando(?:me)?|decidir|to decide|waiting for me|pending)\b|\bque (?:cosas )?esperan?\b|\bwhat(?:'s| is) waiting\b"),
    ("working", r"\b(?:en marcha|en curso|esta haciendo|estan haciendo|haciendose|trabajando|corriendo|running|going on|working on|in progress)\b"),
    ("parcels", r"\b(?:paquetes?|pedidos?|envios?|parcels?|packages?|deliver(?:y|ies))\b"),
    ("due", r"\b(?:caduc\w+|venc\w+|vence|plazos?|expir\w+|deadlines?|due|urgentes?|urgent)\b"),
    ("agenda", r"\b(?:que (?:me )?(?:tengo|hay|toca|tenia|tenemos)|que tengo que hacer|tengo (?:algo|algun\w*|libre|citas?|planes)|hay (?:algo|algun\w*)|agenda|citas?|calendario|el dia|mi dia|el plan|what do i have|what's on|what is on|my day|the day|anything on|am i free|appointments?|calendar)\b"),
))
_WHEN_Q = re.compile(r"^(?:dime\s+|tell me\s+)?(?:cuando|a que hora|que dia|para cuando|en que fecha|when)\b(?:\s+(?:me\s+)?(?:es|son|vence|vencen|caduca|caducan|llega|llegan|toca|tengo|empieza|acaba|termina|sale|cumple|is|are|does|do|will|expires?))*")
_PART = (("morning", r"\b(?:por|de|en) la manana\b|\b(?:in the|this|tomorrow) morning\b"), ("afternoon", r"\b(?:por|de|esta) (?:la )?tarde\b|\bafternoon\b"), ("evening", r"\bpor la noche\b|\besta noche\b|\bevening\b|\btonight\b"))
_DAYS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6,
         "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}


def when_of(said: str, today: date, default: str = "") -> Optional[dict[str, Any]]:
    """The days a question is about: ``{from, to, name, part?}``."""
    part = next((name for name, pattern in _PART if re.search(pattern, said)), "")
    clean = re.sub(r"\b(?:por|de|en) la manana\b", " ", said)
    iso = lambda name, a, b=None: {"from": a.isoformat(), "to": (b or a).isoformat(), "name": name, **({"part": part} if part else {})}    # noqa: E731
    sunday = today + timedelta(days=6 - today.weekday())
    if re.search(r"\burgent(?:e|es)?\b", clean):
        return iso("urgent", today, today + timedelta(days=2))
    found = re.search(r"\b(?:(antes de(?:l)?|hasta(?: el)?|para el|before|by|until)\s+)?(?:el\s+|este\s+|la\s+|on\s+|this\s+)?(" + "|".join(_DAYS) + r")(\s+que viene|\s+proximo)?\b", clean)
    if found:
        ahead = (_DAYS[found.group(2)] - today.weekday()) % 7 or 7
        day = today + timedelta(days=ahead)
        return iso("until", today, day) if found.group(1) else iso("day", day)
    if re.search(r"\bfin de semana\b|\bfinde\b|\bweekend\b", clean):
        saturday = today + timedelta(days=(5 - today.weekday()) % 7) if today.weekday() != 6 else today
        return iso("weekend", saturday, saturday if today.weekday() == 6 else saturday + timedelta(days=1))
    if re.search(r"\b(?:semana que viene|proxima semana|next week)\b", clean):
        return iso("next_week", sunday + timedelta(days=1), sunday + timedelta(days=7))
    if re.search(r"\b(?:semana|week)\b", clean):
        return iso("week", today, sunday if today.weekday() < 5 else today + timedelta(days=7))
    if re.search(r"\b(?:mes|month)\b", clean):
        last = (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return iso("month", today, last if (last - today).days >= 7 else today + timedelta(days=30))
    if re.search(r"\bpasado manana\b|\bday after tomorrow\b", clean):
        return iso("day", today + timedelta(days=2))
    if re.search(r"\b(?:manana|tomorrow)\b", clean):
        return iso("tomorrow", today + timedelta(days=1))
    if re.search(r"\b(?:hoy|today|ahora|now)\b", clean):
        return iso("today", today)
    if found := parse_when(said, now=datetime.combine(today, datetime.min.time())):
        try:
            day = date.fromisoformat(str(found["at"])[:10])
            return iso("until", today, day) if found.get("due") else iso("day", day)
        except ValueError:
            pass
    return {"today": iso("today", today), "month": iso("month", today, today + timedelta(days=30)), "week": iso("week", today, today + timedelta(days=7))}.get(default)


# ------------------------------------------------------------------------------------------------------------ the sentence
@dataclass
class Clause:
    text: str                                      # as it was said
    said: str                                      # folded, numbers in digits, one space, no punctuation
    do: str = ""
    rest: str = ""                                 # what is left after the verb
    clitic: bool = False                           # «descártalo», «mándalo»
    after: str = ""                                # what followed a pause: a reason, a detail


def _said(toks: Iterable[Tok]) -> str:
    return " ".join(t.norm for t in toks)


#: The first word as a recogniser may have heard it, and the one it was.
_HEARD = {"side": "sigue", "sige": "sigue", "punta": "apunta", "prueba": "aprueba", "preparan": "preparame", "jewamy": "llevame", "vea": "ve a", "vem": "ve a", "llevamela": "llevame a"}
_FIRST = "conserva descarta rechaza aprueba acepta ensename muestrame llevame deshaz recuerdame apunta anade convierte prepara imprime abre vacia guarda sigue".split()


def _verb(said: str) -> tuple[str, str, str]:
    """``(do, rest, the words of the verb)`` of a clause, or empty."""
    said = _FILLER.sub("", said + " ").strip()
    for do, pattern in _VERBS:
        m = pattern.match(said)
        if m:
            return do, said[m.end():].strip(), m.group()
    if _TELL.match(said) and any(pattern.search(said) for _, pattern in _ABOUT):
        return "question", said, ""
    if _MAKES.match(said) or _LET_IT.match(said):
        return "make", said, said.split(" ")[0]
    return "", said, ""


def _mended(said: str) -> str:
    """The clause with its first word taken for the verb it sounds like, or as it was."""
    first, _, rest = said.partition(" ")
    known = _HEARD.get(first)
    if known is None and len(first) > 4:
        best = max(((alike(first, v), v) for v in _FIRST), default=(0.0, ""))
        known = best[1] if best[0] >= 0.78 else None
    return f"{known} {rest}".strip() if known else said


def _pieces(toks: list[Tok]) -> list[tuple[int, int, bool]]:
    """The spans between pauses and conjunctions: ``(start, end, after a pause)``."""
    out, start, pause = [], 0, False
    for i, tok in enumerate(toks):
        if tok.norm in _CONJ and i > start:
            out.append((start, i, pause))
            start, pause = i + 1, False
        elif tok.norm in _CONJ and i == start:
            start = i + 1
        if tok.comma and i >= start:
            out.append((start, i + 1, pause))
            start, pause = i + 1, True
    if start < len(toks):
        out.append((start, len(toks), pause))
    return [p for p in out if p[1] > p[0]]


class _Reader:
    def __init__(self, text: str, around: Around):
        self.text, self.around, self.today = text, around, around.now.date()
        self.steps: list[dict[str, Any]] = []
        self.waiting = Names([Item(key=str(i), title=w.title, group="waits", app=w.app, app_name=w.app_name, also=(w.label, w.app_name, w.app), at=w.at) for i, w in enumerate(around.waits)])
        self.apps = Names([Item(key=a["id"], title=re.sub(r"['’]s Hoard$|\s+Hoard$", "", name), group="app", app_name=re.sub(r"['’]s Hoard$|\s+Hoard$", "", a["name"]))
                           for a in around.apps for name in dict.fromkeys((a["name"], a["id"], *a.get("also", ())))])

    # -- names ----------------------------------------------------------------------------------------------------------------
    def waits_for(self, said: str) -> list[tuple[float, Waits]]:
        """What waits and is called like that, best first."""
        words = [w for w in name_words(said) if w not in ("cambio", "cambios", "propuesta", "propuestas", "cosa", "pieza", "changes", "change", "borrador")]
        if not words:
            return []
        rows = [(score, self.around.waits[int(item.key)]) for score, item in self.waiting.find(words)]
        own = [w for w in self.around.waits if any(alike(x, fold(w.app_name or w.app)) >= 0.9 for x in words)]
        if own and len(words) == 1:                               # «lo de Writer»: all that is his
            return [(0.95, w) for w in own]
        return [r for r in rows if r[0] >= SEEN]

    def things(self, said: str) -> list[tuple[float, Item]]:
        words = name_words(said)
        return [r for r in self.around.names.find(words)[:12] if r[0] >= SEEN] if self.around.names is not None and words else []

    def app(self, said: str) -> tuple[float, Optional[Item]]:
        words = [w for w in name_words(said) if w not in ("app", "aplicacion")]
        if not words:
            return 0.0, None
        found = self.apps.find(words[:4])
        if found and found[0][0] >= 0.72:
            return found[0]
        joined = "".join(words)                                    # «el azade», «se el azade»
        for item in self.apps.items:
            if len(joined) > 6 and alike(joined, fold(item.title).replace(" ", "")) >= 0.7:
                return 0.7, item
        place = self.around.place(" ".join(words))                 # what it is for: «el correo», «las recetas»
        return (0.75, next(i for i in self.apps.items if i.key == place)) if place else (0.0, None)

    # -- cutting ----------------------------------------------------------------------------------------------------------------
    def clauses(self) -> list[Clause]:
        toks = tokens(self.text)
        out: list[Clause] = []
        for start, end, pause in _pieces(toks):
            said, raw = _said(toks[start:end]), self.text[toks[start].start:toks[end - 1].end]
            do, rest, verb = _verb(said)
            if not do and not out:
                mended = _mended(said)
                if mended != said:
                    do, rest, verb = _verb(mended)
                    said = mended if do else said
            before = out[-1] if out else None
            if before is not None and before.do in ("note", "remind", "shopping") and not (do and self._is_entry(before)):              # a note is all that follows
                self._join(before, toks, start, end, pause)
                continue
            if _LIST.search(said) and _ADDS.match(_FILLER.sub("", said)) or (before is None and _LIST.search(_said(toks)) and _ADDS.match(_FILLER.sub("", _said(toks)))):
                out.append(Clause(raw, said, "shopping", rest))
                if before is None and end < len(toks):
                    out[-1] = Clause(self.text[toks[start].start:], _said(toks[start:]), "shopping", "")
                    break
                continue
            if not do and (many := self._yes_no(said, raw)):
                out += many
                continue
            if do or _QUESTION.match(said) and before is None:
                out.append(Clause(raw, said, do or "question", rest, bool(verb) and bool(_CLITIC_END.search(verb.split(" ")[0])) and verb.split(" ")[0] not in _PLAIN))
                continue
            if before is not None:
                if before.do in DECISIONS and (_REST.match(said) or self._ordinal(said) or self._is_name(said)):
                    out.append(Clause(raw, said, before.do, said))
                    continue
                if before.do == "open" and (self.app(said)[1] is not None or self._is_thing(said)) or before.do == "look" and (self._is_name(said) or self._is_thing(said)):
                    out.append(Clause(raw, said, before.do, said))
                    continue
                if before.do == "make" and not pause and " con " not in f" {before.said} " and self._is_thing(said):
                    out.append(Clause(raw, before.said.split(" ")[0] + " " + said, "make", before.said.split(" ")[0] + " " + said))
                    continue
                self._join(before, toks, start, end, pause)
                continue
            out.append(Clause(raw, said, "", rest))
        return out

    def _join(self, clause: Clause, toks: list[Tok], start: int, end: int, pause: bool) -> None:
        """What has no order of its own belongs to the one before."""
        said, raw = _said(toks[start:end]), self.text[toks[start].start:toks[end - 1].end]
        at = self.text.rfind(clause.text, 0, toks[start].start + 1)
        clause.text = self.text[at:toks[end - 1].end] if at >= 0 else f"{clause.text} {raw}"
        if pause and clause.do in DECISIONS:
            clause.after = f"{clause.after}, {raw}".strip(", ")
        else:
            link = "" if pause else "y "
            clause.said, clause.rest = f"{clause.said} {link}{said}", f"{clause.rest} {link}{said}".strip()

    def _is_name(self, said: str) -> bool:
        found = self.waits_for(said)
        return bool(found) and found[0][0] >= SURE

    def _is_thing(self, said: str) -> bool:
        found = self.things(said)
        return bool(found) and found[0][0] >= 0.75

    @staticmethod
    def _ordinal(said: str) -> bool:
        return bool(said) and all(w in ORDINALS or w.isdigit() or w in ("el", "la", "los", "las", "cambio", "cambios", "the", "change", "changes") for w in said.split())

    def _yes_no(self, said: str, raw: str) -> list[Clause]:
        """«la carta sí, la carcasa no», with or without the pause between them."""
        out: list[Clause] = []
        left = said
        while left:
            m = re.match(r"^(.+?)\s+(si|vale|tambien|adelante|yes|ok|no|tampoco|fuera)(?=\s|$)", left)
            if not m or not self._is_name(m.group(1)):
                break
            out.append(Clause(raw, m.group(1), "discard" if m.group(2) in ("no", "tampoco", "fuera") else "keep", m.group(1)))
            left = left[m.end():].strip()
        return out

    # -- steps --------------------------------------------------------------------------------------------------------------------
    def read(self) -> list[dict[str, Any]]:
        for clause in self.clauses():
            self.step(clause)
        return self.steps

    def add(self, do: str, es: str, en: str, *, with_: Optional[dict[str, Any]] = None, others: Iterable[dict[str, Any]] = (), sure: bool = True, start: Optional[dict[str, Any]] = None, **more: Any) -> dict[str, Any]:
        step = {"do": do, "does": {"es": es, "en": en}, "with": with_, "others": list(others)[:6], "sure": sure, "changes_data": do in CHANGE, "start": start, **{k: v for k, v in more.items() if v not in (None, "", [])}}
        self.steps.append(step)
        return step

    def step(self, c: Clause) -> None:
        do = c.do
        if do in DECISIONS:
            if not self.decide(c):
                self.make(c)
        elif do == "undo":
            self.add("undo", "Deshacer lo último", "Undo the last thing", start={"path": "/api/talk/undo", "body": {}})
        elif do == "note":
            self.note(c)
        elif do == "remind":
            self.remind(c)
        elif do == "shopping":
            self.shopping(c)
        elif do in ("mode", "mode_off"):
            self.mode(c)
        elif do == "tray_clear":
            self.add("tray_clear", "Vaciar la bandeja", "Empty the tray", start={"path": "/api/tray/clear", "body": {}})
        elif do in ("look", "open"):
            self.show(c)
        elif do == "question":
            self.question(c)
        else:
            self.make(c)

    # .. decisions
    WORDS = {"keep": ("Conservar", "Keep"), "discard": ("Descartar", "Discard"), "continue": ("Seguir con", "Carry on with")}

    def _decided(self, do: str, wait: Waits, *, others: Iterable[Waits] = (), sure: bool = True, changes: Optional[list[int]] = None, rest: bool = False, reason: str = "") -> None:
        def way(one: Waits) -> Optional[dict[str, Any]]:
            path, body = one.ways.get(do, ("", {}))
            if path and (changes or rest):
                body = {**body, **({do: changes} if do in body else {"changes": changes} if changes else {})}
            if path and reason and do == "discard" and "decision" in body:
                body = {**body, "reason": reason}
            return {"path": path, "body": body} if path else None

        start = way(wait)
        es, en = self.WORDS[do]
        what_es = "los demás cambios de " if rest else f"{'el cambio' if len(changes) == 1 else 'los cambios'} {' y '.join(map(str, changes))} de " if changes else ""
        what_en = "the other changes of " if rest else f"{'change' if len(changes) == 1 else 'changes'} {' and '.join(map(str, changes))} of " if changes else ""
        self.add(do, f"{es} {what_es}{wait.title}", f"{en} {what_en}{wait.title}", with_=wait.card(), others=[{**w.card(), "start": way(w)} for w in others], sure=sure and bool(start), start=start,
                 changes=changes, rest=rest or None, reason=reason)

    def decide(self, c: Clause) -> bool:
        do, rest = c.do, c.rest
        reason = c.after
        cut = _REASON.search(rest)
        if cut and cut.start() > 0:
            reason, rest = rest[cut.end():].strip(), rest[:cut.start()].strip()
            raw = re.search(r"(?i)\b(?:porque|ya que|pues|que ya|es que|puesto que|because|since|as it)\b\s*(.+)$", c.text, re.S)
            reason = raw.group(1).strip(" .") if raw else reason
        reason = re.sub(r"(?i)^(?:porque|ya que|que(?= ya\b)|pues|because)\s+", "", reason).strip(" .")
        waits = self.around.waits
        rest = re.sub(r"^(?:con|with|a|por)\s+", "", rest)
        # The changes that are named, and whose they are.
        changes, last, rest = self._changes(rest)
        prior = next((s for s in reversed(self.steps) if s["do"] in DECISIONS and s["with"]), None)
        if _REST.match(rest) or _REST.match(re.sub(r"^(?:con|a)\s+", "", rest)):
            if prior is not None and prior.get("changes"):
                wait = next(w for w in waits if w.id == prior["with"]["id"])
                self._decided(do, wait, rest=True, sure=prior["sure"], reason=reason)
                return True
            said = {s["with"]["id"] for s in self.steps if s["with"] and s["do"] in DECISIONS}
            left = [w for w in waits if w.id not in said]
            for wait in left:
                self._decided(do, wait, reason=reason)
            return bool(left)
        everything = re.match(r"^(?:lo\s+)?(?:todo|todos|todas|everything|all)\b(?:\s+(?:lo|los|las|the|of))*\s*", rest)
        if everything:
            rest = rest[everything.end():]
            keep_out: list[Waits] = []
            spared = re.search(r"(?:^|\s)(?:menos|excepto|salvo|except|but|quitando)\s+(.+)$", rest)
            if spared:
                rest = rest[:spared.start()].strip()
                for name in re.split(r"\s+(?:y|ni|and|or)\s+", spared.group(1)):
                    found = self.waits_for(name)
                    if not found:
                        self.missing(name)
                        return True                                 # better to do nothing than to take the one he wanted out
                    keep_out.append(found[0][1])
            chosen = [w for w in waits if w not in keep_out]
            if re.search(r"\b(?:noche|night)\b", rest):
                chosen = [w for w in chosen if w.kind == "night"]
            elif name_words(rest):
                found = [w for _, w in self.waits_for(rest)]
                chosen = [w for w in chosen if w in found]
                if not chosen:
                    self.missing(rest)
                    return True
            for wait in chosen:
                self._decided(do, wait, reason=reason)
            if not chosen:
                self.add("missing", "No hay nada por decidir", "Nothing waits for a decision", name="", sure=True)
            return True
        if re.fullmatch(r"(?:lo\s+)?(?:de\s+)?(?:esta noche|la noche|tonight|last night)", rest):
            chosen = [w for w in waits if w.kind == "night"]
            for wait in chosen:
                self._decided(do, wait, reason=reason)
            return bool(chosen)
        named = name_words(_SELECTED.sub(" ", rest))
        if not named:
            wait = self._pointed(prior, bool(changes))
            if wait is None:
                if do == "keep" and not changes:
                    return False                                    # «guárdalo»: it is not about something that waits
                self.missing("")
                return True
            self._decided(do, wait, changes=self._numbers(changes, last, wait), reason=reason)
            return True
        found = self.waits_for(rest)
        if not found:
            if do == "keep" and re.match(r"guard|save|vale", c.said) or do == "continue":
                return False
            self.missing(re.sub(r"^(?:(?:lo|la|el|los|las|de|del|al|the|of)\s+)+", "", rest))
            return True
        top, wait = found[0]
        near = [w for score, w in found[1:] if score > top - CLEAR]
        self._decided(do, wait, others=near, sure=top >= SURE and not near, changes=self._numbers(changes, last, wait), reason=reason)
        return True

    def _pointed(self, prior: Optional[dict[str, Any]], changes: bool) -> Optional[Waits]:
        """«esto», «lo», «el tercero»: what was just spoken of, what is selected, or the only one there is."""
        waits = self.around.waits
        if changes and prior is not None:
            return next((w for w in waits if w.id == prior["with"]["id"]), None)
        uris = {s.get("uri") for s in self.around.selected if s.get("uri")}
        ids = {s.get("id") for s in self.around.selected if s.get("id")}
        mine = [w for w in waits if w.uri and w.uri in uris or w.id in ids]
        return mine[0] if len(mine) == 1 else waits[0] if len(waits) == 1 and not uris else None

    @staticmethod
    def _changes(said: str) -> tuple[list[int], int, str]:
        """``(the numbers said, how many from the end, the rest of the text)``: «los dos primeros cambios de», «el tercero»."""
        m = re.match(r"^(?:(?:el|la|los|las|the)\s+)?(\d+)\s+(primer[oa]s?|first|ultim[oa]s?|last)(?:\s+(?:cambios?|changes?))?\b", said) or \
            re.match(r"^(?:(?:el|la|los|las|the)\s+)?()(primer[oa]s|ultim[oa]s?|last)\s+(?:cambios?|changes?)\b", said) or re.match(r"^(?:the\s+)()(?:(first|last)\s+\d+)\s+changes?\b", said)
        if m and m.group(2):
            many = int(m.group(1) or 1)
            tail = re.sub(r"^\s*(?:de|del|en|of|in)\s+", "", said[m.end():].strip())
            return ([], many, tail) if m.group(2)[0] in "ul" else (list(range(1, many + 1)), 0, tail)
        m = re.match(r"^(?:(?:el|la|los|las|the)\s+)?((?:(?:\w+)\s+(?:y\s+|and\s+)?(?:el\s+|la\s+|the\s+)?)*?\w+)\s+(?:cambios?|changes?)\b", said)
        words = m.group(1).split() if m else []
        numbers = [n for w in words if (n := ORDINALS.get(w) or (int(w) if w.isdigit() else None))]
        if m and numbers and all(w in ORDINALS or w.isdigit() or w in ("y", "and", "el", "la", "the") for w in words):
            return numbers, 0, re.sub(r"^\s*(?:de|del|en|of|in)\s+", "", said[m.end():].strip())
        m = re.match(r"^(?:el\s+|los\s+|the\s+)?(?:cambios?|changes?)\s+((?:numero\s+)?(?:\w+)(?:\s+(?:y|and)\s+\w+)?)\b", said)
        numbers = [n for w in (m.group(1).split() if m else []) if (n := ORDINALS.get(w) or (int(w) if w.isdigit() else None))]
        if numbers:
            return numbers, 0, re.sub(r"^\s*(?:de|del|en|of|in)\s+", "", said[m.end():].strip())
        if _Reader._ordinal(said):
            return [ORDINALS.get(w) or int(w) for w in said.split() if w in ORDINALS or w.isdigit()], 0, ""
        return [], 0, said

    @staticmethod
    def _numbers(changes: list[int], last: int, wait: Waits) -> Optional[list[int]]:
        if last and wait.changes:
            return list(range(max(1, wait.changes - last + 1), wait.changes + 1))
        return [n for n in changes if not wait.changes or n <= wait.changes] or None

    def missing(self, name: str) -> None:
        self.add("missing", f"No hay nada por decidir que se llame «{name}»" if name else "No sé de cuál hablas", f"Nothing that waits is called “{name}”" if name else "I do not know which one", name=name, sure=False)

    # .. things to look at and to open
    def show(self, c: Clause) -> None:
        do, said = c.do, re.sub(r"^(?:(?:el|la|los|las|lo|de|del|mi|mis|the|my|a|al)\s+)+", "", c.rest)
        mode = None
        if do == "open" and (_SELECTED.search(c.rest) or not said) or do == "look" and (not name_words(_SELECTED.sub(" ", said))):
            if self.around.selected:
                self._shown(do, self.around.selected[0], self.around.selected[1:])
                return
        score, app = self.app(said) if do == "open" else (0.0, None)
        if do == "open" and app is None and (mode := self._mode_named(said)) and "modo" in said:
            return self._enter(mode)
        waits, things = self.waits_for(said), self.things(said)
        cards: list[tuple[float, dict[str, Any]]] = []
        for value, wait in waits:
            cards.append((value + (0.06 if do == "look" else -0.08), wait.card()))
        for value, item in things:
            cards.append((value, {"uri": item.uri or item.key, "title": item.title, "app": item.app, "app_name": item.app_name, "type": item.type, "kind": item.kind}))
        cards.sort(key=lambda r: -r[0])
        if app is not None and (not cards or score >= cards[0][0] - 0.05 or cards[0][0] < 0.8):
            self.add("open", f"Abrir {app.app_name}", f"Open {app.app_name}", with_={"app": app.key, "app_name": app.app_name, "title": app.app_name, "type": "app", "uri": ""}, sure=score >= 0.75, start={"path": f"/api/apps/{app.key}/open", "body": {}})
            return
        if not cards:
            if do == "look" and c.said.startswith(("ver", "mira")) or do == "open" and not said:
                return self.make(c)
            if said and self._page(self.around.plans(c.text, "")):
                return
            self.add("missing", f"No encuentro «{said}»" if said else "No sé de cuál hablas", f"I cannot find “{said}”" if said else "I do not know which one", name=said, why="nowhere", sure=False)
            return
        best = cards[0]
        near, seen = [], {best[1].get("uri") or best[1].get("id")}
        for value, card in cards[1:]:
            if value > best[0] - CLEAR and (key := card.get("uri") or card.get("id")) not in seen and (card["title"], card["app"]) != (best[1]["title"], best[1]["app"]):
                seen.add(key)
                near.append(card)
        self._shown(do, best[1], near, best[0] >= SURE and not near)

    def _shown(self, do: str, card: dict[str, Any], others: Iterable[dict[str, Any]] = (), sure: bool = True) -> None:
        if do == "look":
            self.add("look", f"Enseñar {card['title']}", f"Show {card['title']}", with_=card, others=others, sure=sure)
        else:
            self.add("open", f"Abrir {card['title']}", f"Open {card['title']}", with_=card, others=others, sure=sure, start={"path": "/api/open", "body": {"uri": card["uri"]}} if card.get("uri") else None)

    # .. modes
    def _mode_named(self, said: str) -> Optional[dict[str, Any]]:
        words = [w for w in said.split() if w not in ("modo", "mode", "el", "de", "the", "en", "a", "al")]
        best: tuple[float, Optional[dict[str, Any]]] = (0.0, None)
        for mode in self.around.modes:
            for name in (mode["id"], *mode.get("names", ())):
                for word in words:
                    best = max(best, (alike(word, fold(name)), mode), key=lambda r: r[0])
        return best[1] if best[0] >= 0.78 else None

    def _enter(self, mode: dict[str, Any]) -> None:
        es, en = (*mode.get("names", ()), mode["id"], mode["id"])[:2]
        self.add("mode", f"Entrar en el modo {es}", f"Go into {en} mode", mode=mode["id"], start={"path": "/api/modes/set", "body": {"id": mode["id"]}})

    def mode(self, c: Clause) -> None:
        if c.do == "mode_off":
            self.add("mode", "Salir del modo", "Leave the mode", mode="todo", start={"path": "/api/modes/set", "body": {"id": "todo"}})
        elif found := self._mode_named(c.rest or c.said):
            self._enter(found)
        else:
            self.missing(c.rest)

    # .. questions
    def question(self, c: Clause) -> None:
        said = re.sub(r"^(?:dime|cuentame|tell me)\s+", "", c.said)
        asks_when = _WHEN_Q.match(c.said)
        if asks_when:
            name = re.sub(r"^(?:(?:el|la|los|las|lo|de|del|mi|the|my)\s+)+", "", c.said[asks_when.end():].strip())
            found = self.things(name)
            card = None
            if found:
                item = found[0][1]
                card = {"uri": item.uri or item.key, "title": item.title, "app": item.app, "app_name": item.app_name, "type": item.type, "kind": item.kind}
            if name:
                self.add("answer", f"Decir cuándo es {name}", f"Say when {name} is", about="when", name=name, with_=card, sure=True)
                return
        about = "" if _OPINION.search(said) else next((a for a, pattern in _ABOUT if pattern.search(said)), "")
        if about == "agenda" and re.search(r"\b(?:gast\w+|cost\w+|comid\w+|dinero|spen[dt]\w*)\b", said) or c.said.startswith(("cuanto ", "cuanta ", "how much ")) and about != "pending":
            about = ""
        if not about:
            return self.ask(c)
        when = when_of(said, self.today, {"agenda": "today", "due": "month", "parcels": "week"}.get(about, "")) if about in ("agenda", "due", "parcels") else None
        if about == "due" and re.search(r"\burgent", said):
            when = when_of("urgente", self.today)
        card = None
        if about in ("changes", "pending"):
            found = self.waits_for(re.sub(r"^.*?\b(?:cambios?|propuest[oa]s?|propuesto|changes?)\b", "", said))
            card = found[0][1].card() if found else None
        names = {"help": ("Decir qué se puede pedir", "Say what can be asked"), "tray": ("Decir qué hay en la bandeja", "Say what is in the tray"), "night": ("Contar lo de esta noche", "Tell what was done at night"),
                 "changes": ("Contar los cambios propuestos", "Tell the proposed changes"), "pending": ("Decir qué espera tu decisión", "Say what waits for you"), "working": ("Decir qué está en marcha", "Say what is running"),
                 "parcels": ("Decir qué paquetes llegan", "Say which parcels arrive"), "due": ("Decir qué vence", "Say what is due"), "agenda": ("Decir qué tienes", "Say what you have")}
        self.add("answer", *names[about], about=about, when=when, with_=card)

    # .. what is written down
    def _raw_after(self, c: Clause, pattern: str) -> str:
        """The text as it was said, without the order it began with."""
        toks = tokens(c.text)
        m = re.match(pattern, _said(toks) + " ")
        used = len(m.group().split()) if m else 0
        return c.text[toks[used].start:].strip(" .") if used < len(toks) else ""

    def note(self, c: Clause) -> None:
        text = self._raw_after(c, r"(?:(?:y|oye|faustus|por favor)\s+)*(?:apunt\w+|punta|anot\w+|toma(?:r)? nota|nueva nota|una nota|escribe una nota|nota|take a note|note(?: down)?|write down)(?:\s+(?:de\s+que|que|de|that|a(?=\s+\w+r\s)))?\s")
        text = text[:1].upper() + text[1:]
        if self._to_its_app(self.around.plans(c.text, ""), text):
            return
        self.add("note", f"Apuntar «{text}»", f"Note “{text}”", text=text, sure=bool(text), start={"path": "/api/capture/add", "body": {"text": text, "source": "voice"}} if text else None)

    def _to_its_app(self, plans: list[dict[str, Any]], text: str) -> bool:
        """«Apunta una lavadora de color», with a mini app of washes: it goes there and not to the notes."""
        plan = plans[0] if plans and plans[0].get("id") == "miniapps:tell" and plans[0].get("with") else None
        if plan is not None:
            self.add("note", f"Apuntar «{text}» en {plan['with']['title']}", f"Note “{text}” in {plan['with']['title']}", with_=plan["with"], text=text,
                     start={"path": "/api/miniapps/tell", "body": {"uri": plan["with"]["uri"], "text": plan["args"]["text"]}})
        return plan is not None

    def _is_entry(self, c: Clause) -> bool:
        """What goes in an app, and not in the notes, ends where the next order begins."""
        plans = self.around.plans(c.text, "") if c.do == "note" else []
        return bool(plans) and plans[0].get("id") == "miniapps:tell" and bool(plans[0].get("with"))

    def remind(self, c: Clause) -> None:
        text = self._raw_after(c, r"(?:(?:y|oye|faustus|por favor)\s+)*(?:recuerda\w*|recordar\w*|recordadme|acuerdame|avisa\w*|que no se me (?:olvide|pase|escape)|no me dejes olvidar|ponme un (?:aviso|recordatorio|alarma)|remind me|don't let me forget)(?:\s+(?:que|de|para|to|that|about))?\s")
        found = parse_when(text, now=self.around.now)
        at, uri, before, card = None, "", None, None
        before_it = re.search(r"\b(\d+|una?|dos|tres|cuatro|cinco|seis|siete)\s+(dias?|semanas?|horas?|days?|weeks?|hours?)\s+(?:antes|before)\b", fold(text))
        if before_it:                                              # «dos días antes»: of the date the thing has
            number = {"un": 1, "una": 1}.get(before_it.group(1)) or int(tokens(before_it.group(1))[0].norm)
            unit = before_it.group(2)[0]
            before = {"days": number * 7 if unit in "sw" else number} if unit != "h" else {"hours": number}
            text = (text[:before_it.start()] + text[before_it.end():]).strip(" ,.")
        elif found:
            at = found["at"] if "T" in str(found["at"]) else f"{found['at']}T09:00:00"
            text = str(found.get("rest") or text).strip(" ,.")
        named = self.things(re.sub(r"^\w+(?:r|rlo|rla)\s+", "", fold(text)))
        if named and named[0][0] >= 0.75:
            item = named[0][1]
            uri, card = item.uri or item.key, {"uri": item.uri or item.key, "title": item.title, "app": item.app, "app_name": item.app_name, "type": item.type, "kind": item.kind}
        text = text[:1].upper() + text[1:]
        self.add("remind", f"Recordar «{text}»", f"Remind of “{text}”", text=text, at=at, before=before, with_=card, sure=bool(text) and bool(at or before and uri),
                 start={"path": "/api/talk/remind", "body": {"text": text, **({"at": at} if at else {}), **({"uri": uri} if uri else {}), **({"before": before} if before else {})}} if text else None)

    def shopping(self, c: Clause) -> None:
        toks = tokens(c.text)
        said = _said(toks)
        lead = _ADDS.match(said + " ")
        place = _LIST.search(said)
        used = len(lead.group().split()) if lead else 0
        skip = set(range(len(said[:place.start()].split()), len(said[:place.end()].split()))) if place else set()
        words = [t for i, t in enumerate(toks) if i >= used and i not in skip]
        items, now = [], []
        for tok in words + [Tok("", "y", 0, 0)]:
            if tok.norm in ("y", "e", "and"):
                if now:
                    items.append(now)
                now = []
                continue
            now.append(tok)
            if tok.comma:
                items.append(now)
                now = []
        out = []
        for part in items:
            qty = part[0].norm if part[0].norm.isdigit() and len(part) > 1 else ""
            part = part[1:] if qty or part[0].norm in ("un", "una", "unos", "unas", "a", "an", "some", "el", "la", "los", "las") and len(part) > 1 else part
            if len(part) > 1 and part[0].norm in ("de", "of"):
                part = part[1:]
            out.append({"name": " ".join(t.raw for t in part), **({"qty": qty} if qty else {})})
        names = ", ".join(i["name"] for i in out)
        self.add("shopping", f"Apuntar en la compra: {names}", f"Add to the shopping list: {names}", items=out, sure=bool(out), start={"path": "/api/talk/shopping", "body": {"items": out}} if out else None)

    # .. making something
    def make(self, c: Clause) -> None:
        said = _FILLER.sub("", c.said + " ").strip()
        going = re.match(r"^(?:voy a|vamos a|me pongo a|quiero|toca|time to|let's|going to)\s+(.+)$", said)
        if going and len(going.group(1).split()) <= 2 and (mode := self._mode_named(going.group(1))):
            return self._enter(mode)
        if self.around.modes and len(said.split()) <= 5 and re.match(r"^(?:pon|cambia|activa|con|modo)\b", said) and (mode := self._mode_named(said.split(" ", 1)[-1])):
            return self._enter(mode)
        short = re.match(r"^(?:vea|vem|ven|ve|jewamy a|a)\s+(.+)$", said)
        if (short or not c.do) and len(said.split()) <= 3:
            score, app = self.app(short.group(1) if short else said)
            if app is not None and score >= 0.8:
                self.add("open", f"Abrir {app.app_name}", f"Open {app.app_name}", with_={"app": app.key, "app_name": app.app_name, "title": app.app_name, "type": "app", "uri": ""}, sure=score >= 0.9, start={"path": f"/api/apps/{app.key}/open", "body": {}})
                return
        first = said.split(" ")[0]
        pointed = bool(_SELECTED.search(said)) or c.clitic or bool(_CLITIC_END.search(first)) and first not in _PLAIN and bool(_MAKES.match(said))
        prior = next((s for s in reversed(self.steps) if s.get("with") and s["do"] not in ("answer",)), None)
        target = self.around.selected[0] if pointed and self.around.selected else prior["with"] if pointed and prior else None
        if re.search(r"\b(?:bandeja|tray)\b", said) and re.match(r"^(?:manda\w*|deja\w*|pon\w*|mete\w*|lleva\w*|guarda\w*|echa\w*|sube\w*|anade\w*|envia\w*|put|send|leave|add|keep)\b", said):
            return self.to_tray(said, target)
        tonight = bool(_NIGHT.search(_WANTED_TONIGHT.sub(" ", said))) and not _WANTED_TONIGHT.search(said)
        words = _SELECTED.sub(" ", _NIGHT.sub(" ", _WANTED_TONIGHT.sub(" ", c.text if len(c.text) >= len(said) - 4 else said)))
        words = re.sub(r"(?i)\b(?:para esta noche|esta noche|para mañana(?: por la (?:mañana|tarde))?|tonight|for tomorrow)\b", " ", words)
        words = " ".join(words.split()).strip(" ,.")
        if tonight:
            return self.night(c, said, words, target)
        plans = self.around.plans(words, str((target or {}).get("uri") or ""))
        best = next((p for p in plans if p.get("act") == "convert" and p.get("with") and p.get("sure")), None)
        if self._to_its_app(plans, words[:1].upper() + words[1:]):
            return
        if plans and plans[0].get("id") == "order" and not tonight:
            order = plans[0]
            self.add("open", order["does"]["es"], order["does"]["en"], with_=order.get("with"), sure=True, plan="order", path=order["path"], start={"path": "/api/can/start", "body": {"id": "open", "app": "hub", "path": order["path"]}})
            return
        if self._page(plans):
            return
        if best is not None and (c.do == "make" or target is not None):
            self.converts(best, plans)
            return
        if self.around.rows:
            notes = self.around.rank(words, self.around.rows)
            if notes and max(notes) >= 0.75:
                row = self.around.rows[notes.index(max(notes))]
                label = row.get("does") or row.get("label") or row.get("title") or row.get("id")
                label = label if isinstance(label, dict) else {"es": str(label), "en": str(label)}
                self.add("row", label.get("es", ""), label.get("en", ""), row=row.get("id"), sure=max(notes) >= 0.9)
                return
        loose = next((p for p in plans if p.get("act") == "convert" and p.get("with")), None) if c.do == "make" else None
        if loose is not None and target is not None:
            return self.converts(loose, plans, sure=False)
        self.ask(c, plans[0] if plans and plans[0].get("act") == "ask" and plans[0].get("sure") else None, plans, sure=target is None)

    def _page(self, plans: list[dict[str, Any]]) -> bool:
        """A page made for what was said, with his thing or his words in it."""
        page = plans[0] if plans and plans[0].get("act") == "open" and plans[0].get("sure") else {}
        spot = {k: page[k] for k in ("uri", "path") if page.get(k)}
        if not spot:
            return False
        card = page.get("with")
        name = f": {card['title']}" if card else ""
        self.add("open", page["does"]["es"] + name, page["does"]["en"] + name, with_=card, others=page.get("others") or [], sure=not page.get("guessed"), plan=page["id"],
                 start={"path": "/api/can/start", "body": {"id": "open", "app": page.get("app") or "", **spot}})
        return True

    def converts(self, plan: dict[str, Any], plans: list[dict[str, Any]], sure: bool = True) -> None:
        card, into = plan["with"], plan.get("into")
        asks = any(a.get("required") for a in plan.get("asks") or [])
        self.add("convert", f"{plan['does']['es']}: {card['title']}", f"{plan['does']['en']}: {card['title']}", with_=card, others=plan.get("others") or [], sure=sure and not plan.get("guessed") and not asks and not plan.get("missed"), missed=plan.get("missed"),
                 to=plan.get("gives"), to_label=plan.get("gives_label"), into=into, plan=plan["id"], asks=plan.get("asks") or None, safety=plan.get("safety"), time=plan.get("time"),
                 plans=[{"id": p["id"], "does": p["does"], "gives": p.get("gives")} for p in plans if p is not plan and p.get("act") == "convert"][:3],
                 start={"path": "/api/can/start", "body": {"id": plan["id"], "uri": card["uri"], **({"into": into["uri"]} if into else {})}})

    def to_tray(self, said: str, target: Optional[dict[str, Any]]) -> None:
        name = re.sub(r"\b(?:a|en|to|in|on)\s+(?:la\s+|the\s+)?(?:bandeja|tray)\b", " ", said.split(" ", 1)[1] if " " in said else "")
        cards = list(self.around.selected) if target is not None and self.around.selected else [target] if target else []
        sure = True
        if not cards and name_words(name):
            found = self.things(name)
            cards = [{"uri": i.uri or i.key, "title": i.title, "app": i.app, "app_name": i.app_name, "type": i.type, "kind": i.kind} for _, i in found[:1]]
            sure = bool(found) and found[0][0] >= SURE
        cards = cards or list(self.around.selected)
        if not cards:
            return self.missing(" ".join(name.split()))
        title = ", ".join(c["title"] for c in cards)
        self.add("tray", f"Dejar en la bandeja {title}", f"Leave {title} in the tray", with_=cards[0], sure=sure, start={"path": "/api/tray/add", "body": {"items": [{"uri": c["uri"], "title": c["title"]} for c in cards if c.get("uri")]}})

    def night(self, c: Clause, said: str, words: str, target: Optional[dict[str, Any]]) -> None:
        prior = self.steps[-1] if self.steps else None
        if prior is not None and prior["do"] == "convert" and re.match(r"^(?:que )?(?:lo|la|los|las|me lo|me la)?\s*(?:haz|haga|hagas|hazlo|dejalo|hacedlo|do it)\b", said):
            self.steps.pop()                                        # «conviértelo en presentación y que lo haga esta noche»
            route = prior["plan"].removeprefix("route:")
            return self._tonight(prior["with"], {"route": route, "to": prior.get("to")}, "", prior.get("to_label"), prior["sure"])
        plans = self.around.plans(words, str((target or {}).get("uri") or "")) if len(words.split()) > 1 else []
        best = next((p for p in plans if p.get("act") == "convert" and p.get("with") and p.get("sure")), None)
        finishing = re.match(r"^(?:que )?(?:esta noche )?(?:me )?(?:termin\w+|acab\w+|complet\w+|escrib\w+|sig\w+|revis\w+|corrig\w+|finish|complete|write|review)\b", said)
        if best is not None and not finishing:
            return self._tonight(best["with"], {"route": best["id"].removeprefix("route:"), "to": best.get("gives")}, words, best.get("gives_label"), not best.get("guessed"))
        sure = True
        if target is None:
            found = self.things(re.sub(r"^\w+\s+", "", fold(words)))
            if found:
                item = found[0][1]
                target = {"uri": item.uri or item.key, "title": item.title, "app": item.app, "app_name": item.app_name, "type": item.type, "kind": item.kind}
                sure = found[0][0] >= SEEN
            elif self.around.selected:
                target = self.around.selected[0]
        if target is None:
            return self.ask(c)
        bare = re.fullmatch(r"(?:que\s+)?(?:lo|la|me lo|se)?\s*(?:haz|haga|hagas|hazlo|dejalo|prepara|preparalo|ponlo)?(?:\s+\w{1,2})?", fold(words))
        self._tonight(target, None, "" if bare else words, None, sure)

    def _tonight(self, card: dict[str, Any], convert: Optional[dict[str, Any]], words: str, label: Optional[dict[str, str]], sure: bool) -> None:
        words = words[:1].upper() + words[1:]
        es, en = (f"Esta noche, {card['title']} en {label['es'].lower()}", f"Tonight, {card['title']} into {label['en'].lower()}") if label and convert else (f"Dejar para esta noche {card['title']}", f"Leave {card['title']} for tonight")
        self.add("night", es, en, with_=card, sure=sure, to=(convert or {}).get("to"), text=words,
                 start={"path": "/api/night/queue", "body": {"uri": card["uri"], "title": card["title"], **({"instruction": words} if words and not convert else {}), **({"convert": convert} if convert else {})}} if card.get("uri") else None)

    def ask(self, c: Clause, plan: Optional[dict[str, Any]] = None, plans: Iterable[dict[str, Any]] = (), sure: bool = True) -> None:
        text = c.text.strip(" .")
        could = [{"id": p["id"], "does": p["does"], "gives": p.get("gives")} for p in plans if p.get("act") == "convert" and p.get("sure")][:3]
        self.add("ask", "Preguntar a Faustus", "Ask Faustus", text=text, sure=sure, tool=(plan or {}).get("tool"), plans=could, with_=self.around.selected[0] if self.around.selected and _SELECTED.search(c.said) else None)


#: Words that end like «descártalo» and carry nothing.
_PLAIN = frozenset("vale sala hola tabla pala ala cola escala regla solo todo sigue pasa saca haz una la lo mesa".split())


def understand(text: str, around: Around) -> list[dict[str, Any]]:
    text = " ".join(str(text or "").split())
    if not text:
        return []
    steps = _Reader(text, around).read()
    # Several questions for Faustus in a row are one, as it was said.
    if len(steps) > 1 and all(s["do"] == "ask" for s in steps):
        steps = [{**steps[0], "text": text.strip(" .")}]
    return steps
