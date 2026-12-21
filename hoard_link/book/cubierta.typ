// The whole cover on one sheet: back, spine and front, with flaps if asked.
#import "core.typ": *
#import "pages.typ": crop-marks
#import "blocks.typ": cropped
#let cropped-cover(p, w, h) = context cropped(if type(p) == str { (src: p) } else { p }, w, h)

// Thickness of one sheet in millimetres from its weight and bulk.
#let paper-kinds = (offset80: (80, 1.25), offset90: (90, 1.25), ahuesado80: (80, 1.6), ahuesado70: (70, 1.8), estucado115: (115, 0.92), estucado135: (135, 0.9))
#let spine-of(c, pages) = {
  if get(c, "spine") != none { return float(c.spine) }
  let (g, bulk) = paper-kinds.at(get(c, "paper", default: "ahuesado80"), default: paper-kinds.ahuesado80)
  let g = get(c, "grams", default: g); let bulk = get(c, "bulk", default: bulk)
  calc.max(2, calc.round(pages / 2 * g * bulk / 1000 + get(c, "board", default: 0.6), digits: 1))
}

// EAN-13, drawn as bars.
#let ean13(code, height: 20mm, module: 0.33mm, ink: black) = {
  let digits = code.replace(regex("[^0-9]"), "")
  if digits.len() == 12 { let s = digits.clusters().enumerate().map(((i, c)) => int(c) * if calc.even(i) { 1 } else { 3 }).sum(); digits += str(calc.rem(10 - calc.rem(s, 10), 10)) }
  if digits.len() != 13 { return none }
  let L = ("0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011")
  let G = L.map(p => p.rev().clusters().map(b => if b == "1" { "0" } else { "1" }).join())
  let R = L.map(p => p.clusters().map(b => if b == "1" { "0" } else { "1" }).join())
  let parity = ("LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL")
  let ds = digits.clusters().map(int)
  let bits = "101"
  for i in range(6) { bits += if parity.at(ds.at(0)).at(i) == "L" { L.at(ds.at(i + 1)) } else { G.at(ds.at(i + 1)) } }
  bits += "01010"
  for i in range(6) { bits += R.at(ds.at(i + 7)) }
  bits += "101"
  box(width: 113 * module, height: height + 3.4mm, {
    for (i, b) in bits.clusters().enumerate() { if b == "1" {
      let guard = i < 3 or i > 91 or (i > 44 and i < 50)
      place(top + left, dx: (11 + i) * module, rect(width: module, height: if guard { height + 1.6mm } else { height }, fill: ink, stroke: none)) } }
    let t(x, s) = place(top + left, dx: x * module, dy: height + 0.7mm, text(font: "Radio Canada", size: 7.4pt, number-width: "tabular", tracking: 1.15pt, top-edge: "cap-height", bottom-edge: "baseline", fill: ink, s))
    t(2, digits.slice(0, 1)); t(15.5, digits.slice(1, 7)); t(62, digits.slice(7, 13))
  })
}

#let colour(c, d, fallback) = if c == none { fallback } else if type(c) == array { cmyk(..c.map(x => x * 1%)) } else { rgb(c) }

