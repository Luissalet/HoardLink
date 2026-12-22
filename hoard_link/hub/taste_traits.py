"""What a proposed change does, in words anybody can check: the traits the Hub counts to learn what the person keeps.

:func:`traits` compares the value before and after and returns keys such as ``mente+`` (adds -mente adverbs), ``longer``,
``sets:Ocio`` or ``lines>=4``. No model takes part: the same change always has the same traits, and each one can be seen in
the change itself. :func:`words` says a key in Spanish and in English, as an instruction and as a description.

Standard library only.
"""

from __future__ import annotations

import colorsys
import difflib
import re
import unicodedata
from collections import Counter
from datetime import date, datetime
from typing import Any, Iterable, Mapping, Optional, Sequence
from urllib.parse import unquote

MAX_TEXT = 6000
AFTER = "@after"

# ---------------------------------------------------------------------------------------------------------------------
# words
# ---------------------------------------------------------------------------------------------------------------------

#: infinitive -> (tú, tú after «no», ellos)
VERBS = {
    "añadir": ("añade", "añadas", "añaden"), "quitar": ("quita", "quites", "quitan"), "alargar": ("alarga", "alargues", "alargan"),
    "acortar": ("acorta", "acortes", "acortan"), "cambiar": ("cambia", "cambies", "cambian"), "dejar": ("deja", "dejes", "dejan"),
    "reescribir": ("reescribe", "reescribas", "reescriben"), "corregir": ("corrige", "corrijas", "corrigen"),
    "partir": ("parte", "partas", "parten"), "unir": ("une", "unas", "unen"), "convertir": ("convierte", "conviertas", "convierten"),
    "pasar": ("pasa", "pases", "pasan"), "subir": ("sube", "subas", "suben"), "bajar": ("baja", "bajes", "bajan"),
    "adelantar": ("adelanta", "adelantes", "adelantan"), "retrasar": ("retrasa", "retrases", "retrasan"), "poner": ("pon", "pongas", "ponen"),
    "rellenar": ("rellena", "rellenes", "rellenan"), "vaciar": ("vacía", "vacíes", "vacían"), "borrar": ("borra", "borres", "borran"),
    "mover": ("mueve", "muevas", "mueven"), "activar": ("activa", "actives", "activan"), "desactivar": ("desactiva", "desactives", "desactivan"),
    "aclarar": ("aclara", "aclares", "aclaran"), "oscurecer": ("oscurece", "oscurezcas", "oscurecen"), "redondear": ("redondea", "redondees", "redondean"),
    "usar": ("usa", "uses", "usan"), "traducir": ("traduce", "traduzcas", "traducen"), "tutear": ("tutea", "tutees", "tutean"),
    "tocar": ("toca", "toques", "tocan"), "avivar": ("aviva", "avives", "avivan"), "apagar": ("apaga", "apagues", "apagan"),
    "sobrescribir": ("sobrescribe", "sobrescribas", "sobrescriben"),
}

_PAIR = {                                            # a trait that can be added or taken out: (Spanish, English)
    "mente": ("adverbios en -mente", "adverbs in -ly or -mente"), "intens": ("intensificadores (muy, tan, bastante)", "intensifiers (very, really, quite)"),
    "exclam": ("exclamaciones", "exclamation marks"), "dots": ("puntos suspensivos", "ellipses"), "dash": ("incisos entre rayas", "asides between dashes"),
    "semicolon": ("puntos y coma", "semicolons"), "paren": ("paréntesis", "parentheses"), "emoji": ("emojis", "emojis"),
    "bold": ("negritas o cursivas", "bold or italics"), "heading": ("encabezados", "headings"), "figures": ("cifras", "figures"),
    "dialogue": ("diálogo", "dialogue"), "question": ("preguntas", "questions"), "simile": ("comparaciones (como un…, como si…)", "similes (like a…, as if…)"),
    "filler": ("conectores de relleno (además, cabe destacar, en definitiva)", "filler connectors (moreover, it is worth noting, in short)"),
    "link": ("enlaces", "links"), "quotes": ("comillas", "quotation marks"), "code": ("código", "code"),
    "gradient": ("degradados", "gradients"), "shadow": ("sombras", "shadows"), "upper": ("mayúsculas", "capitals"),
}

