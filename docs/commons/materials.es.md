# Materiales: qué acepta y qué entrega cada app

Cada app dice en su manifiesto qué cosas tiene, qué materiales acepta y qué entrega. El Hub lee los manifiestos (también los de las apps paradas) y calcula el camino entre dos apps. Nadie escribe código para una pareja.

## Lo que hace cada app (resumen)

1. Pon el bloque `x-family.materials` en `faustus-plugin.json`.
2. Escribe tres funciones cortas (`things`, `preview`, `material`) e instálalas con una línea.
3. Pásale el comprobador: `python -m hoard_link.fam_materials check faustus-plugin.json` y, con la app en marcha, `python -m hoard_link.fam_materials probe http://127.0.0.1:PUERTO --token data/mcp-token`. (Dentro de tu app el paquete es el tuyo: `python -m cicero_hoard.hoard_link.fam_materials …`. En una app Node: `node server/hoard-commons/materials.js check faustus-plugin.json` y `… probe URL --token …`.)

La ayuda común se copia a cada app desde este repositorio:

```
python scripts/sync_vendored.py --apps <app> --files fam_materials.py
```

En una app Python deja `hoard_link/fam_materials.py`; en una Node, `server/hoard-commons/materials.js` y `family-materials.json`.

## 1. Tipos

El vocabulario es cerrado. Un material se escribe `tipo` o `tipo/formato` (`mesh`, `mesh/stl`).

| tipo | qué es | formatos habituales |
|---|---|---|
| `text` | texto | `plain`, `markdown`, `html`, `srt` |
| `quote` | pasaje con su cita | `json`: `{uri, title, text, locator?}` |
| `document` | documento | `pdf`, `docx`, `odt`, `epub`, `html`, `pptx` |
| `deck` | presentación | `pptx`, `pdf`, `html`, `json` |
| `table` | tabla, hoja, serie de datos | `csv`, `tsv`, `xlsx`, `json`, `parquet` |
| `image` | imagen | `png`, `jpeg`, `webp`, `svg`, `gif`, `avif` |
| `audio` | sonido o habla grabada | `wav`, `mp3`, `ogg`, `m4a`, `flac`, `opus` |
| `video` | vídeo o animación | `mp4`, `webm`, `mov`, `mkv`, `gif` |
| `voice` | una voz con la que hablar | `json`, `wav` |
| `mesh` | malla o pieza 3D | `stl`, `3mf`, `glb`, `gltf`, `obj`, `ply`, `step`, `blend`, `vox` |
| `print` | trabajo listo para la impresora | `gcode`, `3mf` |
| `page` | página web o artículo leído | `html`, `markdown` |
| `link` | dirección web | `url` |
| `code` | código o proyecto | `text`, `zip`, `json` |
| `design` | pantalla, lienzo o interfaz | `html`, `json`, `svg`, `png` |
| `style` | paleta, tipografía, estilo | `json`, `css` |
| `character` | personaje | `json` |
| `place` | lugar, mapa, ruta | `geojson`, `json`, `gpx`, `relief` |
| `task` | tarea o compromiso | `json` |
| `deadline` | plazo, cita, fecha | `json`, `ics` |
| `contact` | persona u organización | `json`, `vcf` |
| `expense` | gasto, factura, ingreso | `json`, `csv` |
| `product` | producto, pedido, envío | `json` |
| `item` | objeto físico, pieza, existencias | `json` |
| `recipe` | receta o menú | `json`, `markdown` |
| `game` | juego, partida, combate | `json` |
| `card` | tarjeta de estudio | `json`, `csv` |
| `miniapp` | aplicación pequeña de una página | `html` |
| `model` | modelo de IA, entrenamiento, evaluación | `json`, `safetensors`, `gguf` |
| `data` | datos sueltos que no son nada de lo anterior | `json`, `zip` |

