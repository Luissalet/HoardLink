# Hoard Hub

Hoard Hub es el centro de la familia de aplicaciones locales Hoard: reúne tus cosas de todas las apps, las busca, las convierte, las abre y enseña lo que espera tu decisión. Incluye Hoard Link (`hoard_link`), la biblioteca que las apps llevan dentro para hablar entre ellas y usar modelos de IA locales.

[English](README.md)

![Hoard Hub](docs/hub.png)

## Qué es

**Hoard Hub** escucha en la interfaz local y tiene una ventana de escritorio y una interfaz web. Descubre las apps por su `faustus-plugin.json`, las abre y controla, reparte el uso de las GPU y ofrece búsqueda, agenda, avisos, correo, reglas, copias y el Ágora.

**Hoard Link** usa la biblioteca estándar de Python y `httpx`. Resuelve qué servidor y modelo usar para una capacidad (`llm`, `vision`, `embeddings`, `tts`, `stt`, `image`, `video`, `music`), explica la elección y da prioridad a los modelos que ya están cargados.

## Qué hace Hoard Hub

**Inicio y lo que espera**
- Inicio enseña los encargos en marcha, lo que necesita atención, dónde lo dejaste y las apps, a un toque.
- **Tus decisiones pendientes** reúne los cambios propuestos en todas las apps: en qué cosa y de qué app, qué había y qué habría, y por qué. Se conservan o se descartan uno a uno o todos, se puede retocar uno antes de conservarlo, deshacer lo decidido y abrir la cosa en su app. Lo que se crearía se ve entero antes ([propuestas](docs/commons/proposals.md)). Debajo, las preguntas, avisos y piezas que esperan respuesta ([lo que espera](docs/commons/waiting.md)).
- Bandeja, Mesa: las cosas de todas las apps por proyecto, por día o por asunto; en qué se puede convertir cada una, ahora o esta noche; lo que se ha quedado viejo; y cómo estaban cualquier día anterior, para recuperar una sin tocar lo que hay ([la Mesa](docs/facets/desk.md)).
- Desde que te fuiste, al final de Bandeja, Resumen: qué ha llegado, qué se hizo solo y qué vence, por asuntos, y se resuelve línea a línea ([volver](docs/commons/coming-back.md)).
- Bandeja, Cambios: lo que los agentes han hecho en tus cosas, por cosa, por trabajo o por agente, con el antes y el después. Se deshace un sitio, un cambio o todo desde una hora, con vista previa, se puede rehacer, y cada cambio se ve en una ventana que lo compara ([deshacer](docs/commons/undo.md)).
- Lo que conservas y descartas enseña a los agentes: preferencias concretas, con sus casos, que puedes corregir, pausar o borrar ([gusto](docs/commons/taste.md)).
- Solo interrumpe lo que caduca; lo demás va a dos resúmenes al día, en Bandeja, Resumen, con reglas que se editan ([resúmenes](docs/facets/summaries.md)).

**Encontrar, convertir y encargar**
- Encontrar cualquier cosa con unas palabras, como salgan: fechas, personas, tipos y erratas incluidas. Un índice de palabras y de sentido; el sentido pide instalar un modelo pequeño que corre en el procesador ([encontrar](docs/facets/find.md)). La página Buscar enseña las cosas de tus apps, también de las paradas, y debajo filtros, facetas y la memoria central ([buscar](docs/facets/search.md)).
- Cada app declara qué materiales acepta y entrega, y el Hub calcula cómo ir de una cosa a otra en uno a tres pasos, arranca lo que haga falta, sigue tras un corte y recuerda el origen ([materiales](docs/commons/materials.es.md)).
- Órdenes, Encargos a las apps: una frase se convierte en un plan de piezas que se hace solo; «así no: más vieja», u otra vista o altura, rehace solo lo que toca ([órdenes](docs/commons/orders.md)).
- Automatización, Qué se puede hacer: escribe «quiero imprimir el mapa de mi novela» y sale cómo, con tu mapa ya puesto ([docs/commons/can.md](docs/commons/can.md)).
- Una puerta para lo que llega: suelta, pega, comparte desde el móvil o di algo, y el Hub propone dónde va, con sus datos. Un toque lo lleva y otro lo trae. Está en Bandeja, Capturar, en `/capture` en el móvil, y desde cualquier página con Ctrl+Alt+G, con Ctrl K o soltando algo encima ([capturar](docs/commons/capture.md)).
- Comparar dos cosas o dos versiones de una: textos, documentos, tablas, imágenes, presentaciones, audio, vídeo y piezas 3D ([comparar](docs/commons/compare.md)).
- Un mundo: un personaje, un lugar o un objeto de Writer es el mismo en todas las apps, con sus rasgos en cada capítulo, y el Hub dice qué retrato o voz se ha quedado viejo ([mundo](docs/commons/world.md)).
- Incrustar una tabla, una pieza o un pasaje de una app en un documento de otra, sin copiarlo ([incrustar](docs/commons/embeds.md)).

