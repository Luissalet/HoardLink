// Lays out a `hoard.book/1` document: a JSON description of a book in, printed
// pages out. The same file serves every app; see docs/commons/book.md.
#import "designs.typ": designs, words
#import "text.typ": clean, hyphen-points

#let mm(n) = n * 1mm
#let wj = "\u{2060}"
#let get(d, k, default: none) = if type(d) == dictionary { let v = d.at(k, default: default); if v == none { default } else { v } } else { default }

// ---------------------------------------------------------------- settings
#let settle(book) = {
  let d = designs.at(get(book, "design", default: "aldina"), default: designs.aldina)
  let o = get(book, "options", default: (:))
  for (k, v) in o { if v != none { d.insert(k, v) } }
  if "trim" in o { d.insert("trim", (float(o.trim.at(0)), float(o.trim.at(1)))) }
  let lang = get(book, "lang", default: "es").slice(0, 2)
  let print = get(book, "print", default: (:))
  let bleed = if get(print, "bleed") != none { float(print.bleed) } else { 0 }
  let marks = get(print, "marks", default: false)
  let slug = if marks { calc.max(bleed + 7, 10) } else { bleed }
  d.insert("lang", lang)
  d.insert("w", if lang in words { words.at(lang) } else { words.en })
  d.insert("bleed", mm(bleed)); d.insert("slug", mm(slug)); d.insert("marks", marks)
  d.insert("W", mm(d.trim.at(0))); d.insert("H", mm(d.trim.at(1)))
  d.insert("L", d.leading * 1pt); d.insert("em", d.size * 1pt)
  // A custom trim keeps the design's margins and takes the lines that fit.
  if "lines" not in o and "trim" in o {
    let base = designs.at(get(book, "design", default: "aldina"), default: designs.aldina)
    let foot = base.trim.at(1) - base.top - base.lines * base.leading * 0.352778
    d.insert("lines", calc.floor((d.trim.at(1) - d.top - foot) / (d.leading * 0.352778)))
  }
  d.insert("block-h", d.lines * d.leading * 1pt)
  d.insert("block-w", mm(d.trim.at(0) - d.inside - d.outside))
  d.insert("full-w", d.block-w + if "side" in d { mm(d.side + d.gutter) } else { 0mm })
  // Print black is black ink alone; a screen file uses plain black too.
  d.insert("ink", if get(print, "black", default: "k") == "k" { cmyk(0%, 0%, 0%, 100%) } else { luma(0) })
  d.insert("soft", if get(print, "black", default: "k") == "k" { cmyk(0%, 0%, 0%, 62%) } else { luma(38%) })
  d.insert("notes", get(o, "notes", default: "foot"))
  d
}

// The ascent and descent every line box gets: together, exactly one line.
#let ascent = 0.74
#let set-text(d, body) = {
  set text(font: (d.font, "Literata", "Source Serif 4"), size: d.em, lang: d.lang, fill: d.ink, hyphenate: true,
    top-edge: d.L * ascent, bottom-edge: -d.L * (1 - ascent),
    number-type: if d.onum { "old-style" } else { "lining" }, overhang: true,
    costs: (hyphenation: 50%, runt: 220%, widow: 100%, orphan: 100%))
  set par(justify: true, leading: 0pt, spacing: 0pt, linebreaks: "optimized",
    justification-limits: (spacing: (min: 78%, max: 135%), tracking: (min: -0.01em, max: 0.018em)))
  set block(spacing: 0pt, above: 0pt, below: 0pt)
  body
}

// Any block, brought up to a whole number of lines so the grid survives it.
#let on-grid(d, body, above: 0, below: 0, align-to: top, sticky: false, width: 100%, min: 0) = layout(size => {
  let w = if type(width) == ratio { size.width * width } else { width }
  let h = measure(block(width: w, body)).height
  let n = calc.max(min, calc.ceil(h / d.L - 0.02))
  block(breakable: false, sticky: sticky, width: size.width, height: (n + above + below) * d.L, inset: (top: above * d.L, bottom: below * d.L), align(align-to, block(width: w, body)))
})

