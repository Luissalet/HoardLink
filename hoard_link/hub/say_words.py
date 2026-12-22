"""Words as they are heard: folding, a Spanish and English ear, numbers, and finding a thing by what it is called.

A recogniser writes «Fidias» for Phidias, «la cacasa» for la carcasa and «7» for siete. Everything that compares what a
person said with the name of something goes through here. Standard library only.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Iterable, Optional

UNITS = {
    "cero": 0, "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
    "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16, "diecisiete": 17, "dieciocho": 18, "diecinueve": 19,
    "veinte": 20, "veintiuno": 21, "veintiun": 21, "veintidos": 22, "veintitres": 23, "veinticuatro": 24, "veinticinco": 25, "veintiseis": 26,
    "veintisiete": 27, "veintiocho": 28, "veintinueve": 29,
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
}
TENS = {"treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90,
        "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
ORDINALS = {
    "primer": 1, "primero": 1, "primera": 1, "primeros": 1, "primeras": 1, "segundo": 2, "segunda": 2, "tercer": 3, "tercero": 3, "tercera": 3, "cuarto": 4, "cuarta": 4,
    "quinto": 5, "quinta": 5, "sexto": 6, "sexta": 6, "septimo": 7, "septima": 7, "octavo": 8, "octava": 8, "noveno": 9, "novena": 9, "decimo": 10, "decima": 10,
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
}
ROMAN = {"ii": 2, "iii": 3, "iv": 4, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "xi": 11, "xii": 12, "xiii": 13, "xiv": 14, "xv": 15, "xvi": 16, "xvii": 17, "xviii": 18, "xix": 19, "xx": 20}
STOP = frozenset("""a al algo ante aquel aquella aquello con cual de del desde donde e el ella ello en entre era es esa ese eso esta este esto estos estas fue ha han hay
la las le les lo los me mi mis muy ni nos o os para pero por porque pues que se ser si sin sobre son su sus te tu tus un una unas uno unos y ya
an and are as at be but by for from has have he her his i if in into is it its my of on or our she so that the their them then there they this to was we with you your""".split())


def fold(text: Any) -> str:
    """Lower case, without accents, ñ included."""
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower()) if not unicodedata.combining(c))


_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)


@dataclass(frozen=True)
class Tok:
    raw: str
    norm: str            # folded, numbers in digits
    start: int
    end: int             # offsets in the text
    comma: bool = False  # a pause (, ; . :) comes after it


def tokens(text: str) -> list[Tok]:
    found = []
    for m in _WORD.finditer(text):
        raw = m.group()
        norm = fold(raw).replace("’", "'")
        tail = text[m.end():m.end() + 2].lstrip()
        found.append(Tok(raw, norm, m.start(), m.end(), tail[:1] in tuple(",;.:!?")))
    out: list[Tok] = []
    i = 0
    while i < len(found):
        tok = found[i]
        after = found[i + 1] if i + 1 < len(found) else None
        last = found[i + 2] if i + 2 < len(found) else None
        if tok.norm in TENS:
            value, used = TENS[tok.norm], 1
            if after and after.norm == "y" and last and 0 < UNITS.get(last.norm, 0) < 10:
                value, used = value + UNITS[last.norm], 3
            elif after and 0 < UNITS.get(after.norm, 0) < 10:
                value, used = value + UNITS[after.norm], 2
            end = found[i + used - 1]
            out.append(Tok(text[tok.start:end.end], str(value), tok.start, end.end, end.comma))
            i += used
            continue
        # «un», «una», «one» stay as words: they are articles far more often than numbers.
        value = UNITS.get(tok.norm)
        norm = str(value) if value is not None and tok.norm not in ("un", "una", "uno", "one") else tok.norm.lstrip("0") or "0" if tok.norm.isdigit() else tok.norm
        out.append(Tok(tok.raw, norm, tok.start, tok.end, tok.comma))
        i += 1
    return out


@lru_cache(maxsize=20000)
def ear(word: str) -> str:
    """How a folded word sounds to a Spanish ear, so two spellings of one sound are the same."""
    w = word.replace("'", "")
    if w.isdigit():
        return w
    for a, b in (("sch", "s"), ("sh", "s"), ("ph", "f"), ("th", "t"), ("ck", "k"), ("qu", "k"), ("gue", "ge*"), ("gui", "gi*"), ("ch", "x"), ("ll", "y"), ("wh", "w"),
                 ("ge", "je"), ("gi", "ji"), ("je*", "ge"), ("ji*", "gi"), ("ce", "se"), ("ci", "si"), ("z", "s"), ("ks", "x"), ("c", "k"), ("q", "k"), ("v", "b"), ("w", "u"), ("h", "")):
        w = w.replace(a, b)
    w = w.replace("*", "")
    if w.endswith("y"):
        w = w[:-1] + "i"
    return re.sub(r"(.)\1+", r"\1", w)


def distance(a: str, b: str, limit: int) -> int:
    """Edits between two words, or ``limit + 1`` as soon as it is certain that there are more."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before, row = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        now = [i]
        for j, y in enumerate(b, 1):
            cost = min(row[j] + 1, now[-1] + 1, row[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, before[j - 2] + 1)
            now.append(cost)
        if min(now) > limit:
            return limit + 1
        before, row = row, now
    return row[-1]


@lru_cache(maxsize=60000)
def alike(a: str, b: str) -> float:
    """How much two folded words sound the same: 1 the same, 0 nothing alike."""
    if a == b:
        return 1.0
    if a.isdigit() or b.isdigit():
        return 0.0
    x, y = ear(a), ear(b)
    if x == y:
        return 0.97
    short, long_ = sorted((len(x), len(y)))
    if short < 3:
        return 0.0
    if x[:-1] == y or y[:-1] == x or (long_ - short <= (1 if short < 5 else 2) and short >= 4 and (x.startswith(y) or y.startswith(x))):
        return 0.9                                            # plural, gender, the ending of a verb
    limit = 1 if long_ <= 5 else 2 if long_ <= 8 else 3
    d = distance(x, y, limit)
    if d > limit:
        return 0.0
    score = 1 - d / long_
    return score if x[0] == y[0] else score - 0.12


def number_of(norm: str) -> Optional[int]:
    if norm.isdigit():
        return int(norm)
    return ORDINALS.get(norm)


def name_words(text: str) -> list[str]:
    """The words of a title worth hearing, with its numbers in digits («Capítulo VII» → capitulo, 7)."""
    out = []
    for tok in tokens(str(text or "")):
        norm = str(ROMAN[tok.norm]) if tok.norm in ROMAN and tok.raw.isupper() else tok.norm
        if norm not in STOP or norm.isdigit():
            out.append(norm)
    return out


@dataclass
class Item:
    """Something that can be pointed at by its name."""
    key: str
    title: str
    group: str                     # proposal, night, thing, app, mode, row
    app: str = ""
    app_name: str = ""
    type: str = ""                 # material: deck, mesh, text…
    kind: str = ""                 # the app's word: chapter, model…
    uri: str = ""
    at: Optional[float] = None
    also: tuple[str, ...] = ()     # other words it answers to
    data: dict[str, Any] = field(default_factory=dict)


class Names:
    """Find items by words heard. Rare words count more than common ones."""

    def __init__(self, items: Iterable[Item]):
        self.items = list(items)
        self.words: list[list[str]] = []
        self.where: dict[str, list[int]] = defaultdict(list)
        for i, item in enumerate(self.items):
            title = name_words(item.title)
            own = title + [w for extra in item.also for w in name_words(extra)]
            self.words.append(title)
            for word in set(own):
                self.where[word].append(i)
        self.by_letter: dict[str, list[str]] = defaultdict(list)
        for word in self.where:
            self.by_letter[ear(word)[:1]].append(word)

    def weight(self, word: str) -> float:
        return 1.0 + math.log((len(self.items) + 1) / (len(self.where.get(word, ())) + 1))

    def near(self, word: str) -> list[tuple[str, float]]:
        if word in self.where:
            found = [(word, 1.0)]
            # The other spellings of the same word: «luz» also finds «luces».
            return found + [(w, s) for w in self.by_letter[ear(word)[:1]] if w != word and (s := alike(word, w)) >= 0.9]
        pool = self.by_letter[ear(word)[:1]] if len(word) < 5 else self.where
        return [(w, s) for w in pool if (s := alike(word, w)) >= (0.8 if len(word) <= 4 else 0.7)]

    def find(self, said: list[str]) -> list[tuple[float, Item]]:
        """``(0..1, item)``, best first: how much of what was said is in its name."""
        said = [w for w in dict.fromkeys(said) if w not in STOP or w.isdigit()]
        if not said:
            return []
        score: dict[int, float] = defaultdict(float)
        total = 0.0
        for word in said:
            near = self.near(word)
            weight = self.weight(near[0][0]) if near else 1.6
            total += weight
            best: dict[int, float] = {}
            for name, similarity in near:
                for i in self.where[name]:
                    best[i] = max(best.get(i, 0.0), similarity)
            for i, similarity in best.items():
                score[i] += similarity * weight
        out = []
        for i, value in score.items():
            title = self.words[i]
            covered = sum(1 for w in title if any(alike(w, s) >= 0.7 for s in said)) / len(title) if title else 0.0
            out.append((0.86 * value / total + 0.14 * covered, self.items[i]))
        out.sort(key=lambda pair: (-pair[0], -(pair[1].at or 0)))
        return out
