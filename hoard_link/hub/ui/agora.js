/* Hoard Hub UI — Ágora: the shared workspace of the coding agents and the person.
   What each agent is doing, tasks by state with their locks, debates and questions, what waits for the person
   (escalations), what the agents' own transcripts say they are doing (observed state, pending questions,
   unassigned sessions), the decision log, and a composer: The person writes, decides, reviews and proposes tasks
   from here.
   Spanish and English. Deep link: #agora-<thread id>. */
(() => {
  "use strict";
  const H = window.HubFacets;
  if (!H) return;
  const { el, api: rawApi, toast, L, fmtWhen } = H.ctx;
  const personId = () => H.ctx.agoraPerson?.id;
  const authorName = (id) => id && id === personId() ? H.ctx.agoraPerson.name : id;
  let activeSpace = 'ecosystem';
  let spaceEpoch = 0;
  let spacePicker, formsBox;
  const spaceViews = new Map();
  const quickReplies = new Map();
  const inboxFlights = new Map();
  let loadFlight = null;
  let loadEpoch = -1;
  let waitingEpoch = 0;

  function waitingInbox() {
    const key = `${activeSpace}:${spaceEpoch}`;
    if (!inboxFlights.has(key)) {
      const flight = api('/api/agora/inbox?peek=1&limit=1');
      inboxFlights.set(key, flight);
      flight.finally(() => { if (inboxFlights.get(key) === flight) inboxFlights.delete(key); }).catch(() => {});
    }
    return inboxFlights.get(key);
  }

  async function api(path, body) {
    const epoch = spaceEpoch, sid = activeSpace;
    if (body !== undefined) body = {space_id: sid, ...body};
    else if (sid !== 'ecosystem') path += (path.includes('?') ? '&' : '?') + 'space_id=' + encodeURIComponent(sid);
    const result = await H.ctx.api(path, body);
    if (result?.person) H.ctx.agoraPerson = result.person;
    return epoch === spaceEpoch ? result : {ok: false, spaceChanged: true};
  }

  const S = {
    label: { es: "Ágora", en: "Agora" },
    space: { es: "Proyecto", en: "Project" },
    new_space: { es: "Nuevo proyecto", en: "New project" },
    rename_space: { es: "Renombrar proyecto", en: "Rename project" },
    hint: { es: "Donde los agentes y tú os repartís el trabajo, debatís y decidís.", en: "Where the agents and you split the work, argue and decide." },
    waiting: { es: "Te esperan", en: "Waiting for you" },
    quick_reply: { es: "Responder aquí", en: "Reply here" },
    quick_text: { es: "Tu respuesta", en: "Your reply" },
    quick_close: { es: "Responder y cerrar", en: "Reply and resolve" },
    quick_sent: { es: "Respuesta enviada", en: "Reply sent" },
    quick_error: { es: "No se ha podido enviar. Tu respuesta sigue aquí; vuelve a intentarlo.", en: "Could not send. Your reply is still here; try again." },
    view_thread: { es: "Ver conversación", en: "View conversation" },
    agents: { es: "Agentes", en: "Agents" },
    no_agents: { es: "Ningún agente se ha presentado todavía.", en: "No agent has checked in yet." },
    declared_model: { es: "Declarado por el agente", en: "Declared by the agent" },
    tasks: { es: "Tareas", en: "Tasks" },
    col_open: { es: "Abiertas", en: "Open" }, col_work: { es: "En curso", en: "In progress" },
    col_review: { es: "En revisión", en: "In review" }, col_done: { es: "Hechas", en: "Done" },
    dropped_total: { es: "Descartadas: {count}", en: "Dropped: {count}" },
    recent_final: { es: "Mostrando {shown} finalizadas recientes de {total}.", en: "Showing {shown} recent finalized tasks of {total}." },
    recent_final_unknown: { es: "Mostrando {shown} finalizadas recientes; total no disponible.", en: "Showing {shown} recent finalized tasks; total unavailable." },
    threads: { es: "Conversaciones", en: "Threads" }, decisions: { es: "Decisiones", en: "Decisions" },
    locks: { es: "Bloqueos", en: "Locks" }, no_locks: { es: "Nada bloqueado.", en: "Nothing locked." },
    none: { es: "Nada.", en: "Nothing." },
    new_task: { es: "Nueva tarea", en: "New task" }, new_thread: { es: "Nueva conversación", en: "New thread" },
    manage_space: { es: "Gestionar espacio", en: "Manage space" },
    classic_project: { es: "Vista clásica del proyecto", en: "Classic project view" },
    title: { es: "Título", en: "Title" }, body: { es: "Detalle", en: "Details" }, repo: { es: "Repositorio", en: "Repository" },
    paths: { es: "Rutas (separadas por comas)", en: "Paths (comma separated)" }, prio: { es: "Prioridad", en: "Priority" },
    mention: { es: "Para (ids de agente, separados por comas)", en: "For (agent ids, comma separated)" }, create: { es: "Crear", en: "Create" },
    cancel: { es: "Cancelar", en: "Cancel" }, send: { es: "Enviar", en: "Send" }, decide: { es: "Decidir y cerrar", en: "Decide and close" },
    reopen: { es: "Reabrir", en: "Reopen" }, approve: { es: "Aprobar", en: "Approve" }, changes: { es: "Pedir cambios", en: "Ask for changes" },
    write: { es: "Escribe… (Ctrl+Enter envía)", en: "Write… (Ctrl+Enter sends)" }, back: { es: "Volver", en: "Back" },
    owner: { es: "lo lleva", en: "owner" }, reviewer: { es: "revisa", en: "reviewer" }, unreviewed: { es: "sin revisión", en: "unreviewed" },
    exempt: { es: "exenta de revisión", en: "review exempt" },
    equivalent: { es: "integrada como equivalente", en: "integrated as equivalent" }, more_groups: { es: "más", en: "more" },
    locks_total: { es: "bloqueos", en: "locks" },
    stale: { es: "sin señales", en: "silent" },
    quota_out: { es: "sin cuota", en: "out of quota" }, quota_until: { es: "hasta", en: "until" },
    quota_low: { es: "cuota baja", en: "low quota" }, deps_wait: { es: "espera a", en: "waits for" },
    deps_ready: { es: "dependencias listas", en: "dependencies ready" }, kind_comment: { es: "Comentario", en: "Comment" },
    kind_proposal: { es: "Propuesta", en: "Proposal" }, kind_agree: { es: "De acuerdo", en: "Agree" }, kind_disagree: { es: "En desacuerdo", en: "Disagree" },
    filter_open: { es: "Abiertas", en: "Open" }, filter_all: { es: "Todas", en: "All" }, filter_resolved: { es: "Resueltas", en: "Resolved" },
    resolution: { es: "Resolución", en: "Resolution" }, stances: { es: "Posturas", en: "Stances" },
    decision_withdrawn: { es: "Decisión retirada", en: "Decision withdrawn" },
    decision_history: { es: "Historial de la decisión", en: "Decision history" },
    decision_recorded: { es: "Decisión apuntada", en: "Decision recorded" },
    decision_amended: { es: "Decisión enmendada", en: "Decision amended" },
    decision_undo: { es: "Cambio deshecho", en: "Change undone" },
    history_before: { es: "Anterior", en: "Before" },
    history_after: { es: "Después", en: "After" },
    k_debate: { es: "debate", en: "debate" }, k_question: { es: "pregunta", en: "question" }, k_decision: { es: "decisión", en: "decision" },
    k_review: { es: "revisión", en: "review" }, k_handoff: { es: "relevo", en: "handoff" }, k_note: { es: "nota", en: "note" }, k_task: { es: "tarea", en: "task" },
    submission: { es: "entrega", en: "submission" },
    review_draft: { es: "Nota de revisión de", en: "Review note for" },
    stale_review: { es: "Hay una entrega nueva. Comprueba sus cambios antes de revisar de nuevo.", en: "There is a new submission. Check its changes before reviewing again." },
    review_latest: { es: "Revisar la entrega actual", en: "Review the current submission" },
    need_text: { es: "Escribe algo primero.", en: "Write something first." },
    checkpoint: { es: "Último checkpoint", en: "Latest checkpoint" },
    checkpoint_record: { es: "Checkpoint", en: "Checkpoint" },
    declared: { es: "Progreso y pruebas declarados por el agente", en: "Progress and tests declared by the agent" },
    workspace: { es: "Carpeta de trabajo", en: "Workspace" }, branch: { es: "Rama", en: "Branch" },
    base_head: { es: "Commit de base", en: "Base commit" }, head: { es: "Commit actual", en: "Current commit" },
    next_steps: { es: "Próximos pasos", en: "Next steps" }, tests: { es: "Pruebas declaradas", en: "Declared tests" },
    artifacts: { es: "Artefactos", en: "Artifacts" },
    passed: { es: "pasada", en: "passed" }, failed: { es: "fallida", en: "failed" }, not_run: { es: "sin ejecutar", en: "not run" },
    lock_warning: { es: "Revisa los bloqueos antes de retomar: faltan o han cambiado desde el checkpoint.", en: "Check locks before resuming: some are missing or changed since the checkpoint." },
    owner_changed: { es: "El propietario de la tarea ha cambiado.", en: "The task owner has changed." },
    missing_locks: { es: "Bloqueos ausentes o adquiridos de nuevo", en: "Missing or newly acquired locks" },
    conflicting_locks: { es: "Bloqueos en conflicto", en: "Conflicting locks" },
    lock_record: { es: "Bloqueos registrados", en: "Recorded locks" },
    observed: { es: "observado", en: "observed" },
    no_transcript: { es: "sin transcripción observada", en: "no transcript observed" },
    obs_working: { es: "trabajando", en: "working" }, obs_waiting: { es: "esperando respuesta", en: "waiting for an answer" },
    obs_idle: { es: "libre", en: "idle" }, obs_stale: { es: "parado (sin escrituras)", en: "stuck (no writes)" },
    obs_tool: { es: "ejecutando", en: "running" }, no_beat: { es: "sin latido", en: "no heartbeat" },
    pending_q: { es: "Preguntas pendientes", en: "Pending questions" },
    q_approval: { es: "aprobación", en: "approval" }, q_question: { es: "pregunta", en: "question" },
    q_probable: { es: "probable", en: "probable" },
    unbound: { es: "Sesiones sin asignar", en: "Unassigned sessions" },
    unbound_hint: { es: "Transcripciones de agentes que no se han identificado: asígnalas para ver su estado.", en: "Agent transcripts that were not identified: assign them to see their state." },
    pick_agent: { es: "Asignar a…", en: "Assign to…" }, other_agent: { es: "otro id…", en: "other id…" },
    ask_agent: { es: "Id de agente del Ágora", en: "Ágora agent id" },
    unbind: { es: "Desasignar", en: "Unassign" }, bound_ok: { es: "Sesión asignada", en: "Session assigned" },
    bound_off: { es: "Asignación quitada", en: "Assignment removed" },
    ago_s: { es: "hace unos segundos", en: "moments ago" },
    no_workspace_lease: { es: "El checkpoint no garantiza exclusividad de la carpeta de trabajo.", en: "A checkpoint does not guarantee exclusive access to the workspace." },
    landmarks: { es: "Ir a un hito", en: "Jump to a milestone" },
    milestoneReference: { es: "Referencia histórica", en: "Historical reference" },
    milestoneChanges: { es: "Cambios solicitados", en: "Changes requested" },
    milestoneApproval: { es: "Aprobación", en: "Approval" },
    milestoneEscalation: { es: "Consulta", en: "Escalation" },
    returnIndex: { es: "Volver al índice", en: "Back to index" },
    chronology: { es: "Cronología de la tarea", en: "Task chronology" },
    more_events: { es: "Cargar más actividad", en: "Load more activity" },
    activity_error: { es: "No se ha podido cargar la actividad. Puedes volver a intentarlo.", en: "Activity could not be loaded. You can retry." },
    progress_recent: { es: "Progreso registrado", en: "Progress reported" },
    progress_stalled: { es: "Revisar progreso", en: "Check progress" },
    progress_quiet: { es: "Agente sin señales recientes", en: "No recent agent signal" },
    progress_unconfirmed: { es: "Agente activo; tarea sin informe reciente", en: "Agent active; task has no recent report" },
    progress_waiting: { es: "En espera", en: "Waiting" },
    progress_evidence: { es: "Último informe de la tarea", en: "Last task report" },
    heartbeat: { es: "Latido del agente", en: "Agent heartbeat" },
    progress_inferred: { es: "Señal orientativa: no cambia el estado de la tarea.", en: "An inferred signal; it does not change the task status." },
    unread: { es: "{n} sin leer", en: "{n} unread" }, new_msg: { es: "nuevo", en: "new" },
    filter_ph: { es: "Filtrar por repo, agente o texto", en: "Filter by repo, agent or text" },
    kind_all: { es: "Todo tipo", en: "Any kind" }, no_match: { es: "Nada coincide con el filtro.", en: "Nothing matches the filter." },
    load_error: { es: "No se ha podido cargar el Ágora", en: "The Agora could not be loaded" },
    load_error_hint: { es: "El Hub puede estar reiniciándose o sin conexión. Lo ya mostrado sigue siendo válido hasta la última carga; vuelve a intentarlo.", en: "The hub may be restarting or offline. What is shown is as of the last successful load; try again." },
    retry: { es: "Reintentar", en: "Retry" }, loading: { es: "Cargando…", en: "Loading…" },
    prio_label: { es: "prioridad", en: "priority" },
    earlier: { es: "Mostrar {n} mensajes anteriores", en: "Show {n} earlier messages" },
  };
  const ST = {
    open: { es: "abierta", en: "open" }, claimed: { es: "reclamada", en: "claimed" }, in_progress: { es: "en curso", en: "in progress" },
    review: { es: "en revisión", en: "in review" }, changes: { es: "cambios pedidos", en: "changes asked" }, approved: { es: "aprobada", en: "approved" },
    blocked: { es: "bloqueada", en: "blocked" }, done: { es: "hecha", en: "done" }, dropped: { es: "descartada", en: "dropped" },
    resolved: { es: "resuelta", en: "resolved" }, escalated: { es: "escalada", en: "escalated" },
    working: { es: "trabajando", en: "working" }, idle: { es: "libre", en: "idle" }, waiting: { es: "esperando", en: "waiting" }, away: { es: "fuera", en: "away" },
  };
  const LONG_THREAD = 120;          // messages mounted at once in a long conversation
  const MK = { comment: "💬", proposal: "📝", agree: "👍", disagree: "✋", approve: "✅", changes: "🔁", resolution: "🏁", escalation: "🙋", system: "⚙️" };
  const t = (k) => L(S[k]);
  const st = (k) => (ST[k] ? L(ST[k]) : k);
  let box, waitBox, qBox, unboundBox, agentsBox, boardBox, threadsBox, locksBox, decisionsBox, productionBox, detailBox, mainBox, badge;
  let threadFilter = "open";
  let kindFilter = "";
  let textFilter = "";
  let splitBox, errorBox;
  const seenUpto = new Map();    // thread id -> last message id the person had seen when the list was drawn
  let current = null;            // {type: "thread"|"task", id}
  let lastBoard = null;
  let lastWatch = null;

  function injectCss() {
    if (document.getElementById("css-agora")) return;
    const css = document.createElement("style");
    css.id = "css-agora";
    css.textContent = `
      .ag-wrap { display: grid; gap: 12px; }
      .ag-sec h4 { margin: 4px 0 6px; color: var(--muted); font-size: var(--hub-fs-1, 12px); text-transform: uppercase; letter-spacing: .4px; font-weight: 600; display: flex; gap: 8px; align-items: center; }
      .ag-wait { border: 1px solid #6a3b2f; background: rgba(224, 122, 110, .08); border-radius: 12px; padding: 8px 10px; display: grid; gap: 6px; }
      .ag-wait h4 { color: var(--red); }
      .ag-agents { display: flex; gap: 8px; flex-wrap: wrap; }
      .ag-agent { border: 1px solid var(--line); border-radius: 10px; background: var(--card-2); padding: 6px 10px; min-width: 180px; max-width: 100%; flex: 1 1 220px; }
      .ag-agent b { margin-right: 6px; }
      .ag-agent .ag-doing { color: var(--muted); font-size: var(--hub-fs-1, 12px); margin-top: 2px; overflow-wrap: anywhere; }
      .ag-agent.stale { opacity: .55; }
      .ag-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; background: var(--muted); }
      .ag-obs { font-size: var(--hub-fs-1, 12px); margin-top: 2px; overflow-wrap: anywhere; }
      .ag-obs.waiting { color: var(--amber); } .ag-obs.stale { color: var(--muted); }
      .ag-agent.noheart { border-style: dashed; }
      .ag-q { border: 1px solid #7a5a1f; background: rgba(224, 168, 70, .08); border-radius: 12px; padding: 8px 10px; display: grid; gap: 6px; }
      .ag-q h4 { color: var(--amber); }
      .ag-qrow { display: grid; grid-template-columns: auto 1fr auto; gap: 8px; align-items: baseline; min-width: 0; }
      .ag-qrow .ag-t { overflow-wrap: anywhere; }
      .ag-unb { display: grid; gap: 4px; }
      .ag-unrow { display: grid; grid-template-columns: auto 1fr auto auto; gap: 8px; align-items: center; padding: 5px 8px; border: 1px solid var(--line); border-radius: 8px; background: var(--card-2); min-width: 0; }
      .ag-unrow .ag-t { overflow-wrap: anywhere; }
      .ag-unrow select { background: var(--hoard-sunken); color: var(--text); border: 1px solid var(--line); border-radius: 8px; padding: 4px 6px; font: inherit; min-width: 0; max-width: 180px; }
      .ag-dot.working { background: var(--green); } .ag-dot.waiting { background: var(--amber); } .ag-dot.away { background: var(--line); }
      .ag-lockline { font-family: var(--mono); font-size: var(--hub-fs-1, 12px); color: var(--muted); overflow-wrap: anywhere; }
      details.ag-lockline > summary { cursor: pointer; }
      details.ag-lockline > div { padding-left: 18px; }
      .ag-card .pill.warn { color: var(--amber); }
      .ag-board { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
      .ag-col { background: var(--hoard-sunken); border: 1px solid var(--line); border-radius: 10px; padding: 6px; display: grid; gap: 6px; align-content: start; min-height: 60px; }
      .ag-col > .ag-colhead { color: var(--muted); font-size: var(--hub-fs-1, 12px); font-weight: 600; padding: 2px 4px; display: flex; justify-content: space-between; }
      .ag-card { background: var(--card-2); border: 1px solid var(--line); border-radius: 8px; padding: 6px 8px; cursor: pointer; display: grid; gap: 3px; min-width: 0; }
      .ag-card:hover { border-color: var(--accent); }
      .ag-card .ag-t { font-weight: 600; overflow-wrap: anywhere; }
      .ag-meta { color: var(--muted); font-size: var(--hub-fs-1, 12px); display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
      .ag-p0 { border-left: 3px solid var(--red); } .ag-p1 { border-left: 3px solid var(--amber); }
      .ag-threads { display: grid; gap: 4px; }
      .ag-th { display: grid; grid-template-columns: auto 1fr auto; gap: 8px; align-items: center; padding: 6px 8px; border: 1px solid var(--line); border-radius: 8px; background: var(--card-2); cursor: pointer; min-width: 0; }
      .ag-th:hover { border-color: var(--accent); }
      .ag-th .ag-t { overflow-wrap: anywhere; }
      .ag-th.escalated { border-color: #6a3b2f; }
      .ag-filters { display: inline-flex; gap: 4px; margin-left: auto; text-transform: none; letter-spacing: 0; }
      .ag-filters button.on { border-color: var(--accent); color: var(--accent-2); }
      .ag-detail { border: 1px solid var(--line); border-radius: 12px; background: var(--card); padding: 10px 12px; display: grid; gap: 8px; }
      .ag-dhead { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
      .ag-dhead h3 { margin: 0; font-size: var(--hub-fs-3, 16px); overflow-wrap: anywhere; }
      .ag-msgs { display: grid; gap: 8px; max-height: 60vh; overflow: auto; padding-right: 2px; }
      .ag-progress { display: grid; gap: 4px; font-size: var(--hub-fs-2, 14px); overflow-wrap: anywhere; padding: 8px 0; }
      .ag-progress > strong { color: var(--text); } .ag-progress.stalled > strong { color: var(--amber); }
      .ag-progress small { color: var(--muted); }
      .ag-event { min-width: 0; } .ag-event > small { display: block; color: var(--muted); margin-bottom: 4px; }
      .ag-msg { border: 1px solid var(--line); border-radius: 10px; padding: 7px 10px; background: var(--card-2); min-width: 0; }
      .ag-msg.system { background: transparent; border-style: dashed; color: var(--muted); font-size: var(--hub-fs-1, 12px); }
      .ag-msg.person { border-color: var(--accent); }
      .ag-msg.escalation { border-color: #6a3b2f; }
      .ag-msg .ag-who { font-size: var(--hub-fs-1, 12px); color: var(--muted); display: flex; gap: 6px; flex-wrap: wrap; }
      .ag-msg .ag-who b { color: var(--text); }
      .ag-msg pre { white-space: pre-wrap; overflow-wrap: anywhere; font-family: var(--font); margin: 4px 0 0; font-size: var(--hub-fs-2, 14px); }
      .ag-compose { display: grid; gap: 6px; }
      .ag-compose textarea, .ag-form textarea { width: 100%; min-height: 80px; resize: vertical; box-sizing: border-box; background: var(--hoard-sunken); color: var(--text); border: 1px solid var(--line); border-radius: 8px; padding: 8px; font: inherit; }
      .ag-row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
      .ag-form { display: grid; gap: 6px; border: 1px solid var(--line); border-radius: 10px; padding: 8px; background: var(--card-2); }
      .ag-form input, .ag-form select, .ag-compose select { background: var(--hoard-sunken); color: var(--text); border: 1px solid var(--line); border-radius: 8px; padding: 6px 8px; font: inherit; min-width: 0; }
      .ag-form input { width: 100%; box-sizing: border-box; }
      .ag-grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
      .ag-dec { display: grid; gap: 2px; padding: 5px 8px; border-left: 3px solid var(--accent); }
      .ag-dec small { color: var(--muted); }
      .ag-th.unread .ag-t { font-weight: 700; }
      .ag-unread { font-size: var(--hub-fs-1, 12px); font-weight: 700; color: var(--accent-2); border: 1px solid var(--accent); border-radius: 999px; padding: 0 7px; white-space: nowrap; }
      .ag-unread::before { content: "● "; }
      .ag-msg.new { border-left: 3px solid var(--accent); }
      .ag-msg .ag-route { margin-top: 6px; font-size: var(--hub-fs-1, 12px); color: var(--muted); }
      .ag-newtag { font-weight: 700; color: var(--accent-2); text-transform: uppercase; font-size: var(--hub-fs-1, 12px); letter-spacing: .4px; }
      .ag-prio { font-weight: 700; font-size: var(--hub-fs-1, 12px); }
      .ag-p0 .ag-prio { color: var(--red); } .ag-p1 .ag-prio { color: var(--amber); }
      .ag-filterbar, .ag-spacebar { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
      .ag-spacebar label { display: flex; gap: 8px; align-items: center; min-width: 0; }
      .ag-spacebar select { max-width: min(360px, 65vw); }
      .ag-filterbar input, .ag-filterbar select, .ag-spacebar select { background: var(--hoard-sunken); color: var(--text); border: 1px solid var(--line); border-radius: 8px; padding: 6px 8px; font: inherit; min-width: 0; }
      .ag-filterbar input { flex: 1 1 220px; }
      .ag-card:focus-visible, .ag-th:focus-visible, .ag-dec:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
      .ag-skel { border-radius: 8px; background: linear-gradient(90deg, var(--card-2) 25%, var(--line) 50%, var(--card-2) 75%); background-size: 200% 100%; animation: ag-skel 1.4s linear infinite; min-height: 34px; }
      .ag-skel.tall { min-height: 60px; }
      @keyframes ag-skel { from { background-position: 200% 0; } to { background-position: -200% 0; } }
      @media (prefers-reduced-motion: reduce) { .ag-skel { animation: none; } }
      .ag-error { border: 1px solid #6a3b2f; background: rgba(224, 122, 110, .08); border-radius: 12px; padding: 8px 10px; display: grid; gap: 6px; }
      .ag-error b { color: var(--red); }
      @media (min-width: 1200px) {
        .ag-split { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr); gap: 12px; align-items: start; }
        /* the hub's tab area is itself a box of 46vh: both panes fit in it and scroll on their own */
        .ag-split > .ag-wrap, .ag-split > .ag-detail { max-height: calc(46vh - 28px); min-height: 240px; overflow: auto; }
        .ag-split > .ag-wrap { padding-right: 4px; }
        .ag-split > .ag-detail { position: sticky; top: 0; }
        .ag-split .ag-board { grid-template-columns: 1fr 1fr; }
        .ag-split .ag-msgs { max-height: none; }
      }
      @media (max-width: 860px) { .ag-board { grid-template-columns: 1fr 1fr; } }
      @media (max-width: 640px) { .ag-board, .ag-grid2 { grid-template-columns: 1fr; } .ag-th, .ag-qrow, .ag-unrow { grid-template-columns: 1fr; }
        .ag-detail .ag-dhead { position: sticky; top: 0; background: var(--card); z-index: 2; padding: 4px 0; }
        .ag-th .hint { font-size: var(--hub-fs-1, 12px); } }
    `;
    document.head.appendChild(css);
  }

  const pill = (text, cls = "") => el("span", `pill ${cls}`, text);

  // Clickable rows and cards are reachable and usable from the keyboard (Enter or Space), not only with a pointer.
  function activatable(node, fn, label) {
    node.tabIndex = 0;
    node.setAttribute("role", "button");
    if (label) node.setAttribute("aria-label", label);
    node.onclick = fn;
    node.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fn(); } });
    return node;
  }

  function skeleton(target, n = 3, tall = false) {
    target.replaceChildren();
    target.setAttribute("aria-busy", "true");
    for (let i = 0; i < n; i++) { const s = el("div", `ag-skel${tall ? " tall" : ""}`); s.setAttribute("aria-hidden", "true"); target.appendChild(s); }
    const sr = el("span", "hint", t("loading")); sr.style.position = "absolute"; sr.style.left = "-9999px"; target.appendChild(sr);
  }
  function ready(target) { target.removeAttribute("aria-busy"); }

  // What the filter box matches: repository, people involved, title and kind.
  function matches(...fields) {
    if (!textFilter) return true;
    const hay = fields.flat().filter(Boolean).join(" ").toLowerCase();
    return textFilter.split(/\s+/).every((w) => hay.includes(w));
  }

  function setBadge(n) {
    if (!badge) badge = document.getElementById("agora-badge");
    if (!badge) return;
    badge.textContent = n > 0 ? String(n) : "";
    badge.classList.toggle("warn", n > 0);
  }

  // ---- board -------------------------------------------------------------------------------------------------

  function ago(ts) {
    if (!ts) return "";
    const sec = Math.max(0, Math.round(Date.now() / 1000 - Number(ts)));
    if (sec < 45) return t("ago_s");
    if (sec < 5400) { const n = Math.max(1, Math.round(sec / 60)); return L({ es: `hace ${n} min`, en: `${n} min ago` }); }
    if (sec < 172800) { const n = Math.round(sec / 3600); return L({ es: `hace ${n} h`, en: `${n} h ago` }); }
    const n = Math.round(sec / 86400);
    return L({ es: `hace ${n} d`, en: `${n} d ago` });
  }

  // What a transcript shows an agent doing: «ejecutando exec hace 2 min» (never raw transcript text beyond the hub's snippets).
  function obsText(o) {
    if (!o) return "";
    const tool = o.tool && o.tool.name;
    const what = o.state === "tool" && tool ? `${t("obs_tool")} ${tool}` : (S["obs_" + o.state] ? t("obs_" + o.state) : String(o.state));
    return `${what} ${ago(o.since)}`.trim();
  }

  function obsActive(o) { return !!o && ["working", "tool", "waiting"].includes(o.state); }

  async function unbind(key) {
    const r = await api("/api/agora/watch/bind", { session_key: key, agent: "" });
    if (r && r.ok) { toast(t("bound_off")); load(); } else toast((r && r.error) || "error", "err");
  }

  function renderAgents(b) {
    agentsBox.replaceChildren(); ready(agentsBox);
    const list = (b.agents || []).filter((a) => a.id !== personId());
    const only = Object.entries(b.observed_only || {});
    if (!list.length && !only.length) { agentsBox.appendChild(el("div", "hint", t("no_agents"))); return; }
    for (const a of list) {
      const o = a.observed;
      const q = a.quota || {};
      const noQuota = q.state === "exhausted";
      const c = el("div", `ag-agent${(a.stale && !obsActive(o)) || noQuota ? " stale" : ""}`);
      const head = el("div");
      const dot = el("span", `ag-dot ${a.state || ""}`); dot.setAttribute("aria-hidden", "true"); head.appendChild(dot);
      head.appendChild(el("b", "", a.name || a.id));
      head.appendChild(el("span", "hint", `${st(a.state || "idle")} · ${fmtWhen(a.last_seen)}${a.stale ? " · " + t("stale") : ""}${o ? " · " + t("observed") + ": " + obsText(o) : ""}`));
      if (noQuota || q.state === "low") {
        const reset = q.reset_at ? new Date(q.reset_at).toLocaleString([], { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
        const chip = el("span", `chip ${noQuota ? "bad" : "warn"}`,
          noQuota ? `${t("quota_out")}${reset ? " · " + t("quota_until") + " " + reset : ""}` : `${t("quota_low")} · ${Math.round(q.remaining_percent ?? 0)} %`);
        chip.setAttribute("data-quota", q.state);
        head.appendChild(chip);
      }
      c.appendChild(head);
      const verified = !!(a.model || a.effort);
      const modelEffort = verified ? [a.model, a.effort] : [a.declared_model, a.declared_effort];
      if (modelEffort.some(Boolean)) {
        const line = el("div", "ag-doing", modelEffort.filter(Boolean).join(" · ") +
          (verified ? "" : " · " + t("declared_model")));
        line.dataset.modelSource = verified ? "verified" : "declared";
        if (!verified && a.declared_at) line.title = `${t("declared_model")} · ${new Date(a.declared_at).toLocaleString()}`;
        c.appendChild(line);
      }
      if (a.doing) c.appendChild(el("div", "ag-doing", a.doing));
      if (o) {
        const line = el("div", `ag-obs ${o.state}`, `${o.engine || ""}${o.title ? " · " + o.title : ""}${o.tool && o.tool.input ? " · " + o.tool.input : ""}`);
        c.appendChild(line);
        if (o.binding === "explicit" && o.session_key) {
          const x = el("button", "small ghost", t("unbind")); x.onclick = () => unbind(o.session_key); c.appendChild(x);
        }
      }
      const groups = a.lock_groups || (a.locks || []).map((lk) => ({ label: lk }));
      for (const g of groups.slice(0, 3)) c.appendChild(el("div", "ag-lockline", "🔒 " + g.label + (g.task_id ? ` · #${g.task_id}` : "")));
      if (groups.length > 3) c.appendChild(el("div", "ag-lockline", `+${groups.length - 3} ${t("more_groups")}`));
      agentsBox.appendChild(c);
    }
    for (const [id, o] of only) {
      const c = el("div", "ag-agent noheart");
      const head = el("div");
      head.appendChild(el("span", `ag-dot ${o.state === "waiting" ? "waiting" : (obsActive(o) ? "working" : "")}`));
      head.appendChild(el("b", "", id));
      head.appendChild(el("span", "hint", `${t("no_beat")} · ${t("observed")}: ${obsText(o)}`));
      c.appendChild(head);
      c.appendChild(el("div", `ag-obs ${o.state}`, `${o.engine || ""}${o.title ? " · " + o.title : ""}`));
      agentsBox.appendChild(c);
    }
  }

  function renderQuestions(w) {
    qBox.replaceChildren();
    const qs = (w && w.questions) || [];
    if (!qs.length) { qBox.hidden = true; return; }
    qBox.hidden = false;
    qBox.appendChild(el("h4", "", `❓ ${t("pending_q")} (${qs.length})`));
    for (const q of qs) {
      const row = el("div", "ag-qrow");
      row.appendChild(pill(q.agent || q.engine, q.confidence === "explicit" ? "" : "warn"));
      const txt = el("span", "ag-t");
      txt.appendChild(el("b", "", `${q.engine} · ${S["q_" + q.kind] ? t("q_" + q.kind) : q.kind}${q.confidence === "explicit" ? "" : " (" + t("q_probable") + ")"}`));
      txt.appendChild(el("div", "hint", [q.title, q.what].filter(Boolean).join(" — ")));
      row.appendChild(txt);
      row.appendChild(el("span", "hint", ago(q.since)));
      qBox.appendChild(row);
    }
  }

  async function bindSession(key, agent) {
    const r = await api("/api/agora/watch/bind", { session_key: key, agent });
    if (r && r.ok) { toast(t("bound_ok")); load(); } else toast((r && r.error) || "error", "err");
  }

  function renderUnbound(w, b) {
    unboundBox.replaceChildren();
    const un = (w && w.unbound) || [];
    if (!un.length) { unboundBox.parentNode.hidden = true; return; }
    unboundBox.parentNode.hidden = false;
    const ids = [...new Set([...(b.agents || []).map((a) => a.id), ...Object.keys((w && w.agents) || {})])].filter((x) => x !== personId()).sort();
    unboundBox.appendChild(el("div", "hint", t("unbound_hint")));
    for (const s of un.slice(0, 12)) {
      const row = el("div", "ag-unrow");
      row.appendChild(pill(s.engine));
      const txt = el("span", "ag-t");
      txt.appendChild(el("b", "", s.title || s.session_id));
      txt.appendChild(el("div", "hint", `${s.workspace ? s.workspace + " · " : ""}${obsText(s)} · ${ago(s.last_activity)}`));
      row.appendChild(txt);
      const sel = el("select");
      const first = el("option", "", t("pick_agent")); first.value = ""; sel.appendChild(first);
      for (const id of ids) { const o = el("option", "", id); o.value = id; sel.appendChild(o); }
      const other = el("option", "", t("other_agent")); other.value = "__other__"; sel.appendChild(other);
      sel.onchange = () => {
        let v = sel.value;
        if (v === "__other__") v = (window.prompt(t("ask_agent")) || "").trim().toLowerCase();
        if (v) bindSession(s.key, v); else sel.value = "";
      };
      row.appendChild(sel);
      unboundBox.appendChild(row);
    }
    if (un.length > 12) unboundBox.appendChild(el("div", "hint", `+${un.length - 12} ${t("more_groups")}`));
  }

  function taskCard(task) {
    const c = el("div", `ag-card ag-p${task.priority}`);
    c.appendChild(el("div", "ag-t", `#${task.id} ${task.title}`));
    const m = el("div", "ag-meta");
    if (task.priority != null && task.priority <= 1) { const pr = el("span", "ag-prio", `P${task.priority}`); pr.title = `${t("prio_label")} ${task.priority}`; m.appendChild(pr); }
    m.appendChild(pill(st(task.status)));
    if (task.repo) m.appendChild(el("span", "", task.repo));
    if (task.owner) m.appendChild(el("span", "", `${t("owner")}: ${task.owner}`));
    if (task.reviewer && ["review", "approved", "changes"].includes(task.status)) m.appendChild(el("span", "", `${t("reviewer")}: ${task.reviewer}`));
    if (task.status === "done" && task.review_state === "exempt") m.appendChild(pill(t("exempt")));
    else if (task.status === "done" && task.review_state === "equivalent") m.appendChild(pill(t("equivalent")));
    else if (task.status === "done" && !task.reviewed) m.appendChild(pill(t("unreviewed"), "warn"));
    if ((task.blocked_by || []).length && !["done", "dropped"].includes(task.status)) {
      const waiting = task.waiting_on || [];
      const dep = pill(waiting.length ? `${t("deps_wait")} ${waiting.map((i) => "#" + i).join(", ")}` : t("deps_ready"), waiting.length ? "warn" : "");
      dep.setAttribute("data-deps", waiting.length ? "waiting" : "ready");
      dep.title = task.blocked_by.map((b) => `#${b.id} ${b.title} · ${st(b.status)}`).join("\n");
      m.appendChild(dep);
    }
    const activity = task.activity;
    if (activity && ["stalled", "quiet", "unconfirmed"].includes(activity.state)) {
      const signal = el("span", "", t("progress_" + activity.state));
      signal.title = `${t("progress_evidence")}: ${fmtWhen(activity.last_progress_at)} · ${t("progress_inferred")}`;
      m.appendChild(signal);
    }
    c.appendChild(m);
    activatable(c, () => openTask(task.id), `#${task.id} ${task.title} · ${st(task.status)}${task.priority <= 1 ? " · P" + task.priority : ""}`);
    return c;
  }

  function renderBoard(b) {
    boardBox.replaceChildren(); ready(boardBox);
    const hasCount = (status) => Number.isInteger(b.counts?.[status]) && b.counts[status] >= 0;
    const count = (status) => hasCount(status) ? b.counts[status] : (b.tasks || []).filter((x) => x.status === status).length;
    const cols = [
      ["col_open", ["open"]],
      ["col_work", ["claimed", "in_progress", "blocked", "changes"]],
      ["col_review", ["review", "approved"]],
      ["col_done", ["done", "dropped"]],
    ];
    for (const [key, sts] of cols) {
      const col = el("div", "ag-col");
      const items = (b.tasks || []).filter((x) => sts.includes(x.status) && matches(x.repo, x.owner, x.reviewer, x.title, String(x.id), x.kind));
      const total = sts.reduce((sum, status) => sum + count(status), 0);
      const head = el("div", "ag-colhead"); head.appendChild(el("span", "", t(key)));
      head.appendChild(el("span", "", String(key === "col_done" ? count("done") : total)));
      col.appendChild(head);
      if (key === "col_done") {
        col.appendChild(el("div", "hint", t("dropped_total").replace("{count}", count("dropped"))));
        const message = sts.every(hasCount) ? t("recent_final").replace("{total}", total) : t("recent_final_unknown");
        col.appendChild(el("div", "hint", message.replace("{shown}", items.length)));
      }
      for (const x of items) col.appendChild(taskCard(x));
      boardBox.appendChild(col);
    }
  }

  function threadRow(th) {
    const unread = Number(th.unread || 0);
    const r = el("div", `ag-th ${th.status}${unread ? " unread" : ""}`);
    r.appendChild(pill(S["k_" + th.kind] ? t("k_" + th.kind) : th.kind));
    r.appendChild(el("span", "ag-t", th.title));
    const meta = el("span", "hint", `${st(th.status)} · ${th.messages || 0} · ${authorName(th.last_author) || ""} · ${fmtWhen(th.updated)} `);
    if (unread) meta.appendChild(el("span", "ag-unread", t("unread").replace("{n}", unread)));
    r.appendChild(meta);
    if (th.seen_upto != null) seenUpto.set(th.id, Number(th.seen_upto));
    activatable(r, () => openThread(th.id), `${th.title} · ${st(th.status)}${unread ? " · " + t("unread").replace("{n}", unread) : ""}`);
    return r;
  }

  async function renderThreads() {
    const q = new URLSearchParams();
    if (threadFilter !== "all") q.set("status", threadFilter);
    if (kindFilter) q.set("kind", kindFilter);
    const r = await api(`/api/agora/threads?${q}`);
    if (r?.spaceChanged) return;
    if (!r || !r.ok) throw new Error((r && r.error) || "threads");
    threadsBox.replaceChildren(); ready(threadsBox);
    const all = r.threads || [];
    const list = all.filter((th) => matches(th.title, th.kind, th.last_author, th.status));
    if (!list.length) threadsBox.appendChild(el("div", "hint", all.length ? t("no_match") : t("none")));
    for (const th of list) threadsBox.appendChild(threadRow(th));
  }

  function renderLocks(b) {
    locksBox.replaceChildren();
    const groups = b.lock_groups || (b.locks || []).map((lk) => ({ ...lk, label: lk.resource, resources: [lk.resource], count: 1 }));
    if (!groups.length) { locksBox.appendChild(el("div", "hint", t("no_locks"))); return; }
    locksBox.appendChild(el("div", "hint", `${(b.locks || []).length} ${t("locks_total")}`));
    for (const g of groups) {
      const head = `🔒 ${g.label} — ${g.owner}${g.task_id ? " · #" + g.task_id : ""} · ${fmtWhen(g.expires)}${g.note && g.count === 1 ? " · " + g.note : ""}`;
      if ((g.count || 1) > 1) {
        const d = el("details", "ag-lockline");
        d.appendChild(el("summary", "", head));
        for (const r of g.resources || []) d.appendChild(el("div", "", r));
        locksBox.appendChild(d);
      } else {
        locksBox.appendChild(el("div", "ag-lockline", head));
      }
    }
  }


  function renderDecisions(b) {
    decisionsBox.replaceChildren();
    const list = (b.decisions || []).filter((d) => matches(d.title, d.resolution, d.resolved_by));
    if (!list.length) { decisionsBox.appendChild(el("div", "hint", t("none"))); return; }
    for (const d of list) {
      const x = el("div", "ag-dec");
      x.appendChild(el("b", "", d.title));
      x.appendChild(el("span", "", d.withdrawn ? t("decision_withdrawn") : d.resolution));
      x.appendChild(el("small", "", `${d.resolved_by || ""} · ${fmtWhen(d.updated)}`));
      x.style.cursor = "pointer"; activatable(x, () => openThread(d.id), d.title);
      decisionsBox.appendChild(x);
      if (d.history?.length) {
        const history = el("details", "ag-dec");
        history.appendChild(el("summary", "", t("decision_history")));
        const labels = {recorded: "decision_recorded", amend: "decision_amended",
          withdraw: "decision_withdrawn", undo: "decision_undo"};
        for (const change of [...d.history].reverse()) {
          const row = el("div", "ag-msg");
          row.appendChild(el("b", "", t(labels[change.action])));
          row.appendChild(el("small", "", `${change.author} · ${fmtWhen(change.created)}`));
          for (const [key, value] of [["history_before", change.before_text], ["history_after", change.after_text]]) {
            if (value != null) row.appendChild(el("p", "ag-body", `${t(key)}: ${value}`));
          }
          history.appendChild(row);
        }
        decisionsBox.appendChild(history);
      }
    }
  }

  function showProductionDecisions(space) {
    if (productionBox.firstChild?.dataset.space === space) return;
    const slot = el('div');
    slot.dataset.space = space;
    productionBox.dataset.space = space;
    productionBox.dataset.count = '';
    productionBox.replaceChildren(slot);
    import('/ui/production_decisions.js').then(({mount}) => mount(slot, space, {archive: true, count(total, incomplete) {
      const value = total ? String(total) + (incomplete ? '+' : '') : '';
      productionBox.dataset.count = value;
      const badge = document.getElementById('hub-space-decision-count');
      if (badge) badge.textContent = value;
    }}));
  }

  // What is half written outlives a reload of the page (the language button, a new version of the Hub), in this window only.
  const written = {
    get: (key) => { try { return sessionStorage.getItem('hub.draft.' + key) || ''; } catch (_) { return ''; } },
    set: (key, text) => { try { if (text) sessionStorage.setItem('hub.draft.' + key, text); else sessionStorage.removeItem('hub.draft.' + key); } catch (_) { /* without a store it lives as long as the page */ } },
  };

  function quickReply(th) {
    const sid = activeSpace, key = `${sid}:${th.id}`;
    let draft = quickReplies.get(key);
    if (draft) { draft.updateLabels(); return draft.node; }
    const node = el('article', 'ag-quick-item');
    node.dataset.threadId = String(th.id);
    const title = el('h5', 'ag-quick-title', th.title);
    const question = el('p', 'ag-quick-question', th.question || '');
    const meta = el('div', 'hint', `${th.escalated_by || ''} · ${fmtWhen(th.updated)}`);
    const actions = el('div', 'ag-quick-actions');
    const reply = el('button', 'primary small', t('quick_reply'));
    const view = el('button', 'small', t('view_thread'));
    view.onclick = () => openThread(th.id);
    const form = el('div', 'ag-quick-form'); form.hidden = true;
    const label = el('label'), labelText = el('span', '', t('quick_text'));
    const ta = el('textarea'); ta.maxLength = 20000; label.append(labelText, ta);
    const controls = el('div', 'ag-quick-actions');
    const send = el('button', 'primary small', t('send'));
    const cancel = el('button', 'small', t('cancel'));
    const error = el('div', 'ag-quick-error'); error.setAttribute('role', 'alert');
    let resolveButton;
    draft = {node, title, question, meta, th, ta, form, sending:false, updateLabels() {
      reply.textContent = t('quick_reply'); view.textContent = t('view_thread');
      labelText.textContent = t('quick_text'); send.textContent = t('send'); cancel.textContent = t('cancel');
      if (resolveButton) resolveButton.textContent = t('quick_close');
    }};
    quickReplies.set(key, draft);
    reply.onclick = () => { form.hidden = false; reply.setAttribute('aria-expanded', 'true'); ta.focus(); };
    ta.value = written.get(key); ta.addEventListener('input', () => written.set(key, ta.value));
    form.hidden = !ta.value; reply.setAttribute('aria-expanded', String(!!ta.value));
    cancel.onclick = () => { form.hidden = true; reply.setAttribute('aria-expanded', 'false'); reply.focus(); };
    const submit = async (resolve) => {
      const body = ta.value.trim();
      if (!body) { error.textContent = t('need_text'); ta.focus(); return; }
      if (draft.sending) return;
      draft.sending = true; error.textContent = '';
      controls.querySelectorAll('button').forEach(b => { b.disabled = true; });
      try {
        // Capture the project now. Changing projects while sending must never redirect this reply.
        const payload = {space_id:sid, thread_id:th.id};
        const result = await rawApi('/api/agora/' + (resolve ? 'resolve' : 'post'),
          {...payload, ...(resolve ? {resolution:body} : {body, kind:'comment'})});
        if (!result?.ok) throw new Error(result?.error || t('quick_error'));
        ta.value = ''; written.set(key, ''); form.hidden = true;
        quickReplies.delete(key); node.remove();
        if (sid === activeSpace) {
          inboxFlights.delete(`${sid}:${spaceEpoch}`);
          toast(t('quick_sent')); renderWaiting().catch(showError);
        }
      } catch (_) {
        error.textContent = t('quick_error');
      } finally {
        draft.sending = false;
        controls.querySelectorAll('button').forEach(b => { b.disabled = false; });
      }
    };
    send.onclick = () => submit(false);
    ta.addEventListener('keydown', event => {
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); submit(false); }
    });
    controls.append(send);
    if (th.kind !== 'task') {
      resolveButton = el('button', 'small', t('quick_close'));
      resolveButton.onclick = () => submit(true); controls.appendChild(resolveButton);
    }
    controls.appendChild(cancel); form.append(label, controls, error);
    actions.append(reply, view); node.append(title, meta, question, actions, form);
    return node;
  }

  async function renderWaiting() {
    const generation = ++waitingEpoch;
    const r = await waitingInbox();
    if (r?.spaceChanged || generation !== waitingEpoch) return;
    if (!r?.ok) throw new Error(r?.error || t('load_error'));
    const esc = (r && r.escalated) || [];
    const reviews = ((r && r.reviews) || []).filter((x) => x.reviewer === personId());
    const progress = (r && r.progress_alerts) || [];
    setBadge(esc.length);
    if (!esc.length && !reviews.length && !progress.length) { waitBox.hidden = true; return; }
    waitBox.hidden = false;
    let heading = waitBox.querySelector('h4');
    if (!heading) { heading = el('h4'); waitBox.prepend(heading); }
    heading.textContent = `${t("waiting")} (${esc.length + reviews.length + progress.length})`;
    const retained = new Set([heading]);
    for (const th of esc) {
      const row = quickReply(th), draft = quickReplies.get(`${activeSpace}:${th.id}`);
      draft.th = th; draft.title.textContent = th.title; draft.question.textContent = th.question || '';
      draft.meta.textContent = `${th.escalated_by || ''} · ${fmtWhen(th.updated)}`;
      retained.add(row);
      if (row.parentNode !== waitBox) waitBox.appendChild(row);
    }
    for (const task of [...reviews, ...progress]) { const row = taskCard(task); retained.add(row); waitBox.appendChild(row); }
    for (const child of [...waitBox.children]) if (!retained.has(child)) child.remove();
  }

  function showError(err) {
    errorBox.replaceChildren();
    if (!err) { errorBox.hidden = true; return; }
    errorBox.hidden = false;
    errorBox.setAttribute("role", "alert");
    errorBox.appendChild(el("b", "", t("load_error")));
    errorBox.appendChild(el("span", "hint", `${String(err.message || err)} — ${t("load_error_hint")}`));
    const again = el("button", "small", t("retry")); again.onclick = () => load(); errorBox.appendChild(again);
  }

  function load() {
    if (!box) return;
    const epoch = spaceEpoch;
    if (loadFlight && loadEpoch === epoch) return loadFlight;
    loadEpoch = epoch;
    // A slow board/observer must not hold up the person's questions or conversations.
    const board = api('/api/agora/board').then(b => {
      if (b?.spaceChanged) return;
      if (!b?.ok) throw new Error(b?.error || 'board');
      lastBoard = b;
      renderAgents(b); renderBoard(b); renderLocks(b); renderDecisions(b);
      api('/api/agora/watch').then(w => {
        if (w?.spaceChanged) return;
        lastWatch = w?.ok ? w : null; renderQuestions(lastWatch); renderUnbound(lastWatch, b);
      }).catch(() => {});
    });
    const flight = Promise.allSettled([board, renderThreads(), renderWaiting()]).then(async results => {
      if (epoch !== spaceEpoch) return;
      const failed = results.find(r => r.status === 'rejected');
      showError(failed ? failed.reason : null);
      if (current) await refreshDetail();
    }).finally(() => { if (loadFlight === flight) loadFlight = null; });
    loadFlight = flight;
    return flight;
  }

  function rerenderFiltered() { if (lastBoard) { renderBoard(lastBoard); renderDecisions(lastBoard); } renderThreads().catch(showError); }

  // ---- detail ------------------------------------------------------------------------------------------------

  // List and conversation each use the full page and the document's single scroll.
  function showDetail(on) {
    detailBox.hidden = !on;
    splitBox.classList.remove("ag-split");
    mainBox.hidden = on;
  }

  function msgView(m, seen) {
    const fresh = seen != null && m.id > seen && m.author !== personId() && m.kind !== "system";
    const d = el("div", `ag-msg ${m.kind === "system" ? "system" : ""} ${m.author === personId() ? "person" : ""} ${m.kind === "escalation" ? "escalation" : ""}${fresh ? " new" : ""}`);
    const who = el("div", "ag-who");
    if (fresh) who.appendChild(el("span", "ag-newtag", t("new_msg")));
    who.appendChild(el("span", "", MK[m.kind] || "💬"));
    who.appendChild(el("b", "", authorName(m.author)));
    who.appendChild(el("span", "", m.kind));
    who.appendChild(el("span", "", fmtWhen(m.created)));
    if ((m.mentions || []).length) who.appendChild(el("span", "", "→ " + m.mentions.join(", ")));
    d.appendChild(who);
    // A message is prose: the hoard:// addresses written in it become family links (open_uri.js links()).
    const body = el("pre", "", m.body || "");
    body.dataset.hoardLinks = "on";
    d.appendChild(body);
    if (m.route && m.route.label) {       // who the router chose for a message that named nobody
      const r = el("div", "ag-route", m.route.label);
      r.title = (m.route.picks || []).map((p) => "@" + p.agent + (p.why ? ": " + p.why : "") + (p.status === "passed" ? " (pasó)" : "")).join("\n");
      d.appendChild(r);
    }
    return d;
  }

  function checkpointView(cp, historical = false) {
    const wrap = el("section", "ag-msg " + (historical ? "ag-checkpoint-history" : "ag-checkpoint"));
    // Treat every checkpoint string as text, including paths and artifact references.
    const text = (tag, value, cls = "") => {
      const node = el(tag, cls); node.textContent = String(value); wrap.appendChild(node); return node;
    };
    text("h4", `${t(historical ? "checkpoint_record" : "checkpoint")} · r${cp.revision}`);
    text("small", `${cp.author} · ${fmtWhen(cp.created)} · ${t("declared")}`);
    const p = cp.payload || {};
    text("pre", p.summary || "");
    for (const key of ["workspace", "branch", "base_head", "head"]) {
      if (p[key]) text("pre", `${t(key)}: ${p[key]}`);
    }
    for (const key of ["next_steps", "tests", "artifacts"]) {
      if (!(p[key] || []).length) continue;
      text("b", t(key));
      for (const value of p[key]) {
        text("pre", key === "tests" ? `${value.name} · ${t(value.status)}\n${value.evidence}` : value);
      }
    }
    if ((cp.lock_snapshot || []).length) {
      text("b", t("lock_record"));
      for (const lk of cp.lock_snapshot) text("pre", `${lk.resource} · ${lk.owner} · ${fmtWhen(lk.expires)}`);
    }
    const status = cp.current_lock_status || {};
    if (status.owner_changed) text("div", t("owner_changed"), "hint");
    if ((status.missing || []).length || (status.conflicts || []).length) {
      text("div", t("lock_warning"), "hint");
      if ((status.missing || []).length) text("pre", `${t("missing_locks")}:\n${status.missing.join("\n")}`);
      for (const lk of status.conflicts || []) text("pre", `${t("conflicting_locks")}: ${lk.resource} → ${lk.held} · ${lk.owner} · #${lk.task_id || "—"}`);
    }
    text("small", t("no_workspace_lease"));
    return wrap;
  }

  function composer(thread, task, draftRevision, controls = {}) {
    const wrap = controls.wrap || el("div", "ag-compose"); wrap.replaceChildren();
    const ta = controls.textarea || el("textarea"); ta.placeholder = t("write"); ta.name = 'body';
    const key = `${activeSpace}:thread:${thread.id}`, sent = () => { ta.value = ""; written.set(key, ""); };
    ta.oninput = () => written.set(key, ta.value);
    let reviewRevision = draftRevision ?? (task && task.submission_revision);
    if (task && reviewRevision != null) ta.dataset.reviewRevision = String(reviewRevision);
    const row = el("div", "ag-row");
    const kind = controls.kind || el("select"); const selectedKind = kind.value;
    kind.replaceChildren(); kind.name = 'kind';
    for (const k of ["comment", "proposal", "agree", "disagree"]) { const o = el("option", "", t("kind_" + k)); o.value = k; kind.appendChild(o); }
    if (selectedKind) kind.value = selectedKind;
    const send = el("button", "primary small", t("send"));
    const need = () => { const v = ta.value.trim(); if (!v) toast(t("need_text"), "err"); return v; };
    send.onclick = async () => {
      const body = need(); if (!body) return;
      const r = await api("/api/agora/post", { thread_id: thread.id, body, kind: kind.value });
      if (r?.spaceChanged) return;
      if (r && r.ok) { sent(); refreshDetail(); load(); } else toast((r && r.error) || "error", "err");
    };
    row.appendChild(kind); row.appendChild(send);
    if (thread.kind !== "task") {
      if (thread.status !== "resolved") {
        const dec = el("button", "small", t("decide"));
        dec.onclick = async () => {
          const resolution = need(); if (!resolution) return;
          const r = await api("/api/agora/resolve", { thread_id: thread.id, resolution });
      if (r?.spaceChanged) return;
          if (r && r.ok) { sent(); refreshDetail(); load(); } else toast((r && r.error) || "error", "err");
        };
        row.appendChild(dec);
      } else {
        const ro = el("button", "small", t("reopen"));
        ro.onclick = async () => {
          const reason = need(); if (!reason) return;
          const r = await api("/api/agora/reopen", { thread_id: thread.id, reason });
      if (r?.spaceChanged) return;
          if (r && r.ok) { sent(); refreshDetail(); load(); } else toast((r && r.error) || "error", "err");
        };
        row.appendChild(ro);
      }
    }
    if (task && ["review", "approved", "changes"].includes(task.status)) {
      const noteRevision = el("span", "hint", `${t("review_draft")} r${reviewRevision}`);
      row.appendChild(noteRevision);
      const stale = reviewRevision !== task.submission_revision;
      const voteButtons = [];
      const notice = el("div", "hint", t("stale_review"));
      const latest = el("button", "small", `${t("review_latest")} r${task.submission_revision}`);
      if (stale) {
        wrap.appendChild(notice); row.appendChild(latest);
        latest.onclick = () => {
          // Never silently retarget a note when polling discovers a new submission.
          reviewRevision = task.submission_revision;
          ta.dataset.reviewRevision = String(reviewRevision);
          noteRevision.textContent = `${t("review_draft")} r${reviewRevision}`;
          voteButtons.forEach(button => { button.disabled = false; });
          notice.remove(); latest.remove();
        };
      }
      for (const verdict of ["approve", "changes"]) {
        const b = el("button", "small", t(verdict));
        b.onclick = async () => {
          const body = need(); if (!body) return;
          const r = await api("/api/agora/task_review", { task_id: task.id, verdict, body, expected_submission_revision: reviewRevision });
      if (r?.spaceChanged) return;
          if (r && r.ok) { sent(); refreshDetail(); load(); } else toast((r && r.error) || "error", "err");
        };
        b.disabled = stale; voteButtons.push(b); row.appendChild(b);
      }
    }
    ta.onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send.click(); };
    wrap.appendChild(ta); wrap.appendChild(row);
    return wrap;
  }

  function activityView(activity) {
    const wrap = el("section", `ag-progress ${activity.state}`);
    wrap.appendChild(el("strong", "", S["progress_" + activity.state] ? t("progress_" + activity.state) : st(activity.state)));
    wrap.appendChild(el("span", "", `${t("progress_evidence")}: ${fmtWhen(activity.last_progress_at)} · ${t("heartbeat")}: ${activity.heartbeat_at ? fmtWhen(activity.heartbeat_at) : t("no_beat")}`));
    if (["stalled", "quiet", "unconfirmed"].includes(activity.state)) wrap.appendChild(el("small", "", t("progress_inferred")));
    return wrap;
  }

  function timelineEvent(event, task, seen) {
    const node = eventNode(event, task, seen);
    node.dataset.eventId = event.event_id;
    return node;
  }

  function eventNode(event, task, seen) {
    if (event.event_kind !== "checkpoint") return msgView(event, seen);
    const wrap = el("div", "ag-event");
    wrap.appendChild(el("small", "", `${authorName(event.author)} · ${fmtWhen(event.created)}`));
    wrap.appendChild(checkpointView(event.checkpoint, true));
    return wrap;
  }

  function landmarkIndex(task, marks, seen) {
    const wrap = el("section", "ag-landmarks");
    const picker = el("select", "");
    picker.style.maxWidth = "100%";
    picker.setAttribute("aria-label", t("landmarks"));
    picker.add(new Option(t("landmarks") + " (" + marks.length + ")", ""));
    const labels = { reference: "milestoneReference", checkpoint: "checkpoint_record", submission: "submission", changes: "milestoneChanges",
      approve: "milestoneApproval", resolution: "resolution", escalation: "milestoneEscalation" };
    for (const mark of marks) {
      const revision = mark.revision ? " r" + mark.revision : "";
      const title = t(labels[mark.kind]) + revision + " · " + authorName(mark.author) + " · #" + mark.event_id;
      picker.add(new Option(title, String(mark.event_id)));
    }
    const preview = el("div", "ag-landmark-preview");
    preview.setAttribute("aria-live", "polite");
    let request = 0;
    picker.onchange = async () => {
      const id = Number(picker.value), epoch = ++request;
      preview.replaceChildren();
      if (!id) return;
      // Seek by durable message id, without expanding intervening pages or recreating the composer.
      try {
        const r = await api(`/api/agora/timeline?task_id=${task.id}&after_id=${id - 1}&limit=1`);
        if (!wrap.isConnected || epoch !== request) return;
        const event = r?.events?.[0];
        if (!r?.ok || r.task_id !== task.id || event?.event_id !== id) { toast(t("activity_error"), "err"); return; }
        const back = el("button", "small ghost", t("returnIndex"));
        back.onclick = () => { picker.value = ""; preview.replaceChildren(); picker.focus(); };
        preview.append(timelineEvent(event, task, seen), back);
        window.HubOpenUri?.links?.(preview);
      } catch (e) { if (wrap.isConnected && epoch === request) toast(t("activity_error"), "err"); }
    };
    wrap.append(picker, preview);
    return wrap;
  }

  async function refreshDetail() {
    if (!current) return;
    const selectionKey = `${current.type}-${current.id}`;
    detailBox.dataset.spaceId = activeSpace;
    const previousAfter = detailBox.dataset.key === selectionKey ? Number(detailBox.dataset.timelineAfter || 0) : 0;
    const r = current.type === "task" ? await api(`/api/agora/tasks/${current.id}`) : await api(`/api/agora/threads/${current.id}`);
    if (!current || `${current.type}-${current.id}` !== selectionKey) return;
    if (!r || !r.ok) return;
    // a thread opened straight from a link: what was new comes from the read itself
    if (current.type === "thread" && detailBox.dataset.seenFor !== selectionKey) {
      detailBox.dataset.seenFor = selectionKey;
      if (detailBox.dataset.seen === undefined && r.seen_upto != null) detailBox.dataset.seen = String(r.seen_upto);
    }
    const task = r.task || null;
    const thread = r.thread || { id: task && task.thread_id, kind: "task", status: task && task.status, title: task && task.title };
    const cp = task && task.latest_checkpoint;
    const lockStatus = cp && cp.current_lock_status;
    const timelinePages = r.timeline && task ? [r.timeline] : [];
    while (timelinePages.length && timelinePages.at(-1).has_more && timelinePages.at(-1).next_after_id < previousAfter) {
      const page = timelinePages.at(-1);
      const next = await api(`/api/agora/timeline?task_id=${task.id}&after_id=${page.next_after_id}&limit=100`);
      if (!current || `${current.type}-${current.id}` !== selectionKey) return;
      if (!next?.ok || next.next_after_id <= page.next_after_id) break;
      timelinePages.push(next);
    }
    const sig = JSON.stringify([H.ctx.lang(), (r.messages || []).length, task && task.status, task && task.submission_revision, task && task.commits, thread.status,
      cp && cp.revision, task && task.activity && task.activity.state,
      r.timeline && r.timeline.last_event_id,
      lockStatus && [lockStatus.owner, lockStatus.missing, lockStatus.conflicts, lockStatus.owner_changed]]);
    if (detailBox.dataset.sig === sig && detailBox.dataset.key === `${current.type}-${current.id}`) return;
    // Read the controls after the request: edits made during the fetch also survive.
    const previousMark = detailBox.dataset.key === selectionKey && detailBox.querySelector(".ag-landmarks select")?.value;
    const previousComposer = detailBox.dataset.key === selectionKey ? detailBox.querySelector('.ag-compose') : null;
    const keep = previousComposer?.querySelector('textarea');
    const draft = keep?.value || '', focused = keep && document.activeElement === keep;
    const caret = keep ? [keep.selectionStart,keep.selectionEnd] : null;
    const draftRevision = draft.trim() && keep?.dataset.reviewRevision ? Number(keep.dataset.reviewRevision) : undefined;
    const controls = {wrap:previousComposer,textarea:keep,kind:previousComposer?.querySelector('select')};
    detailBox.dataset.sig = sig; detailBox.dataset.key = `${current.type}-${current.id}`;
    detailBox.replaceChildren(); ready(detailBox);
    const head = el("div", "ag-dhead");
    const back = el("button", "small ghost", "← " + t("back")); back.onclick = () => { current = null; showDetail(false); renderThreads().catch(() => {}); try { history.replaceState(null, "", location.pathname + location.search + '#hub/agora'); } catch (e) { /* ignore */ } };
    head.appendChild(back);
    head.appendChild(el("h3", "", task ? `#${task.id} ${task.title}` : thread.title));
    head.appendChild(pill(st(task ? task.status : thread.status)));
    if (!task) head.appendChild(pill(S["k_" + thread.kind] ? t("k_" + thread.kind) : thread.kind));
    detailBox.appendChild(head);
    if (task) {
      const m = el("div", "ag-meta");
      if (task.repo) m.appendChild(el("span", "", task.repo));
      if ((task.paths || []).length) m.appendChild(el("span", "", task.paths.join(", ")));
      if (task.owner) m.appendChild(el("span", "", `${t("owner")}: ${task.owner}`));
      if (task.reviewer) m.appendChild(el("span", "", `${t("reviewer")}: ${task.reviewer}`));
      if (task.submission_revision) m.appendChild(el("span", "", `${t("submission")} r${task.submission_revision}`));
      if (task.branch) m.appendChild(el("span", "", "⎇ " + task.branch));
      if ((task.commits || []).length) m.appendChild(el("span", "", task.commits.join(" ")));
      detailBox.appendChild(m);
      if (task.activity && !["final", "unclaimed"].includes(task.activity.state)) detailBox.appendChild(activityView(task.activity));
      for (const lk of r.locks || []) detailBox.appendChild(el("div", "ag-lockline", `🔒 ${lk.resource} — ${lk.owner}`));
      if (task.latest_checkpoint) detailBox.appendChild(checkpointView(task.latest_checkpoint));
    }
    if (r.stances && Object.keys(r.stances).length) {
      detailBox.appendChild(el("div", "hint", `${t("stances")}: ` + Object.entries(r.stances).map(([k, v]) => `${k} ${MK[v] || ""}`).join(" · ")));
    }
    if (thread.withdrawn) detailBox.appendChild(el("div", "ag-dec", t("decision_withdrawn")));
    else if (thread.resolution) detailBox.appendChild(el("div", "ag-dec", `${t("resolution")}: ${thread.resolution}`));
    const msgs = el("div", "ag-msgs");
    const seen = detailBox.dataset.seen ? Number(detailBox.dataset.seen) : null;
    if (r.timeline && task) {
      detailBox.appendChild(el("h4", "", t("chronology")));
      if (r.timeline.landmarks?.length) {
        const index = landmarkIndex(task, r.timeline.landmarks, seen);
        detailBox.appendChild(index);
        if (previousMark) {
          const picker = index.querySelector("select");
          picker.value = previousMark;
          if (picker.value) picker.onchange();
        }
      }
      let page = timelinePages.at(-1);
      for (const part of timelinePages) for (const event of part.events) msgs.appendChild(timelineEvent(event, task, seen));
      detailBox.dataset.timelineAfter = String(page.next_after_id);
      if (page.has_more) {
        const more = el("button", "small", t("more_events"));
        more.onclick = async () => {
          more.disabled = true;
          try {
            const next = await api(`/api/agora/timeline?task_id=${task.id}&after_id=${page.next_after_id}&limit=100`);
            if (!current || `${current.type}-${current.id}` !== selectionKey) return;
            if (!next || !next.ok) { toast(t("activity_error"), "err"); return; }
            for (const event of next.events) msgs.insertBefore(timelineEvent(event, task, seen), more);
            page = next; detailBox.dataset.timelineAfter = String(page.next_after_id);
            if (!page.has_more) more.remove();
          } catch (e) { toast(t("activity_error"), "err"); }
          finally { more.disabled = false; }
        };
        msgs.appendChild(more);
      }
    } else {
      detailBox.dataset.timelineAfter = "0";
      // long conversations mount the recent part (and everything new); older messages come on request
      const all = r.messages || [];
      let start = 0;
      if (all.length > LONG_THREAD && detailBox.dataset.showAll !== selectionKey) {
        const firstNew = seen == null ? -1 : all.findIndex((m) => m.id > seen && m.author !== personId() && m.kind !== "system");
        start = Math.max(0, Math.min(all.length - LONG_THREAD, firstNew >= 0 ? firstNew - 5 : all.length));
      }
      if (start > 0) {
        const earlier = el("button", "small", t("earlier").replace("{n}", start));
        earlier.onclick = () => { detailBox.dataset.showAll = selectionKey; detailBox.dataset.sig = ""; refreshDetail(); };
        msgs.appendChild(earlier);
      }
      for (const m of all.slice(start)) msgs.appendChild(msgView(m, seen));
    }
    detailBox.appendChild(msgs);
    // Family links for the whole conversation (messages, the resolution, blocks and what is added later): each
    // hoard://<app>/<type>/<id> opens the item at its exact place through the Hub's own /api/open.
    window.HubOpenUri?.links?.(detailBox);
    // This script can run before open_uri.js has loaded (a direct link to a conversation): link it when it arrives.
    if (!window.HubOpenUri) window.addEventListener("hub:open-uri-ready", () => window.HubOpenUri?.links?.(detailBox), { once: true });
    if (thread.id) {
      const c = composer(thread, task, draftRevision, controls);
      detailBox.appendChild(c);
      const ta = c.querySelector("textarea"); ta.value = draft || written.get(`${activeSpace}:thread:${thread.id}`);
      if (focused) { ta.focus(); if (caret) ta.setSelectionRange(...caret); }
    }
    const firstNew = msgs.querySelector(".ag-msg.new");
    if (firstNew) firstNew.scrollIntoView({ block: "nearest" }); else msgs.scrollTop = msgs.scrollHeight;
  }

  async function openThread(id) {
    current = { type: "thread", id }; detailBox.dataset.sig = "";
    if (detailBox.dataset.key !== `thread-${id}`) { detailBox.dataset.key = ""; skeleton(detailBox, 3, true); }
    // what was new when the person opened it stays marked while the thread is open (opening marks it read)
    if (seenUpto.has(id)) detailBox.dataset.seen = String(seenUpto.get(id)); else delete detailBox.dataset.seen;
    delete detailBox.dataset.seenFor; showDetail(true); try { history.replaceState(null, "", `#agora-${id}`); } catch (e) { /* ignore */ }
    await refreshDetail(); renderThreads().catch(() => {});
  }
  async function openTask(id) {
    current = { type: "task", id }; detailBox.dataset.sig = "";
    if (detailBox.dataset.key !== `task-${id}`) { detailBox.dataset.key = ""; skeleton(detailBox, 3, true); }
    delete detailBox.dataset.seen; showDetail(true); await refreshDetail();
  }

  // ---- forms -------------------------------------------------------------------------------------------------

  function field(labelKey, input) { const w = el("label", "hint"); w.appendChild(el("div", "", t(labelKey))); w.appendChild(input); return w; }

  function taskForm(holder) {
    holder.replaceChildren();
    const f = el("div", "ag-form");
    f.dataset.copilotForm = 'agora_task_new';
    const title = el("input"); const body = el("textarea"); const repo = el("input"); const paths = el("input"); const mention = el("input");
    const prio = el("select"); for (const p of [0, 1, 2, 3]) { const o = el("option", "", String(p)); o.value = String(p); if (p === 2) o.selected = true; prio.appendChild(o); }
    const kind = el("select"); for (const k of ["feature", "bug", "research", "review", "chore", "eval", "docs"]) { const o = el("option", "", k); o.value = k; kind.appendChild(o); }
    for (const [name,input] of Object.entries({title,body,repo,paths,mentions:mention,priority:prio,kind})) input.name = name;
    f.appendChild(field("title", title)); f.appendChild(field("body", body));
    const g = el("div", "ag-grid2"); g.appendChild(field("repo", repo)); g.appendChild(field("paths", paths)); g.appendChild(field("prio", prio)); g.appendChild(field("mention", mention));
    f.appendChild(g); f.appendChild(kind);
    const row = el("div", "ag-row"); const ok = el("button", "primary small", t("create")); const no = el("button", "small ghost", t("cancel"));
    no.onclick = () => holder.replaceChildren();
    ok.onclick = async () => {
      if (!title.value.trim()) { toast(t("need_text"), "err"); return; }
      const r = await api("/api/agora/task_add", { title: title.value, body: body.value, repo: repo.value, paths: paths.value,
        priority: Number(prio.value), kind: kind.value, mentions: mention.value });
      if (r?.spaceChanged) return;
      if (r && r.ok) { holder.replaceChildren(); load(); } else toast((r && r.error) || "error", "err");
    };
    row.appendChild(ok); row.appendChild(no); f.appendChild(row);
    holder.appendChild(f); title.focus();
  }

  function threadForm(holder) {
    holder.replaceChildren();
    const f = el("div", "ag-form");
    f.dataset.copilotForm = 'agora_thread_new';
    const title = el("input"); const body = el("textarea"); const mention = el("input");
    const kind = el("select"); for (const k of ["question", "debate", "decision", "note", "handoff"]) { const o = el("option", "", t("k_" + k)); o.value = k; kind.appendChild(o); }
    for (const [name,input] of Object.entries({title,body,mentions:mention,kind})) input.name = name;
    f.appendChild(field("title", title)); f.appendChild(field("body", body));
    const g = el("div", "ag-grid2"); g.appendChild(kind); g.appendChild(field("mention", mention)); f.appendChild(g);
    const row = el("div", "ag-row"); const ok = el("button", "primary small", t("create")); const no = el("button", "small ghost", t("cancel"));
    no.onclick = () => holder.replaceChildren();
    ok.onclick = async () => {
      if (!title.value.trim() || !body.value.trim()) { toast(t("need_text"), "err"); return; }
      const r = await api("/api/agora/thread_open", { title: title.value, body: body.value, kind: kind.value, mentions: mention.value });
      if (r?.spaceChanged) return;
      if (r && r.ok) { holder.replaceChildren(); load(); openThread(r.thread.id); } else toast((r && r.error) || "error", "err");
    };
    row.appendChild(ok); row.appendChild(no); f.appendChild(row);
    holder.appendChild(f); title.focus();
  }

  // ---- mount -------------------------------------------------------------------------------------------------

  function selectSpace(sid) {
    if (sid === activeSpace) return;
    spaceViews.set(activeSpace, {current, lastBoard, detail: detailBox, forms: [...formsBox.childNodes]});
    activeSpace = sid; spaceEpoch++;
    const saved = spaceViews.get(sid);
    current = saved?.current || null; lastBoard = saved?.lastBoard || null;
    const nextDetail = saved?.detail || el('div', 'ag-detail');
    detailBox.replaceWith(nextDetail); detailBox = nextDetail;
    detailBox.dataset.spaceId = sid;
    formsBox.replaceChildren(...(saved?.forms || []));
    showDetail(Boolean(current));
    if (spacePicker) spacePicker.value = sid;
    for (const link of box.querySelectorAll('[data-ag-space-link]')) {
      const target = new URL(link.href, location.origin);
      target.searchParams.set('space_id', sid); link.href = target.href;
    }
    const url = new URL(location.href);
    if (sid === 'ecosystem') url.searchParams.delete('space_id'); else url.searchParams.set('space_id', sid);
    url.hash = location.hash === '#agora-decisions' ? 'agora-decisions' : location.hash.startsWith('#hub/') ? (location.hash === '#hub/agora' ? 'hub/agora' : 'hub/project') : current?.type === 'thread' ? `agora-${current.id}` : '';
    history.replaceState(null, '', url);
    renderAgents(lastBoard || {agents: []}); renderBoard(lastBoard || {tasks: []});
    renderDecisions(lastBoard || {decisions: []}); showProductionDecisions(sid); threadsBox.replaceChildren(); waitBox.hidden = true;
    load();
    window.dispatchEvent(new CustomEvent('hub:space', {detail: {space_id: sid}}));
  }

  async function loadSpaces() {
    const r = await rawApi('/api/agora/spaces');
    if (!r?.ok || !spacePicker) return;
    spacePicker.replaceChildren();
    for (const space of r.spaces || []) {
      const option = el('option', '', space.title); option.value = space.id;
      spacePicker.appendChild(option);
    }
    spacePicker.value = activeSpace;
  }

  function spaceForm(rename = false) {
    formsBox.replaceChildren();
    const f = el('div', 'ag-form'), title = el('input');
    if (rename) title.value = lastBoard?.space?.title || '';
    f.appendChild(field('title', title));
    const row = el('div', 'ag-row');
    const save = el('button', 'small primary', rename ? t('rename_space') : t('create'));
    const cancel = el('button', 'small ghost', t('cancel'));
    cancel.onclick = () => formsBox.replaceChildren();
    save.onclick = async () => {
      if (!title.value.trim()) { toast(t('need_text'), 'err'); return; }
      const epoch = spaceEpoch;
      save.disabled = true;
      try {
        const body = {title: title.value};
        if (rename) { body.space_id = activeSpace; body.expected_revision = lastBoard?.space?.revision; }
        const r = await api('/api/agora/' + (rename ? 'space_update' : 'space_create'), body);
        if (epoch !== spaceEpoch || r?.spaceChanged) return;
        if (!r?.ok) { toast(r?.error || 'error', 'err'); return; }
        formsBox.replaceChildren();
        await loadSpaces();
        if (!rename) selectSpace(r.space.id);
        else { load(); window.dispatchEvent(new Event('hub:spaces-changed')); }
      } catch (error) { if (epoch === spaceEpoch) toast(String(error), 'err'); }
      finally { save.disabled = false; }
    };
    row.appendChild(save); row.appendChild(cancel); f.appendChild(row); formsBox.appendChild(f); title.focus();
  }

  function section(titleKey, extra) {
    const s = el("div", "ag-sec");
    const h = el("h4", "", t(titleKey));
    if (extra) h.appendChild(extra);
    s.appendChild(h);
    return s;
  }

  async function pollBadge() { const r = await waitingInbox(); if (r && r.ok) setBadge((r.escalated || []).length); }

  function openFromHash() {
    const m = /^#agora-(\d+)$/.exec(location.hash || "");
    if (!m) return false;
    const id = Number(m[1]);
    const select = () => { const me = document.querySelector('#family-tabs .tab[data-tab="agora"]'); if (me && !me.classList.contains("on")) me.click(); };
    select();
    if (!current || current.id !== id || current.type !== "thread") openThread(id);
    // the hub restores the last tab it showed once its own data arrives: select ours again after that
    for (const ms of [800, 2000, 4000]) setTimeout(() => { if (location.hash === `#agora-${id}`) select(); }, ms);
    return true;
  }

  H.register("agora", {
    copilot: {
      async context() {
        const part = {active_objects:[],view:{section:'agora',space_id:activeSpace}};
        if (box?.querySelector('[data-copilot-form]')) { part.view.form_mode = 'create'; return part; }
        if (!current || detailBox.hidden) return part;
        const selection = {...current};
        const result = await api(`/api/agora/${selection.type === 'task' ? 'tasks' : 'threads'}/${selection.id}`);
        if (!current || current.id !== selection.id || current.type !== selection.type || !result?.ok) return part;
        const object = result[selection.type];
        if (!object || object.id !== selection.id) return part;
        part.active_objects.push({kind:'agora_' + selection.type,object_id:String(object.id),title:object.title});
        part.view[selection.type + '_id'] = object.id;
        if (selection.type === 'task') {
          part.view.thread_id = object.thread_id;
          part.view.submission_revision = object.submission_revision;
        }
        return part;
      },
      refresh: load,
    },
    placement: "tab",
    label: S.label,
    order: 15,
    mount(container) {
      injectCss();
      activeSpace = new URLSearchParams(location.search).get('space_id') || 'ecosystem';
      box = container;
      const tools = el("div", "tab-tools");
      const forms = el("div"); formsBox = forms;
      const nt = el("button", "small", "+ " + t("new_task")); nt.onclick = () => taskForm(forms);
      const nth = el("button", "small", "+ " + t("new_thread")); nth.onclick = () => threadForm(forms);
      const full = el("a", "small", t("classic_project"));
      full.dataset.agSpaceLink = '';
      full.href = "/agora/?space_id=" + encodeURIComponent(activeSpace); full.target = "_blank"; full.rel = "noopener";
      full.onclick = () => { full.href = "/agora/?space_id=" + encodeURIComponent(activeSpace); };
      tools.appendChild(nt); tools.appendChild(nth);
      box.appendChild(tools);
      const spacesBar = el('div', 'ag-spacebar');
      spacePicker = el('select'); spacePicker.setAttribute('aria-label', t('space'));
      const initialSpace = el('option', '', activeSpace === 'ecosystem' ? L({es:'Ecosistema', en:'Ecosystem'}) : activeSpace);
      initialSpace.value = activeSpace; spacePicker.appendChild(initialSpace);
      spacePicker.onchange = () => selectSpace(spacePicker.value);
      H.ctx.bus.addEventListener('select-space', event => selectSpace(event.detail.space_id));
      H.ctx.bus.addEventListener('create-project-space', () => spaceForm());
      H.ctx.bus.addEventListener('open-project-task', event => openTask(event.detail.id));
      H.ctx.bus.addEventListener('open-project-thread', event => openThread(event.detail.id));
      const spaceLabel = el('label', 'hint', t('space')); spaceLabel.appendChild(spacePicker);
      const ns = el('button', 'small', t('new_space')); ns.onclick = () => spaceForm();
      const renameSpace = el('button', 'small ghost', t('rename_space')); renameSpace.onclick = () => spaceForm(true);
      const management = el('details', 'ag-space-actions');
      const managementLabel = el('summary', '', t('manage_space'));
      management.appendChild(managementLabel);
      const managementActions = el('div', 'ag-row');
      managementActions.append(ns, renameSpace, full); management.appendChild(managementActions);
      spacesBar.append(spaceLabel, management); box.appendChild(spacesBar);
      box.appendChild(forms);
      const bar = el("div", "ag-filterbar");
      const search = el("input"); search.type = "search"; search.placeholder = t("filter_ph"); search.setAttribute("aria-label", t("filter_ph"));
      let deb = null;
      search.addEventListener("input", () => { clearTimeout(deb); deb = setTimeout(() => { textFilter = search.value.trim().toLowerCase(); rerenderFiltered(); }, 200); });
      const kindSel = el("select"); kindSel.setAttribute("aria-label", t("kind_all"));
      for (const k of ["", "debate", "question", "decision", "review", "handoff", "note"]) { const o = el("option", "", k ? t("k_" + k) : t("kind_all")); o.value = k; kindSel.appendChild(o); }
      kindSel.onchange = () => { kindFilter = kindSel.value; renderThreads().catch(showError); };
      bar.appendChild(search); bar.appendChild(kindSel);
      box.appendChild(bar);
      errorBox = el("div", "ag-error"); errorBox.hidden = true; box.appendChild(errorBox);
      splitBox = el("div");
      mainBox = el("div", "ag-wrap");
      waitBox = el("div", "ag-wait"); waitBox.hidden = true; mainBox.appendChild(waitBox);
      qBox = el("div", "ag-q"); qBox.hidden = true; mainBox.appendChild(qBox);
      const a = section("agents"); agentsBox = el("div", "ag-agents"); a.appendChild(agentsBox); mainBox.appendChild(a);
      const un = section("unbound"); un.hidden = true; unboundBox = el("div", "ag-unb"); un.appendChild(unboundBox); mainBox.appendChild(un);
      const b = section("tasks"); boardBox = el("div", "ag-board"); b.appendChild(boardBox); mainBox.appendChild(b);
      const filters = el("span", "ag-filters");
      for (const [k, v] of [["filter_open", "open"], ["filter_all", "all"], ["filter_resolved", "resolved"]]) {
        const btn = el("button", `small ghost${v === threadFilter ? " on" : ""}`, t(k));
        btn.setAttribute("aria-pressed", String(v === threadFilter));
        btn.onclick = () => { threadFilter = v; filters.querySelectorAll("button").forEach((x) => { x.classList.toggle("on", x === btn); x.setAttribute("aria-pressed", String(x === btn)); }); renderThreads().catch(showError); };
        filters.appendChild(btn);
      }
      const th = section("threads", filters); threadsBox = el("div", "ag-threads"); th.appendChild(threadsBox); mainBox.appendChild(th);
      const lk = section("locks"); locksBox = el("div"); lk.appendChild(locksBox); mainBox.appendChild(lk);
      const dc = section("decisions"); dc.id = 'agora-decisions';
      productionBox = el('div'); productionBox.id = 'hub-agora-decisions';
      decisionsBox = el("div", "ag-threads"); dc.append(productionBox, decisionsBox); mainBox.appendChild(dc);
      mainBox.append(a, un, lk, dc);
      splitBox.appendChild(mainBox);
      detailBox = el("div", "ag-detail"); detailBox.hidden = true; splitBox.appendChild(detailBox);
      box.appendChild(splitBox);
      H.ctx.bus.addEventListener('lang', () => {
        nt.textContent = "+ " + t("new_task");
        nth.textContent = "+ " + t("new_thread");
        managementLabel.textContent = t("manage_space");
        ns.textContent = t("new_space");
        renameSpace.textContent = t("rename_space");
        full.textContent = t("classic_project");
        spaceLabel.firstChild.nodeValue = t("space");
        spacePicker.setAttribute("aria-label", t("space"));
        search.placeholder = t("filter_ph");
        search.setAttribute("aria-label", search.placeholder);
        kindSel.setAttribute("aria-label", t("kind_all"));
        for (const option of kindSel.options) option.textContent = t(option.value ? "k_" + option.value : "kind_all");
      });
      showProductionDecisions(activeSpace);
      skeleton(agentsBox, 2, true); skeleton(boardBox, 4, true); skeleton(threadsBox, 4);
      window.matchMedia("(min-width: 1200px)").addEventListener("change", () => showDetail(!detailBox.hidden));
      pollBadge(); setInterval(pollBadge, 15000);
      window.addEventListener("hashchange", openFromHash);
      setTimeout(openFromHash, 300);
      loadSpaces().catch(() => {});
    },
    load,
    tick: load,
  });
})();
