# The margin of a thing

One line in an app, for the thing on screen:

```html
<script type="module" src="/api/family/related.js"></script>
<hoard-related uri="hoard://cicero/deck/7" item-title="Consejo de enero" text-from="#slide-text"></hoard-related>
```

and in every app the same, in the same order, only when there is something to say:

1. where the person left it,
2. the changes proposed for it, to keep or discard,
3. what it comes from, and whether that has changed since; what came out of it, and what has been left behind,
4. what the memory knows about it (`<hoard-known>`),
5. what the other apps have about the same matter,
6. where it is embedded, and what it has embedded.

The Hub is asked once per thing (`GET /api/things/margin?uri=`, through the app's own `/api/family/hub/`) and the page loads
only the parts that have something. Without the Hub, or when `data-private` covers the element, there are none.

- A part the page already shows for the same `uri` is not repeated. `without="proposals embeds"` leaves out the ones named:
  `place`, `proposals`, `from`, `made`, `embeds`. `known="off"` leaves out what the memory knows.
- `refresh()` asks again. It also asks on its own when the window comes back.

## Adding a part

Nothing changes in the apps. An element of the family that takes a `uri` and draws nothing (`hidden` or `data-empty`) when it
has nothing, a file served at `/api/family/`, and a method in a facet of the Hub:

```python
from .margin import section

def margin(self, uri):
    return [section("trips", 45, "hoard-trip", "trips.js")] if self.has(uri) else []
```

Order: up to 50 above the list, the rest below. It answers from what it keeps, in a moment, and calls no app. `uris=[…]`,
what it names, is not said again by what the memory knows. Code: `hoard_link/hub/margin.py`, `hoard_link/related_element.py`.
