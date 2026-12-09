/* Hoard Hub UI — Ágora debates (companion to agora.js, like agora_blocks.js).
   Paints, inside a thread or task conversation, the findings board of its debates: columns by status
   (proposed / challenged / verified / rejected), the consensus (who verifies what), the frozen snapshot, and the
   person's controls: open a debate, file a finding, verify / challenge / reject one, close the debate (outcome into
   the decision log, tasks from the adopted findings). Spanish and English. */
(() => {
  "use strict";
  const H = window.HubFacets;
  if (!H || !H.ctx) return;
  const { el, toast, L, fmtWhen } = H.ctx;

  const S = {
    debates: { es: "Debates", en: "Debates" },
    open_debate: { es: "Abrir debate", en: "Open debate" },
    title: { es: "Título (por defecto, el del hilo)", en: "Title (defaults to the thread's)" },
    question: { es: "Pregunta (por defecto, el primer mensaje)", en: "Question (defaults to the first message)" },
    participants: { es: "Participantes (ids separados por comas)", en: "Participants (comma-separated ids)" },
    files: { es: "Ficheros enlazados, uno por línea (ruta#L10-L20)", en: "Linked files, one per line (path#L10-L20)" },
    commits: { es: "Commits (separados por comas)", en: "Commits (comma-separated)" },
    start: { es: "Empezar debate", en: "Start debate" },
    col_proposed: { es: "Propuestos", en: "Proposed" }, col_challenged: { es: "Cuestionados", en: "Challenged" },
    col_verified: { es: "Verificados", en: "Verified" }, col_rejected: { es: "Rechazados", en: "Rejected" },
    open: { es: "abierto", en: "open" }, closed: { es: "cerrado", en: "closed" },
    snapshot: { es: "Instantánea congelada", en: "Frozen snapshot" },
    consensus: { es: "Consenso", en: "Consensus" },
    verify: { es: "Verificar", en: "Verify" }, challenge: { es: "Cuestionar", en: "Challenge" },
    reject: { es: "Rechazar", en: "Reject" }, note: { es: "Nota (qué has comprobado o qué falla)", en: "Note (what you checked or what is wrong)" },
    need_note: { es: "Escribe una nota para cuestionar o rechazar.", en: "Write a note to challenge or reject." },
    verified_by: { es: "verifican", en: "verified by" }, challenged_by: { es: "cuestionan", en: "challenged by" },
    rejected_by: { es: "rechazan", en: "rejected by" }, evidence: { es: "Evidencia", en: "Evidence" },
    add_finding: { es: "Añadir hallazgo", en: "Add finding" }, claim: { es: "Afirmación", en: "Claim" },
    evidence_lines: { es: "Evidencia, una por línea (ruta#L1-L9, commit, URL, $ comando)", en: "Evidence, one per line (path#L1-L9, commit, URL, $ command)" },
    file_it: { es: "Archivar hallazgo", en: "File finding" },
    close: { es: "Cerrar debate", en: "Close debate" }, outcome: { es: "Resultado (entra en el registro de decisiones)", en: "Outcome (goes into the decision log)" },
    spawn: { es: "Crear tareas de los hallazgos verificados con adopt/adapt", en: "Open tasks from verified adopt/adapt findings" },
    close_it: { es: "Cerrar y registrar decisión", en: "Close and record decision" },
    outcome_label: { es: "Resultado", en: "Outcome" }, decision: { es: "Decisión en el hilo", en: "Decision in thread" },
    tasks: { es: "Tareas", en: "Tasks" }, none: { es: "Sin hallazgos todavía.", en: "No findings yet." },
    d_adopt: { es: "adoptar", en: "adopt" }, d_adapt: { es: "adaptar", en: "adapt" }, d_drop: { es: "descartar", en: "drop" },
    d_needs_luis: { es: "Pendiente de ti", en: "Waiting for you" },
    d_needs_person: { es: "Pendiente de ti", en: "Waiting for you" }, round: { es: "ronda", en: "round" },
    filed: { es: "archivados", en: "filed" }, done: { es: "Hecho", en: "Done" },
    files_n: { es: "fichero(s)", en: "file(s)" }, commits_n: { es: "commit(s)", en: "commit(s)" },
    notes_n: { es: "nota(s)", en: "note(s)" },
    amend: { es: "Corregir", en: "Amend" }, save_amend: { es: "Guardar corrección", en: "Save amendment" },
    more_evidence: { es: "Más evidencia, una por línea", en: "More evidence, one per line" },
    withdraw: { es: "Retirar", en: "Withdraw" },
    repo: { es: "Repositorio (fija los ficheros a su HEAD; en una tarea, el suyo)", en: "Repository (pins the files to its HEAD; a task's by default)" },
  };
  const t = (k) => L(S[k] || { es: k, en: k });
  const STATUSES = ["proposed", "challenged", "verified", "rejected"];
  const dispositions = () => ["adopt", "adapt", "drop", H.ctx.agoraPerson ? "needs_person" : "needs_luis"];
  const cache = new Map();      // detail key -> last debates payload (repaint without flicker)
  const drafts = new Map();     // draft id -> text typed by the person (survives detail rebuilds)
  const inflight = new Set();
  const formsOpen = new Set();
  let viewer;
  const personId = () => H.ctx.agoraPerson?.id || viewer;

  function injectCss() {
    if (document.getElementById("css-agora-debate")) return;
    const css = document.createElement("style");
    css.id = "css-agora-debate";
    css.textContent = `
      .ag-debates { display: grid; gap: 10px; margin: 6px 0 10px; }
      .ag-deb-head { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
      .ag-deb-head h4 { margin: 0; font-size: var(--hub-fs-1, 12px); text-transform: uppercase; letter-spacing: .4px; color: var(--muted); }
      .ag-deb { border: 1px solid var(--line, #333); border-radius: 10px; padding: 8px 10px; display: grid; gap: 8px; }
      .ag-deb-title { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
      .ag-deb-title b { font-size: var(--hub-fs-2, 14px); }
      .ag-deb-pill { font-size: var(--hub-fs-1, 12px); padding: 1px 7px; border-radius: 999px; border: 1px solid var(--line, #444); color: var(--muted); }
      .ag-deb-pill.open { color: var(--green, #3fb950); border-color: currentColor; }
      .ag-deb-cons { font-size: var(--hub-fs-1, 12px); color: var(--muted); display: flex; gap: 10px; flex-wrap: wrap; }
      .ag-deb-cons span b { color: var(--text, inherit); }
      .ag-deb-board { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 8px; }
      .ag-deb-col { border-radius: 8px; padding: 6px; display: grid; gap: 6px; align-content: start; min-height: 60px;
                    background: color-mix(in srgb, var(--card, #1a1a1a) 85%, transparent); border-top: 3px solid var(--line, #444); }
      .ag-deb-col.challenged { border-top-color: var(--amber, #d29922); }
      .ag-deb-col.verified { border-top-color: var(--green, #3fb950); }
      .ag-deb-col.rejected { border-top-color: var(--red, #f85149); }
      .ag-deb-col h5 { margin: 0; font-size: var(--hub-fs-1, 12px); text-transform: uppercase; letter-spacing: .4px; color: var(--muted); }
      .ag-fnd { border: 1px solid var(--line, #333); border-radius: 7px; padding: 6px 7px; display: grid; gap: 5px; font-size: var(--hub-fs-2, 14px);
                background: var(--card, #161616); }
      .ag-fnd-top { display: flex; gap: 6px; align-items: baseline; flex-wrap: wrap; font-size: var(--hub-fs-1, 12px); color: var(--muted); }
      .ag-fnd-top b { color: var(--text, inherit); font-size: var(--hub-fs-1, 12px); }
      .ag-fnd-claim { white-space: pre-wrap; word-break: break-word; }
      .ag-fnd ul { margin: 0; padding-left: 16px; font-size: var(--hub-fs-1, 12px); }
      .ag-fnd li code { font-size: var(--hub-fs-1, 12px); word-break: break-all; }
      .ag-fnd pre, .ag-deb pre { margin: 0; white-space: pre-wrap; word-break: break-word; font-size: var(--hub-fs-1, 12px); max-height: 180px; overflow: auto; }
      .ag-fnd-who { font-size: var(--hub-fs-1, 12px); color: var(--muted); }
      .ag-fnd-act { display: grid; gap: 4px; }
      .ag-fnd-act textarea, .ag-deb-form textarea, .ag-deb-form input { width: 100%; box-sizing: border-box; }
      .ag-fnd-act textarea { min-height: 34px; resize: vertical; font-size: var(--hub-fs-1, 12px); }
      .ag-fnd-btns { display: flex; gap: 4px; flex-wrap: wrap; }
      .ag-deb-form { display: grid; gap: 6px; padding: 8px; border: 1px dashed var(--line, #444); border-radius: 8px; }
      .ag-deb-form .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
      .ag-deb details summary { cursor: pointer; font-size: var(--hub-fs-1, 12px); color: var(--muted); }
    `;
    document.head.appendChild(css);
  }

  const detailNow = () => document.querySelector(".ag-detail");
  const spaceOf = (detail) => (detail && detail.dataset.spaceId) || "ecosystem";

  function get(detail, path) {
    const sid = spaceOf(detail);
    return H.ctx.api(sid === "ecosystem" ? path : path + (path.includes("?") ? "&" : "?") + "space_id=" + encodeURIComponent(sid));
  }

  async function post(detail, op, body) {
    const r = await H.ctx.api("/api/agora/" + op, { space_id: spaceOf(detail), ...body });
    if (!r || !r.ok) { toast((r && r.error) || "error", "err"); return null; }
    return r;
  }

  function draft(id, tag = "textarea", placeholder = "") {
    const node = el(tag);
    node.placeholder = placeholder;
    node.dataset.draft = id;
    node.value = drafts.get(id) || "";
    node.addEventListener("input", () => drafts.set(id, node.value));
    return node;
  }

  const clear = (...ids) => ids.forEach((id) => drafts.delete(id));
  const lines = (text) => String(text || "").split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
  const csvList = (text) => String(text || "").split(/[,\n]/).map((s) => s.trim()).filter(Boolean);

  function keyOf(detail) {
    const m = /^(thread|task)-(\d+)$/.exec((detail && detail.dataset.key) || "");
    return m ? { type: m[1], id: Number(m[2]), key: `${spaceOf(detail)}:${m[1]}-${m[2]}` } : null;
  }

  function query(k) {
    return `/api/agora/debates?full=1&${k.type === "task" ? "task_id" : "thread_id"}=${k.id}`;
  }

  function evidenceItem(e) {
    const li = el("li");
    li.appendChild(el("span", "", `[${e.kind}] `));
    if (e.kind === "url" && /^https?:\/\//i.test(e.ref || "")) {
      const a = el("a", "", e.ref); a.href = e.ref; a.target = "_blank"; a.rel = "noopener"; li.appendChild(a);
    } else {
      li.appendChild(el("code", "", e.ref || e.note || ""));
    }
    if (e.output) {
      const d = el("details"); d.appendChild(el("summary", "", "output")); d.appendChild(el("pre", "", e.output)); li.appendChild(d);
    }
    if (e.note && e.ref) li.appendChild(el("div", "ag-fnd-who", e.note));
    return li;
  }

  function stanceBox(detail, debate, f, rerender) {
    const box = el("div", "ag-fnd-act");
    const id = `deb-${debate.id}-f${f.id}`;
    const ta = draft(id, "textarea", t("note"));
    const row = el("div", "ag-fnd-btns");
    const own = f.author === personId();   // the person's own finding: only withdrawing it makes sense
    for (const op of own ? ["reject"] : ["verify", "challenge", "reject"]) {
      const b = el("button", op === "verify" ? "small primary" : "small", own ? t("withdraw") : t(op));
      b.dataset.op = op; b.dataset.finding = String(f.id);
      b.onclick = async () => {
        const note = ta.value.trim();
        if (op !== "verify" && !note) { toast(t("need_note"), "err"); ta.focus(); return; }
        b.disabled = true;
        const r = await post(detail, "debate_" + op, { finding_id: f.id, debate_id: debate.id, note });
        b.disabled = false;
        if (r) { clear(id); rerender(r); }
      };
      row.appendChild(b);
    }
    box.appendChild(ta); box.appendChild(row);
    return box;
  }

  function findingCard(detail, debate, f, rerender) {
    const card = el("div", "ag-fnd");
    card.dataset.finding = String(f.id);
    const top = el("div", "ag-fnd-top");
    top.appendChild(el("b", "", `F${f.id}`));
    top.appendChild(el("span", "", f.author));
    top.appendChild(el("span", "ag-deb-pill", t("d_" + f.disposition)));
    top.appendChild(el("span", "", `${t("round")} ${f.round}`));
    card.appendChild(top);
    card.appendChild(el("div", "ag-fnd-claim", f.claim));
    if ((f.evidence || []).length) {
      const ul = el("ul");
      for (const e of f.evidence) ul.appendChild(evidenceItem(e));
      card.appendChild(ul);
    }
    const who = [];
    for (const k of ["verified_by", "challenged_by", "rejected_by"]) if ((f[k] || []).length) who.push(`${t(k)}: ${f[k].join(", ")}`);
    if (who.length) card.appendChild(el("div", "ag-fnd-who", who.join(" · ")));
    const notes = (f.events || []).filter((e) => ["verify", "challenge", "reject"].includes(e.kind) && e.note);
    if (notes.length) {
      const d = el("details");
      d.appendChild(el("summary", "", `${notes.length} ${t("notes_n")}`));
      for (const e of notes) d.appendChild(el("div", "ag-fnd-who", `#${e.seq} ${e.author} · ${t(e.kind)} · ${e.note}`));
      card.appendChild(d);
    }
    if (debate.status === "open") {
      // stances on others' findings; on the person's own, withdrawing it (once withdrawn there is nothing left to do)
      if (f.author !== personId() || f.status !== "rejected") card.appendChild(stanceBox(detail, debate, f, rerender));
      card.appendChild(toggle(t("amend"), `deb-${debate.id}-f${f.id}-amend`, () => amendForm(detail, debate, f, rerender)));
    }
    return card;
  }

  // Amend a finding (the person may amend any): a new claim, more evidence, another disposition. A changed claim
  // sends it back to be verified again; standing challenges stay until their authors answer.
  function amendForm(detail, debate, f, rerender) {
    const form = el("div", "ag-deb-form");
    const base = `deb-${debate.id}-f${f.id}-amend`;
    const claim = draft(base + "-claim", "textarea", t("claim"));
    if (!drafts.has(base + "-claim")) claim.value = f.claim || "";
    const ev = draft(base + "-ev", "textarea", t("more_evidence"));
    const disp = el("select");
    const options = dispositions();
    for (const d of options) { const o = el("option", "", t("d_" + d)); o.value = d; disp.appendChild(o); }
    disp.value = drafts.get(base + "-disp") || (options.includes(f.disposition) ? f.disposition : options.at(-1));
    disp.onchange = () => drafts.set(base + "-disp", disp.value);
    const go = el("button", "small primary", t("save_amend"));
    go.onclick = async () => {
      const body = { finding_id: f.id, debate_id: debate.id, disposition: disp.value, evidence: lines(ev.value) };
      const text = claim.value.trim();
      if (text && text !== f.claim) body.claim = text;
      go.disabled = true;
      const r = await post(detail, "debate_finding", body);
      go.disabled = false;
      if (r) { clear(base + "-claim", base + "-ev", base + "-disp"); formsOpen.delete(base); rerender(r); }
    };
    const row = el("div", "row"); row.appendChild(disp); row.appendChild(go);
    form.appendChild(claim); form.appendChild(ev); form.appendChild(row);
    return form;
  }

  function snapshotView(snap) {
    const d = el("details");
    const files = snap.files || [];
    d.appendChild(el("summary", "", `${t("snapshot")} · ${files.length} ${t("files_n")} · ${(snap.commits || []).length} ${t("commits_n")}`
      + (snap.head ? ` · ${String(snap.head).slice(0, 10)}` : "") + (snap.digest ? ` · sha256 ${snap.digest.slice(0, 12)}` : "")));
    const question = el("pre", "", snap.question || "");
    question.dataset.hoardLinks = "on";         // the question is prose (the frozen files below are code)
    d.appendChild(question);
    for (const f of files) {
      d.appendChild(el("div", "ag-fnd-who", f.ref + (f.lines ? ` (L${f.lines[0]}-L${f.lines[1]})` : "")
        + (f.freeze_error ? ` · ${f.freeze_error}` : "")));
      if (f.text) d.appendChild(el("pre", "", f.text));
    }
    if ((snap.commits || []).length) d.appendChild(el("div", "ag-fnd-who", snap.commits.join(" ")));
    return d;
  }

  function consensusView(view) {
    const c = view.consensus || {};
    const row = el("div", "ag-deb-cons");
    // the server's summary is English; the page writes the counts in its own language
    const counts = c.counts || {};
    const summary = STATUSES.filter((s) => counts[s]).map((s) => `${counts[s]} ${t("col_" + s).toLowerCase()}`).join(", ") || t("none");
    const head = el("span"); head.appendChild(el("b", "", t("consensus") + ": ")); head.appendChild(document.createTextNode(summary));
    row.appendChild(head);
    for (const [who, n] of Object.entries(c.participants || {})) {
      row.appendChild(el("span", "", `${who}: ${n.filed} ${t("filed")} · ${n.verify}✓ ${n.challenge}? ${n.reject}✗`));
    }
    return row;
  }

  function boardView(detail, view, rerender) {
    const board = el("div", "ag-deb-board");
    for (const s of STATUSES) {
      const col = el("div", "ag-deb-col " + s);
      col.dataset.status = s;
      const items = view.findings.filter((f) => f.status === s);
      col.appendChild(el("h5", "", `${t("col_" + s)} · ${items.length}`));
      for (const f of items) col.appendChild(findingCard(detail, view.debate, f, rerender));
      board.appendChild(col);
    }
    return board;
  }

  function findingForm(detail, debate, rerender) {
    const form = el("div", "ag-deb-form");
    const base = `deb-${debate.id}-new`;
    const claim = draft(base + "-claim", "textarea", t("claim"));
    const ev = draft(base + "-ev", "textarea", t("evidence_lines"));
    const disp = el("select");
    for (const d of dispositions()) { const o = el("option", "", t("d_" + d)); o.value = d; disp.appendChild(o); }
    disp.value = drafts.get(base + "-disp") || "adopt";
    disp.onchange = () => drafts.set(base + "-disp", disp.value);
    const go = el("button", "small primary", t("file_it"));
    go.onclick = async () => {
      if (!claim.value.trim()) { claim.focus(); return; }
      go.disabled = true;
      const r = await post(detail, "debate_finding", { debate_id: debate.id, claim: claim.value.trim(),
                                                       evidence: lines(ev.value), disposition: disp.value });
      go.disabled = false;
      if (r) { clear(base + "-claim", base + "-ev"); rerender(r); }
    };
    const row = el("div", "row"); row.appendChild(disp); row.appendChild(go);
    form.appendChild(claim); form.appendChild(ev); form.appendChild(row);
    return form;
  }

  function closeForm(detail, debate, rerender) {
    const form = el("div", "ag-deb-form");
    const id = `deb-${debate.id}-outcome`;
    const outcome = draft(id, "textarea", t("outcome"));
    const lab = el("label", "hint"); const cb = el("input"); cb.type = "checkbox"; cb.checked = true;
    lab.appendChild(cb); lab.appendChild(document.createTextNode(" " + t("spawn")));
    const go = el("button", "small primary", t("close_it"));
    go.onclick = async () => {
      if (!outcome.value.trim()) { outcome.focus(); return; }
      go.disabled = true;
      const r = await post(detail, "debate_close", { debate_id: debate.id, outcome: outcome.value.trim(), spawn_tasks: cb.checked });
      go.disabled = false;
      if (r) { clear(id); toast(`${t("done")} · ${t("decision")} ${r.decision_thread_id}` + ((r.tasks || []).length ? ` · ${t("tasks")} #${r.tasks.join(", #")}` : "")); rerender(r); }
    };
    form.appendChild(outcome); const row = el("div", "row"); row.appendChild(lab); row.appendChild(go); form.appendChild(row);
    return form;
  }

  function toggle(label, key, build) {
    const wrap = el("div");
    const b = el("button", "small", label);
    b.dataset.toggle = key;
    const holder = el("div");
    const show = () => { holder.replaceChildren(); if (formsOpen.has(key)) holder.appendChild(build()); };
    b.onclick = () => { if (formsOpen.has(key)) formsOpen.delete(key); else formsOpen.add(key); show(); };
    show();
    wrap.appendChild(b); wrap.appendChild(holder);
    return wrap;
  }

  function debateCard(detail, view, rerender) {
    const d = view.debate;
    const card = el("section", "ag-deb");
    card.dataset.debate = String(d.id);
    const title = el("div", "ag-deb-title");
    title.appendChild(el("b", "", `#${d.id} ${d.title}`));
    title.appendChild(el("span", "ag-deb-pill " + d.status, t(d.status)));
    title.appendChild(el("span", "ag-fnd-who", `${d.opened_by} · ${fmtWhen(d.created)} · ${(d.participants || []).join(", ")}`));
    card.appendChild(title);
    card.appendChild(snapshotView(d.snapshot || {}));
    card.appendChild(consensusView(view));
    if (view.findings.length) card.appendChild(boardView(detail, view, rerender));
    else card.appendChild(el("div", "hint", t("none")));
    if (d.status === "open") {
      const row = el("div", "ag-deb-head");
      row.appendChild(toggle(t("add_finding"), `deb-${d.id}-add`, () => findingForm(detail, d, rerender)));
      row.appendChild(toggle(t("close"), `deb-${d.id}-close`, () => closeForm(detail, d, rerender)));
      card.appendChild(row);
    } else {
      card.appendChild(el("div", "ag-dec", `${t("outcome_label")}: ${d.outcome || ""}`));
      const meta = [`${t("decision")} ${d.decision_thread_id}`];
      if ((d.spawned_tasks || []).length) meta.push(`${t("tasks")}: #${d.spawned_tasks.join(", #")}`);
      card.appendChild(el("div", "ag-fnd-who", meta.join(" · ")));
    }
    return card;
  }

  function openForm(detail, k, rerender) {
    const form = el("div", "ag-deb-form");
    const base = `deb-open-${k.key}`;
    const title = draft(base + "-title", "input", t("title"));
    const question = draft(base + "-q", "textarea", t("question"));
    const people = draft(base + "-p", "input", t("participants"));
    if (!people.value) people.value = "claude, codex";
    const files = draft(base + "-files", "textarea", t("files"));
    const commits = draft(base + "-commits", "input", t("commits"));
    const repo = draft(base + "-repo", "input", t("repo"));
    const go = el("button", "small primary", t("start"));
    go.onclick = async () => {
      go.disabled = true;
      const body = { participants: csvList(people.value), files: lines(files.value), commits: csvList(commits.value) };
      body[k.type === "task" ? "task_id" : "thread_id"] = k.id;
      if (title.value.trim()) body.title = title.value.trim();
      if (question.value.trim()) body.question = question.value.trim();
      if (repo.value.trim()) body.repo = repo.value.trim();
      const r = await post(detail, "debate_open", body);
      go.disabled = false;
      if (r) { clear(base + "-title", base + "-q", base + "-p", base + "-files", base + "-commits", base + "-repo"); formsOpen.delete(base); rerender(r); }
    };
    for (const n of [title, question, people, files, commits, repo]) form.appendChild(n);
    const row = el("div", "row"); row.appendChild(go); form.appendChild(row);
    return form;
  }

  function render(detail, k, data) {
    const wrap = el("section", "ag-debates");
    wrap.dataset.key = k.key;
    const rerender = () => refresh(detail, k, true);
    const head = el("div", "ag-deb-head");
    head.appendChild(el("h4", "", `${t("debates")} · ${(data.debates || []).length}`));
    head.appendChild(toggle(t("open_debate"), `deb-open-${k.key}`, () => openForm(detail, k, rerender)));
    wrap.appendChild(head);
    for (const view of data.debates || []) wrap.appendChild(debateCard(detail, view, rerender));
    return wrap;
  }

  function paint(detail, k, data) {
    injectCss();
    const old = detail.querySelector(".ag-debates");
    const active = document.activeElement;
    const focused = active && active.dataset ? active.dataset.draft : null;
    const caret = focused && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
    const wrap = render(detail, k, data);
    if (old) old.replaceWith(wrap);
    else {
      const msgs = detail.querySelector(".ag-msgs");
      const anchor = msgs && msgs.previousElementSibling && msgs.previousElementSibling.tagName === "H4" ? msgs.previousElementSibling : msgs;
      if (anchor) detail.insertBefore(wrap, anchor); else detail.appendChild(wrap);
    }
    if (focused) {
      const n = wrap.querySelector(`[data-draft="${CSS.escape(focused)}"]`);
      if (n) { n.focus(); if (caret) try { n.setSelectionRange(...caret); } catch (e) { /* inputs without a caret */ } }
    }
  }

  const again = new Map();   // key -> force: a refresh asked while one is in flight runs right after it
  async function refresh(detail, k, force) {
    if (inflight.has(k.key)) { again.set(k.key, Boolean(again.get(k.key) || force)); return; }
    inflight.add(k.key);
    try {
      const r = await get(detail, query(k));
      if (!r || !r.ok) return;
      if (!personId()) {
        const guild = await get(detail, "/api/agora/guild?done_limit=0&offline_limit=0").catch(() => null);
        viewer = guild?.viewer;
      }
      const now = detailNow(); const nk = keyOf(now);
      if (!now || !nk || nk.key !== k.key) return;
      const sig = JSON.stringify(r.debates);
      const prev = cache.get(k.key);
      cache.set(k.key, { sig, data: r });
      const shown = now.querySelector(".ag-debates");
      if (!force && shown && shown.dataset.key === k.key && prev && prev.sig === sig) return;
      paint(now, k, r);
    } catch (e) {
      /* the board must never break the conversation */
    } finally {
      inflight.delete(k.key);
      if (again.has(k.key)) { const f = again.get(k.key); again.delete(k.key); refresh(detailNow(), k, f); }
    }
  }

  function check() {
    const detail = detailNow();
    if (!detail || detail.hidden) return;
    const k = keyOf(detail);
    if (!k) return;
    connect();
    const shown = detail.querySelector(".ag-debates");
    if (shown && shown.dataset.key === k.key) return;
    const c = cache.get(k.key);
    if (c) paint(detail, k, c.data);   // the conversation was rebuilt: put the board back at once
    refresh(detail, k, false);
  }

  const obs = new MutationObserver(check);
  const start = () => obs.observe(document.body, { childList: true, subtree: true });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();

  // Live: the hub's event stream (/api/events/stream, Server-Sent Events named by type) announces every debate write
  // (agora.debate.opened|finding|stance|closed with debate_id and thread_id), so a write made from the terminal, a
  // tool or another page shows on the open board at once. Polling stays as the fallback: every 8 s while the stream
  // is down, every 60 s while it is healthy.
  const DEBATE_EVENTS = ["agora.debate.opened", "agora.debate.finding", "agora.debate.stance", "agora.debate.closed"];
  const POLL_DOWN_MS = 8000, POLL_LIVE_MS = 60000;
  const live = { source: null, healthy: false, events: 0 };
  window.__agoraDebateLive = live;   // read by tests and handy when debugging the page

  function openBoard() {
    const detail = detailNow();
    const k = keyOf(detail);
    return detail && !detail.hidden && k ? { detail, k } : null;
  }

  function onDebateEvent(msg) {
    let ev = null;
    try { ev = JSON.parse(msg.data); } catch (e) { return; }
    live.events += 1;
    const d = (ev && ev.data) || {};
    const open = openBoard();
    if (!open || (d.space_id || "ecosystem") !== spaceOf(open.detail)) return;
    const c = cache.get(open.k.key);
    const threadId = c && c.data && c.data.thread_id;
    if (d.thread_id != null && threadId != null && Number(d.thread_id) !== Number(threadId)) return;
    refresh(open.detail, open.k, false);
  }

  function connect() {
    if (live.source || typeof EventSource === "undefined") return;
    const src = new EventSource("/api/events/stream");
    live.source = src;
    src.onopen = () => {
      const recovered = !live.healthy;
      live.healthy = true;
      const open = openBoard();
      if (recovered && open) refresh(open.detail, open.k, false);   // catch up on what happened while it was down
    };
    src.onerror = () => {
      live.healthy = false;
      // a dropped connection reconnects by itself; one refused with an HTTP error (a restarting hub) is CLOSED for
      // good, so forget it and the 2 s tick opens a new stream
      if (src.readyState === 2) { src.close(); if (live.source === src) live.source = null; }
    };
    for (const type of DEBATE_EVENTS) src.addEventListener(type, onDebateEvent);
  }

  let lastPoll = 0;
  setInterval(() => {
    const open = openBoard();
    if (!open || document.hidden) return;
    connect();
    const every = live.healthy ? POLL_LIVE_MS : POLL_DOWN_MS;
    if (Date.now() - lastPoll < every) return;
    lastPoll = Date.now();
    refresh(open.detail, open.k, false);
  }, 2000);
})();
