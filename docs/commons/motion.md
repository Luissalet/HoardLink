# Light and movement

How things light up and move in every app, from the shared code. The theme (`scripts/theme/motion.css`, inside `hoard-theme.css`) has the keys, the
track and the marks; `hoard_link/ui/motion.js` (`/api/family/motion.js`, also `hoardGestures.motion`) has what needs a measure. An app that loads the
theme and the gestures has all of it without writing anything.

## The rules

1. **Light turns on at once and goes out in 90 ms**, like a lamp: a row under the pointer, what is chosen, the edge of a key.
2. **What changes place travels; what is born, is born where it was asked for.** The thing itself moves, not a box around it.
3. **A key sinks one pixel with no transition**, by pointer, by Enter or by its letter, and stays down with its lamp on while it works.
4. **The page changes first and is drawn moving later.** Focus and keys are never held: with a look half closed, the arrows already move the list.
5. **The second press wins**: every movement is taken over from where it is, never waited for.
6. **One text is never drawn over another.** One goes, then the other comes; a row that leaves is covered by the next one at the same pace.
7. **Work in progress says what is known**: lit is done, dim is being done, dark is to come, and how long it has been. No invented figures.

| Curve | Value | For |
|---|---|---|
| `--hoard-curva` | `cubic-bezier(.2,.8,.2,1)` | everything that arrives |
| to leave | `cubic-bezier(.4,0,1,.6)` | what goes away without a place to go to |
| to close | `cubic-bezier(.25,.65,.35,1)` | text that closes over what was taken out |

| Time | For |
|---|---|
| 0 | a key going down, a row lighting up, the selection moved with the keyboard |
| 90 ms (`--hoard-t1`) | light going out, a menu appearing |
| 130 to 150 ms (`--hoard-t2`) | closing, a notice, a change discarded or kept |
| 200 ms (`--hoard-t3`) | what changes place or grows |
| 500 ms | only the light of something just done, cooling down |

## When not to animate

* **With the keyboard, in lists**: the selection jumps. Held down, an arrow is 30 rows a second.
* **What arrives while somebody writes or reads**: it is put in place, still.
* **What repeats by itself.** Nothing breathes, floats or shimmers. The one mark that moves on its own, `.h-carga`, adds one mark a second.
* **Behind**: a hidden page, or less motion asked for (`prefers-reduced-motion`), gets the change and nothing else. `still()` says so.
* **Glass**: move what is under it or the whole panel, with `translate`, `scale` and `opacity`. Never its blur.
* **From one section to another**, or a long page for another: a cut, with the key that slides. A passage would explain nothing.
* **When in doubt.** A cut is better than a movement that explains nothing.

## What comes with the theme

```html
<button class="h-btn" aria-busy="true" style="--v:.4">Exporting</button>   <!-- down, lamp on after 300 ms; --v if the part done is known -->
<div class="h-seg"> … <button aria-pressed="true">                         <!-- the key slides along the track; the same in .h-tabs -->
<div class="h-prog" data-pasos style="--n:4;--v:.5;--hasta:.75"></div>       <!-- four steps, two done, the third under way -->
```

The key slides only if the page changes `aria-pressed` on the buttons it already has; a toolbar written again with `innerHTML` jumps.
`patch(node, html)` writes only what is different, leaves alone what the page put there itself (`data-queda`) and does not put out a working key.

## In your own code

```js
import motion, { flip, leave, enter, working, view } from '/api/family/motion.js';      // React: from your copy of hoard_link/ui/motion.js

flip(() => list.children, () => sort(list));                    // what stays goes to its new place (key: (n) => n.dataset.id when the nodes are new)
leave(row, 'keep', { to: () => cardOf(id) });                   // decided: what is below covers it, its picture goes to where it lives. Or 'discard'
enter(row);                                                     // it is back: the gap opens again
working(button, save());                                        // down until the promise ends; gives the promise back
view(() => setDetail(id));                                      // one view for another, with View Transitions where there are
```

* What is heavy waits for the journey to end: the look reads and draws a model 220 ms after it opens, under the picture that has travelled.
* `flip` and `leave` measure before and after, so call them with the function that changes the page. In React, wrap the change in `flushSync`.
* They use `translate`, `scale` and `opacity`, never `transform`: whatever place the page gives its elements stays.
* `flip` takes `was: (node) => key` for what takes over from something else: the result of a job starts where the job was.
* `leave` gives back a function that withdraws everything, for when the app says no and the row has to come back.
* `glow(node)` is the light of something just done; `cool(node)`, the same for words that have just become part of a text.
* `fuse({out, stay, rest}, 'keep' | 'discard' | 'undo')` melts a change into its text; `<hoard-proposal-text>` already does it.
* `fly(source, from, to)` sends a copy of a picture from one box to another, over everything. The look and the tray use it.

## Check it

Press things fast: Space twice, an arrow held down, A four times over four proposed changes. The last press has to win and none may be lost.
`document.getAnimations().length` is 0 a second after you stop. Then look at it frame by frame, and take out what you doubt.
With the Desk full (400 things, on a GPU) nothing is animated at rest, not even with a job running, and most movements keep 60 frames a second. What still
misses some: opening a model (its first drawing, once the journey has ended), and going from shelves to list; more at density 2. Without a GPU the glass is what
costs: `backdrop-filter` is the first thing to look at.
