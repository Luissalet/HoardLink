# Travel mode

The Hub, the Desk and the apps you choose move to a Spark, the PC can be switched off, and everything is used from the phone at
one address. One button brings it all back with its changes. *Versión en español al final.*

`System › Travel` (`#hub/travel`), `GET /api/travel`, `hub_travel_status`, `hub_travel_plan`, `hub_travel_prepare`.

## What happens

1. **Choose.** The screen lists every app with its data, its memory on the Spark, what it will not do away from the PC, and the
   ones that stay with the reason. It adds up the time (from the speed measured to that Spark) and says whether it fits with the
   language model loaded. It also says whether the phone is on the private network and whether the PC can be switched on remotely.
2. **Get ready** (optional, any day before). Sends each app's program, installs its packages for the Spark's processor and starts it
   there once with empty data. No data moves and nothing closes.
3. **Take.** Each app closes, is copied and is checked at both ends, three at a time; then the Hub. It can be cancelled until the
   handover. An app that cannot be closed or copied stays on the PC, whole, and the rest goes on.
4. **Away.** On the PC's address a small page says where everything is, offers to switch the PC off (30 seconds, can be stopped),
   shows the phone's address as a code, and passes the calls of other programs on to the Hub that is in charge.
5. **Back.** The Spark stops, only what changed is brought and checked next to the PC's folder, then it takes its place. An app that
   also changed on the PC asks which copy counts; the other one is kept in `travel/kept`.

## Who holds the data

There is one record on each side: `<hub data>/travel/state.json` on the PC, `~/hoard-travel/state.json` on the Spark. They say, for
the Hub and for each app, `pc` or `node`, with the number of the handover (`epoch`). Each handover is decided by one write of the
side that holds the data:

| Moment of the cut | Who holds it | What happens next |
|---|---|---|
| Preparing or copying | PC | The Hub starts as always and says so. The copies on the Spark are discarded the next time |
| After the PC's handover, before the Spark starts | Spark | Whoever starts on the PC finishes the trip. A Spark that says it cannot start gives everything back by itself |
| The connection drops at that moment | Spark | Nobody guesses: the page asks, and **Try again** is safe |
| On the way back, before the signature | Spark | The PC puts its files back as they were and starts the return again |
| The PC never comes back during a return | Spark | After 10 minutes without news the Spark goes on working |
| After the Spark's signature | PC | The PC finishes; asking for the signature again answers the same |

A Hub that starts on the PC while the family is away does not open its copy of the data: it runs the page of step 4.

## The phone

`travel_front.py` is the door: it answers for the Hub and for each app on its own port of the Spark's private name
(`https://<spark>.<tailnet>.ts.net:8810`, `:5182`…, published with `tailscale serve`, never on the internet). It tells each app that
the request comes from its own page and turns every `http://127.0.0.1:<port>` that an app writes into the address that works from
outside. Streams, WebSockets and uploads pass as they come. A stopped app starts when it is opened. What is opened from the
phone, or from a browser on another computer, comes up there and not on the machine of the Hub: on a phone in the same page, and going back
returns to the Hub. Reading without coverage and sending later is [offline](commons/offline.md).

An app with a window of its own has no page for a phone. Writer runs on the Spark without a screen and the door shows its window
(`travel_screen.py`, `travel_screen.html`): laid out for the size of the phone, touched with the finger and written in with the
phone's keyboard, its suggestions included. Lists open as a list of the phone; a long touch offers to copy what is selected. Only
looking, touching and typing pass to its debugging port; the rest of that port stays inside the Spark. Files of the phone cannot be
opened from there.

While the Hub is away, `POST /api/apps/<id>/open` and `POST /api/open` answer `{"ok": true, "mode": "url", "url": …}`: nobody sits at
the machine, so the page that asked goes to the address itself.

## With the PC on