**Automatizar**
- Atajos: cuando pasa algo, a una hora o con un botón, haz esto con estas cosas. Se escriben en una frase o se montan tocando, y se prueban con el pasado ([atajos](docs/commons/shortcuts.md)). Reglas y trabajos programados están en la misma lista.
- El turno de noche de Faustus deja sus preguntas y sus piezas entre tus decisiones pendientes; ahí se ve también lo que queda para esta noche, se quita algo, se empieza ya o se le deja descansar ([noche](docs/facets/night.md)).
- Encargos entre apps que siguen tras una caída sin escribir dos veces ([encargos](docs/facets/flows.md)), y llamadas que se paran solas cuando no pueden funcionar ([paradas](docs/commons/stalled.md)).
- Modos (Todo, Escribir, Taller, Trabajo y los tuyos): qué apps y modelos están preparados y quién puede interrumpir; también desde Ctrl K ([modos](docs/facets/modes.md)).
- Textos y voces: señala lo que hace que un texto parezca de una máquina, lo reescribe con el modelo de la familia y guarda la voz de quien escribe ([prosa](docs/facets/prose.md)).

**Ver y contar**
- Sistema, Qué está pasando: qué app trabaja ahora, quién tiene el modelo, cómo están las máquinas, quién pide qué a quién y qué pasaba a cualquier hora ([mapa vivo](docs/facets/live-map.md)).
- Pantallas: qué se ve en cada monitor en cada modo ([pantallas](docs/facets/screens.md)).
- Bandeja, Agenda: las fechas de todas las apps en lista, por horas, semana, mes o como lo que queda por hacer. Una cita se arrastra a otra hora o día, se apunta con una frase, busca ratos libres y trae calendarios; mover un plazo lo cambia en su app; el móvil se suscribe a ella con un código ([agenda](docs/facets/agenda.md)).
- El anuario: un año, un mes o un proyecto contado con tus cosas, en pantalla y en PDF, desde la agenda ([anuario](docs/YEARBOOK.md)).
- Miniapps que Faustus hace con una frase, en su ventana ([miniapps](docs/facets/miniapps.md)), y una lista común para escuchar ([escuchar](docs/facets/listen.md)).

**En todas las apps**
- Espacio da un vistazo a lo seleccionado, Ctrl K hace algo con ello y la bandeja del borde lleva cosas de una app a otra ([gestos](docs/commons/gestures.md)). Con Ctrl K pulsado se habla ([hablar](docs/commons/talk.md)).
- F8 señala algo que está mal y guarda lo que hace falta para repetirlo y arreglarlo ([averías](docs/commons/faults.md)).
- «Volver a…» devuelve la ventana, la página y la fila desde la que se abrió algo. Las direcciones `hoard://` abren el sitio exacto de cada cosa ([abrir por URI](docs/facets/open-uri.md)).
- Un tema común, oscuro y claro, en español e inglés, con el mismo movimiento ([movimiento](docs/commons/motion.md)) y lo último leído también sin conexión ([sin conexión](docs/commons/offline.md)).

