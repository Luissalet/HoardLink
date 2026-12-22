// Everything that can stand between two paragraphs.
#import "core.typ": *

#let small(d, body, italic: false) = {
  set text(font: if d.head-font == d.font { d.font } else { d.head-font }, size: d.em * (if d.head-font == d.font { 0.88 } else { 0.8 }), top-edge: 0.72em, bottom-edge: -0.28em, number-type: if d.head-font == d.font { "old-style" } else { "lining" }, hyphenate: false)
  set par(leading: 0.22em, justify: false, first-line-indent: 0pt, linebreaks: "optimized")
  if italic and d.head-font == d.font { emph(body) } else { body }
}

// ---------------------------------------------------------------- pictures
#let sized(p) = {
  let w = get(p, "pw", default: get(p, "w")); let h = get(p, "ph", default: get(p, "h"))
  if w == none or h == none { let m = measure(image(p.src)); (m.width / 1pt, m.height / 1pt) } else { (float(w), float(h)) }
}
// The picture filling a w × h box, cropped around its point of interest.
#let cropped(p, w, h) = {
  let (iw, ih) = sized(p)
  let focus = get(p, "focus", default: (0.5, 0.42))
  let k = calc.max(w / (iw * 1pt), h / (ih * 1pt))
  let W = iw * k * 1pt; let H = ih * k * 1pt
  let slide(over, f, box, all) = -calc.min(over, calc.max(0pt, f * all - box / 2))
  block(width: w, height: h, clip: true, breakable: false, place(top + left, dx: slide(W - w, focus.at(0), w, W), dy: slide(H - h, focus.at(1), h, H), image(p.src, width: W, height: H, alt: get(p, "alt", default: plain(get(p, "caption"))))))
}
#let edge-x(d, right) = -(mm(if right { d.inside } else { d.outside }) + d.bleed)
#let silent = [#metadata(none) <silent>]
#let silent-folio = none

// A picture over the whole sheet, on the next page that is free. Its caption
// waits at the foot of the page before it, or of the page after with `carry`.
#let caption-elsewhere(d, p) = place(bottom, float: true, clearance: d.L * 0.8, small(d, italic: true, context {
  let me = here().page()
  let there = query(<plate>).filter(m => m.value.src == p.src)
  let at = if there.len() == 0 { me + 1 } else { there.sorted(key: m => calc.abs(m.location().page() - me)).first().location().page() }
  text(fill: d.soft, (if at == me + 1 { d.w.after } else if at == me - 1 { d.w.before } else { d.w.page + " " + str(counter(page).at(there.first().location()).first()) }) + ". ")
  inline(d, p.caption)
}))
#let plate-page(d, p) = block(width: 100%, height: d.block-h, breakable: false, {
  silent; [#metadata((src: p.src)) <plate>]; mark(get(p, "id"), kind: "image")
  context { let right = calc.odd(here().page())
    place(top + left, dx: edge-x(d, right), dy: -mm(d.top) - d.bleed, cropped(p, d.W + 2 * d.bleed, d.H + 2 * d.bleed)) }
})
#let plate(d, p) = {
  if get(p, "caption") != none { caption-elsewhere(d, p) }
  place(top, float: true, clearance: 0pt, plate-page(d, p))
}

// A map: whole, inside the margins, on one page or across two that face each other.
#let map-pages(d, p, spread: false) = if not spread {
  block(width: 100%, height: d.block-h, breakable: false, context {
    silent; mark(get(p, "id"), kind: "image")
    let (iw, ih) = sized(p); let foot = if get(p, "caption") != none { 2 * d.L } else { 0pt }
    let k = calc.min(d.block-w / (iw * 1pt), (d.block-h - foot) / (ih * 1pt))
    set align(center + horizon)
    image(p.src, width: iw * k * 1pt, height: ih * k * 1pt, alt: get(p, "alt"))
    if foot > 0pt { block(above: 0.5 * d.L, small(d, italic: true, inline(d, p.caption))) }
  })
} else {
  pagebreak(weak: true, to: "even")
  for half in (0, 1) {
    block(width: 100%, height: d.block-h, breakable: false, context {
      silent; if half == 0 { mark(get(p, "id"), kind: "image") }
      let (iw, ih) = sized(p)
      let k = calc.min((2 * d.W - 2 * mm(d.outside)) / (iw * 1pt), d.block-h / (ih * 1pt))
      let (w, h) = (iw * k * 1pt, ih * k * 1pt)
      place(horizon + left, dx: if half == 0 { d.W - w / 2 - mm(d.outside) } else { -mm(d.inside) },
        block(width: w / 2 + if half == 0 { d.bleed } else { 0pt }, height: h, clip: true, place(top + left, dx: if half == 0 { 0pt } else { -w / 2 }, image(p.src, width: w, height: h, alt: get(p, "alt")))))
    })
    if half == 0 { pagebreak() }
  }
}