Parentescos que el Hub ya conoce y no hay que declarar: una `quote`, un `code` o una `page/markdown` valen donde piden `text`; un `deck/pdf` vale como `document/pdf` y un `deck/pptx` como `document/pptx`; un `print/3mf` vale como `mesh/3mf`; una `voice/wav` vale como `audio/wav`; `text/markdown` vale donde piden `text/plain`.

`data` y los tipos de `task` a `card` se entregan y se reciben, pero el Hub no los usa como escala intermedia.

## 2. El manifiesto

```json
"x-family": {
  "materials": {
    "v": 1,
    "things": [
      {"kind": "deck", "type": "deck", "label": {"es": "Presentación", "en": "Presentation"},
       "formats": ["deck/pptx", "document/pdf", "text/markdown", "image/png"]}
    ],
    "accepts": [
      {"type": ["text/markdown", "text/plain"], "tool": "deck_from_markdown",
       "args": {"markdown": "$text", "title": "$title?"},
       "gives": {"kind": "deck", "id": "deck.id"},
       "does": {"es": "Crea una presentación con el texto", "en": "Creates a presentation from the text"},
       "time": "seconds"},
      {"type": ["image/png", "image/jpeg", "image/webp"], "into": "deck", "tool": "asset_import",
       "args": {"deck_id": "$into", "path": "$path"},
       "does": {"es": "Añade la imagen a la presentación", "en": "Adds the image to the presentation"},
       "time": "seconds"}
    ],
    "delivers": [
      {"kind": "deck", "tool": "deck_export_handout", "args": {"deck_id": "$id", "slides_per_page": 2},
       "gives": {"type": "document/pdf", "path": "path"},
       "does": {"es": "Prepara un PDF para imprimir con dos diapositivas por hoja", "en": "Prepares a two-per-page PDF to print"},
       "time": "seconds"}
    ]
  }
}
```

### `things`: lo que la persona reconoce como suyo

Una presentación, un capítulo, una factura, un modelo 3D, una reunión. No son cosas: ajustes, trabajos en cola, sesiones, fragmentos, cachés. Una app suele tener entre 1 y 6 clases.

| campo | |
|---|---|
| `kind` | la clase, igual que en sus direcciones `hoard://<app>/<kind>/<id>` y en `x-family.open` |
| `type` | qué material es (tabla de arriba) |
| `label` | `{es, en}`, en singular |
| `gathered` | opcional, `true`: las recoge un robot para leer. Van detrás de todo lo de la persona |
| `formats` | lo que `GET /api/family/material` sabe exportar de esa cosa, el mejor primero. Solo formatos que salen en segundos y sin modelo. Si una cosa concreta no sale en todos, pon `formats=[…]` en su fila |

### `accepts`: lo que la app recibe

| campo | |
|---|---|
| `type` | un material o una lista: `mesh` admite cualquier malla, `mesh/stl` solo STL |
| `kinds` | en vez de `type`, o además: cosas concretas de otra app, `["vulcan/model"]`. Solo si de verdad no vale otra |
| `tool` | la herramienta de la app |
| `args` | los argumentos, con marcas `$…` donde va el material (abajo) |
| `gives` | qué sale y en qué parte de la respuesta (abajo) |
| `into` | la clase de cosa propia que lo recibe, cuando se añade a algo que ya existe. `$into` es su id. Sin `gives`, el resultado es esa misma cosa |
| `does` | `{es, en}`: una frase con verbo que dice lo que pasa. Sin nombre de la app |
| `time` | `seconds`, `minutes` u `hours` |
| `needs` | opcional: `["model"]` si usa el modelo de lenguaje, `["gpu"]`, `["internet"]` |
| `quality` | opcional: `exact` (no se pierde nada; por defecto), `good` (se pierde algo de formato), `guess` (lo interpreta un modelo) |
| `uses` | opcional: ids de otras apps que esa herramienta necesita por su cuenta (`["prospero"]`). Sin ellas instaladas, el Hub no ofrece la ruta |
| `asks` | opcional: datos que solo sabe la persona: `[{"arg": "voice", "label": {"es": "Voz", "en": "Voice"}, "required": false}]`. Con `required: true` la ruta se ofrece, pero pide el dato antes de empezar |
| `wait` | si la herramienta contesta con un trabajo en cola (abajo) |
| `outside` | `true` si publica, envía o paga algo fuera de este ordenador. El Hub nunca lo mete en una ruta por su cuenta |
| `id` | opcional: nombre fijo de la entrada; por defecto, el de la herramienta |