_FIXED: dict[str, tuple[str, str, str]] = {          # key -> (Spanish verb, Spanish object, English phrase)
    "longer": ("alargar", "el texto", "make the text longer"), "shorter": ("acortar", "el texto", "make the text shorter"),
    "splits": ("partir", "las frases en otras más cortas", "split sentences into shorter ones"), "joins": ("unir", "frases", "join sentences"),
    "spelling": ("corregir", "solo ortografía o puntuación", "fix only spelling or punctuation"),
    "swap": ("cambiar", "una palabra suelta por otra", "swap a single word for another"),
    "word_in": ("añadir", "palabras sueltas a la frase (un adjetivo, un matiz)", "slip extra words into the sentence (an adjective, a nuance)"),
    "word_out": ("quitar", "palabras sueltas de la frase", "drop single words from the sentence"),
    "rewrite": ("reescribir", "la frase entera", "rewrite the whole sentence"),
    "to_list": ("convertir", "párrafos en listas", "turn paragraphs into lists"), "from_list": ("convertir", "listas en párrafos", "turn lists into paragraphs"),
    "line+": ("añadir", "líneas o viñetas", "add lines or bullets"), "line-": ("quitar", "líneas o viñetas", "take out lines or bullets"),
    "in_dialogue": ("tocar", "los diálogos", "touch the dialogue"),
    "lines<=1": ("dejar", "una sola línea", "leave a single line"), "lines>=4": ("dejar", "cuatro líneas o más", "leave four lines or more"),
    "lines>=7": ("dejar", "siete líneas o más", "leave seven lines or more"),
    "long_sentence": ("dejar", "frases de más de 30 palabras", "leave sentences of more than 30 words"),
    "short_sentences": ("dejar", "frases de menos de 12 palabras", "leave sentences under 12 words"),
    "to_es": ("traducir", "al español", "translate into Spanish"), "to_en": ("traducir", "al inglés", "translate into English"),
    "to_usted": ("pasar", "a trato de usted", "switch to formal address (usted)"), "to_tu": ("tutear", "", "switch to informal address (tú)"),
    "to_first": ("pasar", "a primera persona", "switch to the first person"), "from_first": ("quitar", "la primera persona", "take the first person out"),
    "fills": ("rellenar", "lo que está vacío", "fill in what is empty"), "clears": ("vaciar", "lo que está escrito", "clear what is written"),
    "overwrites": ("sobrescribir", "lo que ya está puesto", "overwrite what is already set"),
    "up": ("subir", "la cifra", "raise the figure"), "down": ("bajar", "la cifra", "lower the figure"),
    "far": ("cambiar", "la cifra a más del doble o menos de la mitad", "change the figure to over double or under half"),
    "round": ("redondear", "la cifra", "round the figure"), "later": ("retrasar", "la fecha", "move the date later"),
    "earlier": ("adelantar", "la fecha", "bring the date forward"), "on": ("activar", "la casilla", "switch it on"), "off": ("desactivar", "la casilla", "switch it off"),
    "items+": ("añadir", "elementos a la lista", "add items to the list"), "items-": ("quitar", "elementos de la lista", "take items off the list"),
    "lighter": ("aclarar", "el color", "make the colour lighter"), "darker": ("oscurecer", "el color", "make the colour darker"),
    "vivid": ("avivar", "el color", "make the colour more vivid"), "muted": ("apagar", "el color", "make the colour more muted"),
    "warmer": ("pasar", "a colores más cálidos", "move to warmer colours"), "cooler": ("pasar", "a colores más fríos", "move to cooler colours"),
    "rounder": ("redondear", "más las esquinas", "round the corners more"), "squarer": ("dejar", "las esquinas más rectas", "make the corners squarer"),
    "op:insert": ("añadir", "elementos nuevos", "add new items"), "op:delete": ("borrar", "elementos", "delete items"),
    "op:move": ("cambiar", "el orden", "change the order"),
}

