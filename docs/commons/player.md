# `<hoard-player>`: listening for a long while

One player for what is heard for minutes or hours: a reading, a meeting, a diary, a rehearsal. The waveform of the quick look (`paint` in `gestures.js`) stays for a glance.
`install_spa` / `installSpa` serve it at `/api/family/player.js`. It takes the colours and the letter of the page: from the gestures, from `hoard-theme.css`, or from the text around it.

```html
<script type="module" src="/api/family/player.js"></script>
<div class="h-rueda"><hoard-player-text for="player"></hoard-player-text></div>
<hoard-player id="player" titled></hoard-player>
```
```js
const player = document.getElementById('player');
await player.load({
  id: 'r7', title: 'The lighthouse', by: 'Clara', src: '/api/listening/r7/audio?format=m4a', seconds: 1840, lang: 'en',
  chapters: [{ at: 0, title: 'One' }, { at: 612.4, title: 'Two' }],
  lines: [{ at: 0, to: 2.1, text: 'The lighthouse.', kind: 'heading', paragraph: 1 }, { at: 3, to: 7.9, text: '…', paragraph: 2, who: 'Ana', refs: [{ quote: '…' }] }],
  skipped: [{ before: 2, label: { es: 'Nota al pie', en: 'Footnote' }, text: '…' }], marks: [{ line: 1 }], key: 'audio:r7',
}, { at: 84.5, until: null, play: true });
```

- Controls: play, 15 s back and 30 s forward, paragraph, chapter, speed, turn off by itself (minutes, end of the chapter, end of this one) and go back to where that began, mark.
- `<hoard-player-text>` shows the lines grouped by `paragraph`, lights the sentence that sounds, follows it until the person scrolls away, and plays from the sentence that is touched. With the attribute `skipped` it also shows what is not read, in its place. `kind`: `text`, `heading`, `item`, `quote`, `table`, `aside`. Its property `track` shows another text than the one that sounds, without stopping it; a tap there gives `hoard-player-pick {id, line}`.
- `player.queue = [{id, title, at?, until?}]` and `player.resolve = async (item) => track`: what comes next plays on its own, also with the screen locked.
- Lock screen and headphones through Media Session: play, pause, 15/30 s, seek, chapter or paragraph. The person can make the «previous» button of the headphones mark the sentence.
- `key`: with [`offline.js`](offline.md) in the page, a file kept under that key plays without a network.
- A track without `src` plays while it is being prepared: `clip: async (line) => ({ url, pause }) | null`; `player.update({ src, seconds, lines })` when the whole file is there goes on from the same sentence.
- `marks: null` takes the mark button away. `titled` shows the title over the controls.

Events, on the player and bubbling: `hoard-player-time {id, at, playing}` (every 5 s, when it stops, when it is moved and when the page goes away: save the place), `hoard-player-line {id, line}`, `hoard-player-mark {id, at, line, text}`, `hoard-player-end {id, at, whole}`, `hoard-player-change {id}`.
Methods: `load`, `update`, `play`, `pause`, `toggle`, `seek`, `skip`, `jump`, `paragraph`, `chapter`, `next`, `previous`, `mark`, `sleep`. Properties: `time`, `seconds`, `playing`, `line`, `track`, `rate`, `audio`.

## Castellano

El reproductor largo, igual en todas las apps: `<hoard-player>` son los mandos y `<hoard-player-text>`, el texto con la frase que suena encendida. Con «Apagar sola» se para tras unos minutos o al acabar el capítulo, y al volver ofrece ir a donde empezó la cuenta. La vista rápida de un audio sigue siendo la de `gestures.js`.