**Marcas de `args`.** Una marca ocupa el valor entero (`"$path"`) o va dentro de un texto (`"Resumen de ${title}"`). Con `?` al final, el argumento se quita si no se sabe (`"$title?"`). Valen dentro de objetos y listas.

| marca | |
|---|---|
| `$path` | ruta local absoluta del fichero |
| `$text` | el contenido, si es texto |
| `$url` | la dirección web |
| `$json` | el contenido ya leído, si es JSON |
| `$uri` | la dirección `hoard://` de la cosa de la que sale. Si `args` solo lleva `$uri` u `$origin`, tu app lee la cosa por sí misma y la ruta solo sirve partiendo de una cosa |
| `$origin` | `{uri, revision, locator?}` de esa cosa |
| `$id`, `$revision`, `$title`, `$name` | id, revisión, título y nombre de fichero |
| `$type`, `$format` | `document/pdf` y `pdf` |
| `$into` | id de la cosa que recibe |
| `$project` | proyecto compartido, si lo hay |
| `$lang` | `es` o `en` |
| `$folder` | carpeta propia de esa conversión, para que la herramienta deje ahí lo que haga. Pásala si por defecto escribe junto al original |

A la herramienta le llega lo que sabe leer: una cita o un programa donde se pide texto van como fichero de texto (`.md`, `.txt`), no como JSON ni con una extensión que rechace. Un registro suelto (`contact/json`, `product/json`…) pone el título que él mismo trae en `title` o `name`, y una cita suelta, el `$origin` de su `uri`. Si la herramienta contesta que no ha hecho nada, se enseña lo que diga en `message`, `error`, `note` o `hint`: escríbelo para una persona.

**`gives`.** Un objeto (o una lista si salen varias cosas; la primera es la principal):

- Una cosa de la app: `{"kind": "deck", "id": "deck.id"}` o `{"kind": "deck", "uri": "uri"}`. Si lo que hace esa herramienta no sale en todos los formatos de su clase, dilo: `"formats": ["text/markdown"]` (un papel guardado desde un texto no tiene PDF).
- Un material: `{"type": "audio/wav", "path": "file.path"}`; en vez de `path` puede ser `text`, `url` o `json`.

El valor es el camino dentro de la respuesta de la herramienta (`a.b.0.c`; una lista de caminos es «el primero que exista»). Se pueden añadir `title` y `revision` igual.

**`wait`.** `{"job": "job.id", "tool": "job_get", "args": {"job_id": "$job"}, "state": "status", "done": ["done"], "failed": ["failed", "cancelled"], "every_s": 3}`. El Hub pregunta hasta que acaba, y `gives` se lee en la última respuesta de `tool`; si no nombra la cosa, vale la que nombró la primera (una producción, que existe antes de que acabe su render).

### `delivers`: lo que la app saca de sus cosas con una herramienta

Igual que `accepts`, pero empieza en una cosa propia: `kind` (una clase o una lista) en lugar de `type`. Úsalo para lo que tarda, usa un modelo o necesita su herramienta (leer un capítulo en voz alta, laminar un modelo). Lo que es solo exportar va en `formats`.

Una app que transforma un material suelto en otro (texto a voz, imagen a malla) lo declara en `accepts` con `gives: {"type": …}`.

### Cómo elige el Hub

Cada paso cuesta uno; suben el coste `time`, `needs`, `quality`, lo que ha fallado antes y tener que arrancar la app. Por eso importa que sean ciertos. Además:

