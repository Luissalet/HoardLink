# Hoard Hub

Hoard Hub es el centro de control de escritorio de la familia de aplicaciones locales Hoard. Incluye Hoard Link (`hoard_link`), una biblioteca de Python que las aplicaciones pueden incorporar para localizar y utilizar modelos de IA locales.

[English](README.md)

![Hoard Hub](docs/hub.png)

## Qué es

**Hoard Link** usa la biblioteca estándar de Python y `httpx`. Resuelve qué servidor y modelo usar para una capacidad (`llm`, `vision`, `embeddings`, `tts`, `stt`, `image`, `video`, `music`), explica la elección y da prioridad a los modelos que ya están cargados.

**Hoard Hub** escucha en la interfaz local y tiene una ventana de escritorio y una interfaz web. Descubre las apps por su `faustus-plugin.json`, las abre y controla, coordina el uso de las GPU y ofrece eventos, reglas, trabajos, copias, avisos, correo, agenda, búsqueda y el Ágora.

## Qué hace Hoard Link

- Resuelve un servidor de modelo por capacidad en un orden fijo: configuración explícita (`backend.json`, variables `HOARD_*`), el registro de modelos de Faustus (solo entradas locales o de la red privada; los endpoints en la nube se ignoran) y sondeos en loopback de llama.cpp, Ollama, servidores compatibles con OpenAI y ComfyUI. Si nada resuelve devuelve `unavailable` con los motivos, listos para una pantalla de Ajustes.
- Llama al servidor encontrado mediante `chat` (texto y visión, con plazos distintos para inicio del flujo, inactividad y duración total), `embed`, `tts` o `ComfyClient` para grafos de imagen y vídeo. El chat separa el razonamiento de la respuesta y adapta `effort` (`off`, `low`, `medium`, `high`, `max`) a los controles del servidor.
- Usa solo modelos residentes por defecto (`only_resident`), comprueba que el modelo tenga la capacidad pedida y puede esperar a un llama-server ocupado (`wait_idle`) para que los trabajos de fondo cedan ante el primer plano.
- Ordena los candidatos con rutas medidas: una app de pruebas escribe `~/.hoard/routes.json` con el mejor modelo por tarea y `task="code"` elige en consecuencia. Las rutas solo ordenan; nunca cargan un modelo ni sustituyen una URL explícita.
- Coordina desde el Hub el uso de memoria de GPU (`lease(vram_mb=..., gpu=[2, 3])`) y del navegador (`lane(url)`). Ambos cuentan con un modo local cuando el Hub no está disponible.
- Incluye un lanzador explícito de servidores (`hoard_link.launch`) para ComfyUI, Ollama y comandos propios.
- Sirve datos públicos en vivo con caché que aguanta los fallos de la fuente (`hoard_link.livefeed`).
- Incluye clientes comunes de avisos, correo, agenda, referencias y descarga web (`fam_*`), el panel «Relacionado» con consulta en todas las esferas y el ámbito de cada coincidencia, el instalador del copiloto de Faustus (`install_spa`), el mapa de nombres de Pokémon en español e inglés, un kit de pruebas diferenciales de paridad, un comparador de fidelidad web (SSIM normalizado por punto de control y comprobaciones guionizadas) y el tema compartido.

Límites: sin generación de música por sondeo, sin progreso por websocket en ComfyUI, `tts` necesita Faustus o un comando configurado, y la configuración explícita se da por buena (una dirección obsoleta aparece como `BackendError` en la primera llamada).

## Qué hace Hoard Hub