_PARAM = {                                           # prefix -> the same, with the value in {}
    "sets:": ("poner", "«{}»", "set “{}”"), "from:": ("cambiar", "lo que dice «{}»", "change what says “{}”"),
    "word+:": ("añadir", "la palabra «{}»", "add the word “{}”"), "word-:": ("quitar", "la palabra «{}»", "take out the word “{}”"),
    "item+:": ("añadir", "«{}» a la lista", "add “{}” to the list"), "item-:": ("quitar", "«{}» de la lista", "take “{}” off the list"),
    "tool:": ("usar", "{}", "use {}"), "at:": ("tocar", "{}", "touch {}"), "css+:": ("subir", "{}", "raise {}"), "css-:": ("bajar", "{}", "lower {}"),
    "css:": ("cambiar", "{}", "change {}"),
}


def words(key: str, name: str = "") -> dict[str, dict[str, str]]:
    """``{"es": {"do", "dont", "not", "is", "that"}, "en": {...}}`` for a trait. ``do``/``dont`` are instructions, ``is`` and ``not``
    the same in the infinitive and ``that`` continues «changes that …». ``name`` replaces a value that reads badly (a place)."""
    if key in _FIXED:
        verb, thing, english = _FIXED[key]
    elif key[:-1] in _PAIR and key[-1] in "+-":
        noun_es, noun_en = _PAIR[key[:-1]]
        verb, thing, english = ("añadir", noun_es, f"add {noun_en}") if key[-1] == "+" else ("quitar", noun_es, f"take out {noun_en}")
    else:
        prefix = next((p for p in _PARAM if key.startswith(p)), "")
        if not prefix:
            return {"es": dict.fromkeys(("do", "dont", "is", "not", "that"), key), "en": dict.fromkeys(("do", "dont", "is", "not", "that"), key)}
        value = name or key[len(prefix):].replace("_", " " if prefix == "tool:" else "_")
        verb, thing, english = (part.format(value) for part in _PARAM[prefix])
    do, dont, they = VERBS[verb]
    tail = f" {thing}" if thing else ""
    return {"es": {"do": do + tail, "dont": f"no {dont}{tail}", "is": verb + tail, "not": f"no {verb}{tail}", "that": f"que {they}{tail}"},
            "en": {"do": english, "dont": f"do not {english}", "is": english, "not": f"not {english}", "that": f"that {english}"}}


# ---------------------------------------------------------------------------------------------------------------------
# reading a text
# ---------------------------------------------------------------------------------------------------------------------

_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
_SENTENCE_END = re.compile(r"[.!?…]+[\"»”’')\]]*(?=\s|$)|\n+")
_ES = frozenset("el la los las un una que de del y en con por para no se su al lo como más pero es era había muy sin sobre también esto esta este son fue ya".split())
_EN = frozenset("the a an of and to in is it that was for on with as at by this be are not from his her they but had which you we were there".split())
_NOT_MENTE = frozenset("mente clemente vehemente demente cemente simiente aumente comente fomente lamente alimente experimente argumente "
                       "documente implemente incremente ornamente complemente reglamente fundamente atormente cimente".split())
_NOT_LY = frozenset("only family reply apply ally early fly italy july holy ugly supply belly bully jelly rely lovely friendly lonely silly daily weekly "
                    "monthly yearly assembly anomaly multiply comply imply elderly likely unlikely lily folly rally tally butterfly emily".split())
_INTENS = frozenset("muy tan tanto bastante demasiado súper super very really quite rather pretty so too".split()) - {"so", "too", "tanto", "pretty", "rather"}
_SIMILE = re.compile(r"\b(?:como\s+(?:un|una|unos|unas|si|quien)|igual\s+que|parec(?:e|en|ía|ían)\s+(?:un|una)|like\s+(?:a|an)|as\s+if|as\s+though)\b", re.I)
_FILLER = re.compile(r"\b(?:además|asimismo|cabe (?:destacar|señalar|mencionar)|en definitiva|en resumen|en este sentido|por otro lado|por su parte|sin duda|es importante|"
                     r"moreover|furthermore|additionally|in short|in conclusion|it is worth|it's worth|importantly|notably)\b", re.I)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B50\u2B55]")
