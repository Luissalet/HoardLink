# listen: the list to listen to, from any app

The voice app (Boltagon) keeps the list, prepares the sound and plays it. The Hub takes things to it from any page, opening it when it is closed.

| Route | What it does |
|---|---|
| `GET /api/listen` | The list in order, how much is left, when it will be ready. While the voice app is away, the last list seen, with `saved: true` |
| `GET /api/listen?minutes=45&rate=1.2` | What fits in that time, in the order of the list |
| `POST /api/listen` `{things: [{uri \| url \| text \| path, title?}], style?, when?, first?}` | Puts them on the list. `style: "talk"` asks for a conversation between two voices. What has neither words nor sound comes back in `failed` with its reason |

In every app: **Listen later** in Ctrl K, in the quick look and, through Ctrl K, with what is in the tray (`hoardGestures.listen(things, {style, first})`). Its alternative (Shift Enter) asks for the conversation.

Tool: `hub_listen`. Order, places and marks are tools of the voice app: `listening_queue`, `listening_arrange`, `listening_mark`.

## Castellano

La lista la lleva Boltagon: la ordena, prepara el sonido y lo reproduce. El Hub le lleva cosas desde cualquier pantalla y lo abre si está cerrado. **Escuchar luego** está en Ctrl K, en el vistazo y, por Ctrl K, con lo que haya en la bandeja.
