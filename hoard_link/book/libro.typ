// Entry point: `render(json("book.json"))`.
#import "core.typ": *
#import "pages.typ": set-page
#import "blocks.typ": *

#let roman(n) = numbering("I", n)

// ---------------------------------------------------------------- chapter openings
#let title-heading(ch, body, show-it: true) = {
  let label = (get(ch, "label"), get(ch, "title")).filter(x => x != none and x != "").map(plain).join(". ")
  heading(level: 1, outlined: true, bookmarked: true, body)
}

#let opening-mark(d, book, ch) = {
  let head = if get(ch, "head") != none { ch.head } else if get(ch, "title") != none and plain(ch.title) != "" { plain(ch.title) } else if get(ch, "label") != none { plain(ch.label) } else { get(book, "title", default: "") }
  [#metadata((id: get(ch, "id", default: ""), kind: get(ch, "kind", default: "chapter"), head: head,
    label: plain(get(ch, "label")), number: get(ch, "number"), title: plain(get(ch, "title")))) <opening>]
}

#let epigraph(d, e, above: 0) = {
  let list = if type(e) == array and e.len() > 0 and type(e.first()) == dictionary and "text" in e.first() { e } else { (e,) }
  for x in list {
    on-grid(d, above: above, below: 1, {
      set par(justify: false, first-line-indent: 0pt)
      block(width: 100%, inset: (left: 34%), { set text(size: d.em * 0.93); emph(inline(d, x.text)); if get(x, "source") != none { linebreak(); sc(d, inline(d, x.source)) } })
    })
  }
}

#let head-aldina(d, ch) = {
  let n = get(ch, "number"); let title = get(ch, "title"); let label = get(ch, "label")
  let over = if n != none { roman(n) } else if label != none { inline(d, label) } else { none }
  on-grid(d, above: 4, below: 2, min: 3, align(center, title-heading(ch, {
    set par(justify: false, first-line-indent: 0pt)
    if over != none { block(height: 2 * d.L, text(size: d.em * 1.05, sc(d, all: true, over))) }
    if title != none { balanced(words-of: plain(title), align-to: center, text(size: d.em * 1.5, top-edge: d.L * 1.02, bottom-edge: -d.L * 0.48, hyphenate: false, emph(inline(d, title)))) }
  })))
}

#let head-meseta(d, ch) = {
  let n = get(ch, "number"); let title = get(ch, "title"); let label = get(ch, "label")
  on-grid(d, above: 1, below: 3, min: 4, title-heading(ch, {
    set par(justify: false, first-line-indent: 0pt)
    if n != none { block(height: 3 * d.L, text(size: d.em * 3.1, top-edge: 2.2 * d.L, bottom-edge: -0.8 * d.L, number-type: "old-style", str(n))) }
    else if label != none { block(height: 2 * d.L, sc(d, lower(inline(d, label)))) }
    if title != none { balanced(words-of: plain(title), text(size: d.em * 1.72, top-edge: d.L * 1.2, bottom-edge: -d.L * 0.5, hyphenate: false, inline(d, title))) }
  }))
}

#let head-bolsillo(d, ch) = {
  let n = get(ch, "number"); let title = get(ch, "title"); let label = get(ch, "label")
  let over = if n != none { str(n) } else if label != none { inline(d, label) } else { none }
  on-grid(d, above: 3, below: 2, min: 2, align(center, title-heading(ch, {
    set par(justify: false, first-line-indent: 0pt)
    if over != none { block(height: (if title != none { 1.5 } else { 1 }) * d.L, text(size: d.em * 1.25, number-type: "lining", over)) }
    if title != none { balanced(words-of: plain(title), align-to: center, text(size: d.em * 1.18, top-edge: d.L * 0.9, bottom-edge: -d.L * 0.35, hyphenate: false, tracking: 0.02em, smallcaps(inline(d, title)))) }
  })))
}

