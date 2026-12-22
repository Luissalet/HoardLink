# Prose: does this text read as if a machine had written it?

`hoard_link/fam_prose.py` and its twin `js/hoard-commons/prose.js` mark each tell of generated prose with its place, why it is
one and, when it needs no judgement, a fix. Spanish and English, no model, a few milliseconds per page. It is the only list of
such things in the family: an app that needs another word or turn adds it here.

```python
from .hoard_link import fam_prose
seen = fam_prose.check(text, genre="mail")            # lang is worked out when it is not given
fam_prose.fix(text, seen)["text"]                     # the mechanical fixes only
fam_prose.advice(seen)                                # what to tell whoever writes it again
fam_prose.polish(text, again, genre="mail")           # again(text, advice) -> text, at most twice; the best version stays
```

```js
import { check, fix, advice, polish } from "./hoard-commons/prose.js";    // no Node, no DOM: a page, a worker or a server
```

`check` answers `{ok, lang, genre, words, verdict, score, reasons, counts: {note, check, fault}, findings, ms}`; a finding is
`{id, group, grade, weight, start, end, line, quote, why, hint, fix?: {start, end, text}}`. Places are positions in the text as
given: code points in Python, string positions in JavaScript.

| | |
|---|---|
| Genres | `novel mail report essay diary ui docs general`, plus `line` (one line of dialogue) and `gesture` (one gesture of a scene). Everyday names work too: «novela», `email`, `README` |
| Grades | `fault`: nobody defends it in that genre. `check`: look at it. `note`: only matters when it piles up, and then it becomes a `check` (`piled` says how many there were) |
| Verdict | `clean`, `mixed`, `machine`, or `short` under sixty words. It weighs everything against what people write in that genre, and it needs several different tells: one habit, however often, belongs to a writer |

- Outside fiction, what is between quotation marks is somebody else's and is not judged. In fiction, a character may talk in
  commonplaces: worn images and stock gestures only count in the narration.
- Markdown, code, links and HTML tags are read around. A text wrapped at a column is read as paragraphs. Dialogue is found by its
  dash (`—`, `–`, `--`, `-`) or its quotation marks.
- In `ui`, each line is one label or message, and the two tables of words of [the glossary](glossary.md) apply.
- `polish` throws away a version that loses a figure, one that loses too much of the length (two fifths; three in a short text) and one that is no better. It asks
  for another version when there is a fault, a verdict, or two kinds of thing to check. Two rounds is the limit: the third makes a text worse.

`written(changes, genre=…)` is for an agent that proposes changes (`{"n", "before", "after"}`): what it has just written that reads so and was
not there before. [Proposals](proposals.md) call it on their own.

On the command line: `python -m hoard_link.fam_prose chapter.md --genre novel [--min check] [--fix | --advice | --json]`, exit code
1 with faults or a `machine` verdict; `--rules` lists the rules and `--voice voice.json` adds where it leaves a voice.

## The voice of somebody who writes

`hoard_link/fam_voice.py` and `js/hoard-commons/prose-voice.js` work out a voice from a person's own texts, on their machine and when they
ask for it, and hold other texts against it.

```python
from .hoard_link import fam_voice
mine = fam_voice.profile(chapters, name="Novela", genre="novel")       # texts, or {"text", "title", "uri"}; a JSON object
fam_voice.distance(page, mine)                                         # {"total", "verdict", "traits", "sites"}
fam_voice.brief(mine, about="an argument in the kitchen")["text"]      # what to tell a model that writes for them
fam_prose.check(page, genre="novel", voice=mine)                       # the tells, and where the page leaves the voice
```

- **The profile** holds figures (length and mix of the sentences, paragraphs, punctuation, how dialogue is opened and tagged, person,
  tense, form of address, comparisons, verbs of thinking…), the words they use far more than people do, the common ones they never
  write, how their sentences start, how they greet and sign off in their mail, and up to fourteen short passages of theirs. One kind
  of writing per profile: a novel, the mail, reports, the lines of one character.
- **`distance`** compares two explanations, that this writer wrote it or that people in general did. `total` is 0 for a typical page of
  theirs and 1 at the edge of what they write: `near` up to there, `off` up to 1.8, `far` beyond. `traits` says in words the figures that
  differ most and `sites` gives the places.
- **`brief`** turns the profile into instructions, only where they say something, with the passages that look most like what is going to
  be written.
- With under 800 words (`enough: false`) the examples are still useful and the figures are not; the distance needs some 20,000 words
  to tell two writers of the same time apart.

On the command line: `python -m hoard_link.fam_voice make chapters/*.md --name Novela --genre novel > voice.json`, `… brief voice.json --about "…"`
and `… compare voice.json page.md`.

In the Hub, `hub_voice` and `/api/prose/voices` keep the voices of the family: [facets/prose.md](../facets/prose.md).

## Changing the rules

They are written in `scripts/build_prose_data.py` (patterns in both languages, a grade per genre, why and what to do instead) and in
`scripts/prose_lines.json` (dialogue lines and gestures). `python scripts/build_prose_data.py` writes `hoard_link/_data/prose.json` and
`js/hoard-commons/prose-data.js`; a test fails when they are stale. The structural ones (threes, rhythm, series of adverbs, dashes,
headings) are code in both twins, and `tests/vectors/prose.json` holds them to the same answer.

`scripts/prose_tune.json` holds what was measured: how dense a note is in real writing, and the weights of the verdict.
`_data/prose-words.json` holds how often people use some five thousand words of each language and how much the figures of a voice move.
