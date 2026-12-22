// The page: size, margins, print marks, running heads and folios.
#import "core.typ": *

#let crop-marks(d) = {
  let s = d.slug; let l = 5mm; let g = d.bleed + 1.5mm; let k = 0.25pt + cmyk(100%, 100%, 100%, 100%)
  let W = d.W; let H = d.H
  for (x, sx) in ((s, -1), (s + W, 1)) { for (y, sy) in ((s, -1), (s + H, 1)) {
    place(top + left, line(start: (x + sx * g, y), end: (x + sx * (g + l), y), stroke: k))
    place(top + left, line(start: (x, y + sy * g), end: (x, y + sy * (g + l)), stroke: k))
  } }
}

// What a page shows outside its text: nothing on blanks, openings and plates.
#let furniture(d, book) = context {
  let page = here().page()
  let openings = query(<opening>)
  let ends = query(<body-end>)
  let starts = query(<body-start>)
  if starts.len() == 0 or page < starts.first().location().page() { return }
  if ends.len() > 0 and page > ends.first().location().page() { return }
  if query(<silent>).any(m => m.location().page() == page) { return }
  if query(<spread-from>).any(m => { let from = m.location().page(); calc.even(from) and from + 1 == page }) { return }
  let current = none; let opens = false
  for o in openings {
    let p = o.location().page()
    if p < page { current = o } else if p == page { if current == none or not opens { opens = true }; current = o } else { break }
  }
  if current == none { return }
  // A blank left before a right-hand opening carries nothing.
  let closings = query(<closing>)
  if not opens {
    let closed = closings.filter(c => c.value.id == current.value.id)
    if closed.len() > 0 and closed.last().location().page() < page { return }
  }
  let kind = current.value.kind
  if kind == "part" { return }
  let right = calc.odd(page)
  let folio = counter(std.page).get().first()
  let num = text(number-type: "old-style", str(folio))
  let x0 = d.slug + if right { mm(d.inside) } else { mm(d.outside) - (d.full-w - d.block-w) }
  let width = d.full-w
  let top-y = d.slug + mm(d.top)
  let foot-y = top-y + d.block-h
  let author = get(book, "author", default: ""); let title = get(book, "title", default: "")
  let chapter = get(current.value, "head", default: title)
  let at(y, body) = place(top + left, dx: x0, dy: y, block(width: width, body))
  let outer = if right { std.right } else { std.left }
  set text(top-edge: "cap-height", bottom-edge: "baseline")
  let design = get(book, "design", default: "aldina")
  let heads = get(d, "running", default: true)
  if design == "aldina" {
    at(foot-y + 2 * d.L - 4pt, align(center, text(size: d.em * 0.96, num)))
  } else if design == "meseta" {
    if not opens and heads { at(top-y - 2.05 * d.L, align(outer, text(size: d.em * 0.84, {
      let run-in = sc(d, lower(if right { chapter } else { author }))
      let n = text(size: 1.12em, num)
      if right { run-in + h(1.1em) + n } else { n + h(1.1em) + run-in }
    }))) } else { at(foot-y + 1.75 * d.L, align(outer, text(size: d.em * 0.94, num))) }
  } else if design == "bolsillo" {
    if not opens and heads { at(top-y - 1.75 * d.L, text(size: d.em * 0.9, grid(columns: (2.5em, 1fr, 2.5em),
      if right { none } else { num }, align(center, emph(if right { chapter } else { title })), align(std.right, if right { num } else { none })))) }
    else { at(foot-y + 1.4 * d.L, align(center, text(size: d.em * 0.94, num))) }
  } else {
    let sans(b) = text(font: d.head-font, size: d.em * 0.78, number-type: "lining", b)
    if heads and not opens { at(top-y - 2.1 * d.L, align(outer, sans(text(fill: d.soft, if right { chapter } else { title })))) }
    at(foot-y + 1.9 * d.L, align(outer, sans(text(weight: 600, size: 1.08em, str(folio)))))
  }
}

#let set-page(d, book, body) = {
  let W = d.W + 2 * d.slug; let H = d.H + 2 * d.slug
  let paper = get(d, "paper")
  set page(width: W, height: H, binding: left, fill: if paper == none { none } else { rgb(paper) }, margin: (
    inside: d.slug + mm(d.inside), outside: d.slug + mm(d.outside),
    top: d.slug + mm(d.top), bottom: H - d.slug - mm(d.top) - d.block-h - 0.02pt),
    header: none, footer: none,
    background: { if d.marks { crop-marks(d) } },
    foreground: furniture(d, book))
  body
}