#let head-ensayo(d, ch) = {
  let n = get(ch, "number"); let title = get(ch, "title"); let label = get(ch, "label")
  let sans(b) = text(font: d.head-font, hyphenate: false, number-type: "lining", b)
  on-grid(d, above: 0, below: 5, min: 4, title-heading(ch, {
    set par(justify: false, first-line-indent: 0pt)
    let over = if n != none { str(n) } else if label != none { inline(d, label) } else { none }
    if over != none { block(height: 2 * d.L, sans(text(size: d.em * 1.0, weight: 600, over))) }
    if title != none { balanced(words-of: plain(title), sans(text(size: d.em * 2.1, weight: 600, top-edge: d.L * 1.32, bottom-edge: -d.L * 0.5, inline(d, title)))) }
    if get(ch, "subtitle") != none { block(text(size: d.em * 1.2, style: "italic", top-edge: d.L * 1.0, bottom-edge: -d.L * 0.4, hyphenate: false, inline(d, ch.subtitle))) }
  }))
}

// A day of a journey, or any chapter with a picture and a column of facts.
#let side-column(d, a) = {
  let sans(b, ..k) = text(font: d.head-font, size: d.em * 0.8, hyphenate: false, number-type: "lining", ..k, b)
  set par(justify: false, first-line-indent: 0pt, leading: 0.28em, spacing: 0.4em)
  set text(top-edge: 0.74em, bottom-edge: -0.24em)
  if get(a, "date") != none { sans(weight: 600, inline(d, a.date)); parbreak() }
  if get(a, "place") != none { sans(inline(d, a.place)); parbreak() }
  if get(a, "lines") != none and a.lines.len() > 0 { v(0.7em); for l in a.lines {
    block(above: 0.62em, if type(l) == dictionary and "k" in l { grid(columns: (3.4em, 1fr), gutter: 0.3em, sans(fill: d.soft, inline(d, l.k)), sans(inline(d, l.v))) } else { sans(inline(d, l)) }) } }
  if get(a, "map") != none { v(1.1em); let m = if type(a.map) == str { (src: a.map) } else { a.map }; let (iw, ih) = sized(m); block(above: 0pt, image(m.src, width: mm(d.side), height: mm(d.side) * ih / iw)) }
  if get(a, "notes") != none { v(0.8em); sans(fill: d.soft, inline(d, a.notes)) }
}