- Cuenta lo que la cosa **es**, no cada formato en que se puede guardar. La portada de una presentación es una imagen suya: solo se usa si se pide una imagen, y nunca a mitad de camino.
- Sacar palabras de un sonido, un vídeo, una imagen o una malla (o al revés) en `seconds` y sin `needs` se toma por archivar, no por leer, y queda detrás de lo que de verdad lo transcribe o lo lee.
- Leer de un texto cualquiera algo que solo está en algunos (una receta, un gasto, un plazo, un contacto) se ofrece detrás de lo que vale para todos. Se deduce de `type` y `gives`: no hay que declararlo.
- Un gasto, una tarea o un contacto van antes a la app que los guarda que a un fichero.
- Si lo hecho no sale en el formato pedido, sigue solo por la ruta siguiente (salvo que se eligiera una con `route`), lo dice en `left` y la próxima vez empieza por la que funciona.
- No se repite un tipo, no hay dos `guess` seguidos y una app no se entrega a sí misma.
- Sin destino, no salen las vueltas a la app de la que se parte ni la segunda manera de hacer la misma cosa por su dirección; con `to`, sí.

### Lo que no se declara

- Buscar, listar, ajustes, borrar, y nada que cambie algo que no sea el resultado.
- Dos herramientas que hacen lo mismo: solo la mejor.
- Herramientas que no has probado con un material de verdad.

`x-family.handoffs` se sigue leyendo: el Hub lo convierte solo en `accepts` con `kinds`. Si declaras la misma herramienta en `accepts`, manda `accepts`.

## 3. Las tres rutas de la app

Van detrás de la misma protección que el resto de su API; el Hub entra con el token de la app.

### `GET /api/family/things?since=&q=&limit=&type=&kind=&uri=`

Las cosas más recientes primero. `since` es una fecha ISO, `limit` de 1 a 500 (100 por defecto) y `uri` pide solo esa.

```json
{"ok": true, "v": 1, "app": "cicero", "things": [
  {"uri": "hoard://cicero/deck/7", "kind": "deck", "type": "deck", "title": "Consejo de enero",
   "updated": "2026-12-21T20:01:00Z", "created": "2026-12-18T09:12:00Z",
   "revision": "r-1f0c…", "summary": "14 diapositivas, 3 aprobadas",
   "project": {"uri": "hoard://atlas/project/3", "title": "Consejo"}, "formats": ["deck/pptx", "document/pdf"]}
], "more": false}
```

- `revision` cambia si, y solo si, cambia el contenido. Con ella el Hub sabe qué se ha quedado viejo. Si no das una, la ayuda la saca de la fecha.
- `touched` (opcional): cuándo hizo alguien algo con ella por última vez. Mándalo si tu app reescribe sus cosas por su cuenta (las relee, las migra) y les pone esa fecha; sin él, el Hub lo deduce.
- `summary`: un dato útil, hasta 160 caracteres. No «Presentación creada con Cicero».
- `type` y `formats` en la fila mandan sobre los del manifiesto: valen para una cosa que no es como las demás de su clase, también en `?type=` y en `material`.
- `project` es `null` si no tiene.
- Si tus direcciones llevan barras en el id (`hoard://app/clase/a/b`), pasa `uri=` en la fila: la ayuda y el Hub reconocen las dos formas (`a/b` y `a%2Fb`) como la misma cosa.
- Tiene que contestar en menos de 200 ms: una consulta a la base de datos, sin abrir ficheros.

### `GET /api/family/things/preview?uri=`

Una vista del contenido de verdad, no un icono. `blocks` es una lista ordenada; el primero es el que se pinta en pequeño.

```json
{"ok": true, "v": 1, "uri": "hoard://cicero/deck/7", "title": "Consejo de enero", "type": "deck", "revision": "r-1f0c…",
 "blocks": [
   {"as": "gallery", "images": [{"src": "/api/family/things/asset?uri=…&n=0.0", "alt": "Portada", "width": 960, "height": 540}], "total": 14},
   {"as": "text", "text": "…", "format": "markdown", "truncated": true}
 ]}
```

