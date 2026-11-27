# Visor común de trazas / Common trace viewer

## Uso / Usage

Carga el CSS de `hoard-theme` y después `js/hoard-commons/trace-view.css`. Sirve `trace-view.js` como módulo del navegador. El anfitrión suministra los tramos. El visor acepta datos `hoard.trace/v1` directos o eventos `trace.span` con el tramo en `data`.

Load the shared theme before `trace-view.css` and serve the JavaScript as a browser module. Pass raw spans or `trace.span` event envelopes. A fresh render replaces the host content.

```js
import { renderTraceView } from "./trace-view.js";

const catalog = {
  apps: new Map([["atlas", "Atlas"], ["boltagon", "Boltagon"]]),
  operations: new Map([["voice_tts", "voice_tts"]]),
  models: new Map([["voice-standard", "Voice Standard"]]),
  engines: new Map([["local", "Local"]]),
};
renderTraceView(document.querySelector("#trace"), traceId, events, { lang: "es-ES", catalog });
```

`lang` admite español e inglés. Por defecto sigue el idioma del documento. El visor ordena por inicio, conserva el último tramo válido de cada identificador y dibuja todos los tiempos sobre el mismo eje relativo. Las barras tienen su equivalente textual en cada fila. `traceTimeline(traceId, events)` devuelve la misma selección y sus tiempos sin montar el DOM.

The language defaults to the document language. Each row shows the route, operation, result, relative start and elapsed duration. The timeline uses Unix seconds from `started_at` and milliseconds from `duration_ms`. Only the selected trace and schema metadata appear. The component reads data supplied by its host, so live updates use the host's existing event source.

El contrato `hoard.trace/v1` define la forma de los datos. Para mostrar nombres, el anfitrión pasa en `catalog` mapas de identificador a nombre procedentes de fuentes independientes del tramo: registro de apps, catálogo de herramientas y listas revisadas de modelos y motores. El visor reconoce las etapas comunes `transcribe`, `understand`, `speak` y `execute` por su identificador y las traduce. Una aplicación u operación desconocida tiene etiqueta genérica. Los modelos y motores desconocidos se omiten. Se conservan los resultados, tiempos, índice de GPU, reserva y enlaces de parentesco.

Supply the host's trusted app, operation, model and engine names as `Map<string, string>` values. Populate them from registry or configuration metadata independently of the event feed. The viewer never fetches a catalog. Without one it still renders timings, outcomes and the common stages. `traceTimeline(traceId, events, { catalog })` applies the same name resolution and returns `null` for unknown apps and operations.

## Cabecera en Node / Node header

`family.call` inicia una raíz local cuando se invoca fuera de un contexto. `withTrace(header, work)` enlaza un contexto recibido con las llamadas asíncronas de esa operación, incluidas las que pasan por `fam-services.js`.

```js
import { call, withTrace } from "./hoard-link.js";

return withTrace(incomingHeader, () => call("document-worker", "inspect", args));
```

The root uses a fresh 32-digit lowercase hexadecimal trace ID and 32 zeroes for the parent. A valid incoming `X-Hoard-Trace` passes through unchanged to a loopback Hub. `HOARD_TRACE=0` disables propagation. Redirected requests preserve their usual method rules and drop the tracing header.

## Distribución de copias

1. Partir del Hub autorizado con T1 y T3 integrados. Preparar un árbol aislado por aplicación Node dentro de una raíz de trabajo dedicada a esta sincronización. Usar solo los repositorios expresamente incluidos. `sync_vendored.py` enumera los hijos de cada raíz y lee sus manifiestos antes de filtrar por `--apps`.
2. Por cada copia, revisar cambios sin confirmar y diferencias comprometidas frente al canónico previo en `server/hoard-link.js` y `server/hoard-commons/trace-view.{js,css}`. Conciliar cualquier diferencia local en el canónico o en el consumidor antes de escribir. El comprobador indica diferencias, y la sincronización sustituye los archivos seleccionados.
3. Ejecutar primero el comprobador sobre los árboles dedicados. Un código 1 indica diferencias. Tras verificar rutas y permisos, repetir el comando sin `--check` y revisar el diff de cada aplicación. Después, ejecutar de nuevo el comprobador y las pruebas de cada consumidor.

```powershell
python scripts/sync_vendored.py --roots "<raíz con los árboles aislados autorizados>" --apps cookhoard jobhunter ledger links people --files hoard-link.js trace-view.js trace-view.css --check
```

**Repositorios que requieren comprobación previa.** El [inventario histórico](commons/cohesion-inventory-2026-10-04.json) registra cambios locales de `server/hoard-commons/fam-services.js` en CookHoard, JobHunter's Hoard, Ledger's Hoard, Links Hoard y People's Hoard. Un refresco general vuelve a escribir ese archivo cuando difiere del canónico. La lista de archivos del paso 3 lo deja fuera. El inventario es histórico. El estado actual de los tres destinos de T3 se debe comprobar en los árboles de esos repositorios antes de la sincronización.

En los consumidores Python, el script solo actualiza el paquete Python. La tarea que adopte el visor en una aplicación de ese tipo debe servir explícitamente los dos recursos web canónicos.