#let head-lamina(d, ch) = {
  let title = get(ch, "title"); let label = get(ch, "label"); let hero = get(ch, "image"); let a = get(ch, "aside")
  // The opening picture's caption closes the column of facts.
  if hero != none and get(hero, "caption") != none and "side" in d { a = (..if a == none { (:) } else { a }, notes: (get(a, "notes"), if get(a, "notes") != none { " " }, d.w.above + ". ", hero.caption).filter(x => x != none)) }
  let sans(b) = text(font: d.head-font, hyphenate: false, number-type: "lining", b)
  let names(w) = title-heading(ch, { set par(justify: false, first-line-indent: 0pt); set align(left)
    if label != none or get(ch, "number") != none { block(height: d.L * 1.5, sans(text(size: d.em * 0.86, fill: d.soft, if label != none { inline(d, label) } else { str(ch.number) }))) }
    if title != none { balanced(words-of: plain(title), text(size: d.em * 2.15, top-edge: d.L * 1.35, bottom-edge: -d.L * 0.55, hyphenate: false, inline(d, title))) } })
  let aside-at(dy) = if a != none { context { let right = calc.odd(here().page())
    place(top + left, dx: if right { d.block-w + mm(d.gutter) } else { -mm(d.side + d.gutter) }, dy: dy, { let c = block(width: mm(d.side), side-column(d, a)); block(width: mm(d.side), height: measure(c).height, breakable: false, c) }) } }
  context {
    let shape = if hero == none { 0 } else { let (w, h) = sized(hero); w / h }
    if hero != none and shape >= 1 and "side" in d {
      // The picture gives way when the column of facts needs the room.
      let facts = if a == none { 0 } else { calc.ceil(measure(block(width: mm(d.side), side-column(d, a))).height / d.L) }
      silent-folio; top-bleed(d, (..hero, max: 0.58, caption: none, lines: calc.max(8, d.lines - calc.max(facts + 1, 13))), float: false)
      on-grid(d, above: 1, below: 1, min: 2, { aside-at(0.2 * d.L); names(100%) })
    } else if hero != none and "side" in d {
      // Portrait: into the outer top corner, with the title beside it.
      let pw = mm(d.trim.at(0) * 0.56); let visible = calc.min(pw / shape, d.H * 0.6) - mm(d.top)
      let n = calc.ceil(visible / d.L + 0.5); let tall = mm(d.top) + d.bleed + (n - 0.55) * d.L
      let free = d.W - pw - mm(d.inside) - 6mm
      silent-folio
      block(width: 100%, height: n * d.L, breakable: false, { mark(get(hero, "id"), kind: "image"); context { let right = calc.odd(here().page())
        place(top + left, dx: if right { d.W - pw - mm(d.inside) } else { -mm(d.outside) - d.bleed }, dy: -mm(d.top) - d.bleed, cropped(hero, pw + d.bleed, tall))
        place(bottom + if right { left } else { std.right }, dy: -0.55 * d.L + 0.26 * d.L, block(width: free, names(free))) } })
      block(width: 100%, height: d.L, aside-at(0.2 * d.L))
    } else {
      on-grid(d, above: if a != none or hero == none { 4 } else { 1 }, below: 2, min: 2, { aside-at(0.2 * d.L); names(100%) })
      if hero != none { picture(d, (..hero, fit: "width")) }
    }
  }
}

#let heads = (aldina: head-aldina, meseta: head-meseta, bolsillo: head-bolsillo, ensayo: head-ensayo, lamina: head-lamina)

// A page already laid out by the app: boxes at their place, in millimetres from
// the top left corner of the trimmed page.
#let sheet(d, ch) = block(width: 100%, height: d.block-h, breakable: false, {
  silent; mark(get(ch, "id"), kind: "sheet")
  if get(ch, "title") != none { place(hide(heading(level: 1, inline(d, ch.title)))) }
  context {
    let right = calc.odd(here().page())
    let ox = -mm(if right { d.inside } else { d.outside }); let oy = -mm(d.top)
    let hue(c, fallback) = if c == none { fallback } else if type(c) == array { cmyk(..c.map(x => x * 1%)) } else { rgb(c) }
    if get(ch, "background") != none { place(top + left, dx: ox - d.bleed, dy: oy - d.bleed, rect(width: d.W + 2 * d.bleed, height: d.H + 2 * d.bleed, fill: hue(ch.background, none))) }
    for b in get(ch, "boxes", default: ()) {
      // A box that reaches the edge of the page goes on into the bleed.
      let (x, y, w, h) = (float(get(b, "x", default: 0)), float(get(b, "y", default: 0)), float(get(b, "w", default: d.trim.at(0))), get(b, "h"))
      let (x0, y0, x1) = (mm(x), mm(y), mm(x + w))
      if x <= 0.01 { x0 -= d.bleed }; if x + w >= d.trim.at(0) - 0.01 { x1 += d.bleed }
      let tall = none
      if h != none { let y1 = mm(y + h); if y + h >= d.trim.at(1) - 0.01 { y1 += d.bleed }; if y <= 0.01 and get(b, "src") != none { y0 -= d.bleed }; tall = y1 - y0 }
      let body = if get(b, "src") != none {
        if tall == none { image(b.src, width: x1 - x0) } else if get(b, "fit", default: "cover") == "contain" { block(width: x1 - x0, height: tall, align(center + horizon, image(b.src, width: 100%, height: 100%, fit: "contain"))) } else { cropped(b, x1 - x0, tall) }
      } else if get(b, "fill") != none and get(b, "c") == none and get(b, "blocks") == none {
        rect(width: x1 - x0, height: if tall == none { 0.3pt } else { tall }, fill: hue(b.fill, d.ink), stroke: none)
      } else {
        let sans = get(b, "font", default: "text") == "sans"
        let size = get(b, "size", default: if sans { d.size * 0.8 } else { d.size }) * 1pt
        let lead = get(b, "leading", default: size / 1pt * (if sans { 1.3 } else { 1.45 })) * 1pt
        set text(font: if sans { d.head-font } else { d.font }, size: size, weight: get(b, "weight", default: 400), fill: hue(get(b, "color"), d.ink), number-type: if sans { "lining" } else { "old-style" },
          top-edge: lead * ascent, bottom-edge: -lead * (1 - ascent), hyphenate: get(b, "justify", default: false), style: if get(b, "italic", default: false) { "italic" } else { "normal" })
        set align((left: left, center: center, right: std.right).at(get(b, "align", default: "left")))
        block(width: x1 - x0, height: if tall == none { auto } else { tall }, clip: tall != none, align({ (top: top, middle: horizon, bottom: bottom).at(get(b, "valign", default: "top")) },
          if get(b, "blocks") != none { flow((..d, L: lead, em: size), b.blocks) } else { par(justify: get(b, "justify", default: false), first-line-indent: 0pt, inline(d, b.c)) }))
      }
      let turned = if get(b, "rotate") != none { rotate(b.rotate * 1deg, body) } else { body }
      place(top + left, dx: ox + x0, dy: oy + y0, turned)
    }
    if get(ch, "folio", default: false) { place(top + left, dx: ox + mm(if right { d.inside } else { 12 }), dy: oy + d.H - mm(12), text(font: d.head-font, size: d.em * 0.8, str(counter(page).get().first()))) }
  }
})