// Display lines broken by sense: before a preposition or an article, never
// after one, and of similar length. Anything that is not plain text falls back
// to the narrowest measure that takes no extra line.
#let small-words = ("a","al","ante","bajo","con","contra","de","del","desde","en","entre","hacia","hasta","para","por","sin","sobre","tras","y","e","o","u","ni","que","el","la","los","las","lo","un","una","unos","unas","su","sus","mi","tu","no","se","of","the","and","or","in","on","at","to","for","from","with","by","an","as","is","my","his","her")
#let partitions(n, k) = if k == 1 { ((n,),) } else { let out = (); for i in range(1, n - k + 2) { for rest in partitions(n - i, k - 1) { out.push((i,) + rest) } }; out }
#let balanced(body, align-to: left, words-of: none) = layout(size => {
  if measure(body).width <= size.width { return align(align-to, body) }
  let base = measure(block(width: size.width, body)).height
  if type(words-of) == str and not words-of.contains("\n") {
    let ws = words-of.split(" ").filter(w => w != "")
    let one = measure(block(width: size.width * 100, body)).height
    let k = int(calc.round(base / one))
    if k in (2, 3) and ws.len() > k and ws.len() <= 16 {
      let ems = ws.map(w => w.clusters().len() + 1); let whole = ems.sum(); let total = measure(body).width
      let best = none
      for p in partitions(ws.len(), k) {
        let at = 0; let cost = 0
        for (j, n) in p.enumerate() {
          let w = ems.slice(at, at + n).sum()
          if w / whole * total > size.width * 0.985 { cost = 1e9; break }
          cost += calc.pow(w / whole * k - 1, 2)
          if j < k - 1 { if lower(ws.at(at + n - 1)) in small-words { cost += 1.2 }; if lower(ws.at(at + n)) in small-words { cost -= 0.25 } }
          at += n
        }
        if cost < 1e8 and (best == none or cost < best.cost) { best = (cost: cost, p: p) }
      }
      if best != none {
        // Joining spaces inside each line are fixed; the ones between lines break.
        let at = 0; let lines = ()
        for n in best.p { lines.push(ws.slice(at, at + n).join(" ")); at += n }
        return align(align-to, { show words-of: lines.join(linebreak()); body })
      }
    }
  }
  let tall = w => measure(block(width: w, body)).height
  let lo = size.width * 0.35; let hi = size.width
  for _ in range(9) { let m = (lo + hi) / 2; if tall(m) <= base + 0.1pt { hi = m } else { lo = m } }
  align(align-to, block(width: hi + 0.5pt, align(align-to, body)))
})

// ---------------------------------------------------------------- inline text
#let sc(d, body, all: false) = text(tracking: 0.045em, number-type: "old-style", smallcaps(all: all, body))
#let caps(body) = text(tracking: 0.09em, number-type: "lining", body)

#let centuries = regex("(siglos?|s\\.)[ \u{a0}][IVXLCDM]+\\b")
// The fine space of a book face is a hair; between a figure and its unit the eye asks for a little more.
#let fine(d, s) = if s.contains("\u{202f}") and d.font != "Vollkorn" { s.split("\u{202f}").join(wj + h(0.19em) + wj) } else { s }
#let run(d, s) = {
  if s.contains(centuries) {
    let at = 0
    for m in s.matches(centuries) {
      fine(d, s.slice(at, m.start))
      let cut = m.text.replace("\u{a0}", " ").position(" ")
      let word = m.text.slice(0, cut)
      word + "\u{a0}" + smallcaps(all: true, m.text.slice(cut).trim(regex("[ \u{a0}]")))
      at = m.end
    }
    fine(d, s.slice(at))
  } else { fine(d, s) }
}