_FIGURE = re.compile(r"(?<![\w#.])[-+]?\d+(?:[.,]\d+)*(?![\w])")
_LIST_LINE = re.compile(r"^\s*(?:[-*•▪·]|\d{1,2}[.)])\s+\S", re.M)
_TALK_LINE = re.compile(r"^\s*(?:[—–]|[«\"“]).", re.M)
_USTED, _TU = re.compile(r"\b(?:usted|ustedes|consigo)\b", re.I), re.compile(r"\b(?:tú|te|ti|contigo|tu|tus)\b", re.I)
_FIRST = re.compile(r"\b(?:yo|me|mí|mi|mis|conmigo|nosotros|nos|nuestr[oa]s?|I|my|me|mine|we|our|us)\b")
_STOP = _ES | _EN | frozenset("sus le les me te nos mi tu o u e ni si cuando donde quien cual ha han he hay ser está están él ella ellos ellas eso esa ese aquel aquella "
                              "or if then so its he she him them my your our has have been".split())


def _strip(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def _tokens(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text)]


def language(tokens: Iterable[str]) -> str:
    seen = Counter("es" if t in _ES and t not in _EN else "en" if t in _EN and t not in _ES else "" for t in tokens)
    es, en = seen["es"], seen["en"]
    return "es" if es >= 2 and es > 2 * en else "en" if en >= 2 and en > 2 * es else ""


def _sentences(text: str) -> list[int]:
    """Words of each sentence."""
    return [n for n in (len(_WORD.findall(part)) for part in _SENTENCE_END.split(text)) if n]


def _lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def _is_adverb(word: str, lang: str) -> bool:
    if word.endswith("mente") and lang != "en":
        return len(word) > 7 and word not in _NOT_MENTE
    return lang != "es" and word.endswith("ly") and len(word) > 4 and word not in _NOT_LY


def _dashes(text: str) -> int:
    return len(re.findall(r"(?<=\S)[ ]?[—–](?=\S)|(?<=\s)[—–](?=\s)|(?<=\s)[—–](?=\S)", re.sub(r"(?m)^\s*[—–]\s*", "", text)))


def _marks(text: str, words_: Sequence[str], lang: str) -> dict[str, int]:
    """How many of each mark a text has."""
    return {
        "mente": sum(1 for w in words_ if _is_adverb(w, lang)), "intens": sum(1 for w in words_ if w in _INTENS),
        "exclam": len(re.findall(r"!+", text)), "dots": len(re.findall(r"\.{3,}|…", text)), "dash": _dashes(text), "semicolon": len(re.findall(r";(?=\s|$)", text)),
        "paren": text.count("("), "emoji": len(_EMOJI.findall(text)), "bold": len(re.findall(r"\*\*[^*\n]+\*\*|(?<![*\w])\*[^*\s][^*\n]*\*(?!\*)|<(?:b|strong|em|i)\b", text)),
        "heading": len(re.findall(r"^#{1,6}\s|<h[1-6]\b", text, re.M)), "figures": len(_FIGURE.findall(text)), "dialogue": len(_TALK_LINE.findall(text)),
        "question": len(re.findall(r"\?+", text)), "simile": len(_SIMILE.findall(text)), "filler": len(_FILLER.findall(text)),
        "link": len(re.findall(r"https?://|\]\(", text)), "code": len(re.findall(r"`[^`\n]+`|^```", text, re.M)),
        "gradient": len(re.findall(r"gradient\(", text)), "shadow": len(re.findall(r"box-shadow\s*:|text-shadow\s*:|drop-shadow\(", text)),
        "upper": sum(1 for w in _WORD.findall(text) if len(w) > 3 and w.isupper()), "quotes": len(re.findall(r"[«“\"]", text)),
    }


_SIGNS = ("exclam", "dots", "dash", "semicolon", "paren", "emoji", "bold", "question", "upper", "heading", "code", "dialogue")


