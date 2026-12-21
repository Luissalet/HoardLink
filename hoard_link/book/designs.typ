// The five interiors. Every measure is in millimetres or points of the printed
// page; `lines` × `leading` is the exact height of the text block, so facing
// pages share one baseline grid.
#let designs = (
  // A literary novel, set the Renaissance way: symmetrical, no running heads.
  aldina: (
    name: (es: "Aldina", en: "Aldine"),
    trim: (135, 210), inside: 17, outside: 21, top: 19, lines: 33,
    font: "EB Garamond", size: 11.5, leading: 14.2, indent: 1.25,
    head-font: "EB Garamond", onum: true, open: "recto", drop-cap: 3, small-caps-words: 4,
    scene: "❦", sink: 9,
  ),
  // Contemporary fiction: everything hangs from the left, chapter figures in the margin of the page.
  meseta: (
    name: (es: "Meseta", en: "Plateau"),
    trim: (140, 215), inside: 19, outside: 22, top: 25, lines: 32,
    font: "Alegreya", size: 10.8, leading: 14.2, indent: 1.4,
    head-font: "Alegreya", onum: true, open: "any", drop-cap: 0, small-caps-words: 5,
    scene: "blank", sink: 8,
  ),
  // A paperback: many words to the page and still easy on the eye.
  bolsillo: (
    name: (es: "Bolsillo", en: "Pocket"),
    trim: (120, 185), inside: 15, outside: 14, top: 18, lines: 35,
    font: "Vollkorn", size: 9.1, leading: 12.0, indent: 1.3,
    head-font: "Vollkorn", onum: true, open: "any", drop-cap: 0, small-caps-words: 0,
    scene: "* * *", sink: 7,
  ),
  // Essays and non-fiction: numbered sections, notes at the foot, figures with captions.
  ensayo: (
    name: (es: "Ensayo", en: "Essay"),
    trim: (150, 230), inside: 20, outside: 28, top: 24, lines: 37,
    font: "Source Serif 4", size: 9.8, leading: 13.6, indent: 1.4,
    head-font: "Radio Canada", onum: true, open: "recto", drop-cap: 0, small-caps-words: 0,
    scene: "blank", sink: 8, float: true,
  ),
  // Pictures and words: a text column and a margin column for data, maps and captions.
  lamina: (
    name: (es: "Lámina", en: "Plate"),
    trim: (190, 250), inside: 18, outside: 67, top: 20, lines: 41,
    font: "Literata", size: 9.6, leading: 14.4, indent: 1.4, side: 44, gutter: 5,
    head-font: "Radio Canada", onum: true, open: "any", drop-cap: 0, small-caps-words: 0,
    scene: "blank", sink: 0, float: true,
  ),
)

#let words = (
  es: (contents: "Índice", chapter: "Capítulo", part: "Parte", notes: "Notas", set-in: "Compuesto en", on: "sobre", points: "puntos", pages: "páginas", above: "Arriba", before: "Página anterior", after: "Página siguiente", page: "Página"),
  en: (contents: "Contents", chapter: "Chapter", part: "Part", notes: "Notes", set-in: "Set in", on: "on", points: "point", pages: "pages", above: "Above", before: "Previous page", after: "Next page", page: "Page"),
)