// Across the whole width of the sheet, from its top edge down.
#let top-bleed(d, p, float: true) = context {
  let (iw, ih) = sized(p)
  let full = d.W + 2 * d.bleed
  let tall = calc.min(full * ih / iw, d.H * get(p, "max", default: 0.6))
  let inside = tall - mm(d.top) - d.bleed
  let n = calc.min(calc.ceil((inside / d.L) + 0.5), get(p, "lines", default: 999))
  let tall = mm(d.top) + d.bleed + (n - 0.55) * d.L
  let caption = get(p, "caption")
  let body = block(width: 100%, breakable: false, {
    block(width: 100%, height: n * d.L, { mark(get(p, "id"), kind: "image"); context { let right = calc.odd(here().page())
      place(top + left, dx: edge-x(d, right), dy: -mm(d.top) - d.bleed, cropped(p, full, tall)) } })
    if caption != none { on-grid(d, small(d, italic: true, inline(d, caption)), below: 1) }
  })
  if float { place(top, float: true, clearance: 0pt, { silent; body }) } else { body }
}

#let caption-of(d, p) = { let c = get(p, "caption"); if c != none { block(width: 100%, above: 0pt, inset: (top: 0.45em), small(d, italic: true, inline(d, c))) } }

// Where the design lets figures move, they go to the head or the foot of a page
// and the text closes up behind them.
#let settle-figure(d, b, body) = if get(d, "float", default: false) and get(b, "fit") != "here" { context {
  // Never above the title of the chapter that opens on this page.
  let before = query(selector(<opening>).before(here()))
  let opens = before.len() > 0 and before.last().location().page() == here().page()
  place(if opens { bottom } else { auto }, float: true, clearance: 0pt, body)
} } else { body }

// Across two facing pages. The text goes on behind it until a right-hand page is
// reached, and the picture takes the two that follow; a chapter that ends before
// that leaves the blank.
#let spread-half(d, p, half) = block(width: 100%, height: d.block-h, breakable: false, context {
  silent; [#metadata((src: p.src)) <plate>]; if half == 0 { mark(get(p, "id"), kind: "image") }
  let w = d.W + d.bleed; let h = d.H + 2 * d.bleed
  place(top + left, dx: if half == 0 { edge-x(d, false) } else { -mm(d.inside) }, dy: -mm(d.top) - d.bleed,
    block(width: w, height: h, clip: true, place(top + left, dx: if half == 0 { 0pt } else { -w }, cropped(p, 2 * w, h))))
})
#let spread-now(d, p) = { [#metadata(none) <spread-from>]; pagebreak(weak: true, to: "even"); spread-half(d, p, 0); pagebreak(); spread-half(d, p, 1); pagebreak(weak: true) }
#let spread-chance(d, p, key, n, last: false) = {
  [#metadata((key: key, n: n)) <spread-chance>]
  context {
    // Behind text on a right-hand page, or with a left-hand page still empty.
    let head = d.slug + mm(d.top) + 0.3 * d.L
    let good = query(<spread-chance>).filter(m => m.value.key == key and { let at = m.location().position(); calc.odd(at.page) == (at.y > head) })
    if good.len() > 0 { if good.first().value.n == n { for half in (0, 1) { place(top, float: true, clearance: 0pt, spread-half(d, p, half)) } } }
    else if last { spread-now(d, p) }
  }
}