def _text_traits(before: str, after: str) -> set[str]:
    before, after = before[:MAX_TEXT], after[:MAX_TEXT]
    out: set[str] = set()
    old, new = _tokens(before), _tokens(after)
    lang_old, lang_new = language(old), language(new)
    lang = lang_new or lang_old
    had, has = _marks(before, old, lang_old or lang), _marks(after, new, lang)
    for name, count in has.items():
        if count != had[name]:
            out.add(name + ("+" if count > had[name] else "-"))
    if new:
        lines, sizes = _lines(after), _sentences(after)
        out.add("lines<=1") if lines <= 1 else out.add("lines>=4") if lines >= 4 else None
        if lines >= 7:
            out.add("lines>=7")
        ends = len(re.findall(r"[.!?…]+(?=\s|$|[\"»”’')\]])", after))
        if ends and max(sizes) > 30:                                          # sentences, not the lines of a list
            out.add("long_sentence")
        elif ends >= lines and len(new) >= 6 and max(sizes) < 12:
            out.add("short_sentences")
    if not old or not new:
        return out
    if _TALK_LINE.search(before):
        out.add("in_dialogue")
    listed, lists = len(_LIST_LINE.findall(before)), len(_LIST_LINE.findall(after))
    if lists >= 2 and not listed:
        out.add("to_list")
    elif listed >= 2 and not lists:
        out.add("from_list")
    if lang_old and lang_new and lang_old != lang_new:
        return out | {"to_" + lang_new}
    plain_old, plain_new = [_strip(w) for w in old], [_strip(w) for w in new]
    match = difflib.SequenceMatcher(None, plain_old, plain_new, autojunk=False)
    swapped = [(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in match.get_opcodes() if tag != "equal"]
    gone, came = sum(i2 - i1 for i1, i2, _a, _b in swapped), sum(j2 - j1 for _a, _b, j1, j2 in swapped)
    if not swapped or gone == came <= 3 and all(i2 - i1 == j2 - j1 and all(_near(plain_old[i1 + k], plain_new[j1 + k]) for k in range(i2 - i1)) for i1, i2, j1, j2 in swapped):
        signs = {t for t in out if t[:-1] in _SIGNS}
        return {t for t in out if t.startswith("lines") or t == "in_dialogue"} | (signs or {"spelling"})
    if 1 <= gone <= 2 and 1 <= came <= 2 and len(swapped) == 1 and len(old) > 4:
        out.add("swap")
    elif len(swapped) == 1 and gone + came <= 2 and len(old) > 3:
        out.add("word_in" if came else "word_out")
        if out & {"mente+", "mente-", "intens+", "intens-"}:                # said better by its name
            out -= {"word_in", "word_out"}
    if match.ratio() < 0.35 and min(len(old), len(new)) >= 5:
        out.add("rewrite")
    change = len(new) - len(old)
    if change >= 3 and len(new) >= 1.25 * len(old):
        out.add("longer")
    elif change <= -3 and len(new) <= 0.8 * len(old):
        out.add("shorter")
    a, b = len(_sentences(before)), len(_sentences(after))
    if abs(change) <= max(3, 0.2 * len(old)):
        out.add("splits") if b > a else out.add("joins") if b < a else None
    for pattern, other, key in ((_USTED, _TU, "to_usted"), (_TU, _USTED, "to_tu")):
        if lang != "en" and pattern.search(after) and not pattern.search(before) and other.search(before):
            out.add(key)
    mine_old, mine_new = len(_FIRST.findall(before)), len(_FIRST.findall(after))
    if mine_new and not mine_old:
        out.add("to_first")
    elif mine_old and not mine_new:
        out.add("from_first")
    count_old, count_new = Counter(old), Counter(new)
    for word in (count_new - count_old):
        if len(word) > 2 and word not in _STOP:
            out.add("word+:" + word)
    for word in (count_old - count_new):
        if len(word) > 2 and word not in _STOP:
            out.add("word-:" + word)
    return out


def _near(left: str, right: str) -> bool:
    """The same word with a slip of the keys."""
    return left == right or min(len(left), len(right)) >= 4 and difflib.SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.8


# ---------------------------------------------------------------------------------------------------------------------
# other values
# ---------------------------------------------------------------------------------------------------------------------

_HEX = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$", re.I)
_QUANTITY = re.compile(r"^\s*([-+]?\d+(?:[.,]\d+)?)\s*([^\W\d]{0,4}|%|€|\$)\s*$")
_CSS = re.compile(r"(?:^|[;{\s\"'])([a-z][a-z-]{2,30})\s*:\s*([^;}\"'\n]{1,120})")
_MARKUP = re.compile(r"<(?:style|script)\b.*?</(?:style|script)>|</?[a-zA-Z][^<>]*>", re.S)
_TAG = re.compile(r"</?[a-zA-Z][\w-]*(?:\s[^<>]*)?>|(?:^|[;{])\s*[a-z-]+\s*:\s*[^;{}]+;")


def _number(value: Any) -> Optional[tuple[float, str]]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value), ""
    match = _QUANTITY.match(value) if isinstance(value, str) and len(value) < 24 else None
    if not match:
        return None
    text = match.group(1)
    text = text.replace(",", ".") if "," in text else text
    try:
        return float(text), match.group(2)
    except ValueError:
        return None


