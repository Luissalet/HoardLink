# Traza común · Common trace

## Castellano

Cada evento `trace.span` contiene un tramo `hoard.trace/v1` en `data`. El [JSON Schema](../../hoard_link/_data/trace-v1.schema.json) define los campos. `started_at` usa segundos UTC desde el epoch y `duration_ms` usa el reloj monótono. El resultado es `ok`, `error`, `fallback`, `cancelled` o `timeout`.

`X-Hoard-Trace: <trace_id>/<parent_span>` usa 32 dígitos hexadecimales en minúscula para cada identificador. Un padre de 32 ceros indica raíz y se convierte en `parent_id: null`. `family.call` propaga el tramo actual o inicia una traza en llamadas locales. El proxy `/api/apps/<id>/call` crea un tramo hijo de la cabecera válida y envía ese tramo como padre a la app local. Si falta la cabecera o es inválida, abre una raíz. La identidad de origen viene del token autenticado y el destino refleja el proveedor que contestó cuando se conoce. Los tramos de reserva y los fallos de transporte se distinguen sin registrar los mensajes de error. El proxy encola el tramo al terminar la llamada. Un hilo escribe los tramos y avisa a suscriptores con una cola propia de 256. Si se llena o el trabajo de escritura falla, los tramos afectados cuentan en `trace_queue_dropped` de `GET /api/events/stats`.

Las apps pueden envolver cada etapa con `hoard_link.trace.span`. `family.install_fastapi` asocia la cabecera a las rutas de agentes. En otra entrada HTTP, usa `trace.incoming(request.headers.get(trace.HEADER))` alrededor del trabajo que recibe la cabecera.

```python
from hoard_link import family, trace

with trace.span("transcribe", callee="speech", detail={"engine": "faster-whisper", "gpu": 1}) as stage:
    result = family.call("speech", "transcribe_file", arguments)
    if result.get("ok") is False:
        stage.outcome = "error"
```

El ayudante toma la identidad de `family.configure`. `kind` puede elegir una etiqueta fija ES/EN (`call`, `transcribe`, `understand`, `speak`, `execute`, `stage`). Por defecto se usa la etapa reconocida o la etiqueta genérica. El detalle admite solo identificadores técnicos `model` y `engine`, un índice `gpu` o el booleano `fallback`. El índice admite valores enteros de 0 a 255, incluida la representación decimal de un entero como `1.0`. El Hub lo guarda como `1`. El Hub conserva únicamente los nombres de herramienta declarados en el manifiesto, presentes en el catálogo común o vistos al consultar el catálogo HTTP de la app. Las etapas comunes tienen un vocabulario fijo. Los identificadores de operación, modelo, motor y destino que el Hub desconoce se guardan como `unknown`. Si el catálogo HTTP aún no se ha consultado, el proxy utiliza solo las declaraciones disponibles. La pasarela de streaming del Hub conserva sus dos operaciones fijas y usa la misma cola de trazas. El texto de la persona, los nombres de ficheros, los argumentos, los resultados y las excepciones quedan fuera del contrato.

Los tramos autenticados de Vitruvius usan identificadores fijos para el turno de voz, el corte, la subida, la transcripción y su reserva, la interpretación y el análisis local, el primer audio, la lectura de caché y la ejecución. Conservan las parejas de etiquetas de `hoard.trace/v1` en el bus. El visor traduce cada identificador para distinguir las etapas.

Un hilo agrupa hasta 32 tramos y envía `POST /api/events/trace` con `{"spans":[...]}` y el token de la app. El Hub valida el lote completo, autentica el origen y responde con el número aceptado. `POST /api/events` con `type: "trace.span"` valida un tramo con las mismas reglas. La cola de 256 tramos descarta al llenarse. Si el Hub falla, el lote se descarta sin reintento. La exportación y las cabeceras nuevas se limitan a destinos loopback.

El Hub aplica estos ajustes de `hub.json` al arrancar:

```json
{"trace": {"enabled": true, "disabled_apps": ["app-id"], "sample_rate": 1.0, "max_per_minute": 120,
           "catalog": {"models": ["studio-model"], "engines": ["studio-engine"]}}}
```

`disabled_apps` excluye la app como origen o destino después de canonizar los alias. El nombre `cyrano` y el nombre `boltagon` identifican el mismo origen o destino a efectos de la traza. `catalog.models` y `catalog.engines` amplían el vocabulario de identificadores técnicos. `sample_rate` selecciona trazas de forma determinista por su identificador, entre 0 y 1. El límite deja pasar los primeros tramos seleccionados de cada app en cada minuto UTC y descarta el exceso. La app puede desactivar su exportador y su propagación con `HOARD_TRACE=0`. `HOARD_EVENTS=0` desactiva también la exportación. El Hub elimina los tramos a las 24 horas del registro, con limpieza al arrancar, al acceder al bus y mientras está en ejecución. El límite de filas del bus se aplica a los demás eventos por separado.