#let render-cover(book, pages) = {
  let d = settle(book)
  let c = get(book, "cover", default: (:))
  let spine = mm(spine-of(c, pages))
  let flap = mm(get(c, "flaps", default: 0))
  let W = 2 * d.W + spine + 2 * flap; let H = d.H
  let design = get(book, "design", default: "aldina")
  let sans = d.head-font != d.font
  let paper = colour(get(c, "background"), d, (aldina: cmyk(2%, 4%, 12%, 2%), meseta: cmyk(62%, 32%, 38%, 22%), bolsillo: cmyk(4%, 72%, 78%, 8%), ensayo: cmyk(0%, 0%, 0%, 0%), lamina: cmyk(0%, 0%, 0%, 0%)).at(design))
  let ink = colour(get(c, "ink"), d, (aldina: cmyk(0%, 0%, 0%, 100%), meseta: cmyk(0%, 1%, 6%, 0%), bolsillo: cmyk(0%, 2%, 8%, 0%), ensayo: cmyk(0%, 0%, 0%, 100%), lamina: cmyk(0%, 0%, 0%, 100%)).at(design))
  let title = get(book, "title", default: ""); let author = get(book, "author", default: ""); let house = get(get(book, "imprint", default: (:)), "publisher")
  let s = d.slug
  set page(width: W + 2 * s, height: H + 2 * s, margin: 0pt, fill: none, background: if d.marks { let e = d; e.W = W; crop-marks(e)
    // Fold marks at the spine and the flaps.
    for x in (flap, flap + d.W, flap + d.W + spine, flap + 2 * d.W + spine) { if x > 0mm and x < W { for y in (s - d.bleed - 6mm, s + H + d.bleed + 2mm) { place(top + left, line(start: (s + x, y), end: (s + x, y + 4mm), stroke: (paint: cmyk(100%, 100%, 100%, 100%), thickness: 0.25pt, dash: "dashed"))) } } }
  })
  set text(font: (d.font, "Literata"), lang: d.lang, fill: ink, number-type: "old-style", hyphenate: false, top-edge: 0.74em, bottom-edge: -0.24em)
  set par(leading: 0.3em, justify: false)
  place(top + left, dx: s - d.bleed, dy: s - d.bleed, rect(width: W + 2 * d.bleed, height: H + 2 * d.bleed, fill: paper, stroke: none))
  let front-x = s + flap + d.W + spine
  let art = get(c, "image")
  let ratio = d.trim.at(0) / 135
  let face(b, size, weight: 400) = text(font: if sans { d.head-font } else { d.font }, size: size, weight: weight, b)
  let centre = design in ("aldina", "bolsillo"); let side = if centre { center } else { left }
  let m = 13mm * ratio
  // Front.
  let bleeds = art != none and get(c, "layout", default: if design in ("lamina", "meseta") { "full" } else { "band" }) == "full"
  if art != none {
    if bleeds {
      place(top + left, dx: front-x, dy: s - d.bleed, cropped-cover(art, d.W + d.bleed + if flap > 0mm { 0mm } else { 0mm }, H + 2 * d.bleed))
    } else {
      place(top + left, dx: front-x + m, dy: s + H * 0.40, cropped-cover(art, d.W - 2 * m, H * 0.46))
    }
  }
  let front-ink = if bleeds { colour(get(c, "ink"), d, cmyk(0%, 0%, 0%, 0%)) } else { ink }
  place(top + left, dx: front-x, dy: s, block(width: d.W, height: H, inset: (x: m), {
    set text(fill: front-ink)
    let t = balanced(words-of: title, align-to: side, face(title, 30pt * ratio, weight: if sans { 600 } else { 400 }))
    if design == "aldina" {
      place(top + center, dy: 15mm * ratio, face(sc(d, author), 13pt * ratio))
      place(top + center, dy: 34mm * ratio, block(width: 100%, t))
      if art == none { place(top + center, dy: H * 0.52, text(size: 26pt * ratio, d.scene)) }
      if house != none { place(bottom + center, dy: -13mm * ratio, face(sc(d, house), 10pt * ratio)) }
    } else if design == "bolsillo" {
      place(top + center, dy: 13mm * ratio, face(author, 14pt * ratio))
      place(top + center, dy: 27mm * ratio, block(width: 100%, t))
      if house != none { place(bottom + center, dy: -11mm * ratio, face(house, 9.5pt * ratio)) }
    } else if design == "meseta" {
      place(bottom + left, dy: -44mm * ratio, block(width: 100%, t))
      place(bottom + left, dy: -33mm * ratio, face(author, 14pt * ratio))
      if house != none { place(top + left, dy: 13mm * ratio, face(sc(d, lower(house)), 9.5pt * ratio)) }
    } else {
      place(top + left, dy: 14mm * ratio, face(author, 12.5pt * ratio))
      place(top + left, dy: 24mm * ratio, block(width: 100%, { t; if get(book, "subtitle") != none { v(3mm); balanced(text(size: 14pt * ratio, style: "italic", book.subtitle)) } }))
      if house != none { place(bottom + left, dy: -12mm * ratio, face(house, 9.5pt * ratio)) }
    }
  }))
  // Spine: read from the foot up in Spanish, from the head down in English.
  if spine >= 6mm {
    let size = calc.min(12pt, spine * 0.52)
    let run = block(width: H - 26mm, height: spine, align(horizon, grid(columns: (auto, 1fr, auto), column-gutter: 5mm, align: horizon,
      if centre and not sans { face(sc(d, author), size * 0.86) } else { face(author, size * 0.86) }, face(title, size, weight: if sans { 600 } else { 400 }), if house != none { face(house, size * 0.7) })))
    let up = d.lang != "en"
    place(top + left, dx: s + flap + d.W, dy: s + 13mm, box(width: spine, height: H - 26mm, place(center + horizon, rotate(if up { -90deg } else { 90deg }, reflow: true, run))))
  }
  // Back.
  let blurb = get(c, "back", default: get(book, "blurb"))
  place(top + left, dx: s + flap, dy: s, block(width: d.W, height: H, inset: (x: m + 2mm), {
    if blurb != none { place(top + left, dy: 16mm * ratio, block(width: 100%, { set text(size: 10.4pt * ratio, hyphenate: true); set par(leading: 0.42em, spacing: 0.42em, justify: true, first-line-indent: 1.3em)
      if get(c, "quote") != none { par(first-line-indent: 0pt, justify: false, text(size: 1.32em, style: "italic", inline(d, c.quote))); v(5mm) }
      for (i, p) in (if type(blurb) == array { blurb } else { blurb.split(regex("\n+")) }).enumerate() { par(first-line-indent: (amount: if i == 0 { 0pt } else { 1.3em }, all: true), inline(d, p)) } })) }
    let isbn = get(get(book, "imprint", default: (:)), "isbn")
    if isbn != none { let bars = ean13(isbn, height: 15mm, module: 0.29mm)
      if bars != none { place(bottom + right, dy: -12mm, block(fill: cmyk(0%, 0%, 0%, 0%), inset: (x: 1mm, top: 2mm, bottom: 1.2mm), { text(font: "Radio Canada", size: 6.4pt, fill: cmyk(0%, 0%, 0%, 100%), number-type: "lining", "ISBN " + isbn); v(0.9mm); bars })) } }
    if house != none { place(bottom + left, dy: -13mm, face(house, 9pt)) }
  }))
  // Flaps.
  if flap > 0mm {
    let col(x, b) = place(top + left, dx: x, dy: s, block(width: flap, height: H, inset: (x: 9mm, y: 16mm), { set text(size: 9.2pt, hyphenate: true); set par(leading: 0.4em, spacing: 0.4em); b }))
    if get(c, "front-flap") != none { col(front-x + d.W, for p in c.front-flap.split(regex("\n+")) { par(inline(d, p)) }) }
    if get(c, "back-flap") != none { col(s, for p in c.back-flap.split(regex("\n+")) { par(inline(d, p)) }) }
  }
  [#metadata((spine: spine / 1mm, width: W / 1mm, height: H / 1mm, pages: pages)) <cover>]
}