**Fuera de su ventana**
- En Windows, `Ctrl+Alt+J` abre la paleta sobre cualquier programa con lo elegido allí, `Ctrl+Alt+G` captura, la bandeja sale al arrastrar algo al borde y el icono junto al reloj enseña lo que espera ([fuera de sus ventanas](docs/facets/outside.md)). La tecla y el borde se eligen en Ayuda y ajustes.
- Una extensión para Chrome y Brave lleva los mismos gestos a cualquier web, con subrayados que se vuelven a encontrar. Bancos, correo y ventanas privadas quedan fuera ([extensión](docs/browser-extension.md)).
- Un complemento pone la bandeja dentro de Blender, trae piezas a su tamaño y las devuelve como versión nueva o propuesta ([Blender](docs/facets/blender.md)).
- En el móvil el Hub se abre sin conexión con lo último visto, y lo que decidas sale al volver ([sin conexión](docs/commons/offline.md)). **Abrir al móvil** da al Hub y a las apps del PC una dirección en tu Tailscale. El **modo viaje** lleva el Hub y las apps que elijas a una Spark para apagar el PC, y lo trae de vuelta ([viaje](docs/travel.md)).

**Las aplicaciones**
- Abrir, arrancar, parar y reiniciar apps, perfiles que arrancan varias cosas a la vez, y las apps que tenías en marcha de vuelta al iniciar. Una parada tuya se respeta.
- El anfitrión carga una app al usarla y la saca de la memoria cuando lleva un rato sin uso ([alojar apps](docs/commons/hosting.md)). Un vigilante vuelve a levantar el Hub si se cae.
- Sistema, Versión anterior: una foto de cada app antes de una actualización grande, para volver a ella con sus datos y deshacerlo después ([versión de ayer](docs/facets/yesterday.md)).
- Copias deduplicadas con comprobación y restauración ([copias](docs/BACKUPS.md)), estado de los repositorios y comprobación de enlaces ([enlaces](docs/link-check.md)).
- Correo, chats, compras, esferas con sus cuentas y horas de silencio, y servicios comunes de las apps ([la familia](docs/FAMILY.md)).
- El detalle de arranques, paradas, permisos, traslados y relés está en [operación](docs/OPERATIONS.es.md).

**El modelo y las Sparks**
- La cola del modelo: quien espera una respuesta va primero, y lo de fondo se pausa y sigue sin perder una palabra. Se ve quién lo tiene, quién espera, cuánto gasta cada app y qué se pidió y no se atendió ([cola](docs/commons/model-queue.md)).
- Memoria por GPU, reservas en cola y carriles de navegador por dominio ([trabajo de GPU](docs/gpu-work.md)).
- Faustus, Hermes y Prometheus pueden vivir en el PC o en una DGX Spark, con un cambio de un clic ([colocación](docs/placement.md)).
- Inicio enseña cada Spark: encendida o apagada, temperatura, GPU, memoria y qué lleva. Si la de Faustus se apaga y otra sigue con él, el Hub dice cuál y lo abre allí ([las Sparks](docs/facets/sparks.md)).
- **Taller**, en el menú: qué hace cada Spark, los encargos a agentes y los trabajos en marcha. Convierte las Sparks en máquinas para agentes y trabajos pesados, las cierra una a una y las devuelve al modelo, y dice siempre antes qué se para y cuánto tarda ([taller](docs/facets/workshop.md)).

**Ágora**
- El espacio de los agentes de código y la persona: tareas, hilos, debates con evidencias, decisiones, revisiones ligadas a lo entregado, mensajes directos y una página por agente. Un enrutador elige quién contesta cuando no se nombra a nadie.
- Órdenes de producción partidas en trabajos, con piezas que tienen revisión y procedencia, comprobaciones, defectos y puertas donde solo decide la persona.
- Una consola nativa (también en `/agora/`) lanza sesiones de trabajo de cada proveedor. Referencia: [Ágora](docs/AGORA.md), [órdenes](docs/ORDERS.md), [integración](docs/INTEGRATION.md).