| `as` | campos |
|---|---|
| `image` | `src`, `alt`, `width?`, `height?` |
| `gallery` | `images: [{src, alt, width?, height?}]` (hasta 24), `total` |
| `text` | `text` (hasta 6.000 caracteres), `format`: `plain` o `markdown`, `truncated` |
| `code` | `text`, `language`, `truncated` |
| `table` | `columns: ["…"]`, `rows: [[…]]` (hasta 50), `total` |
| `audio` | `src`, `seconds`, `peaks`: hasta 400 números de 0 a 1; opcionales `chapters: [{at, title}]` y `lines: [{at, to, who, text}]` (segundos): marcas sobre la onda y lo que se dice, para seguir la frase que suena y saltar a ella |
| `video` | `src`, `poster?`, `seconds?`; opcionales `chapters` y `lines`, como en `audio` |
| `mesh` | `src` (`glb` o `stl`, mejor de menos de 8 MB), `format`, `size_mm?: [x, y, z]`, `image?` (una foto para lo pequeño) |
| `document` | `src` (PDF), `pages`, `image?` (la primera página) |
| `colors` | `items: [{"name", "value": "#rrggbb"}]` |
| `facts` | `items: [{"label": {es, en}, "value": "…"}]` (hasta 12): importe, fecha, estado… |
| `link` | `url`, `title`, `site?`, `image?` |
| `place` | `lat`, `lon`, `label?`, `image?` |

En Python y en Node no se escriben los `src`: se le da la ruta del fichero a la ayuda y ella lo sirve (con saltos dentro del audio y el vídeo).

### `GET /api/family/material?uri=&type=`

La cosa, exportada. `type` puede llevar varios en orden de preferencia (`mesh/3mf,mesh/stl`); sin él, el primero de `formats`.

```json
{"ok": true, "v": 1, "uri": "hoard://cicero/deck/7", "revision": "r-1f0c…", "type": "document/pdf",
 "title": "Consejo de enero", "name": "Consejo de enero.pdf", "bytes": 482113,
 "path": "E:\\…\\exports\\Consejo de enero.pdf", "src": "/api/family/material?uri=…&type=document%2Fpdf&raw=1"}
```

Los textos van en `text`, las direcciones en `url` y lo estructurado en `json`, en lugar de `path`. Con `raw=1` contesta los bytes. Si no sabe exportar ese formato: 406 y `{"ok": false, "reason": "no_format", "formats": […]}`. Si la cosa no existe: 404 y `reason: "not_found"`.

## 4. La ayuda común

Python (FastAPI):

```python
# cicero_hoard/family_materials.py
from .hoard_link import fam_materials as fm

def things(q):                       # q.text, q.since (datetime o None), q.limit, q.kinds, q.id
    return [fm.thing("deck", r["id"], r["title"], updated=r["updated_at"], revision=r["rev"],
                     summary=f"{r['slides']} diapositivas") for r in recent_decks(q.text, q.since, q.limit)]

def preview(ref):                    # ref.kind, ref.id, ref.locator, ref.uri; None si no existe
    deck = get_deck(ref.id)
    return deck and [fm.gallery([fm.image(p, alt=t) for p, t in thumbs(deck)], total=len(deck.slides)), fm.text(as_markdown(deck))]

def material(ref, type):             # type: uno de tus `formats`; None si no existe
    if type == "text/markdown":
        return fm.content(as_markdown(get_deck(ref.id)))
    return fm.file(export(ref.id, type))        # también fm.url(…) y fm.data(objeto)

def install(app):
    fm.install_fastapi(app, "cicero", things=things, preview=preview, material=material)
```

y en `main.py`, junto a las demás rutas de la familia: `family_materials.install(app)`.