#let chapter(d, book, ch, carry: none) = {
  let kind = get(ch, "kind", default: "chapter"); let design = get(book, "design", default: "aldina")
  if kind == "part" {
    pagebreak(weak: true, to: "odd")
    opening-mark(d, book, ch)
    block(width: 100%, height: d.block-h, breakable: false, { mark(get(ch, "id"), kind: "part")
      let c = title-heading(ch, { set par(justify: false, first-line-indent: 0pt)
        let sans = d.head-font != d.font
        let f(b, size) = if sans { text(font: d.head-font, weight: 600, size: size, hyphenate: false, b) } else { text(size: size, hyphenate: false, b) }
        if get(ch, "label") != none { block(height: 2.5 * d.L, if sans { f(inline(d, ch.label), d.em) } else { sc(d, all: true, inline(d, ch.label)) }) }
        if get(ch, "title") != none { block(balanced(words-of: plain(ch.title), align-to: if design in ("aldina", "bolsillo") { center } else { left }, f(inline(d, ch.title), d.em * 1.9))) } })
      place(top + (if design in ("aldina", "bolsillo") { center } else { left }), dy: d.lines * 0.3 * d.L, block(width: 88%, c))
      if get(ch, "epigraph") != none { place(bottom, block(width: 100%, epigraph(d, ch.epigraph))) } })
    if get(ch, "blocks", default: ()).len() > 0 { pagebreak(); flow(d, ch.blocks) }
    [#metadata((id: get(ch, "id", default: ""))) <closing>]
    return
  }
  if kind == "plate" { pagebreak(weak: true); plate-page(d, ch.image); pagebreak(weak: true); return }
  if kind == "map" { pagebreak(weak: true); map-pages(d, (..ch.image, id: get(ch, "id")), spread: get(ch, "spread", default: false)); pagebreak(weak: true); return }
  if kind == "sheet" { pagebreak(weak: true); sheet(d, ch); pagebreak(weak: true); return }
  let to = get(ch, "open", default: d.open)
  if to == "recto" { pagebreak(weak: true, to: "odd") } else if to != "run" { pagebreak(weak: true) } else { block(height: 2 * d.L) }
  opening-mark(d, book, ch)
  counter(footnote).update(0)
  mark(get(ch, "id"), kind: "chapter")
  let hero = get(ch, "image")
  if hero != none and design != "lamina" { let f = get(hero, "fit", default: "top"); if f == "top" { top-bleed(d, (..hero, max: 0.46), float: false) } else if f != "facing" { picture(d, hero) } }
  (heads.at(design, default: head-aldina))(d, ch)
  if get(ch, "epigraph") != none { epigraph(d, ch.epigraph) }
  if carry != none { caption-elsewhere(d, carry) }
  flow(d, get(ch, "blocks", default: ()), first: true)
  [#metadata((id: get(ch, "id", default: ""))) <closing>]
}

// ---------------------------------------------------------------- front and back matter
#let front(d, book) = {
  let design = get(book, "design", default: "aldina"); let f = get(book, "front", default: (:)); let on(k, default: true) = get(f, k, default: default)
  let sans = design in ("ensayo", "lamina"); let centre = design in ("aldina", "bolsillo")
  let side = if centre { center } else { left }
  let face(b, size, weight: 400) = text(font: if sans { d.head-font } else { d.font }, size: size, weight: weight, hyphenate: false, top-edge: 0.74em, bottom-edge: -0.24em, b)
  set par(justify: false, first-line-indent: 0pt, leading: 0.28em)
  let sheet(body) = block(width: 100%, height: d.block-h, breakable: false, body)
  let title = inline(d, get(book, "title", default: ""))
  if on("half-title") { sheet(place(top + side, dy: 5 * d.L, face(if sans { title } else { title }, d.em * 1.15))); pagebreak(); sheet(none); pagebreak() }
  if on("title-page") {
    sheet({
      let author = get(book, "author"); let sub = get(book, "subtitle"); let imprint = get(book, "imprint", default: (:))
      let house = (get(imprint, "publisher"), get(imprint, "city"), get(imprint, "year")).filter(x => x != none)
      if author != none { place(top + side, dy: 2 * d.L, if sans { face(inline(d, author), d.em * 1.15) } else { face(sc(d, inline(d, author)), d.em * 1.2) }) }
      place(top + side, dy: d.lines * 0.24 * d.L, block(width: if centre { 92% } else { 100% }, {
        set align(side)
        balanced(words-of: plain(get(book, "title", default: "")), align-to: side, face(title, d.em * (if design == "bolsillo" { 2.5 } else { 2.9 }), weight: if sans { 600 } else { 400 }))
        if sub != none { v(0.9 * d.L); balanced(align-to: side, face(emph(inline(d, sub)), d.em * 1.3)) }
      }))
      if house.len() > 0 { place(bottom + side, { set align(side); if sans { face(house.map(str).join(", "), d.em * 0.92) } else { face({ if get(imprint, "publisher") != none { sc(d, imprint.publisher) }; if house.len() > 1 { linebreak(); text(size: 0.92em, house.filter(x => x != get(imprint, "publisher")).map(str).join(", ")) } }, d.em) } }) }
    })
    pagebreak()
    let im = get(book, "imprint", default: (:)); let lines = get(im, "credits", default: ())
    let c = ()
    if get(im, "edition") != none { c.push(im.edition) }
    c += lines
    if get(im, "copyright") != none { c.push(im.copyright) }
    if get(im, "isbn") != none { c.push("ISBN " + im.isbn) }
    if get(im, "deposit") != none { c.push(im.deposit) }
    if get(im, "rights") != none { c.push(im.rights) }
    sheet(if c.len() > 0 { place(bottom + left, block(width: 82%, { set par(leading: 0.34em); set text(size: d.em * 0.78, top-edge: 0.74em, bottom-edge: -0.24em, font: if sans { d.head-font } else { d.font }); for x in c { block(above: 0.62em, inline(d, x)) } })) })
    pagebreak()
  }
  if get(book, "dedication") != none { sheet(place(top + right, dy: 6 * d.L, block(width: 62%, align(right, emph(inline(d, book.dedication)))))); pagebreak(); sheet(none); pagebreak() }
  if get(book, "epigraph") != none { sheet({ v(d.L * 9); epigraph(d, book.epigraph) }); pagebreak(); sheet(none); pagebreak() }
}

