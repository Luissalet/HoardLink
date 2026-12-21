# Buscar

La pestaña Buscar consulta la memoria central, las aplicaciones en marcha, el correo, los enlaces y los avisos. El comando «Buscar en todo el contenido» de la paleta abre la pestaña con el texto escrito.

## Uso

- La primera página de la memoria se pinta en cuanto llega. Después, cada aplicación y cada almacén del Hub se consultan por separado y sus resultados aparecen en «Otras fuentes». Cada aplicación dispone de dos segundos entre el catálogo y su búsqueda. El detalle de fuentes permite reintentar una consulta sin volver a cargar la memoria. Buscar no arranca aplicaciones.
- «Cualquier palabra» es el modo predeterminado. Cuenta las coincidencias textuales y puede devolver cero. «Palabras y significado» incluye también parecidos y muestra esa cifra como tal. También se puede buscar por todas las palabras, frase exacta, inicio o interior de palabra.
- «Ámbito» ofrece Todo, las esferas y sus proyectos según el catálogo de la memoria. Una esfera abarca sus proyectos y mundos. Un proyecto abarca sus mundos. Cada resultado indica su ámbito. Los filtros de ámbito y tipo se aplican a la memoria central. La paleta consulta todos los ámbitos.
- Las fichas de aplicación y tipo muestran recuentos de la memoria calculados sobre los mismos resultados que el total. Si se filtra una dimensión, las opciones que ampliarían el filtro siguen disponibles con su nombre.
- Las vistas Documentos y Pasajes ordenan por relevancia o por fecha. «Cargar más» trae 20 resultados de la memoria. El texto y los filtros se conservan en el fragmento de la dirección.
- Cada resultado muestra su origen y, cuando están disponibles, el tipo, la fecha, el pasaje y las palabras que coincidieron. Las acciones permiten abrir el resultado, ver su ficha en la memoria, copiar la URI o buscar por su título. En un navegador sin sesión de escritorio, los resultados de aplicaciones en marcha se abren en otra pestaña. La flecha abajo lleva del cuadro de búsqueda a los resultados y la tecla Intro abre el resultado seleccionado.

## HTTP y MCP

- `POST /api/search` recibe un objeto JSON y `GET /api/search` acepta los mismos parámetros. Buscar usa POST con la sesión de escritorio. En un navegador normal consulta por GET desde el propio origen, de modo que la consulta forma parte de la dirección de la petición. Si el servidor rechaza la sesión para POST, la pestaña puede continuar por GET.
- La herramienta de solo lectura `hub_search` usa el mismo contrato. `q` es el texto. `apps` limita por identificador de aplicación e incluye los almacenes propios `mail`, `refs` y `notify`. El valor predeterminado de `sources` es `all`. `sources: "memory"` devuelve la página de la memoria y, cuando procede, `other_sources: [{app, name}]`. `sources: "apps"` consulta las fuentes indicadas en `apps` sin repetir la lectura de la memoria. El plazo de dos segundos se aplica a la consulta independiente de una aplicación.
- `GET /api/search/scopes` y `hub_search_scopes` devuelven `{ok, available, scopes: [{sphere, project?, world?, count?}]}` a partir de `mopple_scopes`. `scope_mode: "all"` pide todos los ámbitos a `mopple_recall`. Los modos `sphere` y `project` amplían el campo `scope` a sus ámbitos descendientes. Se conserva la selección exacta por `scope: {sphere, project, world}` cuando se omite `scope_mode`. Una memoria anterior que rechace la ampliación responde con el ámbito exacto o predeterminado y el Hub indica esa limitación.
- Los catálogos de herramientas se reutilizan durante diez minutos. Los catálogos que fallan se vuelven a intentar tras veinte segundos. Se seleccionan herramientas con un argumento de consulta y nombre de búsqueda, además de buscadores `find_*` y `*_find` declarados de solo lectura. Se excluyen los listados, las herramientas que escriben y las búsquedas externas. Se consultan hasta tres herramientas por aplicación.
- La respuesta agrupa `results` por fuente, con `app`, `name`, `tool`, `ms` y, si procede, `error`. El grupo de la memoria incluye `knowledge: true`, y sus resultados llevan la aplicación de origen. Se conserva una sola copia si coincide la URI, la dirección exacta, un identificador largo de la misma aplicación, un identificador corto con el mismo título o el mismo título y extracto dentro de la aplicación. La pestaña aplica las mismas claves al incorporar otra fuente o página.
- `passages: true` pide `granularity: "passage"`. La respuesta conserva el fragmento citado con `locator`, `chunk_uri` y `also_in` para otras copias del mismo pasaje. `dates` y `matched_terms` añaden fechas estructuradas y las palabras que se pueden resaltar. `open` describe el destino de cada URI, incluida la ficha de memoria si está disponible. Si aún no hay datos de estado de las aplicaciones, la pestaña comprueba el estado al abrir el destino.
- `memory` dice cómo está la memoria: `up`, `down` (parada), `absent`, `building`, `error` y `slow` (en marcha, pero no ha contestado a tiempo). Con `slow`, `providers.mopple.retry_after_s` dice cuándo volver a preguntar; la pestaña lo hace sola tres veces antes de ofrecer «Reintentar».
- A la vez corren como mucho cuatro búsquedas de toda la familia y ocho de una sola aplicación. Una más espera su turno diez segundos y después recibe `503 busy` con `retry_after_s`.
- `limit` admite valores de 0 a 500. Un límite superior a 100 requiere una opción de paginación. Cada búsqueda propia recibe como máximo 50 resultados. `limit: 0` pide el recuento y `offset` avanza por las páginas de la memoria. La respuesta paginada incluye `total`, `has_more`, `offset`, `terms` y `freshness` si la memoria los proporciona.
- Se aceptan `match` (`any`, `all`, `text`, `phrase`, `substring`), `prefix`, `with_title`, `order` (`relevance`, `recent`), `order_by`, `per_document`, `kinds`, `meta`, `locator_prefix`, `locator_prefix_not` y `freshness`. En GET, las listas admiten JSON o valores separados por comas. `meta` y los ámbitos compuestos se pasan como objetos JSON. El Hub valida las opciones antes de consultar la memoria.
- `facets: true` pide a la memoria el recuento por aplicación de origen y tipo en la primera página. Si se filtra una dimensión, se puede pedir un recuento adicional sin ese filtro para conservar las opciones que permitirían ampliar la búsqueda. Si ese recuento supera su plazo, la dimensión aparece en `facets.partial`.
- `memory` indica si la memoria respondió (`up`), está parada (`down`), dio un error (`error`), está preparando el índice de subcadenas (`building` con `retry_after_s`), no está instalada (`absent`) o quedó fuera de esa consulta (`skipped`). Las opciones de presentación o ampliación de ámbito rechazadas por una versión anterior se indican en `providers.mopple.unsupported`.

[Acceso a las rutas](route-auth.md) · [Apertura por URI](open-uri.md)

## Safety, load and phones

The tab opens only `http(s)` and `hoard://` addresses (a `hoard://` one through the Hub's resolution); anything
else is refused with a message. App searches run at most four at a time (`SOURCE_CONCURRENCY`; a new search drops
the queue). Below 600 px the filters fold into «Filtros» (closed) and the destinations and freshness go after the
results, so the first result shows under the search box. Opening a result writes `sel=<uri>` into the address; a
reload or coming back finds that row, marks it (`.is-return`) and focuses it.