**Aplicaciones**
- Las tarjetas de las apps muestran el icono, nombre, propósito, puerto y estado (en marcha, arrancando, parada, puerto ocupado), más el proceso tras el puerto (pid, memoria, tiempo en marcha, hijos).
- Las acciones incluyen Abrir ventana, Navegador, Arrancar, Parar, Reiniciar, Cerrar ventanas, Carpeta, Registro y Arrancar todo / Parar todo. El Hub comprueba la identidad del proceso que escucha o del lanzador que tiene registrado antes de pararlo. Guarda las paradas manuales entre reinicios, con la excepción de «Mantener vivas» que se indica más abajo.
- Perfiles: conjuntos con nombre de apps, comandos externos (un ComfyUI por GPU, un llama-server) y ventanas de escritorio que se arrancan o paran a la vez, con exportación e importación en JSON.
- `launch_overrides` permite que una máquina arranque una app de forma distinta a su manifiesto. Writer arranca con el lanzador de su copia de código fuente.
- Arranque al iniciar sesión en Windows sin permisos de administrador. Restaurar al iniciar: el Hub recuerda las apps locales que tenías en marcha (`running-apps.json`; una app entra cuando se arranca o se la ve responder y solo sale con una parada explícita, así que ni una caída ni un reinicio del PC la borran). Tras un breve asentamiento adopta las que siguen vivas (reinicio solo del Hub) y arranca el resto sin ventana: primero la memoria central, las dueñas de los servicios de la familia y las apps que otro manifiesto `uses` o que declaran `"service": true`; después las demás, de tres en tres, cada una con espera de salud y un reintento. Una app alojada en otra trae a su anfitriona; se omiten las colocadas en otra máquina, las que solo se arrancan a mano, las que abren su propia ventana y las de `apps.never_restore`. `apps.restore_on_start` en `hub.json` (`on` por defecto, `off`) es el conmutador de la página Aplicaciones, que además muestra el último restaurado y el botón «Reintentar las que fallaron». `hub_restore_status` / `GET /api/app-restore` leen el informe (arrancadas, adoptadas, omitidas y fallidas con el motivo y los tiempos) y explican por qué una app en marcha no figura entre las recordadas (`not_remembered`, con `app` y `reason`); `hub_restore_apps` / `POST /api/app-restore` lo lanzan a demanda (idempotente; `only_failed` reintenta solo las fallidas). El primer arranque con esta versión añade al conjunto recordado todas las apps que respondan en ese momento. Las paradas manuales persisten hasta un arranque explícito. El perfil de inicio también respeta las paradas manuales del perfil y de sus apps aptas.
- El Hub comprueba la fecha de modificación y el tamaño de los manifiestos cuando se consulta su lista de apps, como máximo una vez cada 20 s. También comprueba el de una app cuando la reinicia o cuando Abrir por URI no encuentra un patrón. Si el manifiesto deja de ser válido, conserva la última versión válida. Consulta el estado con `hub_manifests` o `GET /api/manifests` y fuerza la recarga con `hub_reload_manifests` o `POST /api/manifests/reload`. [Referencia de manifiestos](docs/facets/manifests.md).
- Una app alojada cuyo módulo está apagado figura como `down` con `hosted_off: true`. Abrir por URI ofrece la app anfitriona.
- Las rutas de datos admiten llamadas de la página del Hub o con un token de la familia. Los cambios de configuración, la restauración, la recarga y el borrado del historial requieren la página o el token del Hub. [Permisos de las rutas](docs/facets/route-auth.md).
- `hub.log` rota por tamaño y los clientes HTTP no registran cada petición. Si un servidor de modelos rechaza las credenciales del Hub, la espera entre consultas crece hasta 10 minutos y el estado del enlace muestra `credentials_rejected`.
- Mantener vivas arranca las apps aptas de la lista (`keep-alive.json` en la carpeta de datos del Hub, con Darwin, Links, Talos y Kafka por defecto; añade la memoria central, `mopple`, para que vuelva sola si se cae), las comprueba cada minuto y aumenta la espera tras los fallos de arranque. Una parada manual se respeta, también tras reiniciar el Hub, hasta un arranque explícito. Las apps con `auto_start: false` quedan excluidas. Gestiona la lista desde el menú de cada app, la paleta de comandos o `hub_keep_alive_set`. Usa `HOARD_HUB_KEEP_ALIVE=0` para desactivar la vigilancia.
- «Hoy», el principio de la página Inicio: lo que necesita atención (avisos de la memoria central, apps que el restaurado no pudo levantar y apps de «mantener vivas» caídas), lo que la memoria central ha registrado en las últimas 24 horas o 7 días por app (con los recuentos de la propia memoria; cada elemento dice si es nuevo o ha cambiado y hace cuánto, y abre en su sitio exacto o, si no lo tiene, en la página de la memoria), la frescura de las fuentes de refresco de la memoria y la última escritura de cada app, dónde lo dejaste (elementos y apps abiertos desde el Hub, en un registro pequeño que se puede borrar o apagar), las apps en marcha / paradas / en otra máquina y la actividad de la familia de las últimas 24 h en recuentos. Cada tarjeta falla sola, y el informe del panel de memoria se lee en segundo plano, así que ninguna tarjeta espera a todas las apps (tampoco justo tras arrancar el Hub); Cada tarjeta conserva su último dato válido durante un día: si su fuente tarda o falla, la tarjeta lo sigue enseñando con una línea «Sin actualizar · dato de hace 12 minutos» y el motivo (el bloque mantiene `state: "unavailable"` y lleva `stale`, `updated_at`, `age_s` y el dato antiguo en `last`). En la actividad van primero los hechos sobre tus cosas; las llamadas internas, descargas y avisos de progreso se cuentan aparte en una línea. `GET /api/today/home`, `hub_today_home`. Ver `docs/facets/today.md`.
- Volver al punto de partida: abrir un resultado desde Buscar guarda la fila en la dirección junto a la consulta y los filtros (`#hub/search?q=…&sel=<uri>`) y le dice al Hub de dónde venía; al volver (la ventana del Hub, una recarga o «Seguir donde lo dejaste» en Hoy con su enlace «Volver a la búsqueda») se repite la búsqueda y esa fila queda marcada y con el foco. `GET /api/today/return?uri=` y `hub_return_point {uri?}` dan la dirección del Hub que lo restaura, para apps y agentes.
- Encargos reanudables entre apps: `hub_flow_begin {flow_id, steps: [{id, app, tool, needs?, arguments}]}` ejecuta los pasos en orden a través del Hub, cada uno con un `request_id` fijo (`<flow_id>.<paso>`); un paso posterior usa un resultado anterior con `{"$result": "<paso>"}`. El estado de cada paso queda en disco (`data/flows.json`), así que `hub_flow_resume` continúa tras una app caída, una respuesta perdida o un reinicio del Hub: pregunta al receptor `family_delivery_get` antes de repetir un paso y se para en `needs_confirm` (nunca escribe dos veces a ciegas) cuando el receptor no sabe decirlo. `hub_flow_get` enseña los pasos, el siguiente y la vuelta al sitio de partida. En «Hoy», «Encargos entre apps» muestra el progreso y permite abrir resultados, comprobar entregas y continuar. Un reenvío dudoso se confirma paso a paso. «Volver al origen» conserva la búsqueda y la selección cuando se guardaron con el encargo.
- Una barra de estado en cada página con Faustus (en marcha, puerto, abrir, arrancar, parar), cuántos Hoards corren y un medidor por GPU.

