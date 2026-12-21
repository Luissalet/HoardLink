"""The orders that are usually given: a sentence and the kind of thing it starts from.

There are no steps here. Each one is planned like any other sentence, from what the installed apps declare, so it gets better
when an app learns something and says so when nothing here can do it.
"""

from __future__ import annotations

from typing import Any

KINDS: tuple[dict[str, Any], ...] = (
    {"id": "figure", "of": ["character"],
     "name": {"es": "Del personaje a la figura", "en": "From the character to the figure"},
     "words": {"es": "Haz el arte de este personaje, su modelo 3D, y un render y una figura para imprimir a partir del modelo",
               "en": "Make the art of this character, its 3D model, and a render and a figure to print from the model"}},
    {"id": "trailer", "of": ["text"], "kinds": ["writing", "chapter"],
     "name": {"es": "Del capítulo al tráiler", "en": "From the chapter to the trailer"},
     "words": {"es": "Haz el cartel y el tráiler de este capítulo", "en": "Make the poster and the trailer of this chapter"}},
    {"id": "meeting", "of": ["audio"], "kinds": ["recording", "meeting"],
     "name": {"es": "De la reunión a la presentación", "en": "From the meeting to the presentation"},
     "words": {"es": "Saca el acta de esta reunión y una presentación a partir del acta", "en": "Take the minutes of this meeting and make a presentation from the minutes"}},
    {"id": "model", "of": ["place", "image"], "kinds": ["map", "place", "terrain", "trip"],
     "name": {"es": "Del mapa a la maqueta", "en": "From the map to the scale model"},
     "words": {"es": "Haz una maqueta de este mapa para imprimir y un render a partir de la maqueta", "en": "Make a scale model of this map to print and a render from the scale model"}},
    {"id": "listings", "of": ["mesh"], "many": 6,
     "name": {"es": "De las piezas a sus fichas", "en": "From the parts to their listings"},
     "words": {"es": "Haz una foto y la ficha de cada una de estas piezas", "en": "Make a picture and the listing of each of these parts"}},
    {"id": "book", "of": ["place"], "kinds": ["trip"],
     "name": {"es": "Del viaje al libro", "en": "From the trip to the book"},
     "words": {"es": "Haz el libro de este viaje en PDF", "en": "Make the book of this trip in PDF"}},
)

__all__ = ["KINDS"]
