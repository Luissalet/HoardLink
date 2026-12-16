/* «Encargos entre apps»: the errands shared by the Hub and Faustus, as a panel of Hoy (the unfinished ones) and as
   their own tab (#hub/flows, every errand; ?flow_id= opens one). Only an explicit action contacts a receiver. */
(() => {
  'use strict';
  const {el, api, L, toast, fmtWhen, bus} = window.HubFacets.ctx;
  const tr = (es, en) => L({es, en});
  const css = el('link');
  css.rel = 'stylesheet';
  css.href = '/ui/flows.css';
  document.head.append(css);
  const panel = el('section', 'hf-panel');
  panel.hidden = true;
  const states = {
    paused: ['En pausa', 'Paused'], waiting: ['Por hacer', 'Waiting'], done: ['Hecho', 'Done'],
    pending: ['En la aplicación', 'Pending in app'], running: ['En curso', 'Running'],
    failed: ['Falló', 'Failed'], blocked: ['Espera otro paso', 'Blocked'],
    needs_confirm: ['Sin confirmar', 'Unconfirmed'],
  };
  const label = s => tr(...states[s]);
  const button = (text, run, cls = 'ghost small') => {
    const b = el('button', cls, text);
    b.type = 'button';
    b.onclick = run;
    return b;
  };
  let flows = [], selected = null, expanded = false, stale = false, loading = false, read = false;
  let revision = 0, detailRequest = 0, busy = false, notice = '', confirmation = null;
  const unfinished = f => f.state !== 'done';
  const message = () => tr('No se pudieron actualizar los encargos.', 'Could not refresh errands.');
  function ask(text, yes, run) {
    confirmation = {text, yes, run};
    draw();
    panel.querySelector('.hf-cancel')?.focus({preventScroll: true});
  }
  async function openResult(step) {
    const client = window.HubOpenUri;
    const {uri, locator} = step.result;
    const flow = selected;
    try {
      const where = await client.resolve(uri, locator);
      if (flow !== selected) return;
      const hit = {uri, locator, title: step.id, open: where};
      if (!where.exact && client.memoryPage(where)) {
        await client.openMemory(hit);
        return;
      }
      const go = () => client.openHit(hit, {origin: flow.origin});
      const prompt = client.startQuestion(where);
      if (prompt) ask(prompt.text, prompt.confirm, go);
      else await go();
    } catch (_) { toast(tr('No se pudo abrir el resultado.', 'Could not open result.'), 'err'); }
  }

  async function refresh() {
    if (loading || busy) return;
    loading = true;
    const version = revision;
    try {
      const answer = await api('/api/flows?limit=200');
      if (!answer?.ok) throw Error();
      if (version !== revision) return;
      flows = answer.flows;
      stale = false;
      read = true;
      const current = flows.find(f => f.flow_id === selected?.flow_id);
      if (current && !confirmation && (current.updated !== selected.updated || current.busy !== selected.busy))
        await select(current.flow_id);
    } catch (_) { stale = true; }
    finally {
      loading = false;
      if (version === revision && !confirmation) draw();
    }
  }

  async function select(id) {
    const request = ++detailRequest;
    confirmation = null;
    notice = '';
    if (!id) { selected = null; draw(); return; }
    try {
      const result = await api('/api/flows?flow_id=' + encodeURIComponent(id));
      if (request !== detailRequest || busy) return;
      if (!result?.ok) throw Error();
      selected = result;
      draw();
    } catch (_) { toast(message(), 'err'); }
  }

  async function resume(confirm = []) {
    if (busy) return;
    busy = true;
    ++detailRequest;
    ++revision;
    const {flow_id, updated} = selected;
    notice = tr('Consultando las aplicaciones…', 'Checking the apps…');
    draw();
    try {
      const result = await api('/api/flows/resume', {flow_id, confirm, expected_updated: updated});
      if (!result?.ok) throw Error();
      selected = result;
      flows = [result, ...flows.filter(f => f.flow_id !== flow_id)];
      notice = result.changed ? tr('El encargo cambió. Revisa los pasos antes de continuar.', 'The errand changed. Review the steps before continuing.')
        : result.busy ? tr('Ya se está ejecutando.', 'Already running.')
        : result.state === 'done' ? tr('Encargo completado.', 'Errand complete.')
        : tr('Estado actualizado.', 'Status updated.');
    } catch (_) {
      notice = tr('Se perdió la respuesta. Actualiza para comprobar el estado.', 'Response lost. Refresh to check the status.');
    } finally { busy = false; draw(); }
  }

  async function discard(id) {
    const result = await api('/api/flows/discard', {flow_id: id}).catch(() => null);
    if (!result?.ok) { toast(tr('No se pudo quitar el encargo.', 'Could not remove the errand.'), 'err'); return; }
    ++revision;
    flows = flows.filter(f => f.flow_id !== id);
    if (selected?.flow_id === id) selected = null;
    draw();
  }

  function detail(f) {
    const body = el('div', 'hf-detail');
    const list = el('ol', 'hf-steps');
    for (const step of f.steps) {
      const row = el('li');
      const status = step.status === 'running' && !f.busy ? tr('Sin respuesta', 'No response') : label(step.status);
      const line = el('div', 'hf-line');
      line.append(el('strong', '', step.id), el('span', 'ht-meta', step.app + ' · ' + step.tool),
        el('span', 'ht-tag', status));
      if (step.status === 'done' && typeof step.result?.uri === 'string' && step.result.uri.startsWith('hoard://')) {
        const open = button(tr('Abrir resultado', 'Open result'), () => openResult(step));
        open.title = step.result.uri;
        line.append(open);
      }
      if (step.status === 'needs_confirm') {
        line.append(button(tr('Reenviar…', 'Resend…'), () => ask(
          tr('¿Reenviar «' + step.id + '» a ' + step.app + '? Puede duplicar una operación ya realizada.',
             'Resend “' + step.id + '” to ' + step.app + '? This could duplicate a completed operation.'),
          tr('Sí, reenviar', 'Yes, resend'), () => resume([step.id]))));
      }
      row.append(line);
      if (step.status === 'failed' && step.error) row.append(el('div', 'ht-meta', step.error));
      if (step.status === 'failed' && step.retryable === false)
        row.append(el('div', 'ht-meta', tr('La aplicación no admite reintentar este paso.', 'The app cannot retry this step.')));
      list.append(row);
    }
    body.append(list);
    const actions = el('div', 'hf-line hf-actions');
    const canRun = f.steps.some(s => s.status === 'waiting' || (s.status === 'failed' && s.retryable !== false));
    if (f.busy) actions.append(button(tr('Actualizar estado', 'Refresh status'), () => select(f.flow_id)));
    else if (canRun || f.steps.some(s => ['pending', 'running', 'needs_confirm'].includes(s.status)))
      actions.append(button(canRun ? tr('Continuar', 'Continue') : tr('Comprobar y continuar', 'Check and continue'),
        () => resume(), 'small hf-resume'));
    if (f.origin?.hash?.startsWith('#hub/')) {
      const back = el('a', 'hf-back', tr('Volver al origen', 'Back to origin') + (f.origin.label ? ' · ' + f.origin.label : ''));
      back.href = f.origin.hash;
      actions.append(back);
    }
    if (!f.busy) actions.append(button(tr('Quitar de la lista', 'Remove from list'), () => f.state === 'done' ? discard(f.flow_id) : ask(
      tr('¿Quitar este encargo sin terminarlo? Lo que ya hicieron las aplicaciones se queda.', 'Remove this errand without finishing it? What the apps already did stays.'),
      tr('Sí, quitar', 'Yes, remove'), () => discard(f.flow_id)), 'ghost small hf-discard'));
    body.append(actions);
    if (notice) {
      const note = el('p', 'ht-meta', notice);
      note.setAttribute('role', 'status');
      body.append(note);
    }
    if (busy || confirmation) body.querySelectorAll('button').forEach(b => { b.disabled = true; });
    if (confirmation) {
      const {text, yes, run} = confirmation;
      const askRow = el('div', 'hf-line hf-ask');
      askRow.append(el('span', '', text),
        button(tr('Cancelar', 'Cancel'), () => { confirmation = null; draw(); }, 'ghost small hf-cancel'),
        button(yes, () => { confirmation = null; draw(); run(); }, 'small hf-confirm'));
      body.append(askRow);
    }
    return body;
  }

  function draw() {
    const focus = panel.contains(document.activeElement) ? document.activeElement.dataset.flow : null;
    panel.replaceChildren();
    const inTab = !!tab && tab.contains(panel);
    if (tabEmpty) tabEmpty.hidden = !read || !!flows.length || stale || !inTab;      // «none» is only said once they were read
    panel.hidden = !flows.length && !stale;
    panel.classList.toggle('ht-card', !panel.hidden);
    if (panel.hidden) return;
    const pending = flows.filter(unfinished);
    const head = el('div', 'hf-line hf-head');
    const title = el('h3', '', tr('Encargos entre apps', 'Cross-app errands'));
    const countLabel = pending.length === 1 ? '1 pendiente' : pending.length + ' pendientes';
    head.append(title, el('span', 'ht-meta', tr(countLabel, pending.length + ' unfinished')));
    const compact = pending.slice(0, 3);
    if (flows.length > compact.length && !inTab) {
      const more = button(expanded ? tr('Ver menos', 'Show less') : tr('Ver todos', 'Show all') + ' (' + flows.length + ')',
        () => { expanded = !expanded; draw(); });
      more.setAttribute('aria-expanded', String(expanded));
      head.append(more);
    }
    panel.append(head);
    if (stale) panel.append(el('p', 'ht-meta', message()), button(tr('Reintentar', 'Retry'), refresh));
    const visible = expanded || inTab ? [...pending, ...flows.filter(f => !unfinished(f))] : compact;
    if (selected && !visible.some(f => f.flow_id === selected.flow_id)) visible.unshift(selected);
    for (const f of visible) {
      const active = selected?.flow_id === f.flow_id;
      const summary = button('', () => select(active ? null : f.flow_id), 'ghost hf-summary');
      summary.disabled = busy;
      summary.dataset.flow = f.flow_id;
      summary.setAttribute('aria-expanded', String(active));
      const info = el('span', 'hf-info');
      info.append(el('strong', '', f.title || f.flow_id), el('span', 'ht-meta', f.apps.join(' → ')));
      const progress = el('progress');
      progress.max = f.total;
      progress.value = f.completed;
      progress.setAttribute('aria-label', tr('Pasos completados', 'Completed steps'));
      const count = el('span', 'hf-count', f.completed + '/' + f.total);
      count.prepend(progress);
      const next = f.next ? tr('Siguiente · ', 'Next · ') + f.next : fmtWhen(f.updated);
      const last = f.last_done && f.next ? tr('Último · ', 'Last · ') + f.last_done + '  /  ' : '';
      summary.append(info, count, el('span', 'ht-meta', last + next), el('span', 'ht-tag', label(f.state)),
        el('span', 'hf-chevron', active ? '−' : '+'));
      panel.append(summary);
      if (active) panel.append(detail(selected));
      if (focus === f.flow_id) summary.focus({preventScroll: true});
    }
  }
  // One panel, in Hoy or in its own tab: whichever is on screen holds it.
  let tab = null, tabEmpty = null, homeHost = null;
  const onTab = () => location.hash.startsWith('#hub/flows');
  window.HubFlows = {mount(host) {
    homeHost = host;
    if (onTab()) return;
    if (!panel.parentElement) refresh();
    host.append(panel);
  }, refresh};
  window.HubFacets.register('flows', {
    placement: 'tab', label: {es: 'Encargos entre apps', en: 'Cross-app errands'}, order: 22,
    mount(container) {
      tab = container;
      tabEmpty = el('p', 'muted hf-empty', tr('Todavía no hay encargos entre aplicaciones. Empieza uno con «Enviar a…» desde un resultado de Buscar.',
        'There are no cross-app errands yet. Start one with “Send to…” from a Search result.'));
      tabEmpty.hidden = true;
      container.append(tabEmpty);
    },
    load() {
      if (!tab || !onTab()) return;
      tab.append(panel);
      draw();
      const id = new URLSearchParams(location.hash.split('?')[1]).get('flow_id');
      refresh().then(() => { draw(); if (id && selected?.flow_id !== id) return select(id); });
    },
  });
  window.addEventListener('hashchange', () => {
    if (onTab() || !tab?.contains(panel)) return;
    const head = homeHost?.isConnected && homeHost.querySelector('.hub-today-head');
    if (head) { head.after(panel); draw(); }
    else panel.remove();
  });
  const home = document.querySelector('#hub-landing .hub-today-head');
  if (home) { home.after(panel); refresh(); }
  bus.addEventListener('lang', () => {
    if (tabEmpty) tabEmpty.textContent = tr('Todavía no hay encargos entre aplicaciones. Empieza uno con «Enviar a…» desde un resultado de Buscar.',
      'There are no cross-app errands yet. Start one with “Send to…” from a Search result.');
    draw();
  });
})();
