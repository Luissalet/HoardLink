// Microtypography that never changes the words: dashes kept with what they
// open or close, real quotes and ellipses, spaces that must not break.
#let wj = "\u{2060}"
#let nb = "\u{a0}"
#let thin = "\u{202f}"

#let opens = regex("^[\\s\u{a0}(\\[¿¡«“‘—–\u{2060}]?$")
#let abbr-es = regex("\\b(Sr|Sra|Srta|Sres|Dr|Dra|Dña|D|Ud|Uds|Vd|Vds|Sto|Sta|Fr|núm|pág|págs|cap|caps|vol|art|fig|St|Mr|Mrs|Ms|No|p|pp|ch) ?\\. (\\S)")
#let units = regex("(\\d) ?(%|€|km|cm|mm|kg|°C|ºC)(\\b|$|[ ,.;:)])")
#let numbered = regex("(\\d) (m|g|h|l|s|min|años|euros|pesetas|a\\. C\\.|d\\. C\\.)\\b")

#let quotes(s, lang, prev) = {
  let (o, c, o2, c2) = if lang in ("es", "pt", "it", "gl", "ca", "fr") { ("«", "»", "“", "”") } else { ("“", "”", "‘", "’") }
  let out = ""; let last = prev; let cs = s.clusters()
  for (i, x) in cs.enumerate() {
    if x == "\"" or x == "'" {
      let next = cs.at(i + 1, default: "")
      let opening = (last == "" or last.match(opens) != none) and next != "" and next != " "
      if x == "\"" { x = if opening { o } else { c } }
      else if opening and lang != "en" and next.match(regex("\d")) == none { x = o2 } else if opening { x = o2 } else { x = "’" }
    }
    out += x
    last = x
  }
  out
}

#let clean(s, lang, prev: "") = {
  if s == "" { return s }
  if s.contains("--") { s = s.replace(regex("(\\S)--"), m => m.captures.at(0) + "—") }
  if s.contains("\"") or s.contains("'") { s = quotes(s, lang, prev) }
  if s.contains("...") { s = s.replace(regex("\\.{3,}"), "…") }
  if s.contains("  ") { s = s.replace(regex(" {2,}"), " ") }
  if prev == "" {
    // A dialogue dash, whatever was typed for it, holds on to its first word.
    s = s.replace(regex("^\\s*(?:—|–|--|-)\\s*(\\S)"), m => "—" + wj + m.captures.at(0))
  }
  if s.contains("--") { s = s.replace("--", "—") }
  if s.contains("—") {
    if lang == "en" {
      s = s.replace(regex("(\\S)—"), m => m.captures.at(0) + wj + "—")
      if prev != "" and prev != " " and s.starts-with("—") { s = wj + s }
    } else {
      s = s.replace(regex("([\\s(¿¡«“])—(\\S)"), m => m.captures.at(0) + "—" + wj + m.captures.at(1))
      s = s.replace(regex("([^\\s(¿¡«“])—"), m => m.captures.at(0) + wj + "—")
      if prev != "" and prev != " " and s.starts-with("—") { s = wj + s }
      if prev == " " and s.starts-with("—") { s = "—" + wj + s.slice(3) }
    }
  }
  if s.contains(". ") { s = s.replace(abbr-es, m => m.captures.at(0) + "." + nb + m.captures.at(1)) }
  if s.contains(regex("\\d")) {
    s = s.replace(units, m => m.captures.at(0) + thin + m.captures.at(1) + m.captures.at(2))
    s = s.replace(numbered, m => m.captures.at(0) + nb + m.captures.at(1))
  }
  s
}

// Places where a Spanish word may be cut: at least two letters before and three after.
#let vowels = "aeiouáéíóúüAEIOUÁÉÍÓÚÜ"
#let together = ("bl", "br", "cl", "cr", "dr", "fl", "fr", "gl", "gr", "pl", "pr", "tr", "ch", "ll", "rr", "qu", "gu")
#let hyphen-points(w, lang) = {
  if lang != "es" or w.match(regex("^\\p{L}+[^\\p{L}]*$")) == none { return () }
  let cs = w.clusters(); let letters = cs.filter(c => c.match(regex("\\p{L}")) != none).len()
  let v = i => i < letters and vowels.contains(cs.at(i))
  let points = (); let offset = 0; let offsets = ()
  for c in cs { offsets.push(offset); offset += c.len() }
  let i = 0
  while i < letters {
    if v(i) {
      let j = i + 1
      while j < letters and not v(j) { j += 1 }
      if j < letters and j > i + 1 {
        let n = j - i - 1
        let cut = if n == 1 { j - 1 } else {
          let pair = lower(cs.at(j - 2) + cs.at(j - 1))
          if pair in together { j - 2 } else { j - 1 }
        }
        if cut >= 2 and letters - cut >= 3 { points.push(offsets.at(cut)) }
      }
      i = j
    } else { i += 1 }
  }
  points
}