**Open to the phone**, on the same page, gives the Hub and every app of the PC an address on the private network without moving
anything (`travel_phone.py`: the same door, inside the PC's Hub; `POST /api/travel/phone {open}`, `hub_phone_access`). What is opened
from the phone opens on the phone, never on the PC's screen: the door marks what comes through it (`X-Hoard-Door`). It stays open or
closed as it was left when the Hub starts again. While it is open the PC does not go to sleep by itself,
and the door opens again without anybody there when it fails or something closes its addresses. A PC that restarts waits
for somebody to sign in; then the Hub comes back by itself when its watchdog or its login start is set, and `{login: true}` (**Make it come
back**) sets the watchdog. Writer is seen as on a trip; when it was
already open, the phone offers to close it, as the person would, and open it again.

## Paths

Some apps keep the full path of their files in their database. In the Spark's copy those values are written for the Spark, only when
the whole value is a path of the app itself (or JSON holding one). On the return a value nobody touched comes back letter by letter,
and what was written away is turned into a path of the PC. The PC's copy is only read on the way out.

## On the Spark

`~/hoard-travel`: `hub/` and `apps/<id>/` (program, packages, `data/`, `extra/<name>/`), `tools/` (uv, Python, Node.js), `front.json`
(`routes: [{app, name, port, listen, public, health, data}]`), `state.json`, `aside/` (copies that no longer count). Two user services:
`hoard-travel-front` and `hoard-travel-hub`. The second one only starts while the record says that this side is in charge, and it starts
again whatever ended it, «Stop Hub» included. `travel_node.py` documents its commands.

Another Spark with a copy of that folder can go on if this one goes off: `travel_node.py adopt <Spark that went off>` there, `yield` here when
it is back, and the PC brings the copy with the highest number. An executable `witness` in the folder is asked before the Hub starts. On a Spark
where the user has no services, `hands/systemctl` and `hands/tailscale`, when they are there, are used in place of the real ones. Prometheus's Hoard does all of this
(its `docs/RELAY.md`).

## For an app

Nothing is needed when the manifest has `launch_hint` and `x-family.isolated_instance`. What only the app knows goes in `x-family.travel`:

```json
"travel": {"ok": false, "why": {"es": "Necesita la impresora.", "en": "It needs the printer."}}
"travel": {"left": ["cache"], "loses": [{"es": "…", "en": "…"}], "folders": [{"name": "media", "path": "%USERPROFILE%/Downloads/X", "env": "X_MEDIA_DIR"}]}
"travel": {"ok": true, "suggested": true, "extras": ["processor"], "env": {"X_ENGINE": "cpu", "X_MODELS": "{data}/models"}, "after": [["venv/bin/python", "-m", "x.models"]]}
```

`left`: folders that do not travel. `loses`: what it will not do. `folders`: data kept outside its own folder, and the variable that tells
the app where it is. The built page of an app travels as it is on the PC, wherever it is: every folder that git ignores and has an
`index.html`. When the program that starts is a part of the repository with its own `package.json`, its packages go next to it.
What the PC encrypts with its own key (web sessions, keys of other services) stays on the PC and is not replaced on the way back.
A LevelDB store, where the page of a desktop app keeps its data, always travels whole, whatever the patterns say.
A link to another file of the same data goes as that file, one that leads outside stays, and the `blobs` of a cache of models (`models--…`) are
not sent twice. A folder with a `python.exe` or a `pyvenv.cfg`, and any `.whl`, stay: they only serve the machine that has them.
For an app that works in another way with no graphics card: `extras`, the optional packages of its `pyproject.toml` that it needs there;
`env`, its settings there (`{data}` is its folder of data); `after`, commands run once in its folder when it is installed, such as
fetching its models. `suggested` ticks it on the screen of the trip.

---

# Modo viaje

El Hub, la Mesa y las apps que elijas pasan a una Spark, el PC se puede apagar y todo se usa desde el móvil en una sola dirección. Un
botón lo trae todo de vuelta con sus cambios. Está en **Sistema › Viaje**.

1. **Elegir.** La pantalla enseña cada app con sus datos, su memoria en la Spark, lo que no hará lejos del PC y las que se quedan, con el
   motivo. Calcula el tiempo con la velocidad medida hasta esa Spark y dice si cabe con el modelo cargado, si el móvil está en
   tu red privada y si el PC se podrá encender a distancia.
2. **Preparar** (opcional, cualquier día antes). Envía el programa de cada app, instala sus paquetes para el procesador de la Spark y la
   arranca allí una vez con datos vacíos. No mueve datos ni cierra nada.
3. **Llevar.** Cada app se cierra, se copia y se comprueba en los dos lados; después, el Hub. Se puede cancelar hasta el relevo. La app que
   no se puede cerrar o copiar se queda en el PC, entera, y las demás siguen.
4. **Fuera.** En la dirección de siempre del PC, una página dice dónde está todo, ofrece apagarlo (30 segundos, se puede parar), enseña la
   dirección del móvil como código y pasa las llamadas de otros programas al Hub que manda.
5. **Volver.** La Spark se para; solo viaja lo que ha cambiado, se comprueba al lado de la carpeta del PC y ocupa su sitio. Si una app
   también ha cambiado en el PC, pregunta cuál de las dos vale; la otra se guarda en `travel/kept`.

Writer, que no tiene página para el móvil, se ve y se toca tal como es: colocado al tamaño del teléfono, con su teclado y sus
sugerencias. Lo que no hace desde ahí es abrir ni guardar ficheros del móvil.

Si el PC se queda encendido no hace falta mover nada: **Abrir al móvil**, en la misma pantalla, da al Hub y a todas las apps del PC
una dirección en tu red privada. Lo que abras desde el móvil se abre en el móvil, y mientras esté abierto el PC no se duerme solo.

Nunca mandan dos a la vez. Si se va la luz a mitad, cada app está entera en uno de los dos sitios y el traslado sigue solo al
encender; si el PC no vuelve, la Spark sigue trabajando a los 10 minutos. Un PC que se enciende sin haber vuelto no toca sus datos: enseña
dónde está todo y el botón para traerlo.

Para encender el PC a distancia hace falta cable de red, tener activado el encendido por red en la BIOS y desactivado el inicio rápido
de Windows. La pantalla dice qué falta; el Hub no cambia ningún ajuste.
