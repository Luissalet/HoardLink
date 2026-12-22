/* Hoard Hub: the words of the family in Spanish and English, once for every screen: what kind of thing an address names,
   where in it (a page, a line, a minute) and what happened to it. Anything not listed is shown as its app wrote it, with
   its dashes as spaces. `node words.js` runs it without a page (tests). */
(() => {
  'use strict';
  // kind: 'Spanish|English|gender', and the plurals that adding s (or es) does not make.
  const KINDS = {
    account: 'cuenta|account|f', activity: 'actividad|activity|f', agenda: 'agenda|diary|f', album: 'álbum|album|m|álbumes', alias: 'alias|alias|m|alias|aliases', anchor: 'referencia|anchor|f',
    anomaly: 'anomalía|anomaly|f', answer: 'respuesta|answer|f', app: 'aplicación|application|f', appliance: 'aparato|appliance|m', arena: 'arena|arena|f', article: 'artículo|article|m', artifact: 'resultado|artifact|m', asset: 'recurso|asset|m',
    backup: 'copia|backup|f', battle: 'combate|battle|m', biography: 'biografía|biography|f', birthday: 'cumpleaños|birthday|m|cumpleaños', board: 'tablero|board|m', 'board-revision': 'versión de tablero|board version|f|versiones de tablero|board versions',
    'brief-run': 'encargo|brief|m', build: 'compilación|build|f', capture: 'captura|capture|f', card: 'tarjeta|card|f', case: 'caso|case|m', catalog: 'catálogo|catalogue|m', 'catalog-game': 'juego del catálogo|catalogue game|m|juegos del catálogo|catalogue games',
    category: 'categoría|category|f', chapter: 'capítulo|chapter|m', character: 'personaje|character|m', chart: 'gráfico|chart|m', chat: 'chat|chat|m', citation: 'cita|quotation|f', claim: 'afirmación|claim|f', clip: 'clip|clip|m',
    codex: 'códice|codex|m', collection: 'colección|collection|f', commitment: 'compromiso|commitment|m', comparison: 'comparación|comparison|f', component: 'componente|component|m', concept: 'concepto|concept|m',
    configuration: 'configuración|configuration|f', container: 'recipiente|container|m', context: 'contexto|context|m', 'context-item': 'contexto|context|m', conversation: 'conversación|conversation|f', crm: 'cliente|client|m', cup: 'copa|cup|f',
    dashboard: 'panel|dashboard|m', dataset: 'conjunto de datos|dataset|m|conjuntos de datos', 'dataset-version': 'versión de datos|data version|f|versiones de datos|data versions', day: 'día|day|m', deadline: 'plazo|deadline|m',
    decision: 'decisión|decision|f', deck: 'presentación|presentation|f', deliverable: 'entrega|deliverable|f', delivery: 'entrega|delivery|f', design: 'diseño|design|m', miniapp: 'miniapp|mini app|f', desktop: 'escritorio|desktop|m', diagram: 'diagrama|diagram|m',
    digest: 'resumen|digest|m|resúmenes', docset: 'documentación|documentation|f|documentaciones|documentation sets', document: 'documento|document|m', dossier: 'expediente|dossier|m', engagement: 'campaña|engagement|f', entity: 'entidad|entity|f',
    event: 'evento|event|m', evidence: 'prueba|piece of evidence|f|pruebas|pieces of evidence', exam: 'examen|exam|m|exámenes', example: 'ejemplo|example|m', excerpt: 'fragmento|excerpt|m', export: 'exportación|export|f', fact: 'dato|fact|m',
    fault: 'avería|fault|f', figure: 'figura|figure|f', file: 'fichero|file|m', folder: 'carpeta|folder|f', 'font-pairing': 'pareja de letras|font pairing|f|parejas de letras', game: 'juego|game|m', 'game-run': 'partida|run|f', gap: 'hueco|gap|m', generation: 'generación|generation|f',
    gift: 'regalo|gift|m', guide: 'guía|guide|f', gym: 'gimnasio|gym|m', highlight: 'subrayado|highlight|m', history: 'historial|history entry|m|historiales|history entries', home: 'casa|home|f', hypothesis: 'hipótesis|hypothesis|f|hipótesis|hypotheses',
    idea: 'idea|idea|f', import: 'importación|import|f', incident: 'incidencia|incident|f', interaction: 'contacto|interaction|m', investigation: 'investigación|investigation|f', invoice: 'factura|invoice|f', item: 'objeto|item|m', job: 'trabajo|job|m', kit: 'kit|kit|m',
    label: 'etiqueta|label|f', launch: 'lanzamiento|launch|m', league: 'liga|league|f', lesson: 'lección|lesson|f', letter: 'carta|letter|f', library: 'biblioteca|library|f', link: 'enlace|link|m', list: 'lista|list|f', loan: 'préstamo|loan|m', location: 'lugar|place|m',
    mail: 'correo|email|m', maintenance: 'mantenimiento|maintenance|m|mantenimientos|maintenance jobs', map: 'mapa|map|m', mass: 'cálculo de peso|weight estimate|m|cálculos de peso', material: 'material|material|m', matrix: 'matriz|matrix|f|matrices|matrices', meeting: 'reunión|meeting|f',
    memory: 'recuerdo|memory|m', menu: 'menú|menu|m|menús', 'menu-day': 'menú del día|day menu|m|menús del día', 'menu-purchase': 'compra del menú|menu shopping|f|compras del menú', message: 'mensaje|message|m', minutes: 'acta|minutes|f|actas|minutes',
    model: 'modelo|model|m', 'model-listing': 'ficha de modelo|model listing|f|fichas de modelo', mode: 'modo|mode|m', moment: 'momento|moment|m', month: 'mes|month|m', node: 'nodo|node|m', note: 'nota|note|f', order: 'pedido|order|m', outline: 'esquema|outline|m',
    page: 'página|page|f', palette: 'paleta|palette|f', pantry: 'despensa|pantry|f', 'pantry-item': 'producto de la despensa|pantry item|m|productos de la despensa', 'pantry-place': 'sitio de la despensa|pantry place|m|sitios de la despensa', part: 'pieza|part|f',
    person: 'persona|person|f|personas|people', piece: 'pieza|piece|f', 'person-date': 'fecha señalada|special date|f|fechas señaladas', persona: 'personalidad|persona|f', photo: 'foto|photo|f', picture: 'imagen|picture|f|imágenes', place: 'lugar|place|m', plan: 'plan|plan|m',
    portfolio: 'cartera|portfolio|f', post: 'publicación|post|f', 'price-history': 'historial de precio|price history|m|historiales de precio', procedure: 'procedimiento|procedure|m', product: 'producto|product|m', production: 'producción|production|f',
    project: 'proyecto|project|m', proposal: 'propuesta|proposal|f', purchase: 'compra|purchase|f', question: 'pregunta|question|f', quote: 'cita|quotation|f', reading: 'lectura|reading|f', 'reading-list': 'lista de lectura|reading list|f|listas de lectura',
    receivable: 'cobro pendiente|receivable|m|cobros pendientes', recipe: 'receta|recipe|f', 'recipe-draft': 'borrador de receta|recipe draft|m|borradores de receta', record: 'registro|record|m', recording: 'grabación|recording|f', reference: 'referencia|reference|f',
    relationship: 'relación|relationship|f', reminder: 'recordatorio|reminder|m', render: 'imagen final|render|f|imágenes finales', report: 'informe|report|m', reservation: 'reserva|reservation|f', restock: 'reposición|restock|f', result: 'resultado|result|m',
    review: 'revisión|review|f', room: 'habitación|room|f', round: 'ronda|round|f', rule: 'regla|rule|f', run: 'ejecución|run|f', 'sale-batch': 'lote de venta|sale batch|m|lotes de venta', scenario: 'escenario|scenario|m', scene: 'escena|scene|f', search: 'búsqueda|search|f',
    segment: 'tramo|segment|m', selection: 'selección|selection|f', series: 'serie|series|f|series|series', service: 'servicio|service|m', serving: 'modelo servido|served model|m|modelos servidos', session: 'sesión|session|f', shipment: 'envío|shipment|m', shopping: 'compra|shopping list|f',
    silhouette: 'silueta|silhouette|f', site: 'sitio|site|m', skill: 'habilidad|skill|f', slide: 'diapositiva|slide|f', slides: 'diapositiva|slide|f', snapshot: 'instantánea|snapshot|f', song: 'canción|song|f', source: 'fuente|source|f', space: 'espacio|space|m',
    'statement-close': 'cierre de cuenta|statement close|m|cierres de cuenta', story: 'historia|story|f', storyboard: 'guion gráfico|storyboard|m|guiones gráficos', studio: 'estudio|studio|m', style: 'estilo|style|m', subject: 'asignatura|subject|f',
    submission: 'envío|submission|m', subscription: 'suscripción|subscription|f', suite: 'batería de pruebas|test suite|f|baterías de pruebas', target: 'objetivo|target|m', task: 'tarea|task|f', term: 'término|term|m', terrain: 'terreno|terrain|m',
    theme: 'tema|theme|m', thesis: 'tesis|thesis|f|tesis|theses', ticket: 'incidencia|ticket|f', timeline: 'línea de tiempo|timeline|f|líneas de tiempo', topic: 'tema|topic|m', tournament: 'torneo|tournament|m', trainer: 'entrenador|trainer|m', transcript: 'transcripción|transcript|f', trial: 'prueba|trial|f',
    trip: 'viaje|trip|m', turn: 'turno|turn|m', twin: 'gemelo|twin|m', tx: 'movimiento|transaction|m', version: 'versión|version|f', video: 'vídeo|video|m', watch: 'vigilancia|watch|f|vigilancias|watches', warranty: 'garantía|warranty|f', watcher: 'vigilante|watcher|m', website: 'web|website|f', workflow: 'flujo|flow|m',
    workbook: 'cuaderno|workbook|m', world: 'mundo|world|m', writing: 'escrito|writing|m',
    'agent-campaign': 'campaña de agentes|agent campaign|f|campañas de agentes', 'capture-source': 'fuente de captura|capture source|f|fuentes de captura', check: 'contraste|fact check|m', copy: 'ejemplar|copy|m',
    cover: 'carta de presentación|cover letter|f|cartas de presentación', cut: 'figura en piezas|figure in parts|f|figuras en piezas|figures in parts', cv: 'CV|CV|m|CV|CVs',
    'decision-example': 'ejemplo de decisión|decision example|m|ejemplos de decisión', 'decision-trial': 'prueba de decisión|decision trial|f|pruebas de decisión', 'design-system': 'sistema de diseño|design system|m|sistemas de diseño',
    'guided-rehearsal': 'ensayo guiado|guided rehearsal|m|ensayos guiados', migration: 'migración|migration|f', motion: 'pieza en movimiento|motion piece|f|piezas en movimiento', notebook: 'cuaderno|notebook|m', play: 'partida|game|f',
    print: 'impresión|print|f', 'print-item': 'pieza en la cola|queued piece|f|piezas en la cola', 'rag-run': 'prueba de búsqueda|retrieval run|f|pruebas de búsqueda', 'rag-set': 'batería de búsqueda|retrieval set|f|baterías de búsqueda',
    rehearsal: 'ensayo|rehearsal|m', relief: 'maqueta|relief model|f', 'saved-dashboard': 'panel|dashboard|m', scan: 'escaneo|scan|m', seed: 'semilla|seed|f', 'source-reference': 'referencia|reference|f',
    'speech-run': 'prueba de voz|speech run|f|pruebas de voz', 'studio-project': 'proyecto|project|m', suit: 'traje|suit|m', 'suit-evaluation': 'evaluación de traje|suit evaluation|f|evaluaciones de traje',
    teacherexam: 'examen para clase|class exam|m|exámenes para clase', translation: 'traducción|translation|f', 'video-run': 'prueba de vídeo|video run|f|pruebas de vídeo', voice: 'voz|voice|f', 'web-run': 'prueba de web|web run|f|pruebas de web',
  };
  // What happened, by the last word of an event's name: Spanish without its ending ('añadid' + o / a / os / as), or whole.
  const DONE = {
    added: 'añadid|added', created: 'cread|created', saved: 'guardad|saved', new: 'nuev|new', updated: 'cambiad|changed', changed: 'cambiad|changed', edited: 'cambiad|changed', deleted: 'borrad|deleted', removed: 'quitad|removed',
    done: 'terminad|finished', completed: 'terminad|finished', finished: 'terminad|finished', ready: 'list|ready', received: 'recibid|received', arrived: 'llegad|arrived', sent: 'enviad|sent', delivered: 'entregad|delivered',
    published: 'publicad|published', imported: 'importad|imported', exported: 'exportad|exported', generated: 'generad|generated', failed: 'fallid|failed', cancelled: 'cancelad|cancelled', archived: 'archivad|archived', moved: 'movid|moved',
    planned: 'planificad|planned', scheduled: 'programad|scheduled', opened: 'abiert|opened', closed: 'cerrad|closed', read: 'leíd|read', noted: 'apuntad|noted', reviewed: 'revisad|reviewed', restored: 'recuperad|restored', matched: 'encontrad|matched',
    started: 'empezad|started', stopped: 'parad|stopped', linked: 'enlazad|linked', converted: 'convertid|converted', paid: 'pagad|paid', overdue: '=con retraso|overdue', due: '=para hoy|due', upcoming: '=por delante|coming up', expiring: '=a punto de caducar|about to expire',
    withdrawn: 'retirad|withdrawn', invalidated: 'descartad|ruled out', evaluated: 'evaluad|evaluated', ran: 'ejecutad|run', applied: 'aplicad|applied', ended: 'terminad|finished', waiting: '=en espera|waiting',
    placed: 'colocad|placed', kept: 'conservad|kept', found: 'encontrad|found', fixed: 'arreglad|fixed', reported: 'apuntad|reported', undone: 'deshech|undone', returned: 'devuelt|returned', bought: 'comprad|bought',
    installed: 'instalad|installed', decided: 'decidid|decided', won: 'ganad|won', lost: 'perdid|lost', played: 'jugad|played', paused: '=en pausa|paused', wrote: 'escrit|written', written: 'escrit|written',
    'app.started': 'arrancad|started', 'service.started': 'arrancad|started',
  };
  const PLACES = [
    [/^(?:page|pag|pg|p)\s*[:.#]?\s*(\d+)$/i, 'página $1', 'page $1'],
    [/^(?:line|l)\s*[:.#]?\s*(\d+)$/i, 'línea $1', 'line $1'],
    [/^(?:line|l)\s*[:.#]?\s*(\d+)\s*-\s*(\d+)$/i, 'líneas $1 a $2', 'lines $1 to $2'],
    [/^(?:chunk|part|c)\s*[:.#]?\s*(\d+)$/i, 'fragmento $1', 'fragment $1'],
    [/^(?:section|sec)\s*[:.#]\s*(.+)$/i, 'sección $1', 'section $1'],
    [/^(?:slide|s)\s*[:.#]\s*(\d+)$/i, 'diapositiva $1', 'slide $1'],
    [/^v(\d+)$/i, 'versión $1', 'version $1'],
  ];
  const spoken = () => {
    const page = typeof document === 'undefined' ? '' : window.HubFacets?.ctx?.lang?.() || document.documentElement.lang;
    return String(page || 'es').toLowerCase().startsWith('en') ? 1 : 0;
  };
  const known = (table, key) => (Object.hasOwn(table, key) ? table[key].split('|') : null);
  const plain = (word) => String(word || '').replace(/[-_]+/g, ' ');
  function plural(word, english) {
    if (english) return /[^aeiou]y$/.test(word) ? word.slice(0, -1) + 'ies' : /(?:s|x|ch|sh)$/.test(word) ? word + 'es' : word + 's';
    if (/[aeiouáéó]$/.test(word)) return word + 's';
    const bare = word.replace(/([áéíóú])([ns])$/, (_, vowel, end) => 'aeiou'['áéíóú'.indexOf(vowel)] + end);
    return bare.replace(/z$/, 'c') + 'es';
  }
  /** kind('document') → 'documento'; kind('document', 2) → '2 documentos'. */
  function kind(name, count, lang = spoken()) {
    const id = String(name || '').toLowerCase().replace(/[\s_]+/g, '-');
    const row = known(KINDS, id) || known(KINDS, id.split('-').at(-1));      // a compound nobody has words for yet: what it is, without its surname
    const one = row ? row[lang] : plain(name);
    if (count === undefined || count === null) return one;
    const many = row ? row[3 + lang] || plural(one, lang) : one;
    const n = Number(count).toLocaleString(lang ? 'en-GB' : 'es-ES');
    return `${n} ${Number(count) === 1 ? one : many}`;
  }
  /** where('page:3') → 'página 3'; a locator nobody has words for stays as it is. */
  function where(locator, lang = spoken()) {
    const text = String(locator || '').trim();
    const time = /^(?:t|time)\s*[:=]\s*(\d+)(?:\.\d+)?s?$/i.exec(text);
    if (time) return `${lang ? 'at' : 'minuto'} ${Math.floor(time[1] / 60)}:${String(time[1] % 60).padStart(2, '0')}`;
    const rule = PLACES.find(([shape]) => shape.test(text));
    return rule ? text.replace(rule[0], rule[1 + lang]) : text;
  }
  /** event('kafka.document.added', 3) → '3 documentos añadidos'; '' when the event has no words. */
  function event(name, count = 1, lang = spoken()) {
    const parts = String(name || '').toLowerCase().split('.');
    const verb = parts.at(-1), thing = parts.at(-2) === 'run' && ['won', 'lost'].includes(verb) ? 'game-run' : parts.at(-2);
    const done = known(DONE, `${thing}.${verb}`) || known(DONE, verb);
    if (!done || !thing || !known(KINDS, thing)) return '';
    if (lang) return `${kind(thing, count, 1)} ${done[1]}`;
    const gender = known(KINDS, thing)[2];
    const how = done[0].startsWith('=') ? done[0].slice(1) : done[0] + (gender === 'f' ? 'a' : 'o') + (Number(count) === 1 ? '' : 's');
    return `${kind(thing, count, 0)} ${how}`;
  }
  const words = {kind, where, event};
  if (typeof window !== 'undefined') window.HubWords = words;
  if (typeof module !== 'undefined') module.exports = words;
})();