Node (Express), antes de `installSpa`:

```js
import { installMaterials, thing, image, gallery, text, table, file, content } from "./hoard-commons/materials.js";
installMaterials(app, {
  app: "links",
  things: (q) => recentLinks(q).map((r) => thing("link", r.id, r.title, { updated: r.updated_at, summary: r.site })),
  preview: (ref) => [image(coverPath(ref.id)), text(articleMarkdown(ref.id))],
  material: (ref, type) => type === "link/url" ? { url: urlOf(ref.id) } : content(articleMarkdown(ref.id)),
});
```

- El tipo y los formatos de cada `kind` se leen del manifiesto: no se repiten.
- Las funciones pueden ser síncronas o asíncronas. La ayuda filtra, ordena, recorta y pone las cabeceras. Con `q.text` busca sus palabras en el título y el resumen; si tu función encuentra algo por otro campo, marca la fila con `matched=True`.
- Si llega `q.id`, devuelve solo esa cosa, aunque sea antigua.
- `fm.audio(ruta)` calcula las ondas y la duración (WAV sin nada más; el resto con ffmpeg si está) y `fm.mesh(ruta)` las medidas de un STL (y, en Python con numpy, sirve una copia ligera si pesa mucho). `fm.table_file(ruta)` lee un CSV.
- Un fallo tuyo en una función contesta `{"ok": false, "reason": "error"}` con 500; el Hub usa lo último que guardó.

## 5. El Hub

Todo admite la página del Hub o el token de cualquier app de la familia. Las fechas son ISO en UTC.

### Cosas

`GET /api/things?type=&app=&q=&since=&project=&limit=60&offset=0` — contesta de lo que guarda el Hub (menos de 300 ms, también con las apps paradas) y refresca por detrás. `limit` llega a 5000. `version` solo cambia si cambia algo de lo que se ve; va también como `ETag` (con `If-None-Match`, 304).

```json
{"ok": true, "version": "7efd0c32fb230489", "total": 1, "took_ms": 15.4, "things": [
  {"uri": "hoard://links/link/0b57dd87-a224-4d6c-aca1-b98502821fa5", "app": "links", "app_name": "Links Hoard",
   "kind": "link", "type": "page", "type_label": {"es": "Página guardada", "en": "Saved page"},
   "title": "El tueste del café", "summary": "127.0.0.1 · 80 palabras",
   "updated": "2026-12-21T22:26:32Z", "created": "2026-12-21T22:26:09Z", "revision": "434900170af4a367",
   "project": null, "formats": ["text/markdown", "link/url"], "running": true, "can_start": true,
   "seen": "2026-12-21T22:37:21Z", "aspect": null, "stale": 1,
   "made_from": {"uri": null, "path": null, "title": "http://127.0.0.1:20010/cafe.html", "outdated": false}}
 ],
 "apps": [{"app": "links", "name": "Links Hoard", "running": true, "can_start": true, "seen": "2026-12-21T22:37:21Z", "things": 1}],
 "types": [{"type": "page", "label": {"es": "Página web", "en": "Web page"}, "things": 1}]}
```

`apart` aparece cuando una cosa no es trabajo de la persona: `found` (la recogió un robot: su clase dice `gathered` o su título es una dirección) o `log` (la escribe una máquina, siempre con los mismos pocos títulos). `stale` es cuántos resultados hechos con esa cosa se han quedado viejos; `made_from` es `{uri, title, outdated}` de lo que salió ella; `aspect`, ancho entre alto de su imagen, o `null` si nadie la ha mirado aún.