**La página**
- La barra lateral agrupa el trabajo en Tu espacio, Herramientas y Entorno. Proyectos abre el resumen y el Ágora de cada proyecto. Inicio y Tus decisiones pendientes muestran las decisiones de producción de todos los espacios, con vistas previas y enlaces a la orden.
- Paleta de comandos (Ctrl+K / ⌘K, o el campo de búsqueda de la cabecera): ir a cualquier página, pestaña, app o proyecto, buscar en la memoria central mientras escribes (pasajes con su documento, app, hace cuánto y las palabras encontradas resaltadas; Intro abre el sitio exacto en la app dueña, o su portada si la app no tiene enlace profundo, y entonces Mayús+Intro abre la página del elemento en la memoria) o buscar en todo el contenido; en modo de acciones rápidas (`>`) abrir, arrancar, parar, reiniciar o mantener viva una app, arrancar o parar todo, arrancar o parar Faustus, abrir el panel de la memoria central y cambiar de tema o de idioma. Todo lo que para algo pide confirmación. Tab salta entre grupos; los recientes duran lo que la sesión del navegador; en el móvil ocupa toda la pantalla.
- Pestaña Buscar: el buscador del ecosistema sobre la memoria central y la búsqueda propia de cada app. Busca mientras escribes; documentos o pasajes; coincidencia por cualquier palabra, todas, frase exacta, dentro de palabra o inicio de palabra; relevancia o más reciente; fichas de app de origen y tipo con los recuentos exactos de la memoria, varias apps y tipos a la vez; la esfera activa como ámbito; «Cargar más»; qué se buscó y qué se descartó; aviso cuando las importaciones de una app van atrasadas. Cada resultado dice hace cuánto es, resalta las palabras que ha encontrado, se abre en su sitio exacto (o en la portada de la app, arrancándola tras preguntar si está parada; entonces ofrece además la página del elemento en la memoria), copia su URI `hoard://` o busca relacionados. La búsqueda vive en la dirección (`#hub/search?q=…`): se puede enlazar y deshacer con Atrás. Solo se abren direcciones `http(s)` y `hoard://`, como mucho cuatro búsquedas de apps a la vez, y en el móvil los filtros se pliegan para que el primer resultado se vea bajo la caja de búsqueda. `hub_search` acepta las mismas opciones (coincidencia, orden, desplazamiento, filtros, facetas) y devuelve `total`, `has_more`, `terms`, `freshness` y dónde abre cada resultado: [docs/facets/search.md](docs/facets/search.md).
- Abrir por URI: cada app declara en `x-family.open` cómo sus URI `hoard://<app>/<tipo>/<id>` se traducen a sus propias páginas; `GET /api/open?uri=&locator=` y la herramienta de solo lectura `hub_open_uri` devuelven la dirección y si es exacta, y `POST /api/open` la abre en la ventana de la app (arrancándola solo si se pide). Si no hay sitio exacto y la memoria central está en marcha, la respuesta ofrece además la página del elemento en la memoria (`memory_page`; la abre `POST /api/open {target: "memory"}`). `GET /api/open/describe?uri=` y `hub_describe_uri` dicen qué nombra una URI (su título y su app). Las páginas del propio Hub convierten las direcciones `hoard://` escritas en el Ágora, los avisos, los chats, el correo y las notas en enlaces que abren el elemento (enlaces de la familia: el mismo guion que sirve cada app, servido también aquí), y el lanzador común hace lo mismo en el panel del asistente de cada app que lo sirva. Contrato, ejemplos y los patrones que declara cada app: [docs/facets/open-uri.md](docs/facets/open-uri.md). Las direcciones propias de Faustus (`hoard://faustus/note|example/...`) se resuelven igual, aquí o en la Spark. `hub_handoff_actions` enumera los receptores (`x-family.handoffs`) que aceptan una selección de direcciones. Los espacios propios del Hub también tienen sus direcciones: `hoard://agora/decision/thread-<id>` (y `hoard://agora/thread/<id>`) abre ese hilo del Ágora, y lo que no tiene página propia (una nota de los agentes `hoard://agents/...`, una decisión de producción) abre la ficha de la memoria central. Un enlace copiado a un elemento de la memoria sin app se busca en todos los ámbitos, así que abre la misma ficha que desde un resultado. `hub_handoff_actions` acepta `{"uris": ["hoard://links/link/1"]}` o `{"selection": [...]}`. «Relacionado» (`<hoard-related>`) también abre a través del Hub: pregunta antes de arrancar una app parada y deja que el Hub abra la ventana (`POST /api/family/related/open`). Las llamadas a herramientas y los catálogos llegan a una app que corre en una Spark por su dirección publicada allí.
- Tema oscuro por defecto. Puedes cambiar al tema claro y alternar entre español e inglés. El navegador recuerda ambos ajustes. En el primer uso selecciona español si el navegador está en español e inglés en los demás casos.

