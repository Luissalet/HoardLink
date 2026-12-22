"""Reading what somebody orders: «haz el arte de este personaje, su modelo 3D y una figura a partir del modelo».

:func:`read` turns a sentence and the things in front of it into **wants** (what has to come out, in order), what each one
says it comes from, the measures it gives and the details nothing may lose. No model is needed and nothing here knows an
app: the words are those of the closed vocabulary of materials (:data:`NOUNS`), plus the names every installed app gives to
its own things in its manifest (``things[].label`` and, when it wants more, ``things[].words``), so the things of a new
app can be ordered by name from the day it is installed.

:func:`merge` takes the same reading made by a language model, when there is one, and keeps what it adds.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from ..fam_materials import is_type, label_of, split_type


def fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "")) if not unicodedata.combining(c)).lower()


@dataclass(frozen=True)
class Noun:
    say: tuple[str, ...]                   # folded, singular
    type: str                              # the material it is ordered as
    es: str
    en: str
    made_from: tuple[str, ...] = ()        # a render is the picture of a model; empty: of whatever there is
    refs: tuple[str, ...] = ()             # the materials it may name when it says where something comes from
    source: bool = False                   # it normally says where something comes from («este capítulo»)
    printable: bool = False
    kind: str = ""                         # app/kind, when the word is an app's own


def _n(say: str, type_: str, es: str, en: str, **more: Any) -> Noun:
    return Noun(tuple(s.strip() for s in say.split("|")), type_, es, en, **more)


NOUNS: tuple[Noun, ...] = (
    _n("render|renderizado|rendering", "image", "Render", "Render", made_from=("mesh",)),
    _n("hoja de personaje|hoja del personaje|character sheet|model sheet", "image", "Hoja de personaje", "Character sheet", made_from=("character",)),
    _n("retrato|portrait", "image", "Retrato", "Portrait", made_from=("character", "contact")),
    _n("portada|cubierta|book cover|cover", "image", "Portada", "Cover"),
    _n("cartel|poster|afiche", "image", "Cartel", "Poster"),
    _n("arte conceptual|concept art|arte|artwork|art|ilustracion|illustration|lamina|dibujo|drawing", "image", "Arte", "Art"),
    _n("imagen|image|foto|photo|fotografia|picture", "image", "Imagen", "Picture"),
    _n("trailer|teaser", "video", "Tráiler", "Trailer"),
    _n("video|clip|animacion|animation|corto|cortometraje|short film|pelicula|movie", "video", "Vídeo", "Video"),
    _n("figura|figurita|figurine|figure|estatuilla|statuette", "mesh", "Figura", "Figure", made_from=("mesh",), printable=True),
    _n("maqueta|scale model|relief map|diorama", "mesh", "Maqueta", "Scale model", made_from=("place", "image"), printable=True),
    _n("modelo 3d|3d model|modelo tridimensional|malla|mesh|escultura|sculpture|busto|bust|modelo|model", "mesh", "Modelo 3D", "3D model"),
    _n("pieza|part|stl", "mesh", "Pieza", "Part", source=True),
    _n("gancho|soporte|bisagra|percha|colgador|abrazadera|llavero|engranaje|escuadra|hook|bracket|hinge|hanger|clamp|keychain|gear", "mesh", "Pieza", "Part", printable=True),
    _n("trabajo de impresion|print job|gcode|laminado", "print", "Impresión", "Print job", made_from=("mesh",)),
    _n("presentacion|presentation|diapositiva|slide|deck", "deck", "Presentación", "Presentation"),
    _n("informe|report|memoria", "document", "Informe", "Report"),
    _n("libro|book|ebook|epub", "document", "Libro", "Book"),
    _n("documento|document|pdf", "document", "Documento", "Document"),
    _n("acta|minutes", "text", "Acta", "Minutes", made_from=("audio", "video", "text")),
    _n("resumen|summary|sinopsis|synopsis", "text", "Resumen", "Summary"),
    _n("transcripcion|transcript", "text", "Transcripción", "Transcript", made_from=("audio", "video")),
    _n("guion|script", "text", "Guion", "Script"),
    _n("descripcion|description|texto|text", "text", "Texto", "Text"),
    _n("tabla|table|hoja de calculo|spreadsheet", "table", "Tabla", "Table"),
    _n("audiolibro|audiobook|narracion|narration|locucion", "audio", "Narración", "Narration", made_from=("text", "document")),
    _n("musica|music|cancion|song|banda sonora|soundtrack", "audio", "Música", "Music"),
    _n("audio|podcast", "audio", "Audio", "Audio"),
    _n("voz|voice", "voice", "Voz", "Voice"),
    _n("pagina web|web page|sitio web|website|web|escaparate", "page", "Página web", "Web page"),
    _n("ficha de venta|ficha de producto|ficha|listing", "product", "Ficha", "Listing"),
    _n("tarjeta de estudio|flashcard|study card|examen|exam|quiz", "card", "Tarjetas de estudio", "Study cards"),
    _n("receta|recipe", "recipe", "Receta", "Recipe", source=True),
    _n("plazo|deadline", "deadline", "Plazos", "Deadlines"),
    _n("tarea|task", "task", "Tareas", "Tasks"),
    # what things are usually called when they are where something comes from
    _n("personaje|character", "character", "Personaje", "Character", source=True),
    _n("capitulo|chapter|escena|scene|relato|cuento|story|novela|novel|manuscrito|manuscript", "text", "Capítulo", "Chapter", source=True, refs=("text", "document")),
    _n("reunion|meeting|grabacion|recording|entrevista|interview", "audio", "Reunión", "Meeting", source=True, refs=("audio", "video", "text")),
    _n("mapa|map", "place", "Mapa", "Map", source=True, refs=("image", "place")),
    _n("viaje|trip|ruta|route|lugar|place|sitio", "place", "Viaje", "Trip", source=True),
    _n("coleccion|collection|carpeta|folder", "data", "Colección", "Collection", source=True, refs=("mesh", "image", "data")),
    _n("pasaje|passage|cita|quote|nota|note", "quote", "Pasaje", "Passage", source=True, refs=("quote", "text")),
    _n("articulo|article|pagina|page", "page", "Artículo", "Article", source=True, refs=("page", "link", "text")),
    _n("datos|data", "table", "Datos", "Data", source=True, refs=("table", "data")),
)

#: What makes a model one to print, said after it.
PRINTABLE = re.compile(r"\b(para imprimir(?:la|lo|las|los)?|imprimibles?|en 3mf|en stl|printable|to print|for printing|ready to print)\b")
FORMATS = {"pdf": ("document", "pdf"), "epub": ("document", "epub"), "docx": ("document", "docx"), "word": ("document", "docx"), "pptx": ("deck", "pptx"),
           "powerpoint": ("deck", "pptx"), "png": ("image", "png"), "mp4": ("video", "mp4"), "mp3": ("audio", "mp3"), "wav": ("audio", "wav"),
           "3mf": ("mesh", "3mf"), "stl": ("mesh", "stl"), "glb": ("mesh", "glb"), "csv": ("table", "csv"), "xlsx": ("table", "xlsx"), "excel": ("table", "xlsx")}
NUMBERS = {"un": 1, "una": 1, "uno": 1, "a": 1, "an": 1, "one": 1, "dos": 2, "two": 2, "tres": 3, "three": 3, "cuatro": 4, "four": 4, "cinco": 5, "five": 5,
           "seis": 6, "six": 6, "siete": 7, "seven": 7, "ocho": 8, "eight": 8, "nueve": 9, "nine": 9, "diez": 10, "ten": 10, "doce": 12, "twelve": 12,
           "quince": 15, "fifteen": 15, "veinte": 20, "twenty": 20, "treinta": 30, "thirty": 30}
#: name, words (folded, masculine singular), hue range in degrees (None for the greys), least saturation, value range
COLOURS: tuple[tuple[str, tuple[str, ...], Optional[tuple[float, float]], float, tuple[float, float]], ...] = (
    ("red", ("rojo", "carmesi", "escarlata", "granate", "red", "crimson", "scarlet"), (345.0, 14.0), 0.42, (0.22, 1.0)),
    ("orange", ("naranja", "orange"), (15.0, 40.0), 0.5, (0.45, 1.0)),
    ("yellow", ("amarillo", "yellow", "dorado", "gold", "golden"), (41.0, 68.0), 0.4, (0.45, 1.0)),
    ("green", ("verde", "green", "esmeralda", "emerald"), (69.0, 170.0), 0.25, (0.15, 1.0)),
    ("blue", ("azul", "blue", "turquesa", "turquoise", "celeste"), (171.0, 255.0), 0.28, (0.15, 1.0)),
    ("purple", ("morado", "violeta", "purpura", "purple", "violet"), (256.0, 310.0), 0.22, (0.15, 1.0)),
    ("pink", ("rosa", "pink", "fucsia", "magenta"), (311.0, 344.0), 0.2, (0.5, 1.0)),
    ("brown", ("marron", "castano", "brown"), (10.0, 45.0), 0.25, (0.15, 0.6)),
    ("black", ("negro", "black"), None, 0.0, (0.0, 0.2)),
    ("white", ("blanco", "white"), None, 0.0, (0.86, 1.0)),
    ("grey", ("gris", "grey", "gray", "plateado", "silver"), None, 0.0, (0.3, 0.75)),
)
_COLOUR_WORDS = {w: name for name, words, *_ in COLOURS for w in words}
_ENGLISH_COLOURS = {"red", "crimson", "scarlet", "blue", "turquoise", "green", "emerald", "yellow", "black", "white", "grey", "gray", "purple", "violet", "pink", "brown", "golden",
                    "gold", "silver", "orange"}

_FROM = (r"a partir de|a partir del|partiendo de|partiendo del|basad[oa]s? en|usando|sacad[oa]s? de|based on|starting from|made from|out of|using|from|desde")
_LINK = r"de|del|con|sobre|para|of|with|for|about|al|a"
_THIS = r"este|esta|esto|estos|estas|ese|esa|eso|esos|esas|dicho|dicha|dichos|dichas|this|that|these|those"
_THE = r"el|la|los|las|the|mi|mis|tu|tus|su|sus|my|your|his|her|its|their"
_AN = r"un|una|unos|unas|a|an|some|otro|otra|another"
_NUM = "|".join(NUMBERS)
_EACH = re.compile(r"\b(cada un[oa]|cada|por pieza|una por|uno por|each|every|per piece|one per)\b")
_TOKEN = re.compile(r"[a-z0-9ñ]+")


@dataclass
class Mention:
    start: int
    end: int                               # characters of the folded text
    noun: Noun
    text: str
    plural: bool = False
    role: str = "want"                     # "want", "ref", "form" («la escena en vídeo»), "same" («un clip de vídeo») or "goal"
    strong: bool = False                   # «a partir de…»
    this: bool = False                     # «este…», «esos…»


@dataclass
class Want:
    noun: Noun
    words: str                             # what was said about it
    count: int = 1
    plural: bool = False
    each: bool = False                     # one for every thing in front
    printable: bool = False
    format: str = ""                       # type/format asked for («en PDF»)
    refs: list[dict[str, Any]] = field(default_factory=list)      # {want: i} | {types, noun, words, strong}
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def to(self) -> str:
        """The material or the kind it is ordered as."""
        return self.format or self.noun.kind or self.noun.type


@dataclass
class Reading:
    text: str
    wants: list[Want]
    refs: list[dict[str, Any]]             # what the sentence says things come from, with no want of its own
    params: dict[str, Any]
    details: list[dict[str, Any]]          # {text, colour?, of?}
    lang: str
    by: str = "words"


def _singulars(token: str) -> tuple[str, ...]:
    out = [token]
    if token.endswith("ces") and len(token) > 4:
        out.append(token[:-3] + "z")
    if token.endswith("es") and len(token) > 4:
        out.append(token[:-2])
    if token.endswith("s") and len(token) > 3:
        out.append(token[:-1])
    return tuple(out)


def own_nouns(apps: Iterable[Any]) -> list[Noun]:
    """The words of the installed apps for their own things. ``apps`` have ``id`` and ``family`` (or are such rows)."""
    out, common = [], {s for n in NOUNS for s in n.say}
    for app in apps:
        app_id = app.get("id") if isinstance(app, dict) else getattr(app, "id", "")
        family = (app.get("family") if isinstance(app, dict) else getattr(app, "family", None)) or {}
        materials = family.get("materials") if isinstance(family, dict) else None
        for row in (materials.get("things") if isinstance(materials, dict) else None) or []:
            if not isinstance(row, dict) or not is_type(row.get("type")) or not isinstance(row.get("label"), dict):
                continue
            label, more = row["label"], row.get("words") if isinstance(row.get("words"), dict) else {}
            says = []
            for lang in ("es", "en"):
                extra = more.get(lang) if isinstance(more.get(lang), list) else []
                says += [" ".join(_TOKEN.findall(fold(w))) for w in [label.get(lang), *extra] if isinstance(w, str)]
            says = tuple(dict.fromkeys(s for s in says if len(s) > 2 and s not in common))
            if says:
                out.append(Noun(says, split_type(row["type"])[0], str(label.get("es")), str(label.get("en")), kind=f"{app_id}/{row.get('kind')}"))
    return out


class _Lexicon:
    def __init__(self, nouns: Iterable[Noun]):
        self.by_first: dict[str, list[tuple[tuple[str, ...], Noun]]] = {}
        for noun in nouns:
            for say in noun.say:
                parts = tuple(say.split())
                self.by_first.setdefault(parts[0], []).append((parts, noun))
        for rows in self.by_first.values():
            rows.sort(key=lambda r: (-len(r[0]), bool(r[1].kind)))

    def at(self, tokens: list[re.Match[str]], i: int) -> Optional[tuple[int, Noun, bool]]:
        best: Optional[tuple[int, Noun, bool]] = None
        for first in _singulars(tokens[i].group()):
            for parts, noun in self.by_first.get(first, ()):
                if i + len(parts) <= len(tokens) and all(p in _singulars(tokens[i + k].group()) for k, p in enumerate(parts)):
                    if best is None or len(parts) > best[0]:
                        best = len(parts), noun, any(tokens[i + k].group() != p for k, p in enumerate(parts))
                    break
        return best


def _numbers(text: str) -> dict[str, Any]:
    """Measures said anywhere: size, length, how many slides."""
    out: dict[str, Any] = {}
    number = r"(?:(\d+(?:[.,]\d+)?)\s*|\b(" + "|".join(k for k in NUMBERS if len(k) > 2) + r")\s+)"
    for m in re.finditer(number + r"(mm|milimetros?|cm|centimetros?|m|metros?|inch(?:es)?|pulgadas?|segundos?|s|seg|seconds?|min|minutos?|minutes?|"
                                  r"diapositivas?|slides?|paginas?|pages?)\b", text):
        amount, unit = float(m.group(1).replace(",", ".")) if m.group(1) else float(NUMBERS[m.group(2)]), m.group(3)
        if unit.startswith(("mm", "mili")):
            out.setdefault("size_mm", amount)
        elif unit.startswith(("cm", "centi")):
            out.setdefault("size_mm", amount * 10)
        elif unit in ("m", "metro", "metros"):
            out.setdefault("size_mm", amount * 1000)
        elif unit.startswith(("inch", "pulg")):
            out.setdefault("size_mm", round(amount * 25.4, 1))
        elif unit.startswith("s") and not unit.startswith("slide"):
            out.setdefault("duration_s", amount)
        elif unit.startswith("min"):
            out.setdefault("duration_s", amount * 60)
        elif unit.startswith(("diap", "slide")):
            out.setdefault("slides", int(amount))
        else:
            out.setdefault("pages", int(amount))
    if re.search(r"\b(en ingles|in english)\b", text):
        out["lang"] = "en"
    elif re.search(r"\b(en (?:castellano|espanol)|in spanish)\b", text):
        out["lang"] = "es"
    return out


def details_in(words: str) -> list[dict[str, Any]]:
    """What must not be lost: «vestido rojo», «con la cicatriz en la ceja», «sin sombrero». A colour can be looked for later."""
    out, seen = [], set()
    plain = fold(words)

    def add(start: int, end: int, **more: Any) -> None:
        text = " ".join(words[start:end].split()).strip(" ,.;:")
        if text and fold(text) not in seen:
            seen.add(fold(text))
            out.append({"text": text, "at": [start, end], **more})
    skip = {"en", "y", "e", "and", "in", "the", "el", "la", "de", "a", "un", "una", "que", "con", "mas", "muy", "more", "with", "is", "es", "son", "are"}
    for m in re.finditer(r"[a-z0-9ñ]+", plain):
        colour = next((_COLOUR_WORDS[c] for c in (*_singulars(m.group()), re.sub(r"as?$", "o", m.group())) if c in _COLOUR_WORDS), None)
        if colour is None:
            continue
        before = re.search(r"([a-z0-9ñ]+)(\s+(?:de color|es|son|is|are|in|en))?\s+$", plain[:m.start()])
        after = re.match(r"\s+([a-z0-9ñ]+)", plain[m.end():])
        if m.group() in _ENGLISH_COLOURS and after and after.group(1) not in skip:
            add(m.start(), m.end() + after.end(), colour=colour, of=after.group(1))
        elif before and before.group(1) not in skip:
            add(before.start(1), m.end(), colour=colour, of=before.group(1))
        else:
            add(m.start(), m.end(), colour=colour)
    for m in re.finditer(r"\b(?:con|sin|with|without)\s+(?!est[aeo]s?\b|es[aeo]s?\b|this|these|that|cada|each)"
                         r"(?:(?!\s+(?:y|e|and|a partir|para|based|from)\s)[^,.;:]){3,60}", plain):
        if not any(m.start() <= d["at"][0] < m.end() for d in out):
            add(m.start(), m.end())
    return out[:12]


def _mentions(plain: str, words: str, things: list[dict[str, Any]], nouns: Iterable[Noun]) -> list[Mention]:
    """Every noun of the vocabulary in the sentence, and the part it plays."""
    lexicon, tokens = _Lexicon((*NOUNS, *nouns)), list(_TOKEN.finditer(plain))
    have = {split_type(t["type"])[0] for t in things if is_type(t.get("type"))}
    found: list[Mention] = []
    i = 0
    while i < len(tokens):
        hit = lexicon.at(tokens, i)
        if hit is None:
            i += 1
            continue
        length, noun, plural = hit
        start, end = tokens[i].start(), tokens[i + length - 1].end()
        i += length
        before = plain[:start]
        if plain[start:end] in FORMATS and found and re.search(r"\b(?:en|in|as|como)\s+(?:un\s+)?$", before):
            continue                                                 # «en PDF» is how, not what
        lead = re.search(rf"(?:\b(?P<strong>{_FROM})|\b(?P<link>{_LINK}))\s+(?:(?P<the>{_THIS}|{_THE}|{_AN}|cada|each|every)\s+)?(?:(?:\d+|{_NUM})\s+)?$", before)
        this = bool(re.search(rf"\b(?:{_THIS})\s+(?:(?:\d+|{_NUM})\s+)?$", before))
        mention = Mention(start, end, noun, words[start:end], plural=plural, this=this)
        named = bool(set(noun.refs or (noun.type,)) & have)
        wanted = [f for f in found if f.role in ("want", "form")]
        if lead and lead.group("strong"):
            mention.role, mention.strong = "ref", True
        elif lead and lead.group("link") in ("para", "for") and lead.group("the") and wanted:
            mention.role = "goal"                                    # «una canción para el tráiler»: the trailer takes it
        elif this:
            mention.role, mention.strong = "ref", bool(_EACH.search(before[-40:]))
        elif lead and lead.group("link") and found and lead.group("link") not in ("para", "for", "a", "al"):
            # «la portada del libro» comes from the book; «un clip de vídeo» is one thing said twice.
            again = lead.group("link") in ("de", "of") and not lead.group("the") and wanted and found[-1] is wanted[-1] and found[-1].noun.type == noun.type
            mention.role = "same" if again else "ref"
        elif re.search(r"\b(en|in|as|como)\s+$", before) and found and found[-1].role == "ref" and not found[-1].strong and not found[-1].this:
            mention.role = "form"                                    # «la escena en vídeo»
        elif noun.source and (named or not re.search(rf"\b(?:{_AN}|\d+|{_NUM})\s+$", before)):
            mention.role = "ref"
        found.append(mention)
    return found


def read(words: str, things: Iterable[dict[str, Any]] = (), *, nouns: Iterable[Noun] = (), lang: str = "") -> Reading:
    """The wants of a sentence. ``things`` are the rows in front (``type``, ``title``): with them, a word that names one is
    where something comes from and not something to make."""
    words = " ".join(str(words or "").split())
    things, plain = list(things), fold(words)
    if len(plain) != len(words):                                     # a letter that folds to two: positions would not match
        words = plain
    have = {split_type(t["type"])[0] for t in things if is_type(t.get("type"))}
    found = _mentions(plain, words, things, nouns)

    def starts(n: int) -> int:
        """Where what is said about a want begins: at what it shows, or at the adjectives before its noun."""
        if found[n].role == "form":
            return found[n - 1].start
        adjectives = re.search(rf"\b(?:{_AN}|{_THE}|\d+|{_NUM})\s+((?:[a-z]+\s+){{1,2}})$", plain[(found[n - 1].end if n else 0):found[n].start])
        return found[n].start - (len(adjectives.group(1)) if adjectives else 0)

    wants: list[Want] = []
    index: dict[int, int] = {}                                       # mention -> want
    formed: dict[int, int] = {}                                      # a ref that is what a form shows -> that want
    for n, m in enumerate(found):
        if m.role == "same":
            index[n] = index[max(index)]
        elif m.role in ("want", "form"):
            begin, stop = starts(n), next((starts(k) for k in range(n + 1, len(found)) if found[k].role in ("want", "form")), len(plain))
            want = Want(m.noun, re.sub(rf"(?:[\s,.;:]|\b(?:y|e|and|{_AN}|{_THE}|\d+|{_NUM}|haz|hazme|make|then|luego|despues)\b)+$", "", words[begin:stop], flags=re.I), plural=m.plural)
            head = re.search(rf"\b(\d+|{_NUM})\s+$", plain[:m.start])
            if head and m.noun.type not in ("deck", "text"):
                want.count = max(1, min(6, int(head.group(1)) if head.group(1).isdigit() else NUMBERS[head.group(1)]))
            wants.append(want)
            index[n] = len(wants) - 1
            if m.role == "form":
                formed[n - 1] = len(wants) - 1

    for n, m in enumerate(found):
        if m.role == "goal":
            owner, taker = max(k for k in range(n) if k in index), next((w for w in wants if w.noun.type == m.noun.type and w.noun.type != "image"), None)
            if taker is not None and wants[index[owner]] is not taker:
                taker.refs.append({"want": index[owner], "strong": False})

    # Where each reference belongs: «a partir de…» to the wants it closes, the rest to the one before.
    stray: list[dict[str, Any]] = []
    for n, m in enumerate(found):
        if m.role != "ref":
            continue
        row = {"types": list(m.noun.refs or (m.noun.type,)), "noun": {"es": m.noun.es, "en": m.noun.en}, "words": m.text, "strong": m.strong, "this": m.this,
               "plural": m.plural, "source": m.noun.source, **({"kind": m.noun.kind} if m.noun.kind else {})}
        if n in formed:
            wants[formed[n]].refs.append({**row, "soft": True})
            continue
        before = [k for k in range(n) if k in index]
        owners = [index[before[-1]]] if before else []
        if m.strong and before:                                      # «un render y una figura a partir de…»: both, but not the one it names nor one that has its own origin
            k = before[-1]
            while True:
                prior = max((j for j in before if j < k and index[j] != index[k]), default=None)
                if prior is None or wants[index[prior]].noun.es == m.noun.es or any(found[j].role == "ref" for j in range(prior + 1, k)) or not re.fullmatch(rf"[^,;.]*\b(?:y|e|and)\s+(?:(?:{_AN}|{_THE}|\d+|{_NUM})\s+)?(?:\w+\s+)?", plain[found[prior].end:found[k].start]):
                    break
                owners.append(index[prior])
                k = prior
        # a want of the same sentence, said before: «sus modelos 3D y un render a partir de esos modelos»
        same = next((w for w in reversed(range(len(wants))) if wants[w].noun.type == m.noun.type and w not in owners and w in {index[k] for k in before}), None)
        if same is not None and (m.this or m.strong or not set(row["types"]) & have):
            for owner in owners:
                wants[owner].refs.append({"want": same, "strong": True})
        elif owners:
            for owner in owners:
                wants[owner].refs.append(dict(row))
        else:
            stray.append(row)

    each, several = _EACH.search(plain), sum(1 for t in things if is_type(t.get("type"))) > 1
    for n, m in enumerate(found):
        if m.role not in ("want", "form"):
            continue
        want = wants[index[n]]
        stop = next((starts(k) for k in range(n + 1, len(found)) if found[k].role in ("want", "form")), len(plain))
        tail = plain[m.end:stop]
        want.printable = want.noun.printable or (want.noun.type == "mesh" and bool(PRINTABLE.search(plain[starts(n):stop])))
        for fmt, (kind, name) in FORMATS.items():
            if kind == want.noun.type and fold(m.text).rstrip("s") == fmt:
                want.format = f"{kind}/{name}"
            elif kind == want.noun.type and re.search(rf"\b(?:en|in|as)\s+(?:un\s+)?{fmt}\b", tail):
                want.format = f"{kind}/{name}"
        want.params = _numbers(plain[(found[n - 1].end if n else 0):stop])
        want.each = several and want.noun.type not in ("deck", "document", "table") and (bool(each) or (want.plural and any(r.get("plural") for r in want.refs)))
    # What is named as an origin is not a detail to keep.
    details = [{k: v for k, v in d.items() if k != "at"} for d in details_in(words) if not any(m.role == "ref" and d["at"][0] <= m.start < d["at"][1] for m in found)]
    return Reading(words, wants, stray, _numbers(plain), details, lang or ("en" if _english(plain) else "es"))


def _english(plain: str) -> bool:
    es = len(re.findall(r"\b(?:el|la|los|las|de|del|un|una|haz|haced|hazme|quiero|para|con|este|esta|y)\b", plain))
    en = len(re.findall(r"\b(?:the|of|make|an|and|this|these|for|with|from|me|i|want|its)\b", plain))
    return en > es


#: What a language model is asked for, with the materials that can be ordered. It only adds: the plan stays the same machine.
MODEL_SCHEMA = {
    "type": "object", "properties": {
        "pieces": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string"}, "name": {"type": "string"}, "about": {"type": "string"}, "from_pieces": {"type": "array", "items": {"type": "integer"}},
            "printable": {"type": "boolean"}, "one_per_thing": {"type": "boolean"}}, "required": ["type", "name"]}},
        "keep": {"type": "array", "items": {"type": "string"}}},
    "required": ["pieces"]}


def merge(reading: Reading, said: Any) -> Reading:
    """The reading with what a model understood (:data:`MODEL_SCHEMA`). Its pieces replace the wants only when it found at
    least as many as the words did; a type out of the vocabulary is left out."""
    rows = [r for r in (said.get("pieces") if isinstance(said, dict) else None) or [] if isinstance(r, dict) and is_type(r.get("type"))][:12]
    if len(rows) < max(1, len(reading.wants)):
        return reading
    wants, used = [], []
    for row in rows:
        base = split_type(row["type"])[0]
        want = next((w for w in reading.wants if w.noun.type == base and w not in used), None)
        if want is None:
            name = " ".join(str(row.get("name") or "").split())[:60] or label_of(base)["es"]
            want = Want(Noun((fold(name),), base, name, name, printable=bool(row.get("printable"))), "")
        used.append(want)
        want.words = " ".join(str(row.get("about") or want.words or row.get("name")).split())[:600]
        want.printable = want.printable or bool(row.get("printable"))
        want.each = want.each or bool(row.get("one_per_thing"))
        if "/" in str(row["type"]) and not want.format:
            want.format = "/".join(split_type(row["type"]))
        wants.append(want)
    old = {id(w): i for i, w in enumerate(reading.wants)}
    move = {old[id(w)]: i for i, w in enumerate(wants) if id(w) in old}
    for i, (row, want) in enumerate(zip(rows, wants)):
        want.refs = [{**r, "want": move[r["want"]]} if "want" in r else r for r in want.refs if "want" not in r or r["want"] in move]
        for j in row.get("from_pieces") or []:
            if isinstance(j, int) and 0 <= j < len(rows) and j != i and not any(r.get("want") == j for r in want.refs):
                want.refs.append({"want": j, "strong": True})
    details, seen = list(reading.details), {fold(d["text"]) for d in reading.details}
    for text in (said.get("keep") or [])[:8]:
        if isinstance(text, str) and text.strip() and fold(text.strip()) not in seen:
            details += [{k: v for k, v in d.items() if k != "at"} for d in details_in(text) or [{"text": " ".join(text.split())[:120]}] if fold(d["text"]) not in seen]
    return Reading(reading.text, wants, reading.refs, reading.params, details[:12], reading.lang, by="model")


__all__ = ["COLOURS", "MODEL_SCHEMA", "NOUNS", "Noun", "Reading", "Want", "details_in", "fold", "merge", "own_nouns", "read"]