#let picture(d, p) = {
  let fit = get(p, "fit", default: "width")
  if fit == "page" { return plate(d, p) }
  if fit == "top" { return top-bleed(d, p) }
  if fit == "spread" { return spread-now(d, p) }
  settle-figure(d, p, layout(size => {
    let (iw, ih) = sized(p)
    let wide = "side" in d and get(p, "wide", default: false)
    let total = if wide { d.full-w } else { size.width }
    let w = total * get(p, "width", default: 1.0)
    let cap = caption-of(d, p)
    let ch = if cap == none { 0pt } else { measure(block(width: w, cap)).height }
    let room = d.block-h - ch - 1.1 * d.L
    let h = w * ih / iw
    if h > room { h = room; w = h * iw / ih }
    let all = h + ch
    let n = calc.ceil(all / d.L + 0.9)
    let gap = (n * d.L - all) / 2
    let body = block(width: w, { mark(get(p, "id"), kind: "image"); image(p.src, width: w, height: h, alt: get(p, "alt", default: plain(get(p, "caption")))); cap })
    block(width: 100%, height: n * d.L, breakable: false, inset: (top: gap),
      if wide { context { let right = calc.odd(here().page()); place(top + left, dx: if right { 0pt } else { size.width - d.full-w }, block(width: d.full-w, align(center, body))) } }
      else { align(center, body) })
  }))
}

// Two to a dozen pictures in justified rows: one height per row, the exact width of the block.
#let rows-of(ratios, width, gap, target) = {
  let n = ratios.len(); let best = none
  let masks = calc.pow(2, calc.min(n, 10) - 1)
  for m in range(masks) {
    let rows = ((0,),)
    for i in range(1, n) { if calc.odd(calc.quo(m, calc.pow(2, calc.min(i - 1, 9)))) { rows.push((i,)) } else { rows.last().push(i) } }
    if rows.any(r => r.len() > 4) { continue }
    let hs = rows.map(r => (width - gap * (r.len() - 1)) / r.map(i => ratios.at(i)).sum())
    let cost = hs.map(h => calc.pow(calc.abs(calc.ln(h / target)), 2)).sum() + if hs.len() > 1 { calc.abs(calc.ln(calc.max(..hs) / calc.min(..hs))) * 0.35 } else { 0 }
    if best == none or cost < best.cost { best = (cost: cost, rows: rows, hs: hs) }
  }
  best
}
#let pictures(d, b) = settle-figure(d, b, layout(size => {
  let ps = b.images; let gap = 1.6mm
  let wide = "side" in d and get(b, "wide", default: true)
  let W = if wide { d.full-w } else { size.width }
  let ratios = ps.map(p => { let (w, h) = sized(p); w / h })
  let grid = rows-of(ratios, W, gap, W * get(b, "row", default: 0.36))
  let caps = ps.enumerate().filter(((i, p)) => get(p, "caption") != none)
  let cap = if get(b, "caption") != none { small(d, italic: true, inline(d, b.caption)) } else if caps.len() > 0 {
    small(d, italic: true, caps.map(((i, p)) => if caps.len() > 1 { text(fill: d.soft)[#(i + 1) ] + inline(d, p.caption) } else { inline(d, p.caption) }).join(h(1em))) }
  let ch = if cap == none { 0pt } else { measure(block(width: W, inset: (top: 0.45em), cap)).height }
  let sum = grid.hs.sum() + gap * (grid.rows.len() - 1)
  let room = d.block-h - ch - 1.1 * d.L
  let k = if sum > room { (room - gap * (grid.rows.len() - 1)) / grid.hs.sum() } else { 1 }
  let all = grid.hs.sum() * k + gap * (grid.rows.len() - 1) + ch
  let n = calc.ceil(all / d.L + 0.9)
  let body = block(width: W, {
    mark(get(b, "id"), kind: "images")
    // A row taller than its share is cropped, never squeezed.
    for (r, h) in grid.rows.zip(grid.hs) {
      if r != grid.rows.first() { v(gap) }
      stack(dir: ltr, spacing: gap, ..r.map(i => cropped(ps.at(i), h * ratios.at(i), h * k)))
    }
    if cap != none { block(inset: (top: 0.45em), cap) }
  })
  block(width: 100%, height: n * d.L, breakable: false, inset: (top: (n * d.L - all) / 2),
    context { let right = calc.odd(here().page()); place(top + left, dx: if right or not wide { 0pt } else { size.width - d.full-w }, body) })
}))

// ---------------------------------------------------------------- text blocks
#let scene-break(d, b) = {
  let look = get(b, "look", default: d.scene)
  if look == "blank" {
    // White space alone vanishes at the edge of a page, so there it shows a star.
    block(width: 100%, height: d.L, sticky: true, breakable: false, { mark(get(b, "id"), kind: "break"); context {
      let y = here().position().y - d.slug - mm(d.top)
      if y < d.L * 0.5 or y > d.block-h - 2.5 * d.L { align(center, text(size: d.em)[\*]) }
    } })
  } else if look == "line" {
    block(width: 100%, height: 2 * d.L, sticky: true, breakable: false, { mark(get(b, "id"), kind: "break"); place(center + horizon, line(length: 12mm, stroke: 0.35pt + d.ink)) })
  } else {
    let star = if look == "* * *" { text(tracking: 0.6em)[\*\*\*] + h(-0.6em) } else { look }
    block(width: 100%, height: 3 * d.L, sticky: true, breakable: false, inset: (top: d.L), { mark(get(b, "id"), kind: "break"); align(center, star) })
  }
}

// A blank line that vanishes at the head of a page and never adds up with another.
#let gap(d) = v(d.L, weak: true)

#let verse(d, b) = { gap(d); layout(size => {
  let stanzas = b.stanzas
  set text(hyphenate: false)
  let ln(l) = inline(d, l, prev: "x")
  let widest = calc.max(..stanzas.sum(default: ("",)).map(l => measure(ln(l)).width))
  let hang = 1.4 * d.em
  let left = calc.max(d.indent * d.em, (size.width - widest) / 2)
  if widest > size.width - left { left = d.indent * d.em }
  let left = calc.min(left, size.width * 0.3)
  if get(b, "title") != none { block(width: 100%, sticky: true, inset: (left: left), { mark(get(b, "id"), kind: "verse"); sc(d, inline(d, b.title)) }); block(height: d.L, sticky: true) }
  for (i, st) in stanzas.enumerate() {
    if i > 0 { block(width: 100%, height: d.L) }
    block(width: 100%, inset: (left: left), breakable: st.len() > 8, { if i == 0 and get(b, "title") == none { place(mark(get(b, "id"), kind: "verse")) }
      for l in st { par(justify: false, first-line-indent: 0pt, hanging-indent: hang, if l == "" { sym.space.nobreak } else { ln(l) }) } })
  }
  if get(b, "source") != none { block(width: 100%, inset: (right: d.indent * d.em), align(right, inline(d, b.source))) }
}); gap(d) }