Límites: sin generación de música por sondeo ni progreso por websocket en ComfyUI, y `tts` necesita Faustus, Boltagon o un comando configurado. La extensión y el complemento se instalan a mano la primera vez. Una app que no declara materiales no sale entre tus cosas en Buscar.

## Qué hace Hoard Link

- Resuelve un servidor de modelo por capacidad en un orden fijo: configuración explícita (`backend.json`, variables `HOARD_*`), el registro de modelos de Faustus (solo entradas locales o de la red privada) y sondeos en loopback de llama.cpp, Ollama, servidores compatibles con OpenAI y ComfyUI. Si nada resuelve devuelve `unavailable` con los motivos.
- Llama al servidor encontrado con `chat` (texto y visión), `embed`, `tts` o `ComfyClient`. El chat separa el razonamiento de la respuesta y adapta `effort` (`off`, `low`, `medium`, `high`, `max`) a los controles del servidor.
- Usa solo modelos residentes por defecto (`only_resident`), comprueba que el modelo tenga la capacidad pedida y ordena los candidatos con rutas medidas (`~/.hoard/routes.json`).
- Coordina con el Hub la memoria de GPU (`lease`) y el navegador (`lane`), con un modo local cuando el Hub no está.
- Trae lo común de las apps, en Python y en Node: materiales, propuestas, deshacer, gestos, tema, avisos, correo, agenda, libros, comparación y el panel de Faustus ([piezas comunes](docs/COMMONS.md)).

Una configuración explícita se da por buena: una dirección obsoleta aparece como `BackendError` en la primera llamada.

## Cómo ejecutarlo

Hoard Link requiere Python 3.11 o superior y `httpx`. Usa el extra `[hub]` para el control de procesos, las comprobaciones de hojas de cálculo, las miniaturas de iconos y las imágenes de piezas, gráficos y páginas incrustados, `[desktop]` para la ventana nativa opcional o `[dev]` para las dependencias de pruebas. El shell opcional de Hoard Window usa Node y las dependencias de `shell/`.

```powershell
git clone https://github.com/Luissalet/HoardLink.git
cd HoardLink
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python examples/status.py            # qué resuelve cada capacidad, y por qué
```

El Hub:

```powershell
python -m hoard_link.hub                      # servidor en 127.0.0.1:8810 y ventana de escritorio
python -m hoard_link.hub --no-window          # sin abrir la ventana: en Windows quedan su icono, su tecla y la bandeja del borde
python -m hoard_link.hub --profile NAME       # arranca un perfil definido en hub.json
python -m hoard_link.hub --install-autostart  # arranca sin ventana al iniciar sesión en Windows
```

En Windows, haz doble clic en `Hoard Hub.cmd`. El fichero de configuración predeterminado es `data/hub.json` (`roots`, `browser`, `window_engine`, `faustus_dir`, `profiles`, `launch_overrides`, `lease_headroom_mb`, `language`, `repos` y más). `HOARD_HUB_ROOTS`, `HOARD_HUB_BROWSER` y `HOARD_HUB_WINDOW_ENGINE` sustituyen los ajustes correspondientes. `--browser` abre una pestaña. Cerrar la ventana de escritorio que gestiona el Hub puede parar el servidor. Usa `--stay` o `exit_with_window: false` para mantenerlo activo. Las apps que arranca el Hub siguen funcionando por su cuenta.

Usa `--uninstall-autostart` para quitar el arranque al iniciar sesión, `--autostart-status` para consultarlo y `--install-autostart --window` para arrancar con ventana. Un [Hub aislado](docs/ISOLATION.md) usa un `--port` y `--data-dir` propios (`HOARD_HUB_PORT` y `HOARD_HUB_DATA_DIR`) y funciona sin ventana. Consulta las demás opciones en la [referencia del Hub](docs/HUB.md). `GET /api/health` identifica el servicio, `GET /api/config` muestra su configuración y `GET /api/apps` y `GET /api/apps/<id>/status` devuelven el estado de las apps.

Usar Hoard Link en una app: copia entero el directorio `hoard_link/` dentro de la app (sin editar la copia) y usa

