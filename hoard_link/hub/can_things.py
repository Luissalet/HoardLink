"""Which of the person's things a text names. The words are those of :mod:`find_words`; with the family's index of things
the facet asks it first, and this ranks what it brings by the same measure as the abilities, so both can be joined."""

from __future__ import annotations

from typing import Any, Iterable

from .can_plans import Asked, Catalogue, roots_of


def rank(cat: Catalogue, asked: Asked, rows: Iterable[dict[str, Any]], limit: int = 14) -> list[dict[str, Any]]:
    """The rows that answer some word of the text, best first. What names the thing (its title) counts most; its type or
    its project alone put it forward only when nothing is named better. ``rows`` come newest first."""
    weights, _ = cat.cover(asked)
    whole = sum(weights) or 1.0
    scored = []
    for n, row in enumerate(rows):
        said = cat.answers(cat.thing_words(row), asked)
        score = sum(w * v for w, v in zip(weights, said)) / whole
        if score <= 0.04:
            continue
        titled = roots_of(row.get("title"))
        named = sum(w for w, (_, many) in zip(weights, asked.terms) if next(iter(many)) in titled) / whole
        fresh = 1.0 / (1.0 + n / 12.0)
        scored.append((score + 0.5 * named + (0.25 if asked.latest else 0.05) * fresh, -n, row))
    scored.sort(key=lambda s: (-s[0], -s[1]))
    return [row for _, _, row in scored[:limit]]


__all__ = ["rank"]