#let contents(d, book) = {
  let design = get(book, "design", default: "aldina"); let sans = design in ("ensayo", "lamina")
  let hd(b) = if sans { text(font: d.head-font, weight: 600, size: d.em * 1.5, b) } else if design == "aldina" { align(center, text(size: d.em * 1.4, emph(b))) } else if design == "meseta" { text(size: d.em * 1.6, b) } else { align(center, text(size: d.em * 1.15, smallcaps(b))) }
  block(width: 100%, height: 5 * d.L, breakable: false, inset: (top: d.L), hd(d.w.contents))
  context {
    let all = query(<opening>)
    set par(justify: false, first-line-indent: 0pt)
    set text(hyphenate: false)
    for o in all {
      let v = o.value; let page = counter(page).at(o.location()).first()
      let num = text(number-type: "old-style", str(page))
      let named = v.title != ""
      let numeral = if v.number == none { none } else if design == "aldina" { sc(d, all: true, roman(v.number)) } else { str(v.number) }
      let text-of = if v.kind == "part" { if named { (if v.label != "" { v.label + ". " } else { "" }) + v.title } else { v.label } } else if named { v.title } else if v.label != "" { v.label } else if v.number != none { d.w.chapter + " " + str(v.number) } else { v.head }
      if v.kind == "part" { block(width: 100%, height: 2 * d.L, inset: (top: d.L), breakable: false, sticky: true, link(o.location(), if sans { text(font: d.head-font, weight: 600, size: d.em * 0.95, text-of) } else { sc(d, text-of) })) }
      else {
        let gutter = if v.number != none and named { if design == "aldina" { calc.max(2.4, 0.62 * calc.max(..all.map(o => if o.value.number == none { 0 } else { roman(o.value.number).len() })) ) * 1em } else { 2em } } else { 0em }
        on-grid(d, link(o.location(), grid(columns: (gutter, 1fr, 3em), if gutter != 0em { numeral }, { set par(hanging-indent: 1em); text-of }, align(bottom + right, num))))
      }
    }
  }
}

