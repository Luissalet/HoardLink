# Prose and voices, in the Hub

Facet `prose` (`hoard_link/hub/prose.py`): one place where any app or agent asks whether a text reads as if a machine had written it, and
where the voices of the person live. Its page is `#hub/prose` (Automate, Prose): a text pasted there or opened from the Desk («Go over the
prose», `#hub/prose?uri=hoard://…`) with each tell underlined and its reason at the margin, to keep or discard with J, K, A and X; the same text
written again by the family's model, change by change; and the voices, each with how it writes and a few passages. What each answer means: [commons/prose.md](../commons/prose.md).

| Route | What it does |
|---|---|
| `POST /api/prose/check` `{text or uri, genre?, lang?, voice?, min?}` | every tell with its place, why and its fix, and a verdict |
| `POST /api/prose/fix` `{text or uri, genre?}` | the text with the mechanical fixes, and what is left |
| `POST /api/prose/rewrite` `{text or uri, genre?, voice?, ask?}` | the text written again by the family's model without its tells and, with a voice, as that person writes: two rounds at most, 24,000 characters at most, and nothing is saved |
| `POST /api/prose/text` `{uri}` | the text of a thing |
| `GET /api/prose/rules` | the rules, with a grade per genre |
| `GET /api/prose/voices` | the voices kept here |
| `POST /api/prose/voices` | keep a voice: `{profile, id?, source?}` as an app worked it out, or `{name, genre, texts?, uris?}` to work it out here |
| `GET /api/prose/voices/<id>`, `/brief?about=&lang=&examples=` | the whole voice; what to tell whoever writes in their name |
| `POST /api/prose/voices/<id>/compare` `{text or uri}` | how far a text is from the voice, and where |
| `POST /api/prose/voices/<id>/delete` | puts it in `deleted/`, beside the others |

`uri` is any thing of any app that gives text (`hoard://writer/chapter/7`). A voice is a JSON file in `<data>/voices/`, on this machine; it is
worked out from the texts its owner chooses and only when they ask.

A version that loses a figure or a good part of the text is thrown away. An agent that can write does not need the rewriting: it corrects its own
text with what `hub_prose_check` says.

Tools: `hub_prose_check` (check, fix or advice), `hub_prose_rewrite` and `hub_voice` (list, brief, compare, make, delete).