- `GET /api/things/thumb?uri=` la primera imagen de su vista previa, para una tarjeta (404 si no tiene).
- `GET /api/things/one?uri=` una cosa, con `made_from`, `made` (lo que ha salido de ella) y si está al día.
- `GET /api/things/preview?uri=` lo mismo que contesta la app, con los `src` ya listos para la página del Hub. Con la app parada, la última vista guardada (`"saved": true`).
- `GET /api/things/material?uri=&type=` igual que la ruta de la app; `raw=1`, los bytes.
- `POST /api/things/refresh {app?}` vuelve a preguntar ahora.
- Dentro del Hub: `hub.facet("materials").on_change(fn)` llama a `fn([{uri, app, kind, type, title, summary, project, updated, revision, gone}])` con lo nuevo, lo cambiado y lo que ya no está; `all_rows()` da todo lo guardado.

### Rutas

`GET /api/materials/routes?uri=hoard://links/link/12` — todo lo que se puede hacer con esa cosa, lo mejor primero. `to=deck` (o `to=document/pdf`, `to=cicero`) deja solo ese destino y da varias alternativas. En lugar de `uri`, `from=audio/wav` calcula desde un material suelto. `into=hoard://cicero/deck/7` ofrece lo que se puede añadir a esa cosa.

`asks` lleva también lo que pide una herramienta de `x-family.handoffs` y la cosa no dice de sí misma. `adds` son las cosas de otras apps a las que se puede añadir esta: `[{app, app_name, kind, label, tool, does, time, needs}]`; se elige una y se convierte con `into`. Si se pide una app que solo añade a lo que ya tiene, `convert` contesta 400 con `reason: "needs_into"` y esa misma lista.

```json
{"ok": true,
 "from": {"uri": "hoard://links/link/0b57dd87-…", "type": "page", "title": "El tueste del café", "formats": ["text/markdown", "link/url"]},
 "routes": [
  {"id": "links/link>text/markdown>cicero:deck_from_markdown", "to": "deck", "to_type": "deck",
   "to_label": {"es": "Presentación", "en": "Presentation"}, "app": "cicero", "app_name": "Cicero's Hoard",
   "does": {"es": "Crea una presentación editable con el texto", "en": "Creates an editable presentation from the text"},
   "steps": [{"app": "cicero", "app_name": "Cicero's Hoard", "tool": "deck_from_markdown", "takes": "text/markdown",
              "gives": "cicero/deck", "gives_label": {"es": "Presentación", "en": "Presentation"},
              "does": {"es": "…", "en": "…"}, "time": "seconds", "needs": [], "quality": "exact"}],
   "time": "seconds", "needs": [], "ready": true, "starts": [], "asks": [], "handoff": false, "score": 0.96}
 ], "unavailable": [],
 "adds": [{"app": "people", "app_name": "People's Hoard", "kind": "person", "label": {"es": "Persona", "en": "Person"},
           "tool": "person_things", "does": {"es": "…", "en": "…"}, "time": "seconds", "needs": []}]}
```

`GET /api/materials/places?uri=|from=&q=&limit=` da las cosas en las que cabe ese material («Añadir a»): cada una con su `uri`, su `title` y la `route` que lo mete dentro.

### Convertir

- `POST /api/materials/convert {"uri", "to"}` coge la mejor ruta; con `"route": "<id>"`, esa. Opcionales: `into`, `title`, `args` (respuestas a `asks`), `project`, `lang`. También admite un material suelto en vez de `uri`: `{"path": "…"}`, `{"text": "…"}`, `{"url": "…"}` o `{"json": …, "type": "expense/json"}`; con `origin: {uri, title?}` se dice de qué cosa salió. Contesta enseguida.
- `GET /api/materials/convert?id=` el estado; sin `id`, las últimas.
- `POST /api/materials/convert/resume {"id"}` sigue donde se quedó. Es un encargo normal: también sale en «Encargos entre apps».

