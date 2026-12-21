"""Finding what the person keeps and what they discard, without making anything up.

A *case* is one decided change: where it was, its traits (:mod:`taste_traits`) and what the person did with it. A
*preference* is a trait whose changes are nearly always kept, or nearly always discarded, in one place and more than the other
changes of that same place. :func:`learn` looks for them; it is arithmetic over the cases, with no model, and it is built to
stay silent when in doubt:

* **It compares like with like.** A trait is measured against the other changes of the same field of the same type of thing
  (whoever keeps every title says nothing about short texts), with an exact test, so few cases give little certainty
  instead of a wrong one.
* **Changes decided together are not separate opinions.** How alike the verdicts inside one proposal are is measured, and
  twenty changes of one proposal count for the few opinions they are worth; «discard all» counts for about one.
* **It looks at hundreds of things**, so chance alone would find some: the bar rises with how many were looked at
  (Benjamini-Hochberg).
* **It keeps the cause and leaves what comes with it.** Who discards adverbs also discards longer texts, since adverbs make
  them longer. The clearest preference is taken first, its cases are set aside and the search starts again with the rest.
* **It says it no wider than it was seen**, and forgets: what the latest cases contradict is dropped, and what no case
  has supported for months expires.

Standard library only.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from statistics import NormalDist
from typing import Iterable, Mapping, Optional, Sequence

from .taste_traits import is_narrow, join_fields

DAY = 86400.0
WINDOW = 365 * DAY            # older cases no longer count
RECENT = 75 * DAY             # looked at apart, to notice a change of mind
FALSE_SHARE = 0.05            # how many of the findings may be chance
MAYBE_SHARE = 0.2             # the same for those only shown to the person, to say yes or no
MIN_CASES, MIN_PROPOSALS = 5.0, 3
ALIKE = 0.15                  # how much two verdicts of one proposal agree beyond chance, until there is enough to measure it
MOST = 40
KEEP, DISCARD = "keep", "discard"
ANY = "*"
#: Where every change does one or the other, disliking one is liking the other: only the dislike is told.
OPPOSITE = {a: b for pair in (("fills", "overwrites"), ("up", "down"), ("later", "earlier"), ("on", "off"), ("rounder", "squarer"), ("lighter", "darker"),
                              ("vivid", "muted"), ("warmer", "cooler")) for a, b in (pair, pair[::-1])}
_N = NormalDist()

Scope = tuple[str, ...]


@dataclass(frozen=True)
class Case:
    """One decided change. ``traits`` are those the person accepted and ``against`` those they refused: all of them on one side,
    unless the change was kept and then corrected by hand."""

    id: str
    app: str
    kind: str
    field: str
    proposal: str
    ts: float
    kept: bool
    traits: frozenset[str] = frozenset()
    against: frozenset[str] = frozenset()

    def scopes(self) -> tuple[Scope, ...]:
        return (ANY,), (self.app,), (self.app, self.kind), (self.app, self.kind, self.field)

    def inside(self, scope: Scope) -> bool:
        return scope == (ANY,) or scope == (self.app, self.kind, self.field)[:len(scope)]

    def says(self, trait: str) -> Optional[bool]:
        """Whether the person accepted this trait here; None when the change does not have it."""
        return True if trait in self.traits else False if trait in self.against else None


@dataclass(frozen=True)
class Evidence:
    kept: int = 0
    total: int = 0
    rest_kept: int = 0
    rest_total: int = 0
    cases: float = 0.0            # opinions they are worth
    proposals: int = 0
    rate: float = 0.5             # share kept, each opinion once
    rest: float = 0.5
    z: float = 0.0                # positive: kept more than the rest

    @property
    def lean(self) -> str:
        return KEEP if self.z > 0 else DISCARD

    @property
    def p(self) -> float:
        return 2 * _N.cdf(-abs(self.z))

    def strong(self, narrow: bool = False) -> bool:
        """Lopsided enough to be worth telling, apart from being certain."""
        if self.cases < MIN_CASES or self.proposals < MIN_PROPOSALS + narrow or self.rest_total < 3:
            return False
        if self.lean == DISCARD:
            return self.rate <= (0.12 if narrow else 0.3) and self.rest - self.rate >= 0.25
        return self.rate >= (0.92 if narrow else 0.78) and self.rate - self.rest >= 0.2


@dataclass(frozen=True)
class Found:
    """A preference the cases support."""

    scope: Scope
    trait: str
    lean: str
    evidence: Evidence
    p: float
    first_ts: float
    last_ts: float
    expires: float
    support: tuple[str, ...] = field(default=(), compare=False)          # ids of its cases, the latest first
    sure: bool = True                                                    # False: worth asking the person, not telling an agent

    @property
    def key(self) -> str:
        return "/".join(p.replace("%", "%25").replace("/", "%2F") for p in self.scope) + "|" + self.trait


# ---------------------------------------------------------------------------------------------------------------------
# certainty
# ---------------------------------------------------------------------------------------------------------------------

def _hypergeometric(n: int, k: int, m: int) -> list[float]:
    """Chances of each number of kept ones among ``m`` picked from ``n`` with ``k`` kept."""
    low, high = max(0, m + k - n), min(m, k)
    out = [0.0] * (high + 1)
    total = math.comb(n, m)
    for a in range(low, high + 1):
        out[a] = math.comb(k, a) * math.comb(n - k, m - a) / total
    return out


def certainty(tables: Iterable[tuple[int, int, int, int]]) -> float:
    """How far from chance several independent tables ``(n, kept, with the trait, with the trait and kept)`` are, as a
    normal deviate (positive: kept more)."""
    tables = [t for t in tables if 0 < t[1] < t[0] and 0 < t[2] < t[0]]
    seen, mean, info = 0, 0.0, 0.0
    for n, k, m, a in tables:
        seen += a
        mean += m * k / n
        info += m * k * (n - k) * (n - m) / (n * n * (n - 1))
    if info <= 0:
        return 0.0
    if info > 80:                                                         # enough for the normal curve
        away = seen - mean
        return math.copysign(max(0.0, abs(away) - 0.25), away) / math.sqrt(info)
    chances = [1.0]
    for n, k, m, _a in tables:
        one, out = _hypergeometric(n, k, m), [0.0] * (len(chances) + min(m, k))
        for i, left in enumerate(chances):
            if left:
                for j, right in enumerate(one):
                    out[i + j] += left * right
        chances = out
    here = chances[seen] if seen < len(chances) else 0.0
    up, down = sum(chances[seen + 1:]) + here / 2, sum(chances[:seen]) + here / 2
    tail = max(min(up, down), 1e-300)
    return math.copysign(-_N.inv_cdf(tail), 1 if up < down else -1) if tail < 0.5 else 0.0


def likeness(cases: Iterable[Case]) -> dict[str, float]:
    """For each app, how much the verdicts of one proposal agree beyond chance (intraclass correlation), drawn towards
    :data:`ALIKE` while there are few proposals."""
    groups: dict[str, dict[tuple, list[int]]] = defaultdict(dict)
    for c in cases:
        unit = groups[c.app].setdefault((c.kind, c.proposal), [0, 0])
        unit[0] += 1
        unit[1] += c.kept
    out = {}
    for app, units in groups.items():
        several = [(n, k) for n, k in units.values() if n > 1]
        total = sum(n for n, _k in several)
        mean = sum(k for _n, k in several) / total if total else 0.5
        pairs = sum(n * (n - 1) for n, _k in several)
        spread = mean * (1 - mean)
        agree = sum((k - n * mean) ** 2 - (k * (1 - mean) ** 2 + (n - k) * mean ** 2) for n, k in several)
        here = agree / pairs / spread if pairs and spread > 0 else ALIKE
        weight = len(several) / (len(several) + 15)
        out[app] = min(0.9, max(0.05, weight * here + (1 - weight) * ALIKE))
    return out


def _by_place(trait: str) -> bool:
    """Most traits are compared inside one field; where or how a change is made can only be compared across them."""
    return not trait.startswith(("at:", "op:", "tool:"))


def weigh(cases: Iterable[Case], trait: str, alike: Mapping[str, float]) -> Evidence:
    """All that some cases say about a trait."""
    by_place = _by_place(trait)
    units: dict[tuple, list] = {}
    for c in cases:
        unit = units.setdefault((c.app, c.kind, c.field if by_place else "", c.proposal), [0, 0, 0, 0])
        said = c.says(trait)
        unit[0] += 1
        unit[1] += c.kept if said is None else said
        if said is not None:
            unit[2] += 1
            unit[3] += said
    return _weigh_units(units, alike)


def _weigh_units(units: Mapping[tuple, Sequence[int]], alike: Mapping[str, float]) -> Evidence:
    places: dict[tuple, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])      # worth and kept: with it, without it
    having: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    for key, u in units.items():
        having[key[:3]][0] += u[0]
        having[key[:3]][1] += u[2]
    comparable = {place for place, (n, m) in having.items() if 0 < m < n}
    kept = total = rest_kept = rest_total = proposals = 0
    for key, (n, k, m, a) in units.items():
        if key[:3] not in comparable:                                     # there all the changes have it, or none
            continue
        kept, total, rest_kept, rest_total, proposals = kept + a, total + m, rest_kept + k - a, rest_total + n - m, proposals + (m > 0)
        close, cell = alike.get(key[0], ALIKE), places[key[:3]]
        if m:
            worth = 1 / (1 + (m - 1) * close)
            cell[0] += m * worth
            cell[1] += a * worth
        if n > m:
            worth = 1 / (1 + (n - m - 1) * close)
            cell[2] += (n - m) * worth
            cell[3] += (k - a) * worth
    tables, sums = [], [0.0, 0.0, 0.0, 0.0]
    for cell in places.values():
        sums = [s + v for s, v in zip(sums, cell)]
        m, rest = round(cell[0]), round(cell[2])
        a, b = min(m, round(cell[1])), min(rest, round(cell[3]))
        tables.append((m + rest, a + b, m, a))
    return Evidence(kept, total, rest_kept, rest_total, sums[0], proposals, sums[1] / sums[0] if sums[0] else 0.5, sums[3] / sums[2] if sums[2] else 0.5,
                    certainty(tables))


# ---------------------------------------------------------------------------------------------------------------------
# looking
# ---------------------------------------------------------------------------------------------------------------------

def _prepared(cases: Iterable[Case]) -> list[Case]:
    """Fields that differ in the name of an item joined, and the field itself as one more thing to like or not."""
    cases = list(cases)
    places: dict[tuple[str, str], set[str]] = defaultdict(set)
    for c in cases:
        places[(c.app, c.kind)].add(c.field)
    joined = {where: join_fields(some) for where, some in places.items()}
    out = []
    for c in cases:
        where = joined[(c.app, c.kind)].get(c.field, c.field)
        here = frozenset({"at:" + where}) if where else frozenset()
        out.append(replace(c, field=where, traits=c.traits | here) if c.kept else replace(c, field=where, against=c.against | here))
    return out


@dataclass
class _Candidate:
    scope: Scope
    trait: str
    evidence: Evidence


class _Search:
    def __init__(self, cases: Sequence[Case], share: float = FALSE_SHARE) -> None:
        self.cases = list(cases)
        self.alike = likeness(self.cases)
        self.share = share

    def weigh(self, cases: Iterable[Case], trait: str) -> Evidence:
        return weigh(cases, trait, self.alike)

    def candidates(self, cases: Sequence[Case]) -> tuple[list[_Candidate], int, int]:
        """Every (place, trait) that is lopsided with enough cases, and how many were looked at (common traits, narrow ones)."""
        inside: dict[tuple[Scope, bool], dict[tuple, list[int]]] = defaultdict(dict)
        seen: dict[tuple[Scope, str], dict[tuple, list[int]]] = defaultdict(dict)
        for c in cases:
            units = {True: (c.app, c.kind, c.field, c.proposal), False: (c.app, c.kind, "", c.proposal)}
            scopes = c.scopes()
            for scope in scopes:
                for by_place, unit in units.items():
                    cell = inside[(scope, by_place)].setdefault(unit, [0, 0])
                    cell[0] += 1
                    cell[1] += c.kept
            for some, said in ((c.traits, 1), (c.against, 0)):
                for trait in some:
                    unit = units[_by_place(trait)]
                    for scope in (scopes if _by_place(trait) else scopes[2:3]):
                        cell = seen[(scope, trait)].setdefault(unit, [0, 0, 0])
                        cell[0] += 1
                        cell[1] += said
                        cell[2] += c.kept and not said
        out, looked, looked_narrow = [], 0, 0
        counted: set[tuple] = set()
        for (scope, trait), cells in sorted(seen.items(), key=lambda kv: (kv[0][0] == (ANY,), -len(kv[0][0]), kv[0])):    # the tightest place first
            if len(cells) < MIN_PROPOSALS or sum(c[0] for c in cells.values()) < MIN_CASES:
                continue
            mark = (trait, frozenset(cells))                               # the same cases as in a tighter place say nothing new
            if mark in counted and _by_place(trait):
                continue
            counted.add(mark)
            units = {key: [n, k - cells.get(key, (0, 0, 0))[2], *cells.get(key, (0, 0, 0))[:2]] for key, (n, k) in inside[(scope, _by_place(trait))].items()}
            evidence = _weigh_units(units, self.alike)
            if evidence.cases < MIN_CASES or not evidence.rest_total:
                continue
            narrow = is_narrow(trait)
            looked, looked_narrow = looked + (not narrow), looked_narrow + narrow
            if evidence.strong(narrow):
                out.append(_Candidate(scope, trait, evidence))
        return out, looked, looked_narrow

    def agree(self, cases: Sequence[Case], one: _Candidate) -> bool:
        """A wide place needs all its parts: none says the opposite, and what is left without the largest one still says it."""
        depth = 0 if one.scope == (ANY,) else len(one.scope)
        if depth >= 3 or not _by_place(one.trait):
            return True
        parts: dict[str, list[Case]] = defaultdict(list)
        for c in cases:
            if c.inside(one.scope):
                parts[(c.app, c.kind, c.field)[depth]].append(c)
        said = {name: self.weigh(some, one.trait) for name, some in parts.items() if any(c.says(one.trait) is not None for c in some)}
        if len(said) == 1:
            return True

        def good(e: Evidence) -> float:
            return e.rate if one.evidence.lean == KEEP else 1 - e.rate

        if any(e.cases >= 3 and good(e) < 0.6 for e in said.values()):
            return False
        largest = max(said, key=lambda name: said[name].cases)
        others = self.weigh((c for name in said if name != largest for c in parts[name]), one.trait)
        return others.cases >= MIN_CASES and others.lean == one.evidence.lean and others.p <= 0.01 and good(others) >= 0.7

    def widest(self, cases: Sequence[Case], candidates: Iterable[_Candidate]) -> list[_Candidate]:
        """One place for each trait: the widest where every part agrees."""
        by_trait: dict[str, list[_Candidate]] = defaultdict(list)
        for c in candidates:
            by_trait[c.trait].append(c)
        out: list[_Candidate] = []
        for options in by_trait.values():
            taken: list[_Candidate] = []
            for option in sorted(options, key=lambda c: len(c.scope) if c.scope != (ANY,) else 0):
                if not any(covers(t.scope, option.scope) for t in taken) and self.agree(cases, option):
                    taken.append(option)
            out += taken
        return out

    def rival(self, cases: Sequence[Case], best: _Candidate, others: Iterable[_Candidate]) -> Optional[_Candidate]:
        """Another one that keeps saying something without the cases of ``best``, while ``best`` says nothing without its."""
        for r in others:
            if r is best or not (covers(best.scope, r.scope) or covers(r.scope, best.scope)):
                continue
            a = self.weigh((c for c in _outside(cases, r) if c.inside(best.scope)), best.trait)
            b = self.weigh((c for c in _outside(cases, best) if c.inside(r.scope)), r.trait)
            left, right = a.z * (1 if best.evidence.z > 0 else -1), b.z * (1 if r.evidence.z > 0 else -1)
            if right > 2.0 and right > left + 1.0:
                return r
        return None

    def run(self) -> list[_Candidate]:
        left, chosen = self.cases, []
        while len(chosen) < MOST and len(left) >= MIN_CASES:
            found, looked, looked_narrow = self.candidates(left)
            passed = _bar([c for c in found if not is_narrow(c.trait)], looked, self.share) \
                + _bar([c for c in found if is_narrow(c.trait)], looked_narrow, self.share / 2)
            passed = sorted(self.widest(left, passed), key=lambda c: (c.evidence.p, len(c.scope), c.trait))
            if not passed:
                break
            best = passed[0]
            for _ in range(4):
                better = self.rival(left, best, passed)
                if better is None:
                    break
                best = better
            best = self.sharper(left, best)
            chosen.append(best)
            left = _outside(left, best)
        return [c for c in chosen if self.lately(c) and self.stands(c, [o for o in chosen if o is not c])]

    def sharper(self, cases: Sequence[Case], best: _Candidate) -> _Candidate:
        """What is said of a whole field, when only some of its changes are behind it, is said of those; and of two opposites,
        the one the person does not want."""
        if best.trait.startswith(("at:", "op:")):
            here = [c for c in cases if c.inside(best.scope) and c.says(best.trait) is not None]
            fields = {c.field for c in here}
            traits = {t for c in here for t in (*c.traits, *c.against) if _by_place(t) and not is_narrow(t)} if len(fields) == 1 else set()
            scope = (*best.scope[:2], *fields)
            inner = [_Candidate(scope, t, e) for t in sorted(traits) for e in [self.weigh(here, t)] if e.strong() and e.p <= 0.02]
            inner = [c for c in inner if c.evidence.lean == best.evidence.lean or OPPOSITE.get(c.trait) in traits]
            if inner:
                best = min(inner, key=lambda c: c.evidence.p)
        other = OPPOSITE.get(best.trait)
        if other and best.evidence.lean == KEEP:
            here = [c for c in cases if c.inside(best.scope)]
            evidence = self.weigh(here, other)
            if evidence.lean == DISCARD and evidence.strong() and sum(1 for c in here if c.says(best.trait) is None and c.says(other) is None) <= 0.1 * len(here):
                return _Candidate(best.scope, other, evidence)
        return best

    def stands(self, one: _Candidate, others: Sequence[_Candidate]) -> bool:
        """It was found first; it still has to say something where the later ones are absent."""
        cases: Sequence[Case] = self.cases
        for other in others:
            cases = _outside(cases, other)
        evidence = self.weigh((c for c in cases if c.inside(one.scope)), one.trait)
        return evidence.cases < MIN_CASES or evidence.lean == one.evidence.lean and evidence.p <= 0.05

    def lately(self, one: _Candidate) -> bool:
        """The latest proposals do not say the opposite."""
        units: dict[str, list[int]] = {}
        for c in sorted((c for c in self.cases if c.inside(one.scope) and c.says(one.trait) is not None), key=lambda c: -c.ts):
            if c.proposal not in units and len(units) >= 6:
                break
            unit = units.setdefault(c.proposal, [0, 0])
            unit[0] += 1
            unit[1] += bool(c.says(one.trait)) == (one.evidence.lean == KEEP)
        rates = [good / n for n, good in units.values()]
        return bool(rates) and sum(rates) / len(rates) >= 0.6 and (len(rates) < 3 or sum(rates[:3]) >= 1)


def covers(wide: Scope, tight: Scope) -> bool:
    return wide == (ANY,) or tight[:len(wide)] == wide


def _outside(cases: Iterable[Case], one: _Candidate) -> list[Case]:
    return [c for c in cases if c.says(one.trait) is None or not c.inside(one.scope)]


def _bar(candidates: list[_Candidate], looked: int, share: float) -> list[_Candidate]:
    """Those that chance does not explain, given how many places and traits were looked at (Benjamini-Hochberg)."""
    ranked = sorted(candidates, key=lambda c: c.evidence.p)
    last = 0
    for i, c in enumerate(ranked, 1):
        if c.evidence.p <= share * i / max(looked, 1):
            last = i
    return ranked[:last]


def learn(cases: Iterable[Case], *, now: float, share: float = FALSE_SHARE, maybe: float = 0.0) -> list[Found]:
    """The preferences that ``cases`` support at ``now``, the best supported first. With ``maybe`` (a looser share), those that
    only pass it follow, with ``sure=False``."""
    cases = list(cases)
    found = _learn(cases, now, share)
    if maybe > share:
        sure = {(f.trait, f.lean) for f in found}
        found += [replace(f, sure=False) for f in _learn(cases, now, maybe)
                  if (f.trait, f.lean) not in sure and not any(s.evidence.total and set(f.support) <= set(s.support) for s in found)]
    return found


def still(cases: Iterable[Case], scope: Scope, trait: str, lean: str, *, now: float) -> Optional[Found]:
    """A preference already known, looked at on its own: what it takes to go on being told is less than to be found among hundreds."""
    live = _prepared(c for c in cases if now - WINDOW <= c.ts <= now + DAY)
    search = _Search(live)
    evidence = search.weigh((c for c in live if c.inside(scope)), trait)
    one = _Candidate(scope, trait, evidence)
    if evidence.lean != lean or evidence.p > 0.02 or not evidence.strong(is_narrow(trait)) or not search.lately(one):
        return None
    found = _finding(search, live, one)
    return found if found.expires > now else None


def _finding(search: _Search, live: Sequence[Case], one: _Candidate) -> Found:
    inside = [c for c in live if c.inside(one.scope)]
    having = sorted((c for c in inside if c.says(one.trait) is not None), key=lambda c: -c.ts)
    last = next(c.ts for c in having if bool(c.says(one.trait)) == (one.evidence.lean == KEEP))
    evidence = search.weigh(inside, one.trait)
    return Found(one.scope, one.trait, one.evidence.lean, evidence, one.evidence.p, having[-1].ts, last, last + (90 + 3 * min(evidence.cases, 30)) * DAY,
                 tuple(c.id for c in having))


def _learn(cases: Iterable[Case], now: float, share: float) -> list[Found]:
    live = _prepared(c for c in cases if now - WINDOW <= c.ts <= now + DAY)
    if len(live) < MIN_CASES:
        return []
    search = _Search(live, share)
    found = search.run()
    lately = [c for c in live if c.ts >= now - RECENT]
    if len(lately) < len(live):
        known = {(c.trait, c.evidence.lean) for c in found}
        found += [c for c in _Search(lately, share / 2).run() if (c.trait, c.evidence.lean) not in known]
    out = [f for f in (_finding(search, live, one) for one in found) if f.expires > now]
    return sorted(out, key=lambda f: (f.p, f.key))


__all__ = ["Case", "Evidence", "Found", "learn", "still", "weigh", "likeness", "certainty", "covers", "KEEP", "DISCARD", "ANY", "DAY", "WINDOW",
           "FALSE_SHARE", "MAYBE_SHARE", "ALIKE"]
