# One world: traits, moments and what has been left behind

A character, a place or an object of Writer has **traits** grouped in **parts**, and each trait holds from a **moment** of the
story. What is made with it (portrait, voice, figure, sprite, video) remembers which parts it used and which moment it stood for.
A change of the eyes leaves the portrait behind and not the voice; a portrait of chapter 1 is still right for chapter 1 when the
scar comes in chapter 3. Everything here is optional and extends `materials.es.md`.

## Parts

`look`, `clothes`, `age`, `voice`, `temper`, `role`; for places also `mood` and `layout`; `other` for the rest. Without a
declaration, an image, a mesh or a video uses `look`, `clothes`, `age`, `mood` and `layout`; a voice or a sound uses `voice`,
`age` and `temper`; anything else uses all. An `accepts` entry of the manifest may say it: `"reads": ["look", "age"]`.

## The app that owns the character

Its rows of `GET /api/family/things` carry the stages, each with only what changes (`null`: it is no longer so):

```json
"traits": {"stages": [
  {"at": "start", "label": {"es": "Al principio", "en": "At the start"}, "order": 0, "set": {"look": {"Ojos": "verdes"}}},
  {"at": "wr_3", "label": {"es": "Capítulo 3", "en": "Chapter 3"}, "order": 3, "set": {"look": {"Cicatriz": "en la ceja izquierda"}}}]}
```

`GET /api/family/material?uri=hoard://writer/character/ID%23at:wr_3` answers the card as it is at that moment. `character/json`
also holds `at` (`{id, label, order}` or `null` for the latest), `traits` (`{part: {revision, values}}`), `age`, `sex`, `clothes`
and `portrait` (a local PNG).

## The Hub

| | |
|---|---|
| `GET /api/world?uri=` | the thing with its `stages`, what was `made` from it (`state`, `why`, `until`, `offer`), how many are `behind`, and `can_make` |
| `GET /api/world?made=` | the same from a result: `from` (who and which moment, or `null`), `state`, `why`, `offer`, `stages`. For a thing outside the world, what it was made from (`plain`: no traits, no moments, the whole origin counts) |
| `GET /api/world?of=` | what came out of any thing, one step down: `made` with their `state` and `offer`, and how many are `behind` |
| `GET /api/world/things?type=&q=&project=` | who there is to choose from, with their stages and values |
| `POST /api/world/made` `{result: {uri}, from: "…#at:wr_3", reads?, args?}` | records what an app made by itself |
| `POST /api/world/redo` `{id \| uri, at?}` or `{source}` | makes it again, whatever it was made from. The new one is an **offer** beside the old one; for another moment both stay |
| `POST /api/world/decide` `{id, keep}` | keeps the offer or the one there was; `/undo` brings it back |
| `POST /api/world/accept` `{id}` | it is right as it is |
| `POST /api/world/moment` `{id, at}` | which moment a result stands for |

`state`: `ok`; `old` (the traits it used are other now, or came later); `until` (right for its moment, and the story changes it at
`until`; another result of the same app for that moment settles it); `replaced`. `why` has `part`, `trait`, `before`, `now`, `since`
and a sentence in both languages. `hub_stale` agrees: a change in a part that was not used is not listed. A `uri` of
`/api/materials/convert` may carry `#at:`. Events: `world.changed`, `world.offer`, `world.decided`. Tools: `hub_world`,
`hub_world_redo`, `hub_world_decide`. The reckoning is `hoard_link/fam_world.py`, with no storage and no network.

## In a page

`gestures.js` has to be there (`install_spa` puts it); `world.js` is served beside it.

```html
<script type="module" src="/api/family/world.js"></script>
<hoard-made-from uri="hoard://silver/trainer/12"></hoard-made-from>
<hoard-made uri="hoard://ledger/report/3"></hoard-made>
<hoard-world uri="hoard://writer/character/7"></hoard-world>              <!-- heading: with its title; only-made: nothing while there is nothing made -->
```
```js
const who = await hoardWorld.pick({ type: 'character', reads: ['look', 'clothes', 'age'] });
// null, or {uri: 'hoard://writer/character/7#at:wr_3', name, at, card, prompt: 'Ojos: verdes. Cicatriz: en la ceja izquierda'}
// several kinds: the person says which. An object is any other card with traits; `reads` may be a list for each kind, and `kind` comes back
const what = await hoardWorld.pick({ type: 'character,place,item', reads: { character: ['look', 'clothes', 'age'], place: ['look', 'layout'], item: ['look'] } });
await hoardWorld.made('hoard://silver/trainer/12', who);      // when no conversion of the Hub made it
```

`<hoard-made-from>` says who a result is and of which moment, warns when it has been left behind, makes it again and lets the
person choose between the two. For a thing outside the world it says what it comes from, and does the same. `<hoard-made>` lists what
came out of a thing, and `<hoard-world>` everything made from a character. They draw nothing when there is nothing, and fire
`hoard-world-changed`. In a page with `<hoard-related>` the first two are already in the margin (`margin.md`).
