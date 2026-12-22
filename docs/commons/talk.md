# Say it and see it done

Hold and talk, in every page that has the [gestures](gestures.md). What was understood appears as steps; what only looks is done at once,
what changes something waits for a yes, and what was done can be undone in one go. It works with the family's own machines and no
connection to anywhere else.

* **On a keyboard**: hold **Ctrl K** (a short press is the palette, as always) or press the microphone of the palette.
* **On a phone**: hold the button of Faustus, or any button of the page with `data-hoard-talk`. Sliding the finger away cancels. A tap on
  Faustus still opens it. A line beside it says once, for two seconds and only where it covers nothing, that it can be held: the Hub keeps
  that it was said (`told` of `GET /api/talk`, `POST /api/talk/told`), so no other app or browser says it again.
* A tap instead of a hold listens until the person stops talking.
* **Hands free** keeps listening, answers aloud and takes "yes", "no" and "stop listening". A question only Faustus can answer is left with
  him, and what he finds waits with the rest. *Answer aloud* alone reads the short answer.
* The sentence stays on the screen and can be corrected by hand; the steps follow what it says now.

## Who does what

| | |
|---|---|
| Sound to text, text to sound | Boltagon (`speech/turns`, `reading`), on the graphics card or, when there is none free, on the processor |
| What the sentence means | `can` (`hub.facet("can").say`), the same reader the palette uses for what is typed |
| Doing it | the owner of each thing: proposals, the night, the materials, the modes, the tray, the capture door |
| Joining them, wording the steps, undoing | `hoard_link/hub/talk.py` |
| The microphone and the window | `hoard_link/ui/voice.js`, `voice-mic.js` |

The names of what is on the screen, and of what the Hub knows, are given to the recogniser, so "conserva lo de Valdehierro" is heard
with its name.

## In a page

```html
<button class="h-btn h-btn-0 h-btn-i" data-hoard-talk aria-label="Talk"></button>
```

A page with a button of its own for Faustus marks it with `data-hoard-hold`: held, it talks. Nothing floats for the voice alone. The palette rows of the page (`hoardGestures.actions`) are understood by voice too:
what they are called and their `keywords` are what a person says.

```js
await hoardGestures.canDictate()                          // whether a microphone button would work here
const d = hoardGestures.dictate(input, { onText, signal, vocabulary: ['Valdehierro'] });   // text into a field, or null for the text alone
await d.stop();  d.cancel();  await d.done                // the text; an error whose message can be shown
hoardGestures.talk({ hold: false, things, text })         // the window; with text, as if it had been said
hoardGestures.handsFree(true)
```

`dictate` writes at the caret and tells the field with `input`. Events on `document`: `hoard-talk-done` `{plan}`, after something was done.
`hoardGestures.off` takes `'talk'`, and `'talkKey'` for holding the button of Faustus alone. A page with its own way to Faustus gives it as `hoardGestures.ask(things, text)`.

## The Hub

| | |
|---|---|
| `GET /api/talk` | whether it can listen and speak now, and what is missing |
| `POST /api/talk/turn {selected, rows, app, lang, encoding, dictate?}` | opens a turn; `{turn}` |
| `POST /api/talk/turn/<id>/audio {seq, data_base64, final}` | a piece of sound, 16 kHz mono, `pcm_s16le` or `adpcm`; `{text}`, and with `final` also `{plan}`. The same `seq` twice is harmless |
| `POST /api/talk/turn/<id>/cancel` | forgets it |
| `POST /api/talk/read {text, selected, rows, app, lang}` | the plan of a sentence that was typed |
| `POST /api/talk/do {plan, steps?, choose?}` | does it, or only those steps, or with another of the things offered |
| `POST /api/talk/undo {plan?}` | takes it back; without `plan`, the last |
| `POST /api/talk/ask {text, selected}` | leaves a question to Faustus, who starts on it now |
| `POST /api/talk/speech {text, lang}` | a short answer as sound |
| `POST /api/talk/later {pieces, said_at, …}` | a whole turn recorded without a connection |
| `POST /api/talk/remind {text, at, uri?}` | a reminder: a task in the Hub's calendar with an alarm. Any alarm of that calendar is told by the Hub's notices at its time |
| `POST /api/talk/shopping {items}` | to the shopping list, through its owner |

A plan: `{id, text, confirm, ready, say, steps: [{n, do, title: {es, en}, detail, with, others, ok, changes_data, icon}]}`.
Questions about the house (what expires, what is on today, parcels, what waits, what the night will do, what changed) are answered from
what the Hub already has, without a model.

Tools: `hub_talk {text, do?}` and `hub_talk_undo`.

## Without a connection

The page records the turn whole and leaves it with [offline.js](offline.md). When the connection is back the Hub understands it as of the
moment it was said. What only adds (a note, a reminder, the shopping list, the tray) is done; what decides something waits for a yes in
`GET /api/waiting` (`kind: said`); a question is answered in the notice; a sentence
that asks for nothing goes to the door of the captures. One notice tells which of them it was.
Hands free says it is kept with the voice of the phone, when it has one of its own. Dictating into a field needs a connection.

## The voice on the processor

Boltagon's processor engine is what makes this work on a machine whose card is busy with a large model, or that has none. How to
install it and what it takes: `docs/PROCESSOR-SPEECH.md` of Boltagon. Without any engine the microphone does not appear, and everything
can still be typed.