#let inline(d, c, prev: "") = {
  if c == none { return none }
  if type(c) == str { return if c.contains("\n") { c.split("\n").map(l => run(d, clean(l.trim(), d.lang, prev: prev))).join(linebreak()) } else { run(d, clean(c, d.lang, prev: prev)) } }
  if type(c) == dictionary {
    if "em" in c { return emph(inline(d, c.em, prev: "x")) }
    if "strong" in c { return strong(inline(d, c.strong, prev: "x")) }
    if "sc" in c { return sc(d, inline(d, c.sc, prev: "x")) }
    if "sup" in c { return super(typographic: true, inline(d, c.sup, prev: "x")) }
    if "sub" in c { return sub(typographic: true, inline(d, c.sub, prev: "x")) }
    if "u" in c { return underline(offset: 0.14em, stroke: 0.4pt, inline(d, c.u, prev: "x")) }
    if "s" in c { return strike(stroke: 0.4pt, inline(d, c.s, prev: "x")) }
    if "code" in c { return text(font: "DejaVu Sans Mono", size: 0.82em, hyphenate: false, c.code) }
    if "lang" in c { return text(lang: c.lang, inline(d, c.c, prev: "x")) }
    if "link" in c { return link(c.link, inline(d, c.c, prev: "x")) }
    if "br" in c { return linebreak() }
    if "note" in c {
      if d.notes == "foot" { return footnote(inline(d, c.note)) }
      return { counter("endnote").step(); context super(typographic: true, str(counter("endnote").get().first())); [#metadata((note: c.note))<endnote>] }
    }
    if "c" in c { return inline(d, c.c, prev: prev) }
    return none
  }
  // An array: each piece knows the character before it, for quotes and dashes.
  let last = prev
  for piece in c {
    inline(d, piece, prev: last)
    if type(piece) == str { if piece.len() > 0 { last = piece.clusters().last() } } else { last = "x" }
  }
}

#let plain(c) = {
  if c == none { "" } else if type(c) == str { c } else if type(c) == array { c.map(plain).join("") } else if type(c) == dictionary {
    if "note" in c { "" } else if "br" in c { " " } else if "code" in c { c.code } else {
      for k in ("em", "strong", "sc", "sup", "sub", "u", "s", "c") { if k in c { return plain(c.at(k)) } }; "" }
  } else { str(c) }
}

// Words with their styling, so a paragraph can be cut in two anywhere.
#let tokens(d, c, prev: "", wrap: it => it) = {
  if type(c) == str {
    let s = clean(c, d.lang, prev: prev)
    let out = ()
    for part in s.replace(regex("(siglos?) ([IVXLCDM]+)\\b"), m => m.captures.at(0) + "\u{a0}" + m.captures.at(1)).matches(regex("[^ ]+| +")) {
      if part.text.starts-with(" ") { out.push((space: true, body: wrap(" "))) } else { out.push((space: false, text: part.text, body: wrap(run(d, part.text)), wrap: wrap)) }
    }
    return out
  }
  if type(c) == array {
    let last = prev; let out = ()
    for piece in c {
      out += tokens(d, piece, prev: last, wrap: wrap)
      if type(piece) == str { if piece.len() > 0 { last = piece.clusters().last() } } else { last = "x" }
    }
    return out
  }
  if type(c) == dictionary {
    if "em" in c { return tokens(d, c.em, prev: "x", wrap: it => wrap(emph(it))) }
    if "strong" in c { return tokens(d, c.strong, prev: "x", wrap: it => wrap(strong(it))) }
    if "sc" in c { return tokens(d, c.sc, prev: "x", wrap: it => wrap(sc(d, it))) }
    return ((space: false, solid: true, body: wrap(inline(d, c, prev: prev))),)
  }
  ()
}
#let joined(ts) = ts.map(t => t.body).join()

// ---------------------------------------------------------------- paragraphs
#let mark(id, kind: "p") = if id != none [#metadata((id: id, kind: kind)) <at>]

#let tuned(b, body) = {
  let a = get(b, "adjust")
  if a == none { return body }
  set text(tracking: get(a, "tracking", default: 0) * 1em) if get(a, "tracking") != none
  set text(hyphenate: false) if get(a, "hyphenate") == false
  set text(costs: (hyphenation: get(a, "hyphenation", default: 50) * 1%)) if get(a, "hyphenation") != none
  set par(linebreaks: "simple") if get(a, "simple") == true
  body
}

#let paragraph(d, b, flush: false) = {
  let body = tuned(b, { mark(get(b, "id")); inline(d, b.c) })
  set align(right) if get(b, "align") == "right"
  set align(center) if get(b, "align") == "center"
  let indent = if flush or get(b, "align") != none { 0pt } else { d.indent * d.em }
  set text(hyphenate: false) if get(b, "align") != none
  par(first-line-indent: (amount: indent, all: true), justify: get(b, "align") == none, body)
}

// First words of a chapter in small capitals, up to the first pause.
#let opening-words(d, ts, n) = {
  let out = (); let count = 0; let open = true
  for t in ts {
    if open and not t.space and count < n and not get(t, "solid", default: false) {
      out.push((..t, body: (t.wrap)(sc(d, t.text))))
      count += 1
      if t.text.ends-with(regex("[,.;:!?…—]")) { open = false }
    } else { out.push(t) }
  }
  out
}