#let boxed-text(d, b, render, size: 0.95, inset: 1.0) = {
  gap(d)
  block(width: 100%, breakable: true, inset: (left: inset * d.indent * d.em, right: inset * d.indent * d.em), {
    set text(size: d.em * size)
    place(mark(get(b, "id"), kind: b.t))
    render
  })
  gap(d)
}

#let list-block(d, b, nested, depth: 0) = {
  if depth == 0 { block(width: 100%, height: d.L * 0.5, sticky: true) }
  for (i, item) in b.items.enumerate() {
    let sign = if get(b, "ordered", default: false) { text(number-type: "old-style", str(get(b, "start", default: 1) + i) + ".") } else { if depth == 0 { "—" } else { "·" } }
    block(width: 100%, inset: (left: d.indent * d.em), {
      place(top + left, dx: -d.indent * d.em, sign)
      let parts = if type(item) == dictionary and "blocks" in item { item.blocks } else { ((t: "p", c: item),) }
      nested(parts, depth + 1)
    })
  }
  if depth == 0 { block(width: 100%, height: d.L * 0.5) }
}

#let table-block(d, b) = {
  let head = get(b, "head"); let rows = b.rows
  let n = calc.max(..rows.map(r => r.len()), if head == none { 0 } else { head.len() })
  let hair = 0.4pt + d.ink
  settle-figure(d, b, on-grid(d, above: 0, min: 1, { mark(get(b, "id"), kind: "table"); set par(justify: false, first-line-indent: 0pt)
    set text(size: d.em * 0.9, hyphenate: false, top-edge: 0.72em, bottom-edge: -0.28em, number-type: "lining", number-width: "tabular")
    let make(columns) = table(columns: columns, stroke: none, inset: (x, y) => (left: if x == 0 { 0pt } else { 0.7em }, right: if x == n - 1 { 0pt } else { 0.7em }, y: 0.32em),
      align: (x, y) => (left: left, right: right, center: center).at(get(b, "align", default: ()).at(x, default: "left")),
      table.hline(stroke: 0.7pt + d.ink),
      ..if head != none { (table.header(..head.map(c => sc(d, inline(d, c)))), table.hline(stroke: hair)) },
      ..rows.map(r => r.map(c => inline(d, c)) + range(n - r.len()).map(_ => [])).flatten(),
      table.hline(stroke: 0.7pt + d.ink))
    v(d.L * 0.95)
    if get(b, "caption") != none { small(d, inline(d, b.caption)); v(0.4em) }
    // A table nearly as wide as the text takes its whole measure; a small one keeps its own.
    layout(size => { let own = make(n); let w = measure(own).width; if n > 1 and w > size.width * 0.68 and w <= size.width { make((1fr,) + (auto,) * (n - 1)) } else { own } })
    v(d.L * 0.6) }))
}

