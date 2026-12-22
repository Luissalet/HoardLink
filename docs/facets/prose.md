# Prose and voices, in the Hub

Facet `prose` (`hoard_link/hub/prose.py`): one place where any app or agent asks whether a text reads as if a machine had written it, and
where the voices of the person live. What each answer means: [commons/prose.md](../commons/prose.md).

| Route | What it does |
|---|---|
| `POST /api/prose/check` `{text or uri, genre?, lang?, voice?, min?}` | every tell with its place, why and its fix, and a verdict |
| `POST /api/prose/fix` `{text or uri, genre?}` | the text with the mechanical fixes, and what is left |
| `GET /api/prose/rules` | the rules, with a grade per genre |
| `GET /api/prose/voices` | the voices kept here |
| `POST /api/prose/voices` | keep a voice: `{profile, id?, source?}` as an app worked it out, or `{name, genre, texts?, uris?}` to work it out here |
| `GET /api/prose/voices/<id>`, `/brief?about=&lang=&examples=` | the whole voice; what to tell whoever writes in their name |
| `POST /api/prose/voices/<id>/compare` `{text or uri}` | how far a text is from the voice, and where |
| `POST /api/prose/voices/<id>/delete` | puts it in `deleted/`, beside the others |

`uri` is any thing of any app that gives text (`hoard://writer/chapter/7`). A voice is a JSON file in `<data>/voices/`, on this machine; it is
worked out from the texts its owner chooses and only when they ask.

Tools: `hub_prose_check` (check, fix or advice) and `hub_voice` (list, brief, compare, make, delete).