#let endnotes(d, book) = context {
  let notes = query(<endnote>); if notes.len() == 0 { return }
  let openings = query(<opening>)
  pagebreak(weak: true, to: if d.open == "recto" { "odd" } else { none })
  opening-mark(d, book, (id: "notes", kind: "matter", title: d.w.notes))
  (heads.at(get(book, "design", default: "aldina"), default: head-aldina))(d, (title: d.w.notes))
  let last = none; let n = 0
  for x in notes {
    n += 1
    let before = openings.filter(o => o.location().page() <= x.location().page())
    let ch = if before.len() > 0 { before.last().value } else { none }
    if ch != none and ch.id != last { last = ch.id; block(height: 2 * d.L, sticky: true, inset: (top: d.L), sc(d, ch.head)) }
    set text(size: d.em * 0.92)
    par(first-line-indent: 0pt, hanging-indent: 1.6em, box(width: 1.6em, text(number-type: "old-style", str(n) + ".")) + inline(d, x.value.note))
  }
  [#metadata((id: "notes")) <closing>]
}

#let colophon(d, book) = {
  let c = get(book, "colophon"); if c == none or c == false { return }
  let own = d.w.set-in + " " + d.font + ", " + str(d.size).replace(".", if d.lang == "en" { "." } else { "," }) + " " + d.w.on + " " + str(d.leading).replace(".", if d.lang == "en" { "." } else { "," }) + (if d.lang == "en" { " " + d.w.points } else { " " + d.w.points }) + "."
  pagebreak(weak: true)
  silent
  block(width: 100%, height: d.block-h, place(bottom + center, dy: -4 * d.L, block(width: 58%, { set par(justify: false, first-line-indent: 0pt); set align(center); set text(size: d.em * 0.92, hyphenate: false); inline(d, if c == true { own } else { c }) })))
}

