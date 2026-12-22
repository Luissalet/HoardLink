"""What the person is busy with, worked out from what they touch together (used by :mod:`coming_back`).

Nobody declares a matter: the novel, the move, the trip. This module gets the things of the family with how much and on
which days the person used each, the pairs that go together (used in the same sitting, one made from the other, open side
by side) and what the person has corrected by hand, and answers groups with a name. No storage, no clock, no model.

How: a graph whose nodes are the things plus one node per project, per distinctive word or name shared by a few titles and
per matter already known; its communities (Louvain) are the matters. A known matter keeps its identity because its node
pulls its things together, and what the person put in or took out by hand always wins.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

#: Words that never say what something is about, in both languages.
STOP = frozenset("""a al ante asi aun bajo cada como con contra cual cuando de del desde donde dos el ella ellas ello ellos en entre era
es esa ese eso esta estas este esto estos fue ha hacia hasta hay la las le les lo los mas me mi mis muy ni no nos o os otra otro para
pero por porque que se segun ser si sin sobre son su sus tal tambien te tras tu tus un una unas uno unos y ya yo
the of and to in on for with from by at an as is are was be or not it its this that these those into over under about your my our we you
nuevo nueva nuevos nuevas new old viejo vieja primer primera first last ultimo ultima version copia copy borrador draft final v
hoy ayer manana today yesterday tomorrow enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre
january february march april may june july august september october november december lunes martes miercoles jueves viernes sabado
domingo monday tuesday wednesday thursday friday saturday sunday eur euros http https www com es org pdf docx png jpg
capitulo capitulos chapter chapters escena scene parte part pagina paginas page pages palabras words notas nota note notes documento
document archivo file factura invoice recibo receipt correo mail mensaje message cambio cambios change changes titulo title""".split())
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
_CUT = re.compile(r"[:;,.!?()\[\]{}«»“”\"|/\\]+|\s[-–—]\s")
MAX_SITTING = 25            # more things than this at once is a list being gone through, not work on them
OFTEN = 3                   # times used along with a matter before that alone makes a thing part of it


def fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "")) if not unicodedata.combining(c)).casefold().strip()


def singular(word: str) -> str:
    if len(word) > 4 and word.endswith("es") and word[-3] not in "aeiou":
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def terms(text: Any) -> set[str]:
    """The words of a text that may say what it is about, folded; a plural counts as its singular."""
    out = set()
    for raw in _WORD.findall(str(text or "")):
        word = fold(raw)
        if len(word) >= 3 and word not in STOP and not word.isdigit():
            out.add(singular(word))
    return out


def phrases(title: str) -> dict[str, str]:
    """Runs of one to five words of a title that could name it: folded -> as written."""
    out: dict[str, str] = {}
    for piece in _CUT.split(title):
        words = [m.group(0) for m in _WORD.finditer(piece)]
        flat = [fold(w) for w in words]
        for i in range(len(words)):
            for j in range(i + 1, min(len(words), i + 5) + 1):
                if flat[j - 1] in STOP or flat[j - 1].isdigit() and j - i == 1:
                    continue
                article = flat[i] in ("la", "el", "los", "las", "the") and words[i][:1].isupper() and j - i > 1
                if flat[i] in STOP and not article:
                    continue
                if any(w not in STOP and not w.isdigit() for w in flat[i:j]):
                    out.setdefault(" ".join(flat[i:j]), " ".join(words[i:j]))
    return out


@dataclass
class Thing:
    uri: str
    title: str = ""
    app: str = ""
    kind: str = ""
    type: str = ""
    summary: str = ""
    project: str = ""                                  # the project's name, from the desk or from its app
    heat: float = 0.0                                  # how much the person has used it lately
    days: frozenset = frozenset()
    last: float = 0.0


@dataclass
class Known:
    """A matter there already was. ``members``: uri -> weight, as they were left."""

    id: str
    name: str = ""
    named: bool = False                                # by the person
    pinned: bool = False
    closed: bool = False
    members: dict[str, float] = field(default_factory=dict)
    added: frozenset = frozenset()
    removed: frozenset = frozenset()


@dataclass
class Group:
    id: str                                            # "" when it is new
    name: str
    named: bool
    things: dict[str, float]                           # uri -> how much it belongs, most first
    why: dict[str, str]                                # uri -> hand | project | together | words | made
    heat: float
    last: float
    words: dict[str, float]
    closed: bool = False


def pairs_of_sittings(sittings: Iterable[Iterable[str]]) -> dict[tuple[str, str], float]:
    """How strongly two things go together, from the sittings in which the person used each: always together weighs a
    lot, together once among many other times does not."""
    alone: dict[str, int] = defaultdict(int)
    both: dict[tuple[str, str], float] = defaultdict(float)
    for sitting in sittings:
        uris = sorted(set(sitting))
        for u in uris:
            alone[u] += 1
        if 2 <= len(uris) <= MAX_SITTING:
            share = 1.0 / math.sqrt(len(uris) - 1)
            for i, a in enumerate(uris):
                for b in uris[i + 1:]:
                    both[(a, b)] += share
    return {k: 1.7 * n / math.sqrt(alone[k[0]] * alone[k[1]]) * min(1.0, .45 + .25 * n) for k, n in both.items()}


def communities(edges: dict[str, dict[str, float]], resolution: float = 1.0) -> dict[str, int]:
    """Louvain: node -> community. Always the same answer for the same graph."""
    graph = {n: dict(v) for n, v in edges.items()}
    members = {n: [n] for n in graph}
    while True:
        total = sum(sum(v.values()) for v in graph.values()) or 1.0
        degree = {n: sum(v.values()) for n, v in graph.items()}
        order, home = sorted(graph, key=lambda n: (-degree[n], n)), {n: n for n in graph}
        weight = dict(degree)
        moved_any = False
        for _ in range(20):
            moved = False
            for n in order:
                mine, to = home[n], defaultdict(float)
                for m, w in graph[n].items():
                    if m != n:
                        to[home[m]] += w
                weight[mine] -= degree[n]
                best, gain = mine, to.get(mine, 0.0) - resolution * weight[mine] * degree[n] / total
                for c in sorted(to):
                    g = to[c] - resolution * weight[c] * degree[n] / total
                    if g > gain + 1e-9:
                        best, gain = c, g
                weight[best] += degree[n]
                if best != mine:
                    home[n], moved, moved_any = best, True, True
            if not moved:
                break
        if not moved_any:
            break
        merged: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        joined: dict[str, list[str]] = defaultdict(list)
        for n, v in graph.items():
            joined[home[n]] += members[n]
            for m, w in v.items():
                merged[home[n]][home[m]] += w
        graph, members = {n: dict(v) for n, v in merged.items()}, dict(joined)
    out: dict[str, int] = {}
    for i, c in enumerate(sorted(members, key=lambda c: (-len(members[c]), min(members[c])))):
        for n in members[c]:
            out[n] = i
    return out


class Vocabulary:
    """Which words are rare enough among these things to mean something."""

    def __init__(self, things: Iterable[Thing]):
        self.n = 0
        self.df: dict[str, int] = defaultdict(int)
        for t in things:
            self.n += 1
            for w in terms(f"{t.title} {t.project}"):
                self.df[w] += 1

    def idf(self, word: str) -> float:
        return math.log(1 + (self.n + 1) / (1 + self.df.get(word, 0)))


def _belonging(uris: list[str], edges: Any, reasons: dict[tuple[str, str], str], sittings: list[set[str]]) -> list[str]:
    """Out of what a community pulled in, what is really part of it: of its project, used along with it often, or tied by a
    word or an origin to one that is. A recipe looked up twice on evenings of the novel is not."""
    whole, met, own = set(uris), defaultdict(int), defaultdict(int)
    for s in sittings:
        here = s & whole
        for u in here:
            own[u] += 1
            met[u] += len(here) > 1
    kept = {u for u in uris if any(v.startswith("p:") for v in edges[u]) or met[u] >= OFTEN and met[u] >= .6 * own[u]}
    if not kept:
        return uris
    for _ in range(3):
        words = {v for u in kept for v in edges[u] if v.startswith("w:")}
        more = {u for u in whole - kept if any(v in words for v in edges[u]) or any(v in kept and reasons.get((min(u, v), max(u, v))) == "made" for v in edges[u])}
        if not more:
            break
        kept |= more
    return [u for u in uris if u in kept]


def group(things: dict[str, Thing], links: dict[tuple[str, str], float], known: Iterable[Known] = (),
          reasons: Optional[dict[tuple[str, str], str]] = None, sittings: Iterable[Iterable[str]] = (),
          avoid: Callable[[str], bool] = lambda name: False) -> list[Group]:
    """The matters among ``things``, warmest first. ``links``: pair -> weight; ``reasons``: pair -> made | beside;
    ``sittings``: what was used in each; ``avoid``: the names that say nothing."""
    together = [s for s in (set(x) for x in sittings) if 2 <= len(s) <= MAX_SITTING]
    known = list(known)
    edges: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))

    def tie(a: str, b: str, w: float) -> None:
        if a != b and w > 0:
            edges[a][b] += w
            edges[b][a] += w

    vocabulary = Vocabulary(things.values())
    for (a, b), w in links.items():
        if a in things and b in things:
            tie(a, b, w)
    by_word: dict[str, list[str]] = defaultdict(list)
    for t in things.values():
        edges[t.uri]                                    # a thing on its own is still a node
        if t.project:
            tie(t.uri, "p:" + fold(t.project), 2.6)
        for w in terms(t.title) | terms(t.project):
            by_word[w].append(t.uri)
    wide = max(6, int(len(things) * .16))
    for w, uris in by_word.items():
        if 2 <= len(uris) <= wide:
            for u in uris:
                tie(u, "w:" + w, 1.25 * min(1.4, vocabulary.idf(w) / 2.2) / math.sqrt(max(1, len(terms(things[u].title)) / 3)))
    for k in known:
        node = "m:" + k.id
        for u in k.added:
            if u in things:
                tie(u, node, 9.0)
        for u in k.members:
            if u in things and u not in k.removed and u not in k.added:
                tie(u, node, .9 if k.named or k.pinned else .5)
        if k.named:
            for w in terms(k.name):
                if w in by_word and len(by_word[w]) <= wide:
                    tie(node, "w:" + w, 1.0)
    where = communities(edges, 1.15)

    parts: dict[int, list[str]] = defaultdict(list)
    for node, c in where.items():
        parts[c].append(node)
    owner = {u: k.id for k in known for u in k.added if u in things}
    held = {k.id: k for k in known}
    out: list[Group] = []
    for nodes in parts.values():
        mine = _belonging([n for n in nodes if n in things and n not in owner], edges, reasons or {}, together)
        ids = [n[2:] for n in nodes if n.startswith("m:")]
        seats: dict[str, list[str]] = {i: [] for i in ids}
        rest: list[str] = []
        for u in mine:
            fit = {i: edges[u].get("m:" + i, 0.0) + sum(edges[u].get(v, 0.0) for v in held[i].members if v != u)
                   for i in ids if u not in held[i].removed}
            if len(ids) == 1 and fit:
                seats[ids[0]].append(u)
            elif fit and max(fit.values()) > 0:
                seats[max(sorted(fit), key=fit.get)].append(u)
            else:
                rest.append(u)
        for i, uris in seats.items():
            out.append(_shape(held[i], uris, nodes, things, edges, vocabulary, reasons))
        if rest and (not ids or len(rest) >= 3):
            out.append(_shape(None, rest, nodes, things, edges, vocabulary, reasons))
    for u, i in owner.items():
        target = next((g for g in out if g.id == i), None)
        if target is None:
            target = _shape(held[i], [], [], things, edges, vocabulary, reasons)
            out.append(target)
        target.things = {u: 1.0, **target.things}
        target.why[u] = "hand"
        target.heat += min(6.0, things[u].heat)
        target.last = max(target.last, things[u].last)
    out = [g for g in out if g.things]
    _name(out, things, vocabulary, held, avoid)
    return sorted(out, key=lambda g: (-g.heat, g.name))


def _shape(k: Optional[Known], uris: list[str], nodes: list[str], things: dict[str, Thing], edges: Any, vocabulary: Vocabulary,
           reasons: Optional[dict[tuple[str, str], str]]) -> Group:
    inside = set(nodes) | set(uris)
    score, why = {}, {}
    for u in uris:
        total = sum(edges[u].values())
        here = sum(w for v, w in edges[u].items() if v in inside)
        score[u] = round((here / total if total else 0.0) * (.4 + min(1.0, things[u].heat / 3)), 4)
        by: dict[str, float] = defaultdict(float)
        for v, w in edges[u].items():
            if v in inside and not v.startswith("m:"):
                by["project" if v.startswith("p:") else "words" if v.startswith("w:")
                   else (reasons or {}).get((min(u, v), max(u, v)), "together")] += w
        why[u] = max(sorted(by), key=lambda x: by[x]) if by else "together"
    share: dict[str, float] = defaultdict(float)
    for u in uris:
        for w in terms(f"{things[u].title} {things[u].project}"):
            share[w] += 1
    words = {w: round(n / max(1, len(uris)) * vocabulary.idf(w), 4) for w, n in share.items() if n >= 2 or len(uris) <= 2}
    return Group(id=k.id if k else "", name=k.name if k and k.named else "", named=bool(k and k.named),
                 things=dict(sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))), why=why,
                 heat=round(sum(min(6.0, things[u].heat) for u in uris), 4), last=max((things[u].last for u in uris), default=0.0),
                 words=dict(sorted(words.items(), key=lambda kv: -kv[1])[:24]), closed=bool(k and k.closed))


def _name(groups: list[Group], things: dict[str, Thing], vocabulary: Vocabulary, held: dict[str, Known], avoid: Callable[[str], bool]) -> None:
    """The project most of it belongs to, else the words its titles share, else the title of its main thing."""
    taken = {fold(g.name) for g in groups if g.name}
    for g in sorted(groups, key=lambda g: (-g.heat, min(g.things))):
        if g.name:
            continue
        weight = {u: 1.0 + min(3.0, things[u].heat) for u in g.things}
        total = sum(weight.values()) or 1.0
        options: list[tuple[float, str]] = []
        projects: dict[str, float] = defaultdict(float)
        for u, w in weight.items():
            if things[u].project:
                projects[things[u].project] += w
        options += [(9 + w / total, name) for name, w in projects.items() if w / total >= .34]
        found: dict[str, float] = defaultdict(float)
        count: dict[str, int] = defaultdict(int)
        written: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for u, w in weight.items():
            for key, raw in phrases(things[u].title).items():
                found[key] += w
                count[key] += 1
                written[key][raw] += 1
        for key, w in found.items():
            if count[key] < 2 or w / total < .16:
                continue
            real = [x for x in key.split() if x not in STOP]
            rare = sum(vocabulary.idf(singular(x)) for x in real) / max(1, len(real))
            raw = max(sorted(written[key]), key=lambda r: written[key][r])
            proper = any(x[:1].isupper() for x in raw.split()[1:]) or (raw[:1].isupper() and count[key] >= 3)
            options.append((min(1.0, 1.6 * w / total) * rare * (1 + .32 * (len(real) - 1)) * (1.25 if proper else 1.0), raw))
        main = max(g.things, key=lambda u: (weight[u], u))
        options.append((.01, things[main].title or things[main].uri))
        options = [o for o in options if not avoid(o[1])] or options[-1:]
        old = held.get(g.id)
        if old and old.name:                                   # it keeps its name while that name still fits
            options = [(s * 1.35 if fold(n) == fold(old.name) else s, n) for s, n in options]
        name = things[main].title
        for _score, option in sorted(options, key=lambda o: (-o[0], o[1])):
            name = option
            if fold(option) not in taken:
                break
        name = " ".join(name.split())[:80]
        g.name = name[:1].upper() + name[1:]
        taken.add(fold(g.name))


def belongs(text: str, groups: Iterable[tuple[str, dict[str, float]]], floor: float = .9) -> Optional[str]:
    """The matter a text is about by its words (a notice, a deadline), or None when it is not clear. ``groups``: id ->
    the ``words`` of a :class:`Group` plus those of its name."""
    said = terms(text)
    if not said:
        return None
    score = sorted(((sum(w for t, w in words.items() if t in said), i) for i, words in groups), reverse=True)
    if not score or score[0][0] < floor or (len(score) > 1 and score[1][0] > .72 * score[0][0]):
        return None
    return score[0][1]