def _date(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}", value) or len(value) > 35:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        try:
            return datetime.combine(date.fromisoformat(value[:10]), datetime.min.time())
        except ValueError:
            return None


def _places(number: float) -> int:
    text = f"{abs(number):.10f}".rstrip("0").rstrip(".").lstrip("0").replace(".", "")
    return len(text.rstrip("0")) or 1


def _number_traits(old: float, new: float) -> set[str]:
    out = {"up" if new > old else "down"}
    if old and new and (abs(new / old) > 2 or abs(new / old) < 0.5):
        out.add("far")
    if _places(new) < _places(old) and old and abs(new - old) <= abs(old) * 0.15:
        out.add("round")
    return out


def _rgb(value: str) -> tuple[float, float, float]:
    text = value.lstrip("#")
    text = "".join(c * 2 for c in text) if len(text) == 3 else text
    red, green, blue = (int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return red, green, blue


def _warmth(hue: float) -> float:
    """1 at orange, -1 at the blue across it."""
    away = abs(((hue * 360 - 30) + 180) % 360 - 180)
    return 1 - away / 90


def _colour_traits(before: Optional[str], after: str) -> set[str]:
    if before is None:
        return set()
    (h1, l1, s1), (h2, l2, s2) = colorsys.rgb_to_hls(*_rgb(before)), colorsys.rgb_to_hls(*_rgb(after))
    out = set()
    if abs(l2 - l1) >= 0.08:
        out.add("lighter" if l2 > l1 else "darker")
    if abs(s2 - s1) >= 0.12:
        out.add("vivid" if s2 > s1 else "muted")
    if s1 > 0.08 and s2 > 0.08 and abs(_warmth(h2) - _warmth(h1)) >= 0.35:
        out.add("warmer" if _warmth(h2) > _warmth(h1) else "cooler")
    return out


def _css_traits(before: str, after: str) -> set[str]:
    """Style declarations that change of value in a piece of a page or a style sheet."""
    old, new = dict(_CSS.findall(before)), dict(_CSS.findall(after))
    if not new or not (old or "{" in after or "style=" in after):
        return set()
    out: set[str] = set()
    for name, value in new.items():
        was = old.get(name)
        if was is None or was.strip() == value.strip():
            continue
        a, b = _number(was.strip()), _number(value.strip())
        if a and b and a[1] == b[1]:
            out.add(("rounder" if b[0] > a[0] else "squarer") if name.endswith("radius") else f"css{'+' if b[0] > a[0] else '-'}:{name}")
        elif _HEX.match(was.strip()) and _HEX.match(value.strip()):
            out |= _colour_traits(was.strip(), value.strip())
        else:
            out.add("css:" + name)
    return out


def flat_text(value: Any, depth: int = 0) -> str:
    """The texts inside an item, one per line, without its ids and addresses."""
    if isinstance(value, str):
        return "" if re.match(r"^(?:hoard|https?|data):|^[0-9A-HJKMNP-TV-Z]{20,}$|^[0-9a-f-]{16,}$|^\d{4}-\d\d-\d\d", value) else value
    if depth > 4:
        return ""
    if isinstance(value, Mapping):
        return "\n".join(t for t in (flat_text(v, depth + 1) for k, v in value.items() if k not in ("id", "$blob", "uri", "url", "mime", "type", "kind")) if t)
    if isinstance(value, (list, tuple)):
        return "\n".join(t for t in (flat_text(v, depth + 1) for v in value) if t)
    return ""


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _is_label(value: Any) -> bool:
    """A short value one picks from a few (a category, a state), not a sentence."""
    return isinstance(value, str) and 0 < len(value.strip()) <= 40 and len(value.split()) <= 4 and "\n" not in value and not value.rstrip().endswith((".", "!", "?", ":", ";"))


def value_traits(before: Any, after: Any) -> set[str]:
    """What turning ``before`` into ``after`` does."""
    if _empty(after):
        return set() if _empty(before) else {"clears"}
    out = {"fills"} if _empty(before) else {"overwrites"}
    if isinstance(after, bool):
        return {"on" if after else "off"}
    a, b = _number(before), _number(after)
    if a and b and a[1] == b[1]:
        return out | _number_traits(a[0], b[0]) if a[0] != b[0] else out
    if b and not isinstance(after, str):
        return out
    d1, d2 = _date(before), _date(after)
    if d2:
        return out | ({"later" if d2 > d1 else "earlier"} if d1 and d1 != d2 else set())
    if isinstance(after, str) and _HEX.match(after):
        return out | _colour_traits(before if isinstance(before, str) and _HEX.match(before) else None, after)
    if isinstance(after, list) and all(isinstance(x, (str, int, float)) for x in after) and (_empty(before) or isinstance(before, list)):
        had, has = {str(x) for x in before or []}, {str(x) for x in after}
        out |= {"item+:" + x[:40] for x in has - had} | {"item-:" + x[:40] for x in had - has}
        return out | ({"items+"} if has - had else set()) | ({"items-"} if had - has else set())
    old, new = before if isinstance(before, str) else flat_text(before), after if isinstance(after, str) else flat_text(after)
    lines = _line_traits(old, new)
    if lines:
        return out | lines | {t for t in _text_traits("", new) if t.startswith("lines")}
    if isinstance(after, str) and _is_label(after) and (_empty(before) or _is_label(before)):
        out.add("sets:" + after.strip())
        if not _empty(before):
            out.add("from:" + str(before).strip())
        return out | {t for t in _text_traits(old, new) if t[:-1] in _PAIR or t == "spelling"}
    return out | _prose_traits(old, new)


def _line_traits(old: str, new: str) -> set[str]:
    """Whole lines put into a list or taken out of it, the rest as it was; empty when it is something else."""
    a, b = [x.strip() for x in old.splitlines() if x.strip()], [x.strip() for x in new.splitlines() if x.strip()]
    if not a or not b or len(a) == len(b) or max(len(a), len(b)) < 2:
        return set()
    short, long = (a, b) if len(a) < len(b) else (b, a)
    rest = iter(long)
    if not all(any(line == other for other in rest) for line in short):
        return set()
    if short is b:
        return {"line-"}
    kept = Counter(a)
    added = [x for x in b if not kept[x] or kept.subtract([x])]
    return {"line+"} | {t for t in _text_traits("", "\n".join(added)) if not t.startswith("lines")}


def _prose_traits(old: str, new: str) -> set[str]:
    if _TAG.search(old) or _TAG.search(new):                                  # a page: its style apart from what it says
        style = _css_traits(old, new) | {name + ("+" if b > a else "-") for name, a, b in (
            (n, _marks(old, [], "")[n], _marks(new, [], "")[n]) for n in ("gradient", "shadow", "heading", "link")) if a != b}
        said, says = _MARKUP.sub(" ", old).strip(), _MARKUP.sub(" ", new).strip()
        return style | (_text_traits(said, says) if said != says and "{" not in says else set())
    return _text_traits(old, new)


# ---------------------------------------------------------------------------------------------------------------------
# a change
# ---------------------------------------------------------------------------------------------------------------------

_ID = re.compile(r"\d|^[0-9A-Za-z_-]{16,}$")


def field_of(path: str, op: str = "set") -> str:
    """The place of a change without its ids: ``slides/01KB/title`` is ``slides/*/title``."""
    parts = [unquote(p) for p in str(path or "").split("/") if p]
    if op in ("insert", "delete") and parts:
        parts[-1] = "*"
    out = []
    for i, part in enumerate(parts):
        ident = part == "*" or bool(_ID.search(part)) or i + 1 < len(parts) and parts[i + 1] == AFTER
        out.append("*" if ident else part)
    if out[-1:] == [AFTER]:
        out.pop()
    return "/".join(out)


def join_fields(fields: Iterable[str]) -> dict[str, str]:
    """Places that only differ in the name of an item (``ingredients/salt/amount``, ``ingredients/oil/amount``) as one."""
    names: dict[tuple[str, ...], set[str]] = {}
    seen = {f: tuple(f.split("/")) for f in fields if f}
    for parts in seen.values():
        for i in range(1, len(parts) - 1):
            if parts[i] != "*":
                names.setdefault((*parts[:i], "*", *parts[i + 1:]), set()).add(parts[i])
    out = {}
    for one, parts in seen.items():
        for i in range(1, len(parts) - 1):
            if len(names.get((*parts[:i], "*", *parts[i + 1:]), ())) >= 3:
                parts = (*parts[:i], "*", *parts[i + 1:])
        out[one] = "/".join(parts)
    return out


def same_place(wide: str, field: str) -> bool:
    """``ingredients/*/amount`` is where ``ingredients/salt/amount`` is."""
    a, b = wide.split("/"), field.split("/")
    return len(a) == len(b) and all(x in ("*", y) for x, y in zip(a, b))


def kind_of(uri: str) -> str:
    match = re.match(r"^hoard://[^/]+/([^/#]+)/", str(uri or ""))
    return unquote(match.group(1)) if match else ""


def traits(change: Mapping[str, Any]) -> list[str]:
    """The traits of a change of a proposal (``op``, ``path``, ``before``, ``after``, ``tool``), in a stable order."""
    op, path = str(change.get("op") or "set"), str(change.get("path") or "")
    if op == "call":
        return ["tool:" + str(change.get("tool") or "?")]
    if path.endswith("/" + AFTER):
        return ["op:move"]
    before, after = change.get("before"), change.get("after")
    if op == "delete":
        return ["op:delete"]
    if op == "insert":
        found = _text_traits("", flat_text(after)) | {"op:insert"}
        if isinstance(after, Mapping):
            found |= {f"sets:{v.strip()}" for k, v in after.items() if k != "id" and _is_label(v) and not _ID.search(v)}
        return sorted(found)
    anchor = change.get("anchor")
    if not isinstance(anchor, Mapping):
        return sorted(value_traits(before, after))
    # a passage of a longer text: how many lines it has says nothing about the text
    if _empty(before) and isinstance(after, str):                             # put between two sentences, or as a line of its own
        found = _text_traits("", after) | ({"line+"} if _own_line(anchor, after) else {"longer"})
    elif _empty(after) and isinstance(before, str):
        found = {"line-"} if _own_line(anchor, before) else {"shorter"}
    else:
        found = _line_traits(str(before), str(after)) or _prose_traits(str(before), str(after))
    return sorted(t for t in found if not t.startswith("lines"))


def _own_line(anchor: Mapping[str, Any], text: str) -> bool:
    """A whole line of a list, not a sentence of a paragraph."""
    prefix, suffix = str(anchor.get("prefix") or ""), str(anchor.get("suffix") or "")
    if "\n" not in prefix + suffix + text.strip("\n") and "\n" not in text:
        return False
    return (not prefix or prefix.endswith("\n") or text.startswith("\n")) and (not suffix or suffix.startswith("\n") or text.endswith("\n"))


#: Traits of one word or one value: there are hundreds, so they need more proof than the rest.
def is_narrow(key: str) -> bool:
    return key.startswith(("word+:", "word-:", "from:", "item+:", "item-:", "css:", "css+:", "css-:"))


__all__ = ["traits", "value_traits", "words", "field_of", "join_fields", "same_place", "kind_of", "is_narrow", "flat_text", "language", "VERBS"]
