"""What an ability means, for sentences that share no word with it: «qué me falta por estudiar» and «study plan until the exam».

The family's small text encoder (:mod:`hoard_link.encoder`, through the facet ``find``, that gives its memory back when nobody
asks) turns the sentence of every ability into a vector, once, and keeps it in ``can.db``; a question becomes another and the
nearest abilities get a hint that :mod:`can_plans` adds to the words. Without the encoder nothing changes: :meth:`Meaning.near`
answers an empty dict.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from typing import Any, Callable, Iterable

from .. import encoder

logger = logging.getLogger("hoard_hub.can")

BATCH = 32
REST = 3.0                       # rests this many times what it works
FLOOR, CEILING = 0.36, 0.56      # a cosine below the first says nothing; above the second it is the same thing said otherwise
KEPT = 60


def sentence(ability: Any) -> str:
    """What is read of an ability: its sentence in both languages and the other ways of saying it."""
    does = ability.does
    also = str(ability.extra.get("also") or "")
    return ". ".join(dict.fromkeys(t for t in (does.get("es", ""), also[:240], does.get("en", "")) if t))[:500]


class Meaning:
    """The vectors of the abilities. ``rows`` and ``write`` are those of the facet's database; ``embed(texts, kind)`` answers
    ``{ok, model, vectors}``."""

    def __init__(self, rows: Callable[..., list[tuple]], write: Callable[..., None], closing: Any, embed: Callable[[list[str], str], dict[str, Any]]):
        self._rows, self._write, self._closing, self._embed = rows, write, closing, embed
        self._lock = threading.Lock()
        self._keys: list[str] = []
        self._matrix: Any = None
        self._built: tuple[Any, ...] = ()
        self._loading = False

    def fill(self, abilities: Iterable[Any]) -> int:
        """Read what has not been read yet, slowly, from the facet's own thread. How many were new."""
        abilities = list(abilities)
        if not abilities or not encoder.installed():
            return 0
        said = {a.key: sentence(a) for a in abilities}
        want = {key: hashlib.sha1(text.encode()).hexdigest()[:20] for key, text in said.items()}
        built = (len(want), hash(tuple(sorted(want.items()))))
        if built == self._built:
            return 0
        self._write("CREATE TABLE IF NOT EXISTS meaning (hash TEXT PRIMARY KEY, model TEXT NOT NULL, vector BLOB NOT NULL)")
        import numpy as np
        have = {h for (h,) in self._rows("SELECT hash FROM meaning WHERE model=?", (encoder.DEFAULT,))}
        left = [(h, said[key]) for h, key in {h: key for key, h in want.items()}.items() if h not in have]
        for start in range(0, len(left), BATCH):
            if self._closing.is_set():
                return start
            some, began = left[start:start + BATCH], time.monotonic()
            answer = self._embed([text for _, text in some], "document")
            if not answer.get("ok"):
                return start
            for (hashed, _), vector in zip(some, answer["vectors"]):
                self._write("INSERT OR REPLACE INTO meaning(hash, model, vector) VALUES(?,?,?)", (hashed, answer["model"], np.asarray(vector, np.float32).tobytes()))
            self._closing.wait(min(2.0, REST * (time.monotonic() - began)))
        stored = dict(self._rows("SELECT hash, vector FROM meaning WHERE model=?", (encoder.DEFAULT,)))
        keys = [k for k, h in want.items() if h in stored]
        matrix = np.frombuffer(b"".join(stored[want[k]] for k in keys), dtype=np.float32).reshape(len(keys), -1) if keys else None
        with self._lock:
            self._keys, self._matrix, self._built = keys, matrix, built
        gone = set(stored) - set(want.values())
        for hashed in gone if len(gone) > 200 else ():                # sentences nobody says any more
            self._write("DELETE FROM meaning WHERE hash=?", (hashed,))
        return len(left)

    def _warm(self) -> None:
        """Read the model behind the first question: that one is answered by its words."""
        if self._loading:
            return
        self._loading = True

        def read() -> None:
            try:
                self._embed(["hola"], "query")
            except Exception:  # noqa: BLE001 - the words go on answering
                logger.warning("the text encoder could not be read", exc_info=True)
            finally:
                self._loading = False
        threading.Thread(target=read, name="can-meaning", daemon=True).start()

    def near(self, text: str) -> dict[str, float]:
        """``{key: 0..1}`` of the abilities that mean something like ``text``."""
        with self._lock:
            keys, matrix = self._keys, self._matrix
        if matrix is None or len(text.split()) < 2:
            return {}
        if not encoder.status().get("loaded"):
            self._warm()
            return {}
        import numpy as np
        answer = self._embed([text], "query")
        if not answer.get("ok"):
            return {}
        found = matrix @ np.asarray(answer["vectors"][0], np.float32)
        best = found.argsort()[::-1][:KEPT]
        return {keys[i]: round(min(1.0, (float(found[i]) - FLOOR) / (CEILING - FLOOR)), 3) for i in best if found[i] > FLOOR}


__all__ = ["Meaning", "sentence"]
