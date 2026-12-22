/* Hoard Hub: modes (facet modes). The selector in the header, the editor and the commands of the palette, over
   /api/modes. The active mode decides what the Home page shows (window.HubModes.shows(block); an empty list is
   everything) and the app it is about gets the first place there; leaving is choosing «Todo».
   Plain DOM, every text es + en, nothing from the data is injected as HTML. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const {el, api, L, lang, bus, toast} = H.ctx;
  const tr = (es, en) => L({es, en});
  const CSS = '/ui/modes.css';
  if (!document.querySelector(`link[href="${CSS}"]`)) {
    const link = document.createElement('link');
    link.rel = 'stylesheet'; link.href = CSS;
    document.head.append(link);
  }
  const BLOCKS = {
    attention: ['Necesita atención', 'Needs attention'], summary: ['Resumen', 'Summary'], resume: ['Seguir donde lo dejaste', 'Pick up where you left off'],
    projects: ['Proyectos', 'Projects'], apps: ['Aplicaciones', 'Applications'], memory: ['Novedades en la memoria', 'New in the memory'],
    freshness: ['Frescura de la memoria', 'Memory freshness'], activity: ['Actividad', 'Activity'], status: ['Estado de la máquina', 'Machine status'],
    things: ['Cosas', 'Things'], suggestion: ['Propuesta del día', 'Suggestion of the day'], night: ['Turno de noche', 'Night shift'], time: ['Barra del tiempo', 'Timeline'],
  };
  const WHY = {window: ['tiene una ventana abierta', 'it has an open window'], working: ['está trabajando', 'it is working'], gpu: ['usa la gráfica', 'it uses the GPU'],
    calls: ['la están usando', 'someone is using it'], keep_alive: ['siempre en marcha', 'always running'], service: ['da servicio a otras', 'other apps lean on it'],
    cannot_come_back: ['no se puede volver a arrancar desde aquí', 'it cannot be started from here'], unknown: ['no se sabe si se usa', 'it is not known whether it is used']};
  let view = null, slot = null, dialog = null, editor = null, menu = null, readAt = 0;
  const nameOf = id => (window.hubApplications?.() || []).find(a => a.id === id)?.name || id;
  function button(label, cls, onclick) { const b = el('button', cls, label); b.type = 'button'; b.onclick = onclick; return b; }

  // -- the page ---------------------------------------------------------------------------------------------------------
  function apply(next) {
    const before = view && JSON.stringify([view.active, view.home]);
    view = next;
    document.documentElement.dataset.hubMode = view.active;
    if (before !== JSON.stringify([view.active, view.home])) {
      window.dispatchEvent(new CustomEvent('hub:mode', {detail: {active: view.active, home: view.home}}));
      paintHome();
    }
    drawSelector();
  }
  const shows = block => !view?.home?.blocks?.length || view.home.blocks.includes(block);
  function paintHome() {
    const parts = {'.hub-home-status': 'status', '.hub-attention': 'attention', '.hub-resume': 'projects', '.hub-home-apps': 'apps', '.hub-summary': 'summary'};
    const landing = document.querySelector('#hub-landing');
    if (!landing) return;
    for (const [selector, block] of Object.entries(parts)) for (const node of landing.querySelectorAll(selector)) node.classList.toggle('is-out-of-mode', !shows(block));
    for (const card of landing.querySelectorAll('.ht-card')) card.classList.toggle('is-out-of-mode', !shows(card.dataset.block));
    let focus = landing.querySelector('.md-focus');
    const app = view?.home?.focus;
    if (!app) { focus?.remove(); return; }
    if (focus?.dataset.app === app) return;
    focus?.remove();
    focus = el('div', 'md-focus'); focus.dataset.app = app;
    focus.append(button(tr(`Abrir ${nameOf(app)}`, `Open ${nameOf(app)}`), 'primary', () => window.hubOpenApplication?.(app)));
    landing.prepend(focus);
  }

  async function refresh() {
    const res = await api('/api/modes').catch(() => null);
    if (res?.ok) { readAt = Date.now(); apply(res); }
    if (view?.applying) setTimeout(refresh, 1500);
  }
  async function set(id) {
    menu?.remove(); menu = null;
    const res = await api('/api/modes/set', {id}).catch(error => ({ok: false, error: String(error)}));
    if (!res?.ok) { toast(res?.error || tr('No se pudo cambiar de modo', 'Could not change the mode'), 'err'); return; }
    apply(res);
    toast(id === 'todo' ? tr('Sin modo', 'No mode') : tr(`Modo ${L(res.mode.name)}`, `${L(res.mode.name)} mode`), 'ok');
    let last = res;
    for (let n = 0; last?.applying && n < 60; n += 1) { await new Promise(done => setTimeout(done, 1500)); last = await api('/api/modes').catch(() => null); }
    if (!last?.ok) return;
    apply(last);
    const errors = last.last?.errors || [];
    if (errors.length) toast(tr('No todo se pudo preparar', 'Not everything could be prepared'), 'err', errors.map(e => `${nameOf(e.what)}: ${e.error}`).join(' · '));
  }

  // -- the selector ---------------------------------------------------------------------------------------------------------
  function drawSelector() {
    if (!slot || !view) return;
    const open = menu?.isConnected;
    const label = L(view.mode.name);
    let main = slot.querySelector('.md-current');
    if (!main) {
      main = button('', 'ghost md-current', () => (menu?.isConnected ? closeMenu() : openMenu()));
      main.setAttribute('aria-haspopup', 'menu'); slot.replaceChildren(main);
    }
    main.textContent = tr('Modo: ', 'Mode: ') + label; main.classList.toggle('is-on', view.active !== 'todo');
    main.setAttribute('aria-label', tr(`Modo: ${label}`, `Mode: ${label}`)); main.setAttribute('aria-expanded', String(!!open));
    main.title = view.until ? tr(`Hasta las ${new Date(view.until * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})}`, `Until ${new Date(view.until * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})}`) : tr('Cambiar de modo', 'Change mode');
    main.setAttribute('aria-busy', String(!!view.applying));
  }
  function closeMenu() { menu?.remove(); menu = null; slot?.querySelector('.md-current')?.setAttribute('aria-expanded', 'false'); }
  function openMenu() {
    menu = el('div', 'md-menu'); menu.setAttribute('role', 'menu');
    for (const mode of view.modes) {
      const item = button(L(mode.name), 'md-item', () => set(mode.id)); item.setAttribute('role', 'menuitemradio'); item.setAttribute('aria-checked', String(mode.id === view.active)); item.dataset.mode = mode.id;
      menu.append(item);
    }
    const edit = button(tr('Editar modos…', 'Edit modes…'), 'md-item md-edit', () => { closeMenu(); openEditor(); }); edit.setAttribute('role', 'menuitem'); menu.append(edit);
    menu.onkeydown = event => {
      const items = [...menu.querySelectorAll('button')], at = items.indexOf(document.activeElement);
      if (event.key === 'Escape') { closeMenu(); slot.querySelector('.md-current').focus(); }
      else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); items[(at + (event.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus(); }
    };
    slot.append(menu); slot.querySelector('.md-current').setAttribute('aria-expanded', 'true');
    (menu.querySelector('[aria-checked="true"]') || menu.firstChild).focus();
  }
  document.addEventListener('pointerdown', event => { if (menu && !slot.contains(event.target)) closeMenu(); }, true);

  // -- the editor --------------------------------------------------------------------------------------------------------------
  // What there is on the desk to choose from: its kinds and its projects.
  let desk = {types: [], projects: []};
  async function readDesk() { try { const [{D}, {plural}] = await Promise.all([import('/ui/desk_data.js'), import('/ui/desk_text.js')]); const kinds = new Set([...D.labels.keys(), ...view.modes.flatMap(m => m.home?.types || [])]); desk = {types: [...kinds].map(id => [id, plural(id, D.labels.get(id))]).sort((a, b) => a[1].localeCompare(b[1])), projects: D.projects.map(p => ['p:' + p.id, p.title])}; } catch (_) { /* without the desk, what the mode already had */ } }
  async function openEditor(id) {
    await readDesk();
    if (!dialog) { dialog = el('dialog', 'md-dialog'); editor = el('div'); dialog.append(editor); document.body.append(dialog); }
    dialog.setAttribute('aria-label', tr('Modos', 'Modes'));
    drawEditor(id || view.active); if (!dialog.open) dialog.showModal();
  }
  const field = (label, input) => { const l = el('label', 'md-field'); l.append(el('span', '', label), input); return l; };
  function input(value, type = 'text') { const i = el('input'); i.type = type; i.value = value ?? ''; return i; }
  function choice(options, value) { const s = el('select'); for (const [v, label] of options) { const o = el('option', '', label); o.value = v; s.append(o); } s.value = value; return s; }
  function checks(options, chosen, legend) {
    const set = el('fieldset', 'md-checks'); set.append(el('legend', '', legend));
    const boxes = options.map(([v, label]) => { const l = el('label'); const c = input('', 'checkbox'); c.checked = chosen.includes(v); c.value = v; l.append(c, document.createTextNode(' ' + label)); set.append(l); return c; });
    return {node: set, get: () => boxes.filter(b => b.checked).map(b => b.value)};
  }
  /** App ids typed by name, with the catalogue as suggestions. */
  function appsField(label, ids) {
    const text = input(ids.map(i => (i === '*' ? tr('todas las demás', 'all the others') : nameOf(i))).join(', ')); text.setAttribute('list', 'md-apps');
    const known = new Map((window.hubApplications?.() || []).flatMap(a => [[a.name.toLowerCase(), a.id], [a.id, a.id]]));
    return {node: field(label, text), get: () => text.value.split(',').map(x => x.trim()).filter(Boolean).map(x => (/^(\*|todas las dem[aá]s|all the others)$/i.test(x) ? '*' : known.get(x.toLowerCase()) || x.toLowerCase()))};
  }
  function drawEditor(id) {
    const creating = id === '';
    const mode = view.modes.find(m => m.id === id) || {id: '', name: {es: '', en: ''}, home: {blocks: [], focus: ''}, apps: {prepare: [], open: [], groups: [], sleep: [], keep: []},
      models: {services: [], ollama: [], free: []}, interrupt: {who: 'all', apps: [], topics: [], urgent: true}, sphere: '', enter: {hours: [], apps: [], leave_with_app: true}};
    const none = mode.id === 'todo';
    editor.replaceChildren();            // its own box: the copilot keeps its launcher inside an open dialog
    const list = el('div', 'md-list'); list.setAttribute('role', 'tablist');
    for (const m of view.modes) { const b = button(L(m.name), 'ghost', () => drawEditor(m.id)); b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', String(m.id === id)); list.append(b); }
    const add = button(tr('Nuevo modo', 'New mode'), 'ghost', () => drawEditor('')); add.setAttribute('role', 'tab'); add.setAttribute('aria-selected', String(creating)); list.append(add);
    const form = el('form', 'md-form');
    const options = el('datalist'); options.id = 'md-apps'; for (const a of window.hubApplications?.() || []) { const o = el('option'); o.value = a.name; options.append(o); } form.append(options);
    const nameEs = input(mode.name.es), nameEn = input(mode.name.en); nameEs.required = true;
    const names = el('div', 'md-row'); names.append(field(tr('Nombre', 'Name (Spanish)'), nameEs), field(tr('Nombre en inglés', 'Name'), nameEn)); form.append(names);
    const kept = {types: mode.home.types || [], apps: mode.home.apps || [], projects: mode.home.projects || []};
    const withKept = (options, ids) => [...options, ...ids.filter(x => !options.some(([v]) => v === x)).map(x => [x, x])];
    const types = none ? null : checks(withKept(desk.types, kept.types), kept.types, tr('Qué cosas salen en la Mesa (ninguna marcada: todas)', 'What shows on the Desk (none ticked: everything)'));
    const from = none ? null : appsField(tr('Solo de estas apps', 'Only from these apps'), kept.apps);
    const inProjects = none || !(desk.projects.length || kept.projects.length) ? null : checks(withKept(desk.projects, kept.projects), kept.projects, tr('Solo de estos proyectos', 'Only from these projects'));
    if (types) form.append(types.node, from.node); if (inProjects) form.append(inProjects.node);
    const ON_DESK = ['night', 'suggestion', 'time'], part = (keys, legend) => checks(keys.map(k => [k, tr(...BLOCKS[k])]), mode.home.blocks, legend);
    const above = part(ON_DESK, tr('Con las cosas', 'With the things')), page = part(Object.keys(BLOCKS).filter(k => !ON_DESK.includes(k) && k !== 'things'), tr('En la página Resumen (nada marcado en ninguna: todo)', 'On the Overview page (nothing ticked in either: everything)'));
    form.append(above.node, page.node);
    const blocks = {get: () => { const l = [...above.get(), ...page.get()]; return l.length && mode.home.blocks.includes('things') ? [...l, 'things'] : l; }};
    const chosen = () => ({types: types ? types.get() : [], apps: from ? from.get() : [], projects: inProjects ? inProjects.get() : kept.projects});
    let read = () => ({});
    if (!none) {
      const open = appsField(tr('Abrir', 'Open'), mode.apps.open), prepare = appsField(tr('Tener preparadas', 'Have ready'), mode.apps.prepare);
      const sleep = appsField(tr('Dejar dormir', 'Let sleep'), mode.apps.sleep), keep = appsField(tr('No dormir nunca', 'Never let sleep'), mode.apps.keep);
      const apps = el('fieldset'); apps.append(el('legend', '', tr('Aplicaciones', 'Applications')), open.node, prepare.node, sleep.node, keep.node);
      const all = button(tr('Dormir todas las demás', 'Let all the others sleep'), 'ghost small', () => { sleep.node.querySelector('input').value = tr('todas las demás', 'all the others'); }); apps.append(all);
      const groups = view.groups.length ? checks(view.groups.map(g => [g, g]), mode.apps.groups, tr('Grupos de arranque', 'Launch groups')) : null; if (groups) apps.append(groups.node);
      form.append(apps);
      const services = input(mode.models.services.map(s => s.id + (s.gpu === null || s.gpu === undefined ? '' : `=${s.gpu}`)).join(', ')), ollama = input(mode.models.ollama.join(', ')), free = input(mode.models.free.join(', '));
      services.placeholder = 'comfyui=1'; const models = el('fieldset');
      models.append(el('legend', '', tr('Gráficas', 'GPUs')), field(tr('Servidores en marcha (servidor=gráfica)', 'Servers running (server=GPU)'), services),
        field(tr('Modelos de Ollama cargados', 'Ollama models loaded'), ollama), field(tr('Servidores que se liberan', 'Servers to free'), free)); form.append(models);
      const who = choice([['all', tr('Todas las apps', 'Every app')], ['apps', tr('Solo estas', 'Only these')], ['none', tr('Nadie', 'Nobody')]], mode.interrupt.who);
      const mine = appsField(tr('Apps', 'Apps'), mode.interrupt.apps);
      const topics = checks(view.topics.map(t => [t.id, L(t.name)]), mode.interrupt.topics, tr('Y además', 'And also'));
      const urgent = el('label', 'md-line'); const urgentBox = input('', 'checkbox'); urgentBox.checked = mode.interrupt.urgent; urgent.append(urgentBox, document.createTextNode(' ' + tr('Lo urgente pasa siempre', 'Urgent things always get through')));
      const stop = el('fieldset'); stop.append(el('legend', '', tr('Quién puede interrumpir', 'Who may interrupt')), who, mine.node, topics.node, urgent);
      const sync = () => { mine.node.hidden = topics.node.hidden = who.value !== 'apps'; }; who.onchange = sync; sync(); form.append(stop);
      const sphere = choice([['', tr('La que esté puesta', 'Whichever is set')], ...view.spheres.map(s => [s.id, L(s.name)])], mode.sphere); form.append(field(tr('Esfera', 'Sphere'), sphere));
      const enter = el('fieldset'); enter.append(el('legend', '', tr('Entrar solo', 'Enter by itself')));
      const hours = el('div'), rows = [];
      const addHours = h => {
        const row = el('div', 'md-row'); const a = input(h.start, 'time'), b = input(h.end, 'time');
        const days = choice([['daily', tr('todos los días', 'every day')], ['weekdays', tr('de lunes a viernes', 'Monday to Friday')], ['weekends', tr('fines de semana', 'weekends')], ...(typeof h.days === 'string' && ['daily', 'weekdays', 'weekends'].includes(h.days) ? [] : [['own', [].concat(h.days).join(', ')]])],
          ['daily', 'weekdays', 'weekends'].includes(h.days) ? h.days : 'own');
        const entry = {get: () => ({start: a.value, end: b.value, days: days.value === 'own' ? h.days : days.value})};
        a.setAttribute('aria-label', tr('Desde', 'From')); b.setAttribute('aria-label', tr('Hasta', 'To'));
        row.append(a, b, days, button(tr('Quitar', 'Remove'), 'ghost small', () => { rows.splice(rows.indexOf(entry), 1); row.remove(); })); rows.push(entry); hours.append(row);
      };
      mode.enter.hours.forEach(addHours);
      const byApp = appsField(tr('Al abrir', 'When this opens'), mode.enter.apps);
      const leave = el('label', 'md-line'); const leaveBox = input('', 'checkbox'); leaveBox.checked = mode.enter.leave_with_app; leave.append(leaveBox, document.createTextNode(' ' + tr('Y salir al cerrarla', 'And leave when it closes')));
      enter.append(hours, button(tr('Añadir horario', 'Add hours'), 'ghost small', () => addHours({start: '09:00', end: '11:00', days: 'daily'})), byApp.node, leave); form.append(enter);
      const texts = node => node.value.split(',').map(x => x.trim()).filter(Boolean);
      read = () => ({home: {blocks: blocks.get(), focus: open.get()[0] || '', ...chosen()}, apps: {open: open.get(), prepare: prepare.get(), sleep: sleep.get(), keep: keep.get(), groups: groups ? groups.get() : mode.apps.groups},
        models: {services: texts(services).map(s => { const [name, gpu] = s.split('='); return {id: name.trim(), gpu: gpu === undefined ? null : /^\d+$/.test(gpu.trim()) ? Number(gpu) : gpu.trim()}; }), ollama: texts(ollama), free: texts(free)},
        interrupt: {who: who.value, apps: mine.get(), topics: topics.get(), urgent: urgentBox.checked}, sphere: sphere.value,
        enter: {hours: rows.map(r => r.get()), apps: byApp.get(), leave_with_app: leaveBox.checked}});
    } else read = () => ({home: {blocks: blocks.get(), focus: '', ...kept}});
    const foot = el('div', 'md-foot'); const save = el('button', 'primary', tr('Guardar', 'Save')); save.type = 'submit'; foot.append(save);
    const plan = el('p', 'md-plan'); plan.setAttribute('role', 'status');
    if (!creating && !none) {
      foot.append(button(tr('Qué haría ahora', 'What it would do now'), 'ghost', async () => {
        plan.textContent = tr('Mirando…', 'Checking…');
        const res = await api('/api/modes/plan?id=' + encodeURIComponent(mode.id)).catch(() => null);
        if (!res?.ok) { plan.textContent = res?.error || 'error'; return; }
        const names = ids => ids.map(nameOf).join(', '), bits = [];
        if (res.start.length) bits.push(tr('Arranca ', 'Starts ') + names(res.start)); if (res.sleep.length) bits.push(tr('Duerme ', 'Puts to sleep ') + names(res.sleep));
        if (res.wake.length) bits.push(tr('Despierta ', 'Wakes ') + names(res.wake)); if (res.missing.length) bits.push(tr('No están instaladas: ', 'Not installed: ') + res.missing.join(', '));
        for (const s of res.stay) bits.push(tr(`${nameOf(s.app)} se queda: ${tr(...(WHY[s.why] || [s.why, s.why]))}`, `${nameOf(s.app)} stays: ${tr(...(WHY[s.why] || [s.why, s.why]))}`));
        plan.textContent = bits.length ? bits.join('. ') + '.' : tr('No cambia ninguna aplicación.', 'It changes no application.');
      }), button(tr('Borrar modo', 'Delete mode'), 'ghost', async event => {
        if (event.target.dataset.sure !== '1') { event.target.dataset.sure = '1'; event.target.textContent = tr('¿Borrarlo?', 'Delete it?'); return; }
        const res = await api('/api/modes/remove', {id: mode.id}); if (!res?.ok) { toast(res?.error || 'error', 'err'); return; }
        await refresh(); drawEditor('todo');
      }));
    }
    foot.append(button(tr('Cerrar', 'Close'), 'ghost', () => dialog.close())); form.append(plan, foot);
    form.onsubmit = async event => {
      event.preventDefault();
      const res = await api('/api/modes/save', {mode: {...(creating ? {} : {id: mode.id}), name: {es: nameEs.value.trim(), en: nameEn.value.trim()}, ...read()}}).catch(error => ({ok: false, error: String(error)}));
      if (!res?.ok) { toast(res?.error || 'error', 'err'); return; }
      toast(tr('Modo guardado', 'Mode saved'), 'ok'); await refresh(); drawEditor(res.mode.id);
    };
    const title = el('header', 'md-head'); title.append(el('h2', '', tr('Modos', 'Modes')), list); editor.append(title, form);
  }

  // -- the palette ---------------------------------------------------------------------------------------------------------------
  (window.HubPaletteSources ||= []).push(() => (view?.modes || []).map(mode => ({
    id: 'mode:' + mode.id, mode: 'both', group: tr('Modos', 'Modes'), title: mode.id === 'todo' ? tr('Salir del modo', 'Leave the mode') : tr('Modo ', 'Mode: ') + L(mode.name),
    detail: mode.id === view.active ? tr('Activo', 'Active') : '', keywords: `modo mode concentracion focus ${mode.name.es} ${mode.name.en}`, run: () => set(mode.id),
  })).filter(cmd => !(cmd.id === 'mode:todo' && view.active === 'todo')).concat([{id: 'mode:edit', mode: 'actions', group: tr('Modos', 'Modes'), title: tr('Editar modos', 'Edit modes'), detail: '', keywords: 'modo mode crear', run: () => openEditor()}]));

  H.register('modes', {
    placement: 'header', label: {es: 'Modo', en: 'Mode'}, order: 5,
    mount(container) { slot = container; slot.classList.add('md-slot'); refresh(); bus.addEventListener('lang', () => { closeMenu(); drawSelector(); document.querySelector('.md-focus')?.remove(); paintHome(); }); },
    load: refresh, tick: () => { if (Date.now() - readAt > 20000) refresh(); },
  });
  new MutationObserver(() => { if (view) paintHome(); }).observe(document.querySelector('#hub-landing') || document.body, {childList: true, subtree: true});
  window.HubModes = {active: () => view?.active, list: () => view?.modes || [], set, shows, openEditor, refresh};
})();
