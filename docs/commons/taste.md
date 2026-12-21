# What the person keeps and discards

Every decision about a proposed change ([proposals.md](proposals.md)) says something about how the person wants the work done.
The Hub (facet `taste`, `hoard_link/hub/taste.py`) turns those decisions into a few concrete preferences, each with the
cases that support it and a date after which it is forgotten, and tells them to the agents that are about to propose. They
are about the work, by app, type of thing, field and type of change; never about the person.

## An app that keeps proposals has nothing to do

`fam_proposals` (Python) and `fam-proposals.js` (Node) already ask, through `fam_taste` / `fam-taste.js`:

- the answer to `proposal_open`, or to the first write call that opens a proposal by itself, carries `preferences`: a few
  lines with what applies to that place;
- the answer to `proposal_add` and to each write call in a proposal carries `reconsider` when some of the changes go
  against them, by number, while the agent can still redo them.

```json
{"id": "01KD…", "preferences": "Lo que la persona conserva y descarta aquí, por lo que ha decidido antes. Si el encargo dice otra cosa, manda el encargo.\n- No añadas adverbios en -mente (descartó 91 de 105)"}
{"changes": [...], "reconsider": ["Cambios 2, 5: la persona descartó 91 de 105 cambios que añaden adverbios en -mente. Rehazlos o quítalos, salvo que el encargo lo pida."]}
```

Without a Hub nothing is added and nothing waits: after one failed call it is not asked again for a minute.

## What counts as a decision

| | |
|---|---|
| kept, discarded | the person decided it in the app, in the Hub or through `hub_proposal_decide`. What an agent decides by its own name does not count, nor what fell with the change it depended on |
| taken back | a change kept and then undone counts as discarded |
| corrected | the person edited by hand, within three days, a passage or value they had kept: `corrected` goes with the change. What they undid counts as discarded, what they left as kept, and what they did as one more thing they want |
| a reason | `decide {discard, why}` or `POST …/<id>/why {why, changes?}`: the person's words, which the next agents read as they are. `<hoard-proposal>` offers «Say why» beside each discarded change |

Anything else that puts changes before the person can send its own decisions:

```json
POST /api/taste/cases  {"app": "faustus", "proposal": "p_3f0c", "title": "Memoria", "agent": "faustus", "cases": [
  {"id": 1, "uri": "hoard://faustus/document/9c", "path": "text", "op": "set", "before": "…", "after": "…", "verdict": "discarded", "why": "sobra", "at": 1798070000}]}
```

`verdict` is `kept`, `discarded`, `undone` or `corrected` (with the value in `corrected`). Sending the same `proposal` again
replaces its cases; with an empty list they are forgotten.

## How it learns

`taste_traits.py` reads what a change does, without a model: the same change always has the same traits and each can be seen
in it (adds -mente adverbs, makes the text shorter, leaves seven lines or more, sets «Otros», raises the figure, overwrites
what was set, rounds the corners…). `taste_learn.py` looks for traits nearly always kept or nearly always discarded in one
place, and more than the other changes of that place:

- compared inside the same field, with an exact test; the changes of one proposal count for the few opinions they are worth,
  so «discard all» is about one;
- the bar rises with how many traits and places were looked at, so that chance does not pass for a preference;
- the clearest is taken first and its cases are set aside, so that what merely comes with it is not told as another one;
- said no wider than it was seen: in a field, a type of thing, an app, or everywhere only when several apps agree;
- dropped when the latest decisions say the opposite, and expired after 90 to 180 days without a case that supports it.

What passes only a looser bar is `maybe`: shown to the person to say yes or no, and told to nobody. A deleted preference
stays deleted even if the cases go on supporting it.

`tests/hub/_taste_world.py` writes histories with hidden preferences and `tests/hub/test_taste.py` checks what is found, what is
missed and that nothing is made up.

## Whether it helps

While there are few proposals without them, one in five is opened without the learned ones (never without those the person
wrote or confirmed). `measure` compares the share of changes kept in both groups; `better` is `null` until the difference is
more than luck. Each preference also says how often agents still propose what it speaks of, before and after telling them.

## Routes and tools

| | |
|---|---|
| `GET /api/taste?app=` | `{preferences, counts, measure, cases, places, settings}`. `state`: `active`, `maybe`, `paused`, `expired`, `deleted` |
| `GET /api/taste/<id>` | one with its cases (before, after, verdict, where to open it) |
| `POST /api/taste` `{text, uri? \| app?, kind?}` | write one in the person's words; it does not expire |
| `POST /api/taste/<id>` `{text?, state?, pinned?}` | correct, pause, delete, bring back, make it last |
| `GET\|POST /api/taste/brief` `{uri \| app, kind, lang?}` | the lines for an agent |
| `POST /api/taste/look` `{uri, changes}` | `notes: [{changes, preference, text}]` |
| `POST /api/taste/cases` | decisions from elsewhere |
| `POST /api/taste/settings` `{learn?, tell?, compare?}` | switches |
| `POST /api/taste/learn` | look again now |

Tools: `hub_taste` and `hub_taste_edit`. Event: `taste.learned` `{preference, app, text, say}`. The person's page is «What you keep»,
in Automation. Code: `fam_taste.brief(uri)`, `.look(uri, changes)`, `.tell(app, group, cases)`; the same names in `fam-taste.js`.