**Hoard Window y tema común**
- Por defecto (`window_engine=auto`), el Hub da prioridad a Hoard Window (`shell/`). Usa `window_engine=chromium` para abrir las apps web directamente en una ventana de aplicación de Chromium. Si falla el shell o no está disponible, el Hub prueba Chromium. Si no encuentra un navegador Chromium, abre una pestaña. Las ventanas de escritorio que gestiona el Hub tienen un perfil por app. Un lanzador nativo puede abrir su propia ventana al arrancar.
- `hoard-theme.css` lleva los tokens de diseño comunes y una paleta por app; un script sincroniza todas las copias vendorizadas.

**GPU y navegadores**
- Un panel de GPU con memoria usada, reservada y disponible por GPU, reservas concedidas y en cola, GPU protegidas y un botón Liberar.
- Un panel de carriles de navegador con un carril por dominio y por perfil de navegador.

**Ejecutar en: este PC o una Spark**
- Faustus, Hermes y Prometheus pueden pasar a una DGX Spark y volver, con copia incremental de datos, reescritura de ajustes, comprobaciones de salud, negativa a arrancarlos en el PC mientras viven en la Spark y un cambio de un clic en la cabecera. El estado remoto se consulta en segundo plano y un túnel SSH inverso mantiene el Hub accesible desde Faustus.
- Las actualizaciones de código en la Spark se preparan en un directorio provisional antes de sustituir el código en uso. El Hub comprueba cada copia y compara el contenido de las bases de datos SQLite y sus diarios. Si el Hub no confirma que la Spark se ha parado, mantiene las apps del PC paradas. Si los datos ya están en el PC y falla un arranque, pulsa **PC** de nuevo para reintentar los arranques locales.
- El nodo elegido se guarda en `placement.json` en la carpeta de datos del Hub. Si la instalación dependía del valor implícito anterior y carece de un nodo guardado, pon el nodo de esa instalación en `placement-default.json` antes de arrancar la nueva versión del Hub. Usa un objeto JSON con `name` (nombre visible), `ssh` (alias SSH) y, opcionalmente, `host` (dirección de red). Al arrancar, el Hub copia ese nodo a `placement.json` solo si falta el nodo guardado. Si no hay un nodo guardado ni uno predeterminado en la instalación, elige uno de los destinos disponibles.
- El Hub expone el MCP por stdio declarado en los manifiestos mediante Streamable HTTP en `/api/mcp/apps/<id>/mcp` con el token bearer del Hub. Cada sesión MCP inicia un puente en la máquina donde está la app. Arranca la app aparte si necesita estar en marcha. Consulta los relés con `GET /api/mcp/apps` o usa `GET /api/mcp/apps/<id>?check=1` para comprobar la salud de una app. `hub_mcp_apps` ofrece el mismo catálogo. `POST /api/mcp/resolve` coteja el comando y los argumentos de un conector antiguo con los manifiestos.
  Tras un arranque local a través del Hub, una revisión Git local distinta o desconocida puede generar un aviso `notifications/tools/list_changed` en el flujo de eventos de la sesión. El cliente puede volver a listar las herramientas tras el aviso. La descripción del relé y `hub_mcp_apps` muestran el último SHA corto conocido en `version` (o `null`) y `tools_generation`. La comparación usa las revisiones registradas en Git de la copia local.
  Una sesión sin uso puede cerrarse tras 300 s sin peticiones ni flujo de eventos abierto, o tras 60 s desde que un flujo que estaba abierto se desconecta (`HOARD_MCP_RELAY_IDLE_S` y `HOARD_MCP_RELAY_DETACHED_S`). Si la sesión ya no existe, inicializa otra al recibir HTTP 404. Consulta la [referencia del relé MCP](docs/HUB.md#family-mcp-relay) para ver la admisión, los catálogos y el cierre de puentes.
- Los clientes comunes de Python y Node (`hoard_link/where.py`, `js/hoard-commons/placement.js`) consultan `GET /api/placement` y guardan la respuesta durante unos segundos. Para Faustus, la dirección de la Spark se prueba después de las configuradas. Usan esta consulta los relés del copiloto, `LinkConfig.faustus_candidates()` y `faustus_origin()`.

**Capa de familia**
- Bus de eventos, llamadas entre apps, reglas (cuando un evento coincide, ejecuta una acción), tareas programadas, copias deduplicadas de datos de apps con verificación y restauración, y auditoría de la familia.
- Comprobación pasiva de enlaces de la familia con estado e historial de fallos, además de sondas de catálogo y salud del proxy por app. Consulta el [comprobador de enlaces](docs/link-check.md).
- Los servicios compartidos abarcan esferas con cuentas, horas de silencio y enrutado propios, avisos (Windows, ntfy, Telegram, correo), una pasarela de correo para la familia, chats de Slack y Microsoft 365, Hoy (agenda, resumen matinal y suscripción al calendario), referencias entre registros, búsqueda entre apps, seguimiento de trabajos largos, compras, descarga web, reglas del Cerebro, sesiones de agentes con deshacer, ejecutores locales para un Faustus remoto, nombres en español e inglés y pruebas de paridad.
- Repos muestra commits sin subir, árboles sucios, ramas sueltas, copias vendorizadas desfasadas, falta de README o LICENSE, fallos de CI y secretos rastreados. Los escaneos son de solo lectura. Puedes actualizar explícitamente las referencias remotas de un repositorio o copiar su orden de subida.
- Las apps pueden usar la resolución de modelos, el esfuerzo de razonamiento y las reservas de GPU del Hub por HTTP con `POST /api/link/chat` para texto o visión y `GET /api/link/status` para consultar los servidores en uso.
- Instancias: una segunda copia de una app sobre otra carpeta de datos puede hablar como la app.
- El informe de flota concilia apps declaradas, trabajos, reglas y vigilantes en Hoy, Esperándote, Bloqueado y En pausa. Sistema muestra quién presta cada servicio, qué programas locales están disponibles y el estado de las interfaces compiladas. El [escáner de conocimiento](docs/KNOWLEDGE.md) inventaría los almacenes locales declarados.
- El catálogo de puestos propone cadenas a partir de los tipos de pieza, habilidades y comprobaciones de los manifiestos. La cadena editorial enlaza el expediente, el manuscrito, el cotejo de continuidad y la exportación a PDF o EPUB. Los agentes pueden comprobar los catálogos de las apps, validar piezas y consultar o cambiar módulos nativos con deshacer.

**Ágora**
- El espacio de trabajo compartido de los agentes de código y la persona: latidos, tareas (abierta, reclamada, en curso, revisión, aprobada, hecha) con bloqueos de todo o nada, hilos, debates con evidencias, registro de decisiones, revisiones ligadas a la revisión de la entrega (con el diff de lo entregado, comentarios en sus líneas que llegan a quien entregó y una revisión guiada que ordena el diff en capítulos con el modelo de la familia), puntos de control, cronologías y un buzón con long poll. El índice de la cronología abre una entrega, voto, punto de control o decisión sin perder la página ni el borrador.
- Los espacios se leen como servidores de chat, con canales, menciones, reacciones, archivos, miembros y rangos.
- Una página para cada agente (cabecera, actividad, instrucciones, memoria, rutinas y uso diario) y mensajes directos. Cada agente puede proponer cambios en sus propias instrucciones y la persona decide si los acepta o los descarta.
- Un enrutador que elige qué agentes contestan lo que la persona escribe sin nombrar a nadie (candidatos puntuados por código, un modelo pequeño de la familia que decide y reglas simples de respaldo), con pase al siguiente candidato y ajustes por servidor.
- Bajo el mensaje de un agente, las herramientas que usó para escribirlo (declaradas o leídas de su sesión observada) y la rutina que lo escribió; las tarjetas de las tareas en curso muestran cuánto lleva su dueño en el turno.
- Hilos a partir de uno o varios mensajes (con propuesta de título, seguimiento, cierre y archivo), mensajes fijados y enlaces `[[Página]]` desde mensajes y tareas al Cerebro de Faustus, con los enlaces entrantes de cada página.
- Una vista en directo con un cursor por agente activo, un observador de las transcripciones de Codex, Cursor y Claude Code, y una consola nativa en Tauri (también en `/agora/`) que lanza sesiones de trabajo de cada proveedor, incluidos trabajadores de Faustus, con recibos, continuar y detener.
- El puesto de integración muestra los fallos registrados por repositorio. Con una referencia de pruebas registrada, un fallo nuevo en las pruebas focales declaradas mantiene abierta la entrega. Consulta [el puesto de integración](docs/INTEGRATION.md).
- Órdenes de producción: lo que pide la persona, partido en trabajos (tareas del Ágora con puesto, entradas, tipos que entregar y comprobación); piezas con revisión, huella y procedencia (hecha a partir de otra o solo mirándola); comprobaciones detalle a detalle; defectos devueltos al trabajo que los causó; y puertas en la página Órdenes donde solo la persona conserva o cancela, con la vista previa que pide cada tipo. Un cotejo visual puede enlazar una diferencia a un defecto abierto de la referencia y declararla en el título de la pieza. Una orden puede recorrer antes su cadena entera en borrador (cada puesto declara su modo borrador y cuánto tarda) en dos a cuatro variantes; la persona conserva una en una puerta temprana y la pasada cara parte de su bloqueo, su profundidad, sus normales y sus fotogramas clave. Cada trabajo recibe el expediente con el encargo, el público, las restricciones, los detalles a conservar y las huellas de los materiales. El expediente puede incluir el contexto compilado por el puesto de origen. Referencia: `docs/ORDERS.md`, `docs/DRAFT-PASS.md`.
  Tras un relevo, el responsable actual de la tarea o el coordinador puede cerrar un intento del trabajador anterior con un motivo y un recibo que permite deshacer el cierre.
- Referencia: `docs/AGORA.md`.

## Cómo ejecutarlo

Hoard Link requiere Python 3.11 o superior y `httpx`. Usa el extra `[hub]` para el control de procesos y las comprobaciones de hojas de cálculo, `[desktop]` para la ventana nativa opcional o `[dev]` para las dependencias de pruebas. El shell opcional de Hoard Window usa Node y las dependencias de `shell/`.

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
python -m hoard_link.hub --no-window          # solo servidor
python -m hoard_link.hub --profile NAME       # arranca un perfil definido en hub.json
python -m hoard_link.hub --install-autostart  # arranca sin ventana al iniciar sesión en Windows
```

En Windows, haz doble clic en `Hoard Hub.cmd`. El fichero de configuración predeterminado es `data/hub.json` (`roots`, `browser`, `window_engine`, `faustus_dir`, `profiles`, `launch_overrides`, `lease_headroom_mb`, `language`, `repos` y más). `HOARD_HUB_ROOTS`, `HOARD_HUB_BROWSER` y `HOARD_HUB_WINDOW_ENGINE` sustituyen los ajustes correspondientes. `--browser` abre una pestaña. Cerrar la ventana de escritorio que gestiona el Hub puede parar el servidor. Usa `--stay` o `exit_with_window: false` para mantenerlo activo. Las apps que arranca el Hub siguen funcionando por su cuenta.

Usa `--uninstall-autostart` para quitar el arranque al iniciar sesión, `--autostart-status` para consultarlo y `--install-autostart --window` para arrancar con ventana. Un [Hub aislado](docs/ISOLATION.md) usa un `--port` y `--data-dir` propios (`HOARD_HUB_PORT` y `HOARD_HUB_DATA_DIR`) y funciona sin ventana. Consulta las demás opciones en la [referencia del Hub](docs/HUB.md). `GET /api/health` identifica el servicio, `GET /api/config` muestra su configuración y `GET /api/apps` y `GET /api/apps/<id>/status` devuelven el estado de las apps.

Para omitir las consultas automáticas de salud local de algunas apps, añade `"directory_health_excluded_apps": ["app-de-ejemplo"]` en `data/hub.json`. El Hub lee esta lista al arrancar. Está vacía de forma predeterminada. Usa los identificadores del directorio. Las apps siguen visibles, y en la API aparecen con `health_check_excluded: true` y sin hora de comprobación. La salud local figura como desconocida. Las acciones explícitas y el comprobador de enlaces de la familia tienen sus propios ajustes.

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
- El repositorio incluye un `faustus-plugin.json`, así que Faustus adopta el Hub como cualquier otra app. Su bloque `skills` nombra los procedimientos de la biblioteca de skills de la familia que encajan con el Hub. `hub_skills_library` con una consulta lista además, en `bank`, lo que el banco de skills de la familia tiene de otras fuentes para las mismas palabras mientras esa app esté arrancada.
- Descubre las herramientas del Hub con `tools/list` de MCP o con `GET /api/agent/tools` autenticado. Llámalas mediante `POST /api/agent/call` o `POST /api/agent/tools/<name>`, y consulta un esquema individual con `GET /api/agent/tools/<name>`. Una herramienta de app con el prefijo de su app (`darwin_find`, `coase_status`) se llama igual: el Hub la envía a esa app como lo haría `hub_call_app` (para escribir, pasa `reason` en los argumentos). Las que no llevan el prefijo de su app (`family_delivery_get`) siguen necesitando `hub_call_app` con la app indicada. Usa el token bearer del Hub (`data/mcp-token` por defecto). Para stdio, ejecuta `python -m hoard_link.hub.mcp`. El catálogo se puede consultar sin Hub en marcha. Las llamadas pueden arrancar bajo demanda un Hub local sin ventana, salvo con `HOARD_HUB_AUTOSTART=0`. `HOARD_HUB_URL` fija el destino del puente y `HOARD_HUB_TOKEN_FILE` indica el fichero del token. Consulta `hub.cmd` y los ejemplos HTTP en la [referencia de comandos para agentes](docs/worker-cli.md), con el catálogo de cada app en `GET /api/apps/<id>/tools` y las llamadas en `POST /api/apps/<id>/call`.
- Ejemplos de herramientas MCP: apps y perfiles (`hub_list_apps`, `hub_start_app`, `hub_stop_all`, `hub_profile_*`, `hub_keep_alive_status`, `hub_keep_alive_set`, `hub_restore_status`, `hub_restore_apps`), GPU y carriles (`hub_lease_*`, `hub_lane_*`), instancias y capa de familia (`hub_instance_*`, `hub_events`, `hub_rule_*`, `hub_job_*`, `hub_backup_*`, `hub_family_audit`, `hub_app_tools`, `hub_call_app`), repos (`hub_repos`, `hub_repo_*`), modelos y colocación (`hub_link_status`, `hub_link_chat`, `hub_placement_*`), descubrimiento (`hub_fleet_status`, `hub_capability_find`, `hub_services_status`, `hub_programs`, `hub_link_check`, `hub_knowledge_scan`, `hub_knowledge_status`, `hub_today_home`, `hub_open_uri`, `hub_describe_uri`, `hub_compiled_ui_status`, `hub_mcp_apps`), correo (`hub_mail_accounts`, `hub_mail_compose`), producción (`hub_station_catalog`, `hub_station_drafts`, `hub_proxy_check`, `hub_modules`, `hub_module_set`, `hub_piece_validate`) y el Ágora (`hub_agora_*`). `scripts/agora.py` es el cliente de línea de comandos del Ágora; sus órdenes `remember`, `recall` y `forget` permiten a cualquier agente guardar notas duraderas en la memoria central (Mopple) por ámbito (ver `docs/AGORA.md`).
- La ventana del propio Hub lleva el panel copiloto compartido de Faustus.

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
