# Books: from a description to printed pages

`hoard_link/fam_book.py` turns a `hoard.book/1` document (plain JSON) into a PDF set like a book from a publisher: one baseline grid shared by
facing pages, real small capitals, old style figures and drop caps, hyphenation in Spanish and English, dialogue dashes that hold on to
their words, no widows or orphans, running heads that keep quiet on openings, blanks and plates. The engine is Typst.

```python
from .hoard_link import fam_book
r = fam_book.render(book, "out.pdf", assets="photos/")            # {"path", "pages", "bytes", "places"}
r = fam_book.render(book, "print.pdf", kind="print")              # 3 mm of bleed, crop marks, TrimBox and BleedBox, black ink alone
c = fam_book.cover(book, "cover.pdf", pages=r["pages"])           # back, spine and front; {"path", "spine", "width", "height"} in mm
blocks = fam_book.from_markdown(text)
```

`fam_book.BookError` says what is wrong and where. `places` gives the page and the point where each block starts, by its `id`.
`python hoard_link/fam_book.py book.json out.pdf [--print] [--cover cover.pdf] [--design aldina]` does the same from a terminal.

## Bring it to an app

```
python scripts/sync_vendored.py --apps hermes --book
```

`--book` copies `hoard_link/book/` (templates and fonts, 4.5 MB) the first time; from then on every sync keeps it up to date, and apps without
the folder never get it. Requirements: `typst>=0.14,<0.16`, and Pillow when there are photographs (it turns and reduces them). No network,
no browser, no other app. Every book is set in a process of its own.

Why this engine: it is one wheel (Apache-2.0) for Windows and ARM64 Linux, breaks paragraphs as a whole rather than line by line, stretches
letters as well as spaces within limits nobody sees, uses the fonts' own small capitals and superiors, writes black as black ink, and sets
a 250 page novel in seconds. A browser prints black as RGB, breaks lines one at a time and has no hyphenation dictionaries when embedded; a
TeX distribution weighs hundreds of megabytes on Windows.

## The document

Only `title` and `chapters` are required.

| field | |
|---|---|
| `title`, `subtitle`, `author`, `lang` | `lang`: `es` (default), `en`… decides quotes, hyphenation and the direction of the spine |
| `design` | `aldina`, `meseta`, `bolsillo`, `ensayo` or `lamina` (below) |
| `options` | any measure of the design: `trim` `[w, h]` in mm, `size`, `leading`, `lines`, `inside`, `outside`, `top`, `open` (`recto`, `any`, `run`), `drop-cap`, `scene`, `running`, `notes` (`foot`, `end`), `float` |
| `front` | `half-title`, `title-page` (true or false), `contents` (`front`, `back`, `none`) |
| `dedication`, `epigraph` `{text, source}`, `imprint` `{publisher, city, year, edition, copyright, isbn, deposit, rights, credits: []}`, `colophon` (text, or `true` for the font and its size) | |
| `cover` | `image`, `layout` (`full`, `band`), `background`, `ink` (`"#rrggbb"` or `[c, m, y, k]`), `back`, `quote`, `paper` or `grams` and `bulk`, `spine`, `flaps`, `front-flap`, `back-flap` |
| `adjust` | per block id: `tracking` (em), `hyphenate`, `hyphenation` (cost in %), to make a paragraph one line shorter or longer |

| design | mm | |
|---|---|---|
| `aldina` | 135×210 | literary novel: EB Garamond, drop cap, centred folio, no running heads |
| `meseta` | 140×215 | contemporary fiction: Alegreya, everything hangs from the left |
| `bolsillo` | 120×185 | paperback: Vollkorn, many words to the page |
| `ensayo` | 150×230 | sections, footnotes, tables, figures that move to the head or foot: Source Serif 4 and Radio Canada |
| `lamina` | 190×250 | pictures and words: a 105 mm reading column and a 44 mm outer column of facts: Literata and Radio Canada |

A chapter has `id`, `title`, `subtitle`, `label`, `number`, `head` (for the running head), `epigraph`, `image`, `aside`, and `blocks` or `markdown`.
`kind` is `chapter`, `matter` (no number), `part`, `plate` (one picture over the whole page), `map` (`image` whole inside the margins; with `spread: true`, across two facing pages) or `sheet`. In `lamina`, a wide `image` opens the
chapter from the top edge, a tall one sits in the outer corner, and `aside` `{date, place, lines: ["…", {k, v}], map, notes}` fills the outer column.

Blocks: `p` (`c`, `align`), `h` (`c`, `level`), `break`, `quote` (`blocks`, `source`), `verse` (`stanzas`, `title`, `source`), `letter` (`place`,
`greeting`, `blocks`, `signature`), `aside` (`title`, `blocks`), `list` (`items`, `ordered`), `table` (`head`, `rows`, `align`, `caption`),
`image` (`src`, `caption`, `focus`, `fit`: `width`, `top`, `page`, `spread`, `here`; `width` 0 to 1; `wide`), `images` (`images`, `caption`, `row`),
`code` (`text`), `space` (`lines`), `newpage`. Inline text is a string or a list of strings and `{em}`, `{strong}`, `{sc}`, `{sup}`, `{sub}`, `{u}`, `{s}`,
`{note}`, `{link, c}`, `{code}`, `{lang, c}`, `{br: true}`.

Text goes in as it is written. Straight quotes, three dots, hyphens standing in for dialogue dashes and spaces that must not break are set right
on the page; the words are never touched.

A `sheet` is a page the app has already laid out: `background`, `folio` and `boxes`, each with `x`, `y`, `w`, `h` in millimetres from the corner of the
trimmed page. A box is a picture (`src`, `focus`, `fit: contain`), text (`c` or `blocks`, `font`: `text` or `sans`, `size`, `leading`, `weight`, `italic`, `color`,
`align`, `valign`, `justify`, `rotate`) or a rule (`fill`). What touches the edge of the page goes on into the bleed by itself.