// The text settings of the whole book, footnotes included.
#let dressed(d, body) = {
  show: set-text.with(d)
  show heading: it => it.body
  show heading: set text(weight: 400, size: d.em)
  set footnote.entry(separator: { line(length: 14mm, stroke: 0.35pt + d.ink); v(0.3 * d.L) }, clearance: 0.75 * d.L, gap: 0pt, indent: 0pt)
  show footnote: set super(typographic: true)
  show footnote.entry: it => {
    let k = 0.8
    set par(leading: 0pt, spacing: 0pt)
    set text(size: d.em * 0.83, top-edge: d.L * k * ascent, bottom-edge: -d.L * k * (1 - ascent), number-type: "old-style")
    set par(first-line-indent: 0pt, justify: true)
    let n = counter(footnote).at(it.note.location()).first()
    pad(top: if n == 1 { 0pt } else { 0pt }, { super(typographic: true, str(n)); h(0.35em); it.note.body })
  }
  body
}

// The measures the proofreader needs to know what is text and what is furniture.
#let geometry-of(d) = (width: d.W / 1pt, height: d.H / 1pt, slug: d.slug / 1pt, top: d.top * 72 / 25.4, inside: d.inside * 72 / 25.4, measure: d.block-w / 1pt,
  lines: d.lines, leading: d.leading, size: d.size, indent: d.indent * d.size)

#let render(book) = {
  let d = settle(book)
  set document(title: get(book, "title", default: ""), author: get(book, "author", default: ()))
  show: set-page.with(d, book)
  show: dressed.with(d)
  let toc = get(get(book, "front", default: (:)), "contents", default: "front")
  front(d, book)
  if toc == "front" { contents(d, book); pagebreak(weak: true) }
  let chapters = get(book, "chapters", default: ())
  if d.open == "recto" or get(book, "front", default: (:)) != (:) { pagebreak(weak: true, to: "odd") }
  [#metadata(none) <body-start>]
  let carry = none
  for ch in chapters {
    chapter(d, book, ch, carry: carry)
    carry = if get(ch, "kind") == "plate" and get(ch.image, "caption") != none { ch.image } else { none }
  }
  endnotes(d, book)
  [#metadata(none) <body-end>]
  if toc == "back" { pagebreak(weak: true); silent; contents(d, book) }
  colophon(d, book)
  // Where every paragraph landed, for the preview and the proof marks.
  context [#metadata((pages: here().page(), geometry: geometry-of(d), ends: query(<closing>).map(m => { let p = m.location().position(); (m.value.id, "end", p.page, calc.round(p.x / 1pt, digits: 2), calc.round(p.y / 1pt, digits: 2)) }), places: query(<at>).map(m => { let p = m.location().position(); (m.value.id, m.value.kind, p.page, calc.round(p.x / 1pt, digits: 2), calc.round(p.y / 1pt, digits: 2)) }))) <info>]
}

// Paragraphs on their own, each at the measure of the book: what a paragraph
// would look like with another setting, without setting the book again.
#let render-galley(book, items) = {
  let d = settle(book)
  set page(width: d.block-w + 40pt, height: 400 * d.L, margin: 20pt)
  show: dressed.with(d)
  for (i, it) in items.enumerate() {
    if i > 0 { pagebreak() }
    if get(it, "first", default: false) { opening(d, it.block) } else { paragraph(d, it.block, flush: get(it, "flush", default: false)) }
  }
}