```python
import os

from hoard_link import Link, LinkConfig
link = Link(LinkConfig.load(path_to_backend_json, env=os.environ, app="argus"))
text = await link.chat([{"role": "user", "content": "..."}], task="code", effort="low")
```

Indica una URL o un comando en `backend.json`, o una URL en `HOARD_<CAP>_URL`, para elegir un servidor explícito. `HOARD_<CAP>_MODEL` selecciona un modelo configurado o, por sí sola, da una preferencia al proceso de descubrimiento. `HOARD_<CAP>_EFFORT` fija el esfuerzo de razonamiento predeterminado. `HOARD_FAUSTUS_URL` y `HOARD_FAUSTUS_TOKEN` configuran el acceso a Faustus. `HOARD_COMFY_URL` fija el servidor de grafos, `HOARD_ROUTES_FILE` selecciona el fichero de rutas medidas y `HOARD_ROUTES=0` o `HOARD_GPU_LEASE=0` desactiva la función correspondiente. Consulta la [referencia de la familia](docs/FAMILY.md).

## Conexión con Faustus

- Hoard Link prueba `127.0.0.1:7000` y `:7001` por defecto, lee el registro de modelos de Faustus y habla con los servidores que resuelve. Si Faustus exige autenticación, configura un token con ámbito `chat` en `faustus.token` de `backend.json` o en `HOARD_FAUSTUS_TOKEN`.
- El repositorio incluye un `faustus-plugin.json`, así que Faustus adopta el Hub como cualquier otra app. La ventana del Hub lleva el panel de Faustus.
- Un agente con un encargo empieza con una frase: `hub_tool_find {q}` dice qué herramienta hace algo, en español o en inglés, en todas las apps, también en las paradas. `hub_app_tools` lista, busca o explica las herramientas de una app, `hub_call_app` la arranca si hace falta y dice qué esperaba una llamada mal hecha, y `hub_call_many` hace varias llamadas en una. Consulta [la caja de herramientas](docs/facets/toolbox.md) y [las llamadas de agentes](docs/commons/agent-calls.md).
- A las herramientas se llega por MCP (`python -m hoard_link.hub.mcp` para stdio) o por HTTP con `GET /api/agent/tools` y `POST /api/agent/call` y el token bearer del Hub (`data/mcp-token`). `HOARD_HUB_URL` fija el destino, `HOARD_HUB_TOKEN_FILE` el fichero del token y `HOARD_HUB_AUTOSTART=0` evita que una llamada arranque un Hub local. `hub.cmd` y los ejemplos HTTP están en la [referencia de comandos para agentes](docs/worker-cli.md), y `scripts/agora.py` es la línea de comandos del Ágora.

## Estructura

| Ruta | Contenido |
|---|---|
| `hoard_link/` | La librería: resolución, chat, embeddings, TTS, ComfyUI, reservas, carriles, arranque, livefeed, clientes `fam_*` |
| `hoard_link/hub/` | El servidor del Hub, facetas, colocación, Ágora e interfaz web |
| `apps/agora/` | La consola nativa del Ágora (Tauri) |
| `shell/` | Hoard Window, el shell Electron común |
| `js/` | Contrapartes en Node (`hoard-link.js`, `hoard-commons`) |
| `docs/` | Referencia: HUB, FAMILY, AGORA, facetas, commons |
| `scripts/` | Sincronización de tema y vendor, paletas, auditoría de cohesión, `agora.py` |
| `examples/` | `status.py` |
| `tests/` | La batería de pytest |
| `data/` | Configuración del Hub, tokens, registros, base del Ágora, copias (no se versiona) |

## Pruebas

```powershell
pytest -q
```

La batería usa transportes simulados y servidores HTTP locales. No necesita GPU, red externa ni modelos descargados. Algunas pruebas usan paquetes de Python opcionales, Node o un navegador sin ventana. Consulta dónde guardar los [datos de pruebas de Node](docs/HUB.md#node-test-data).

## Licencia

MIT, ver [LICENSE](LICENSE).
