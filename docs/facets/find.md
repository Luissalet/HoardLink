# find: one question for everything

`hoard_link/hub/find.py` (the facet), `find_index.py` (the index), `find_words.py` (reading a phrase), `../encoder.py` (meaning).

## Asking

`GET /api/find?q=…&limit=12`, or `POST /api/find` with the same in JSON. `type`, `app`, `since` and `until` filter; what the phrase
itself says about types, apps and dates only leans. The answer is

- `things`: rows like those of `GET /api/things`, each with `found` (`text`, the passage that answers; `marks`, the found words in it as
  `[from, to]`, lit too in the look at the thing; `at`, where it is in the thing's text; `before` / `after`, whether it is cut; `by`: `words`, `meaning`) and `score`;
- `named`: the phrase is the name of the first one («la junta de la comunidad»), and not only something it holds: Ctrl K puts it before
  what could be done;
- `understood`: the words, types, apps and dates that were read in the phrase;
- `meaning`: `ready`; `loading` (ask again in a second); `off` (the encoder is not installed: words only).

`GET /api/find/memory?q=…&limit=5` is what goes below: what only the memory has with those words (`find_memory.py`). Each thing once, and
not at all when `/api/find` gives it already: a passage of a thing of an app, a card of the memory about one («identity …», its number, where it
came from) and the thing itself are the same thing, said by the name a person knows it by. A note of the memory comes with its text, without
numbers, brackets or headings (`own: true`). An answer that has less than 60 % of what was asked is not said, nor a name with nothing under it.
`total` and `apps` count all that the memory has with those words. `hub_find {memory: true}` adds the same.

`GET /api/find` without words answers nothing and leaves the encoder loaded: ask it when a search box opens.
`POST /api/find/picked {q, uri}` says that somebody opened that result: it goes first the next time.
`POST /api/find/which {text, types?, apps?}` gives the one thing a phrase names: `{sure, thing, others}`. `sure` is false when two are
nearly as good.
`GET /api/find/status` and `POST /api/find/index {action: install | pause | go | rebuild}` look after the index.
`POST /api/embed {texts, kind}` gives vectors to the apps (`fam_embed.embed_texts(texts, model="hub")`).
Tools: `hub_find`, `hub_find_index`.

## The index

`<data>/find.db`: `docs` (a row per thing), `words` (FTS5 over stems, so «mandaron» finds «mandado»), `parts` (the card of each thing and its
content in passages of some 480 characters, each with a vector of 384 bytes), `sounds` (how the words of titles sound, for what is said aloud or
misspelt) and `picks`.

It is filled by one thread at the lowest priority:

1. what `materials` says is new, changed or gone, at once;
2. once a day, the whole list of an app with more things than `GET /api/things` keeps (`?all=1`);
3. the content of each thing, one request at a time: its text (`/api/family/material`) or what its preview says. Previews of sound, video,
   images, slides and models are not asked for, only read when somebody has looked at them. An app that is asleep is not woken for each one: every
   twenty minutes, when there is nothing else to read, one that sleeps and has something unread is asked for two minutes;
4. what Mopple keeps (`GET /api/store/feed`), newest first, then what is new; its own cards about a thing that an app has are left out, and its
   notes go in as they read;
5. vectors, eight passages at a time.

The index is made of what the apps hold: when its tables change shape it is made again by itself, and only what was picked stays. A thing that
cannot be read or kept is tried again an hour later and the others go on.

After each step it rests four times what the step took, and it stops while somebody searches or the processor is above 60 %
(`HOARD_FIND_BUSY_CPU`); on a computer that is always busy it still goes on five seconds of every twenty. The encoder and
the vectors leave the memory after 15 minutes without use.

## Ranking

Candidates come from words (BM25), from meaning (every passage is compared, in whole numbers of 8 bits; above 80,000 passages a third of each
vector chooses which to compare whole) and from type, app and date. Each candidate gets one score: how much of what was asked it has, weighing rare words more and the title more than the content; how
close it is in meaning, against what an unrelated thing would be; and small pushes for the type, the app, the date, being recent and having been
picked. The weights are `W` in `find_index.py`. A thing with less than 40 % of what was asked and nothing like it in
meaning is not given.

## The encoder

`python -m hoard_link.encoder install`, the button of the Search page or `hub_find_index {action: "install"}` add `onnxruntime`, `tokenizers`
and `numpy` to the environment of the Hub if they are missing (with `pip`, `uv` or `ensurepip`, whichever there is) and download the model, some
160 MB, checked against its hash. Without it things are found by words only.

## Measuring

`python scripts/bench_find.py` builds an invented family (118 things written by hand among thousands of everyday ones), asks 100 questions
with a known answer and says how often the answer comes first, among three and among ten, and how long it takes. `--articles file.jsonl`
(`["title", "text"]` per line) adds bulk up to `--size`.