```json
{"ok": true, "id": "mat-20261221-qhtzvbne", "state": "done", "title": "El tueste del café → Presentación",
 "to": "deck", "route": "links/link>text/markdown>cicero:deck_from_markdown",
 "from": {"uri": "hoard://links/link/0b57dd87-…", "type": "page", "title": "El tueste del café", "revision": "434900170af4a367"},
 "done": 1, "total": 1, "time": "seconds",
 "steps": [{"id": "s1", "app": "cicero", "app_name": "Cicero's Hoard", "tool": "deck_from_markdown", "state": "done",
            "does": {"es": "…", "en": "…"}, "started": "2026-12-21T22:38:21Z", "finished": "2026-12-21T22:38:21Z"}],
 "result": {"uri": "hoard://cicero/deck/01MADC2Z53ADQMA3CRPKXWE5HC", "type": "deck", "title": "El tueste del café",
            "revision": "eee57f9ac85f392d", "app": "cicero", "kind": "deck",
            "open": "http://127.0.0.1:20001/#/deck/01MADC2Z53ADQMA3CRPKXWE5HC?family=1"},
 "created": "2026-12-21T22:38:21Z", "updated": "2026-12-21T22:38:21Z"}
```

`state`: `waiting` (aún no ha seguido), `running`, `done`, `failed` (con `error`), `needs_confirm` (se perdió la respuesta: `resume` con `"confirm": true` la pide otra vez) y `needs_input` (falta un dato: `asks`; `resume` con `args`). Al acabar, `result` lleva `uri` (si es una cosa), `type`, `title`, `path`, `text` o `url`, y `open` (la dirección para abrirlo). `left`: `[{uri, title, app}]`, lo que dejó hecho una ruta que no llegó al final.

### De dónde salió cada cosa

- `GET /api/materials/stale` lo que se hizo a partir de una revisión que ya ha cambiado. `edited: true` si la persona ha tocado el resultado después.
- `POST /api/materials/redo {"uri"}` lo rehace por el mismo camino desde la revisión de ahora. La nueva queda al lado de la anterior hasta que se elige una (`POST /api/world/decide {"id", "keep"}`; sale en `GET /api/waiting`); la que se deja sigue en su app. Si ya había una nueva por decidir, contesta `state: "waiting_decision"` con ella.
- `GET /api/materials/lineage?uri=` el árbol hacia arriba y hacia abajo.

### De qué web salió

Una fila de `things` puede llevar `web`: una dirección, o una lista de `{url, how}` con `how` = `saved` (guardada), `highlight` (subrayada), `cites` (la cita), `watched` (se vigila), `made` (hecho con ella) o `about` (es de esa persona o cosa; una dirección sin ruta vale por todo el sitio). El Hub contesta con ello `POST /api/browser/known {url}`, sin arrancar ninguna app; lo de las herramientas que reciben la página lo apunta él.

Un material suelto puede ir con `source: {url, title, author, site, published, license}`. Las herramientas que lo quieran lo piden en `args` con `$source` (todo), `$source_url`, `$author` y `$license`; como opcionales, con `?`.
- `GET /api/materials` el registro entero: tipos, qué acepta y entrega cada app y los errores de los manifiestos.

Ejemplo de `stale`; `lineage` da las mismas filas, con `from` y `made` anidados:

```json
{"ok": true, "total": 1, "items": [
  {"id": 5, "result": {"uri": null, "path": "…/el-tueste-del-cafe.pdf", "type": "document/pdf", "app": "cicero",
                       "app_name": "Cicero's Hoard", "title": "El tueste del café", "gone": false},
   "source": {"uri": "hoard://links/link/0b57dd87-…", "path": null, "title": "El tueste del café"},
   "made_with": "6f192ef8aac2377e", "now": "434900170af4a367", "outdated": true, "edited": false,
   "route": "links/link>text/markdown>cicero:deck_from_markdown>document/pdf", "into": null, "can_redo": true,
   "made_at": "2026-12-21T22:26:32Z"}]}
```

Eventos: `materials.converted`, `materials.failed`, `materials.stale`.

Herramientas MCP: `hub_things`, `hub_thing_preview`, `hub_routes`, `hub_convert`, `hub_convert_status`, `hub_convert_resume`, `hub_stale`, `hub_redo`, `hub_lineage`, `hub_materials`.