#let heading-block(d, b) = {
  let level = calc.min(3, get(b, "level", default: 2))
  let sans = d.head-font != d.font
  let t = inline(d, b.c)
  let body = if sans { text(font: d.head-font, weight: 600, size: d.em * (1.12, 1.0, 0.92).at(level - 1), hyphenate: false, number-type: "lining", t) }
    else if level <= 2 { sc(d, all: false, t) } else { emph(t) }
  on-grid(d, above: 1, sticky: true, { mark(get(b, "id"), kind: "heading"); par(justify: false, first-line-indent: 0pt, heading(level: level + 1, body)) })
}

// A run of blocks. `first` marks the opening paragraph of a chapter.
#let flow(d, blocks, first: false, depth: 0, flush: true) = {
  let flush = flush; let start = first
  let moves = get(d, "float", default: false)
  let waiting = none; let chances = 0
  for (at, b) in blocks.enumerate() {
    let t = b.t
    if waiting != none and t in ("p", "break") { chances += 1; spread-chance(d, waiting.b, waiting.key, chances) }
    if t == "image" and get(b, "fit") == "spread" and depth == 0 {
      if waiting != none { spread-chance(d, waiting.b, waiting.key, chances + 1, last: true) }
      waiting = (b: b, key: b.src + str(at) + get(b, "id", default: "")); chances = 0
      continue
    }
    let stays = not (moves and t in ("image", "images", "table") and get(b, "fit") != "here")
    if t == "p" {
      if start { opening(d, b); start = false } else { paragraph(d, b, flush: flush or get(b, "flush", default: false)) }
      flush = false
    } else {
      if t == "break" { scene-break(d, b); flush = true }
      else if t == "h" { heading-block(d, b); flush = true }
      else if t == "image" { picture(d, b); if stays and get(b, "fit", default: "width") not in ("page", "top") { flush = true } }
      else if t == "images" { pictures(d, b); if stays { flush = true } }
      else if t == "verse" { verse(d, b); flush = true }
      else if t == "quote" { boxed-text(d, b, size: 0.94, { flow(d, b.blocks, depth: depth + 1); if get(b, "source") != none { align(right, par(justify: false, first-line-indent: 0pt, inline(d, b.source))) } }); flush = true }
      else if t == "letter" {
        boxed-text(d, b, size: 0.96, {
          if get(b, "place") != none { align(right, par(justify: false, first-line-indent: 0pt, emph(inline(d, b.place)))) }
          if get(b, "greeting") != none { par(justify: false, first-line-indent: 0pt, inline(d, b.greeting)) }
          flow(d, b.blocks, depth: depth + 1, flush: get(b, "greeting") == none)
          if get(b, "signature") != none { block(width: 100%, inset: (right: d.indent * d.em), align(right, sc(d, inline(d, b.signature)))) }
        }); flush = true
      }
      else if t == "aside" {
        boxed-text(d, b, size: 0.92, { if get(b, "title") != none { par(first-line-indent: 0pt, text(font: d.head-font, weight: 600, size: 0.92em, inline(d, b.title))) }; flow(d, b.blocks, depth: depth + 1) }); flush = true
      }
      else if t == "list" { list-block(d, b, (parts, n) => flow(d, parts, depth: depth + 1), depth: depth); mark(get(b, "id"), kind: "list"); flush = true }
      else if t == "table" { table-block(d, b); if stays { flush = true } }
      else if t == "code" { boxed-text(d, b, size: 0.8, { set text(font: "DejaVu Sans Mono", hyphenate: false); par(justify: false, first-line-indent: 0pt, raw(block: false, b.text)) }); flush = true }
      else if t == "space" { block(width: 100%, height: get(b, "lines", default: 1) * d.L); flush = true }
      else if t == "newpage" { pagebreak(weak: true); flush = true }
      if stays and (t != "image" or get(b, "fit", default: "width") not in ("page", "top")) { start = false }
    }
  }
  if waiting != none { spread-chance(d, waiting.b, waiting.key, chances + 1, last: true) }
}