#let opening(d, b) = {
  let first = plain(b.c).trim()
  let spoken = first.starts-with(regex("[-–—]"))
  let ts = tokens(d, b.c)
  let n = d.at("small-caps-words")
  if spoken or ts.len() == 0 or (n == 0 and d.drop-cap == 0) { return paragraph(d, b, flush: true) }
  let lead = ts.at(0)
  let can-drop = d.drop-cap > 1 and not get(lead, "solid", default: false) and lead.text.match(regex("^[«“¿¡\"]?\p{L}")) != none
  if not can-drop {
    return tuned(b, par(first-line-indent: (amount: 0pt, all: true), { mark(get(b, "id")); joined(opening-words(d, ts, n)) }))
  }
  let k = d.drop-cap
  let hang = lead.text.match(regex("^[«“¿¡]"))
  let letters = if hang == none { lead.text } else { lead.text.slice(hang.end) }
  let cap = upper(letters.clusters().first())
  let rest = letters.clusters().slice(1).join()
  let t0 = if rest == none { () } else { ((..lead, text: rest, body: (lead.wrap)(rest)),) }
  let ts = opening-words(d, t0 + ts.slice(1), if n == 0 { 0 } else { n })
  tuned(b, layout(size => {
    let em = 100pt
    let ratio = measure(text(size: em, top-edge: "cap-height", bottom-edge: "baseline", "H")).height / em
    let tall = (k - 1) * d.L + ratio * d.em
    // A tail (Q, J) stops short of the line that runs under the letter: a deep one makes the letter a little smaller.
    let whole-cap = measure(text(size: tall / ratio, top-edge: "cap-height", bottom-edge: "bounds", number-type: "lining", cap)).height
    let room = d.L - measure(text(size: d.em, top-edge: "bounds", bottom-edge: "baseline", "d")).height - 0.06 * d.em
    let fit = calc.min(1, (tall + calc.max(0pt, room)) / whole-cap)
    let glyph = text(size: tall / ratio * fit, top-edge: "cap-height", bottom-edge: "baseline", number-type: "lining", cap)
    let gw = measure(glyph).width
    // That of the Q goes on to the right, beside the last of those lines.
    let side = gw + (if fit < 1 and cap == "Q" { 0.48 } else if rest == none { 0.30 } else { 0.07 }) * d.em + 0.6pt
    let narrow = size.width - side
    let lines(body) = calc.round(measure(block(width: narrow, par(first-line-indent: 0pt, body))).height / d.L)
    // The words that fill the lines beside the letter, broken inside a word if one fits.
    let whole = lines(joined(ts))
    let beside = if whole <= k { joined(ts) } else {
      let lo = 1; let hi = ts.len()
      while hi - lo > 1 { let m = calc.quo(lo + hi, 2); if lines(joined(ts.slice(0, m))) <= k { lo = m } else { hi = m } }
      lo
    }
    let (head, tail) = if whole <= k { (beside, none) } else {
      let i = beside
      while i < ts.len() and ts.at(i).space { i += 1 }
      let j = beside
      while j > 0 and ts.at(j - 1).space { j -= 1 }
      let head = ts.slice(0, j); let tail = ts.slice(i); let done = none
      if i > j and tail.len() > 0 and not get(tail.at(0), "solid", default: false) {
        let w = tail.at(0)
        for p in hyphen-points(w.text, d.lang).rev() {
          let a = w.text.slice(0, p); let z = w.text.slice(p)
          let try = joined(head) + " " + (w.wrap)(a + "-")
          if lines(try) <= k { done = (try, ((w.wrap)(z), joined(tail.slice(1))).join()); break }
        }
      }
      if done == none { (joined(head), joined(tail)) } else { done }
    }
    block(width: 100%, height: k * d.L, breakable: false, sticky: true, {
      place(top + left, dy: d.L * ascent - ratio * d.em, glyph)
      if hang != none { place(top + left, dx: -0.55em, text(size: d.em, hang.text)) }
      place(top + left, dx: side, block(width: narrow, par(first-line-indent: 0pt, { mark(get(b, "id")); head; if tail != none { linebreak(justify: true) } })))
    })
    if tail != none { par(first-line-indent: 0pt, tail) }
  }))
}