## English

Each `trace.span` event carries one `hoard.trace/v1` span in `data`. See the [JSON Schema](../../hoard_link/_data/trace-v1.schema.json). `started_at` is UTC Unix seconds. `duration_ms` is monotonic elapsed time. Outcomes are `ok`, `error`, `fallback`, `cancelled` and `timeout`.

`X-Hoard-Trace: <trace_id>/<parent_span>` carries two 32-character lowercase hexadecimal IDs. A parent of 32 zeroes denotes a root and becomes `parent_id: null`. Local `family.call` requests forward the current context or start a trace. The Hub makes a child span on `/api/apps/<id>/call` and forwards that span as the new parent to the local app. Missing or invalid headers start a root. The caller comes from authentication. The callee identifies the responding provider when known. Timeout and fallback are recorded as outcomes. The proxy hands each span to a 256-entry background writer. It replies independently of SQLite and event subscribers. Queue overflow and failed writes increment `trace_queue_dropped` in `GET /api/events/stats`.

Use `hoard_link.trace.span(operation, callee=..., kind=..., detail=...)` to trace app stages after `family.configure`. `family.install_fastapi` binds incoming headers on agent routes. Other HTTP entry points can bind them with `trace.incoming(header)`. Labels are fixed pairs in Spanish and English. `detail` is restricted to known model and engine IDs, a GPU index and a fallback flag. The GPU index accepts integral values from 0 to 255, including a decimal representation such as `1.0`. The Hub stores it as `1`. The Hub keeps tool names from a manifest declaration, a common service contract or a previously read HTTP catalogue. Common stages have fixed names. The Hub's streaming gateway retains its two fixed operations and uses the same trace queue. Unknown operations, models, engines and destinations are stored as `unknown`. User text, file names, tool arguments, results and exception messages are outside the contract.

Authenticated Vitruvius spans use fixed operations for the voice turn, endpoint, upload, transcription and its fallback, interpretation and local parsing, first audio, cache reading and execution. The bus keeps the original `hoard.trace/v1` label pairs. The viewer labels each operation so the stages remain distinct.

A background worker batches up to 32 spans per authenticated `POST /api/events/trace` request. The Hub validates the whole batch and returns the accepted count. A single span sent to `POST /api/events` follows the same validation. The queue holds at most 256 spans. Saturation and Hub outages drop spans without retrying or delaying work. Trace export and new trace headers are loopback only.

In `hub.json`, `trace.enabled` defaults to true and `trace.disabled_apps` excludes caller and callee IDs after alias normalization. `trace.catalog.models` and `trace.catalog.engines` extend the technical vocabulary with configured IDs. `trace.sample_rate` defaults to 1.0 and samples consistently by trace ID. `trace.max_per_minute` defaults to 120 spans per caller per UTC minute, after sampling. `HOARD_TRACE=0` disables the app's exporter and context propagation. `HOARD_EVENTS=0` also stops its exporter. The Hub expires spans 24 hours after receipt, using a separate budget from its ordinary event history.

## Quién llama a quién · Who calls whom

Abre **Sistema → Quién llama a quién** en el Hub. Elige 5, 15 o 60 minutos y selecciona una conexión en el grafo o en la lista para abrir sus cinco trazas más recientes. La vista se actualiza cada cinco segundos mientras está abierta. Consulta solo el bus local.

Open **System → Who calls whom** in the Hub. Select a 5, 15 or 60 minute window, then select a connection in the graph or its keyboard-accessible list to inspect up to five recent traces. The tab refreshes every five seconds while visible and reads only the local event log.

`GET /api/trace/graph?window_minutes=15` and the read-only tool `hub_trace_graph` return directed connection counts, p50/p95 in milliseconds and the error fraction. Supply both `caller` and `callee` to include retained spans for that pair’s recent traces in the chosen window. The window follows receipt time on the bus. Counts represent distinct recorded call spans and named cross-application stages. Internal stages appear in the timeline. Percentiles use nearest rank. Errors and timeouts contribute to the error fraction. Trace sampling can reduce the number of observations.

The Hub serves a packaged copy of the shared `trace-view.js` and `trace-view.css` component. Update the copies alongside their canonical files in `js/hoard-commons/`. The Hub tests check that both pairs match byte for byte.
