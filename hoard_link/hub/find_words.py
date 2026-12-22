"""Reading what somebody types to find something: «el pdf del seguro que me mandaron en otoño».

:func:`read` takes a text apart into the words that say what it is about, the type of thing, the apps, and when. All of
it leans, nothing filters: a wrong guess lowers a result, it never hides it. Spanish and English, any accents, any order.
Pure functions; the index (:mod:`find_index`) stores its words through the same :func:`stems`.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
import zlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from typing import Any, Iterable, Optional

from .. import dates as _dates
from ..text import fold

WORD = re.compile(r"[^\W_]+(?:[.,]\d+)*", re.UNICODE)

# ---------------------------------------------------------------------------------------------------------------- words
_ENDINGS = {end: 4 if len(end) >= 5 or end in ("ador", "ing", "ed") else 3 for end in (
    "amientos", "imientos", "amiento", "imiento", "aciones", "iciones", "uciones", "acion", "icion", "ucion", "adores", "adoras", "ador", "adora",
    "ariamos", "eriamos", "iriamos", "aremos", "eremos", "iremos", "abamos", "aramos", "ieramos", "iesemos", "iamos", "arian", "erian", "irian",
    "aron", "ieron", "ando", "iendo", "yendo", "aban", "abas", "aran", "eran", "iran", "aria", "iria", "ados", "adas", "idos", "idas",
    "ado", "ada", "ido", "ida", "aba", "ara", "ere", "are", "ire", "amos", "emos", "imos", "arse", "erse", "irse", "arlo", "erlo", "irlo",
    "ar", "er", "ir", "an", "en", "as", "es", "os", "io", "ia", "ios", "ias", "a", "e", "o", "i", "ing", "ed", "s")}
_LONGEST = max(map(len, _ENDINGS))
_BROKEN_IE, _BROKEN_UE, _DIGIT = re.compile(r"(?<=[^aeiougq])ie(?=[^aeiou])"), re.compile(r"(?<=[^aeiougq])ue(?=[^aeiou])"), re.compile(r"\d")


#: «Capítulo VII», «capítulo 7» and «capítulo siete» are one. «Un», «segundo» and «cuarto» are more than numbers: they stay words.
_NUMBERS = {w: str(n) for n, said in enumerate("""cero zero|uno one|dos two ii|tres three iii tercer tercero tercera third|cuatro four iv|cinco five quinto quinta fifth|seis six vi sexto sexta sixth
siete seven vii septimo septima seventh|ocho eight viii octavo octava eighth|nueve nine ix noveno novena ninth|diez ten decimo decima tenth|once eleven xi|doce twelve xii|trece thirteen xiii|catorce fourteen xiv
quince fifteen xv|dieciseis sixteen xvi|diecisiete seventeen xvii|dieciocho eighteen xviii|diecinueve nineteen xix|veinte twenty xx""".replace("\n", "|").split("|")) for w in said.split()}


#: What is stored depends on this: the index is made again when it changes.
VERSION = zlib.crc32(repr((sorted(_ENDINGS.items()), sorted(_NUMBERS.items()), _BROKEN_IE.pattern, _BROKEN_UE.pattern)).encode())


@lru_cache(maxsize=200_000)
def stem(word: str) -> str:
    """A folded word without its ending, so «mandaron», «mandado» and «mandó» are one. The same for what is stored and what
    is asked, so it does not have to be right, only the same."""
    number = _NUMBERS.get(word)
    if number:
        return number
    if len(word) < 4 or _DIGIT.search(word):
        return word
    root = word
    if root.endswith("ces"):
        return root[:-3] + "z"
    for size in range(min(_LONGEST, len(root) - 3), 0, -1):              # the longest ending it has
        least = _ENDINGS.get(root[-size:])
        if least and len(root) - size >= least:
            root = root[:-size]
            break
    if len(root) > 3 and ("ie" in root or "ue" in root):     # miente / mentir, cuento / contar
        root = _BROKEN_UE.sub("o", _BROKEN_IE.sub("e", root, count=1), count=1)
    return root


_ACCENTS = re.compile("[̀-ͯ]+")


def low(text: Any) -> str:
    """A text in lower case without accents, fast (its length may change)."""
    s = str(text or "")
    return s.lower() if s.isascii() else _ACCENTS.sub("", unicodedata.normalize("NFKD", s)).casefold()


def words(text: Any) -> list[str]:
    return WORD.findall(low(text))


def stems(text: Any) -> str:
    """A text as its stems with a space at each side, so a word is found with ``" x " in it``."""
    return " " + " ".join([stem(w) for w in words(text)]) + " "


STOP = frozenset(fold(w) for w in """
a al ante aquel aquella aquellas aquello aquellos aqui algo alguien algun alguna algunas alguno algunos bajo cabe cada casi como con contra cual cuales cuando
cuanto cuanta cuantos cuantas de del desde donde dos e el ella ellas ello ellos en entre era eran eres es esa esas ese eso esos esta estaba estaban estan este esto estos estoy
estas etc fue fueron ha habia habian han has hasta hay he hemos hice hizo iba iban ir la las le les lo los mas me mi mia mio mis mucho muy nada ni no nos nosotros nuestra nuestro o os otra
otro para pero poco por porque pues que quien quienes se sea ser si sido sin sobre solo son soy su sus suya suyo tal tambien tan te tengo tenia tiene tienen todo todos toda todas tu tus tuve u un una
unas uno unos va van voy vamos y ya yo
busca buscar buscame busco encuentra encuentrame encontrar dame ensename enseña muestra muestrame abre abreme quiero necesito aquel tema cosa cosas lo llamaba llama decia dice ponia pone salia sale
guarde guarda guardado tenia vi vimos leí lei hable hablamos hablé cual sitio
the an and are at be by can did do does find for from had has have how i in is it its my of on or our show that this those to was we were what when where which who with you your me give open search some about
""".split())

#: Words people use for the same everyday thing. The first is worth as much as the rest.
_SAME = """
factura recibo|seguro poliza|coche auto automovil vehiculo|piso vivienda apartamento casa|alquiler arrendamiento|movil telefono smartphone|ordenador pc computadora portatil
cumple cumpleanos|gym gimnasio|bici bicicleta|tele television televisor|peli pelicula|nevera frigorifico|cascos auriculares|medico doctor doctora dra|trabajo empleo curro|sueldo salario nomina
multa sancion|mail correo email|clave contrasena password|foto imagen fotografia|video videoclip grabacion|cuento relato historia|libro novela|gata gato|perra perro|bebe nino|padre papa|madre mama
hermana hermano|abuela abuelo|jefe jefa encargado|casero arrendador|vacaciones viaje escapada|billete entrada pasaje|hotel alojamiento|pieza modelo figura|presupuesto precio oferta|reunion llamada junta
acta minuta|analisis analitica|tornillo tornilleria|cargador adaptador|grafica gpu|bateria pila|luz electricidad electrico|basura residuos|dinero importe|examen prueba|apuntes notas|resumen sintesis|cv curriculum
invoice bill receipt|insurance policy|car vehicle|phone mobile|photo picture image|meeting call|flat apartment|trip travel holiday|fridge refrigerator|movie film|job work
"""
_ALIKE: dict[str, tuple[str, ...]] = {}
for _group in re.split(r"[|\n]", _SAME.strip()):
    _roots = tuple(dict.fromkeys(stem(w) for w in _group.split()))
    for _root in _roots:
        _ALIKE[_root] = tuple(dict.fromkeys((*_ALIKE.get(_root, ()), *(r for r in _roots if r != _root))))
_ALIKE[stem("cumpleanos")] = ()                    # what a contract «cumple» is no birthday; who says «el cumple» still finds the whole word

#: Short names people use: «Javi» is written Javier in the contract.
_NAMES = """javi javier|paco francisco fran curro|pepe jose|nacho ignacio|rafa rafael|dani daniel|alex alejandro alejandra|manu manuel manolo|lola dolores|concha concepcion|pili pilar|tere teresa|mari maria|merche mercedes
quique enrique|santi santiago|toni antonio|juanma juan|guille guillermo|edu eduardo|gabi gabriel gabriela|isa isabel|cris cristina|patri patricia|sergi sergio|migue miguel|vero veronica|charo rosario|nando fernando|susi susana"""
for _group in re.split(r"[|\n]", _NAMES):
    _first, *_rest = _group.split()
    for _name in _rest:
        _ALIKE[stem(_first)] = tuple(dict.fromkeys((*_ALIKE.get(stem(_first), ()), stem(_name))))
        _ALIKE[stem(_name)] = tuple(dict.fromkeys((*_ALIKE.get(stem(_name), ()), stem(_first))))

#: Who somebody is, as it may be written in their contact.
RELATIONS = frozenset(stem(w) for w in """hermana hermano madre padre mama papa abuela abuelo tia tio prima primo hija hijo mujer marido novia novio pareja suegra suegro cunada cunado
sobrina sobrino jefa jefe casero casera vecina vecino amiga amigo companera companero abogada abogado gestor gestora asesor asesora medico medica dentista fisio fisioterapeuta psicologa psicologo profesora profesor
tutora tutor clienta cliente electricista fontanero mecanico veterinaria veterinario contable sister brother mother father boss landlord neighbour friend lawyer doctor dentist teacher client accountant""".split())

# ---------------------------------------------------------------------------------------------------------------- types
#: Words that name a type of thing: ``{word: {type: how much}}``, as they are written: by their stems «pago» would be a page. The kinds of
#: each app add their own labels.
_TYPE_WORDS = {
    "document": "documento document papel papeles pdf docx word escrito archivo fichero file", "text": "texto text nota apunte borrador draft escena capitulo fragmento scene chapter", "quote": "cita frase pasaje quote",
    "deck": "presentacion presentation diapositiva diapositivas slides powerpoint pptx charla deck", "table": "tabla hoja excel xlsx csv datos dataset table spreadsheet",
    "image": "foto fotos imagen imagenes fotografia captura pantallazo dibujo photo picture image screenshot", "audio": "audio grabacion voz podcast recording sound",
    "video": "video videoclip clip pelicula corto film", "mesh": "pieza stl 3mf figura modelo impreso imprimi 3d part mesh", "page": "web pagina articulo page article website blog",
    "link": "enlace link url", "recipe": "receta recipe plato cocinar", "contact": "contacto persona telefono contact", "expense": "gasto pago pague cobro costo coste compra expense payment paid cost",
    "deadline": "plazo vencimiento cita caduca deadline", "task": "tarea pendiente recordatorio task todo", "character": "personaje character protagonista", "place": "lugar mapa place map viaje trip",
    "product": "pedido paquete envio order parcel shipment", "game": "juego partida game videojuego", "card": "tarjetas cards flashcards", "item": "objeto trasto item",
    "design": "diseno lienzo design mockup", "miniapp": "miniapp app aplicacion herramienta tool", "style": "paleta colores palette tipografia", "code": "codigo programa script code",
}
TYPE_WORDS: dict[str, dict[str, float]] = {}
for _type, _said in _TYPE_WORDS.items():
    for _word in _said.split():
        for _form in (_word, _word + "s", _word + "es"):
            TYPE_WORDS.setdefault(_form, {})[_type] = 1.0
FORMATS = {w: w for w in "pdf docx epub pptx xlsx csv stl 3mf glb png jpg svg mp3 wav mp4 markdown".split()} | {"word": "docx", "excel": "xlsx", "powerpoint": "pptx"}


# ----------------------------------------------------------------------------------------------------------------- when
@dataclass
class When:
    """A stretch of days somebody meant, and the words that said it."""
    since: date
    until: date
    said: str
    start: int = 0
    end: int = 0

    def fit(self, day: Optional[date]) -> float:
        """1 inside, falling with the distance: people miss dates by a little."""
        if day is None:
            return 0.0
        off = (self.since - day).days if day < self.since else (day - self.until).days if day > self.until else 0
        return 0.5 ** (off / (6.0 + 0.35 * ((self.until - self.since).days + 1)))


_N = {**_dates._NUMBER_WORDS, "unos": 3, "unas": 3, "varios": 3, "varias": 3, "few": 3, "couple": 2, "par": 2}
_UNITS = {"dia": 1, "day": 1, "semana": 7, "week": 7, "mes": 30, "month": 30, "ano": 365, "year": 365}
_SEASONS = {"primavera": (3, 21, 6, 20), "spring": (3, 21, 6, 20), "verano": (6, 21, 9, 22), "summer": (6, 21, 9, 22), "otono": (9, 22, 12, 20), "autumn": (9, 22, 12, 20),
            "fall": (9, 22, 12, 20), "invierno": (12, 21, 3, 20), "winter": (12, 21, 3, 20), "navidad": (12, 18, 1, 7), "navidades": (12, 18, 1, 7), "christmas": (12, 18, 1, 7)}
_MONTH = "|".join(sorted((a for lang in ("es", "en") for names in _dates.MONTHS[lang] for a in names if len(a) > 3 or a in ("may",)), key=len, reverse=True))
_DAY = "|".join(_dates.WEEKDAYS["es"][i][0] for i in range(7)) + "|" + "|".join(_dates.WEEKDAYS["en"][i][0] for i in range(7))
_YEAR = r"(?:\s+(?:de\s+|del\s+|of\s+)?((?:19|20)\d\d)|\s+(pasad[oa]|anterior|last))?"
_RX_AGO = re.compile(r"\bhace\s+(?:como\s+|unos\s+|unas\s+)?(?:un\s+)?(\d+|[a-z]+)\s+(?:de\s+)?(dia|semana|mes|ano)(?:e?s)?\b|\b(?:a\s+)?(\d+|[a-z]+)\s+(?:of\s+)?(day|week|month|year)s?\s+ago\b")
_RX_SEASON = re.compile(r"\b(?:(last)\s+)?(?:(?:en|el|la|este|esta|del|de|in|this|the)\s+)*(" + "|".join(_SEASONS) + r")" + _YEAR + r"\b")
_RX_MONTH = re.compile(r"\b(?:(last)\s+)?((?:(?:a\s+)?(?:principios|primeros|mediados|finales|fines|ultimos)\s+de|early|mid|late)\s+)?(?:(?:en|el|de|del|in|of)\s+)?(?:mes\s+de\s+)?(" + _MONTH + r")" + _YEAR + r"\b")
_RX_NEAR = (
    (re.compile(r"\bantes\s+de\s+ayer\b|\banteayer\b|\bantier\b"), lambda d: (d - timedelta(2), d - timedelta(2))),
    (re.compile(r"\bayer\b|\byesterday\b|\banoche\b"), lambda d: (d - timedelta(1), d - timedelta(1))),
    (re.compile(r"\bhoy\b|\btoday\b|\besta\s+(?:manana|tarde|noche)\b"), lambda d: (d, d)),
    (re.compile(r"\besta\s+semana\b|\bthis\s+week\b"), lambda d: (d - timedelta(d.weekday()), d + timedelta(6 - d.weekday()))),
    (re.compile(r"\b(?:la\s+)?semana\s+(?:pasada|anterior)\b|\blast\s+week\b"), lambda d: (d - timedelta(d.weekday() + 7), d - timedelta(d.weekday() + 1))),
    (re.compile(r"\b(?:la\s+)?semana\s+que\s+viene\b|\bproxima\s+semana\b|\bnext\s+week\b"), lambda d: (d + timedelta(7 - d.weekday()), d + timedelta(13 - d.weekday()))),
    (re.compile(r"\b(?:el\s+)?(?:fin\s+de\s+semana|finde)(?:\s+pasado)?\b|\b(?:last\s+)?weekend\b"), lambda d: (d - timedelta(d.weekday() + 2), d - timedelta(d.weekday() + 1))),
    (re.compile(r"\beste\s+mes\b|\bthis\s+month\b"), lambda d: (d.replace(day=1), d)),
    (re.compile(r"\b(?:el\s+)?mes\s+(?:pasado|anterior)\b|\blast\s+month\b"), lambda d: ((d.replace(day=1) - timedelta(1)).replace(day=1), d.replace(day=1) - timedelta(1))),
    (re.compile(r"\beste\s+ano\b|\bthis\s+year\b"), lambda d: (d.replace(month=1, day=1), d)),
    (re.compile(r"\b(?:el\s+)?ano\s+(?:pasado|anterior)\b|\blast\s+year\b"), lambda d: (date(d.year - 1, 1, 1), date(d.year - 1, 12, 31))),
    (re.compile(r"\bhace\s+(?:muy\s+)?(?:poco|nada)\b|\bultimamente\b|\brecently\b|\bestos\s+dias\b|\bel\s+otro\s+dia\b|\bthe\s+other\s+day\b"), lambda d: (d - timedelta(14), d)),
    (re.compile(r"\bhace\s+(?:mucho|tiempo|siglos)\b|\blong\s+ago\b"), lambda d: (d - timedelta(2200), d - timedelta(240))),
)
_RX_WEEKDAY = re.compile(r"\b(?:el|del|on|last)\s+(" + _DAY + r")(?:\s+pasado)?\b")
_RX_IN_YEAR = re.compile(r"\b(?:(?:en|de|del|in|from)\s+)((?:19|20)\d\d)\b")


def _back(month: int, day: int, today: date) -> int:
    """The year of the last time that day came."""
    return today.year if (month, day) <= (today.month, today.day) else today.year - 1


def read_when(folded: str, today: date) -> Optional[When]:
    """The stretch of time a folded text names, the first way that fits."""
    for pattern, stretch in _RX_NEAR:
        found = pattern.search(folded)
        if found:
            return When(*stretch(today), found.group().strip(), found.start(), found.end())
    found = _RX_AGO.search(folded)
    if found:
        number, unit = (found.group(1), found.group(2)) if found.group(2) else (found.group(3), found.group(4))
        count = int(number) if number.isdigit() else _N.get(number)
        if count:
            middle = today - timedelta(days=count * _UNITS[unit])
            around = timedelta(days=max(0, round(count * _UNITS[unit] * 0.2)) if unit not in ("dia", "day") else count // 5)
            return When(middle - around, middle + around, found.group().strip(), found.start(), found.end())
    for hit in _dates.find_dates(folded, today=today):
        return When(hit.date - timedelta(1), hit.date + timedelta(1), hit.text, hit.start, hit.end)
    found = _RX_SEASON.search(folded)
    if found:
        m1, d1, m2, d2 = _SEASONS[found.group(2)]
        year = int(found.group(3)) if found.group(3) else _back(m1, d1, today)
        since = date(year, m1, d1)
        if (found.group(4) or found.group(1)) and not found.group(3) and since <= today <= date(year + (m2 < m1), m2, d2):
            year -= 1                                                  # «el otoño pasado», said in autumn
        return When(date(year, m1, d1), date(year + (m2 < m1), m2, d2), found.group().strip(), found.start(), found.end())
    found = _RX_MONTH.search(folded)
    if found:
        month = _dates.month_number(found.group(3))
        year = int(found.group(4)) if found.group(4) else _back(month, 1, today)
        if (found.group(5) or found.group(1)) and not found.group(4) and (month, year) == (today.month, today.year):
            year -= 1
        last = calendar.monthrange(year, month)[1]
        part = found.group(2) or ""
        first, end = (1, 10) if re.search("princ|prim|early", part) else (10, 20) if re.search("med|mid", part) else (20, last) if re.search("fin|ult|late", part) else (1, last)
        return When(date(year, month, first), date(year, month, end), found.group().strip(), found.start(), found.end())
    found = _RX_WEEKDAY.search(folded)
    if found:
        back = (today.weekday() - _dates.weekday_number(found.group(1))) % 7 or 7
        return When(today - timedelta(back), today - timedelta(back), found.group().strip(), found.start(), found.end())
    found = _RX_IN_YEAR.search(folded)
    if found and int(found.group(1)) <= today.year:
        return When(date(int(found.group(1)), 1, 1), date(int(found.group(1)), 12, 31), found.group().strip(), found.start(), found.end())
    return None


# ------------------------------------------------------------------------------------------------------------- the whole
@dataclass
class Term:
    """A word asked for: ``ways`` are the stems that answer it, each with how much it is worth."""
    word: str
    root: str
    weight: float = 1.0
    ways: dict[str, float] = field(default_factory=dict)
    prefix: str = ""                                           # still being typed


@dataclass
class Asked:
    text: str
    terms: list[Term] = field(default_factory=list)
    types: dict[str, float] = field(default_factory=dict)
    kinds: dict[tuple[str, str], float] = field(default_factory=dict)
    formats: list[str] = field(default_factory=list)
    apps: dict[str, float] = field(default_factory=dict)
    when: Optional[When] = None
    latest: bool = False                                       # «la última factura»
    meaning: str = ""                                          # what the encoder is given


_RX_LATEST = re.compile(r"\b(?:ultim[oa]s?|mas\s+recientes?|latest|newest|most\s+recent)\b")


def read(text: Any, today: date, *, apps: Optional[dict[str, Iterable[str]]] = None, kinds: Optional[dict[str, dict[tuple[str, str], str]]] = None) -> Asked:
    """``apps`` is ``{id: names}`` and ``kinds`` ``{word of a label: {(app, kind): type}}``, both from the manifests."""
    raw = " ".join(str(text or "").split())[:300]
    typing = bool(raw) and not str(text).endswith((" ", ".", ",", "?"))
    folded = fold(raw)
    asked = Asked(raw, when=read_when(folded, today), latest=bool(_RX_LATEST.search(folded)))
    names = {fold(n): app for app, all_names in (apps or {}).items() for n in all_names if n}
    found = [(m.group(), m.start(), m.end()) for m in WORD.finditer(folded)]
    spoken = []
    for n, (word, start, end) in enumerate(found):
        root, weight = stem(word), 1.0
        in_when = asked.when is not None and asked.when.start <= start and end <= asked.when.end
        if word in names and not in_when:
            before = found[n - 1][0] if n else ""
            asked.apps[names[word]] = 1.0 if before in ("en", "in", "de", "del", "from", "app", "hoard") or len(found) == 1 else 0.5
            weight = 0.35
        for type_, much in TYPE_WORDS.get(word, {}).items():
            # «La foto de los perros» asks for a photo; «el plan de la foto» only mentions one.
            asked.types[type_] = max(asked.types.get(type_, 0.0), much if all(w in STOP for w, _, _ in found[:n]) else much / 3)
            weight = min(weight, 0.45)
        for place, _type in (kinds or {}).get(word, {}).items():
            asked.kinds[place] = 1.0
            weight = min(weight, 0.45)
        if word in FORMATS:
            asked.formats.append(FORMATS[word])
        if in_when:
            weight = 0.35 if len(word) > 3 and not word.isdigit() and word not in STOP else 0.0
        elif _RX_LATEST.fullmatch(word):
            weight = 0.1
        if word in STOP or weight == 0.0 or (len(word) < 2 and not word.isdigit()):
            continue
        spoken.append(Term(word, root, weight))
    seen: dict[str, Term] = {}
    for term in spoken:
        if term.root not in seen:
            term.ways = {term.root: 1.0, **{other: 0.7 for other in _ALIKE.get(term.root, ())}}
            seen[term.root] = term
    asked.terms = list(seen.values())
    if typing and asked.terms and found and asked.terms[-1].word == found[-1][0] and len(found[-1][0]) >= 3:
        asked.terms[-1].prefix = found[-1][0]
    kept = raw
    if asked.when and asked.when.end > asked.when.start:
        kept = raw[:asked.when.start] + " " + raw[asked.when.end:]
    asked.meaning = " ".join(kept.split()) or raw
    return asked


_EAR = (("sch", "s"), ("sh", "s"), ("ph", "f"), ("th", "t"), ("ck", "k"), ("qu", "k"), ("gue", "ge*"), ("gui", "gi*"), ("ch", "x"), ("ll", "y"), ("wh", "w"), ("ge", "je"), ("gi", "ji"),
        ("je*", "ge"), ("ji*", "gi"), ("ce", "se"), ("ci", "si"), ("z", "s"), ("ks", "x"), ("c", "k"), ("q", "k"), ("v", "b"), ("w", "u"), ("h", ""), ("*", ""))


@lru_cache(maxsize=100_000)
def ear(word: str) -> str:
    """How a folded word sounds to a Spanish ear: «Fidias» and Phidias, «Bitrubius» and Vitruvius are the same."""
    for a, b in _EAR:
        word = word.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", word[:-1] + "i" if word.endswith("y") else word)


def near_misses(word: str) -> set[str]:
    """Every string one slip away: a letter missing, extra, changed or swapped with the next. A short word has too many
    neighbours that are words of their own («sart» is not «cart»): of five letters none is changed, of fewer nothing is."""
    if len(word) < 5:
        return set()
    letters = "abcdefghijklmnopqrstuvwxyz"
    cuts = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    out = {a + b[1:] for a, b in cuts if b} | {a + b[1] + b[0] + b[2:] for a, b in cuts if len(b) > 1} | {a + c + b for a, b in cuts for c in letters}
    if len(word) > 5:
        out |= {a + c + b[1:] for a, b in cuts if b for c in letters}
    out.discard(word)
    return out


__all__ = ["Asked", "RELATIONS", "STOP", "Term", "When", "ear", "low", "near_misses", "read", "read_when", "stem", "stems", "words"]
