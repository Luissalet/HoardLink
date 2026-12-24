// «Esta noche», at the end of the pending decisions: when Faustus works by itself, starting it now or letting it rest, what is left for
// it to do and taking something out, and what was already decided (GET /api/night, docs/facets/night.md).
import {api, button, el, heading, keep, node, notice, openThing, said, text, tr, when} from '/ui/page_parts.js';

const STATE = {kept: ['Conservado', 'Kept'], discarded: ['Descartado', 'Discarded'], continued: ['Se siguió con ello', 'Carried on']};
export function mountNight(root) {
  const box = el('div', 'pg-card'); let was = '';
  root.append(heading(tr('Esta noche', 'Tonight')), box); root.hidden = true;
  async function load() {
    const [night, plan] = await Promise.all([api('/api/night'), api('/api/night/plan')].map(one => one.catch(() => null)));
    if (!plan?.ok || night?.enabled === false && !plan.queue?.length) { root.hidden = true; return; }      // Faustus is stopped, or has no night
    const mark = JSON.stringify([plan, night?.pieces?.map(one => [one.id, one.state]), night?.not_delivered, tr('es', 'en')]); root.hidden = false;
    if (mark === was) return; was = mark; paint(night || {}, plan);
  }
  async function act(action, message) {
    const answer = await api('/api/night/tonight', {action}).catch(() => null);
    notice(answer?.ok ? message : said(answer), {bad: !answer?.ok}); was = ''; await load();
  }
  function paint(night, plan) {
    const next = plan.next || {}, going = plan.running, hours = night.window?.start ? `${night.window.start}–${night.window.end}` : '', queue = plan.queue || [];
    const now = going ? plan.making ? tr(`En marcha: ${plan.making.title}`, `Under way: ${plan.making.title}`) : tr('En marcha', 'Under way') : next.skipped ? tr('Esta noche descansa', 'It rests tonight') : hours ? tr(`Faustus trabaja solo de ${hours}`, `Faustus works by itself ${hours}`) : tr('Faustus trabaja solo por la noche', 'Faustus works by itself at night');
    const line = one => {
      const words = [one.convert ? tr('Convertir en ', 'Turn into ') + text(one.convert.label).toLowerCase() : '', one.ask && one.ask !== one.title ? one.ask : ''].filter(Boolean).join(' · '), uri = one.ref?.uri, title = uri ? el('a', '', one.title) : el('b', '', one.title || one.ask);
      if (uri) { title.href = '#'; title.onclick = event => { event.preventDefault(); openThing(uri, one.title); }; }
      return node('li', '', node('div', 'pg-line', node('div', 'pg-title', title, words ? el('small', '', words) : null), button(tr('Quitar', 'Remove'), async () => {
        const answer = await api(`/api/night/queue/${encodeURIComponent(one.id)}/remove`, {}).catch(() => null); was = ''; await load();
        if (!answer?.ok) { notice(said(answer), {bad: true}); return; }
        notice(tr('Quitado', 'Removed'), {label: tr('Deshacer', 'Undo'), run: async () => { const back = await api('/api/night/queue', {...one.ref, title: one.title, instruction: one.ask, when: one.when, ...(one.convert?.to ? {convert: {to: one.convert.to}} : {})}); if (!back.ok) notice(said(back), {bad: true}); was = ''; await load(); }});
      }, 'ghost small')));
    };
    const settled = (night.pieces || []).filter(one => STATE[one.state]), failed = (night.not_delivered || []).filter(one => one.asked);
    const decided = settled.length ? node('details', '', el('summary', '', tr(`Ya decidido (${settled.length})`, `Already decided (${settled.length})`)), node('ul', 'pg-lines', settled.map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', one.title), el('small', '', [tr(...STATE[one.state]), when(one.finished)].filter(Boolean).join(' · '))),
      button(tr('Deshacer', 'Undo'), async () => { const answer = await api(`/api/night/deliveries/${encodeURIComponent(one.id)}/decide`, {decision: 'undo'}).catch(() => null); notice(answer?.ok ? tr('Vuelve a esperar', 'It waits again') : said(answer), {bad: !answer?.ok}); was = ''; await load(); }, 'ghost small')))))) : null;
    box.replaceChildren(...[node('div', 'pg-line', el('span', '', now), node('div', 'pg-actions', going ? button(tr('Parar', 'Stop'), () => act('stop', tr('Parado', 'Stopped'))) : button(tr('Empezar ahora', 'Start now'), () => act('start', tr('En marcha', 'Under way'))),
        next.skipped ? button(tr('Que trabaje esta noche', 'Work tonight'), () => act('resume', tr('Esta noche trabaja', 'It works tonight')), 'ghost small') : button(tr('Que descanse esta noche', 'Rest tonight'), () => act('skip', tr('Esta noche descansa', 'It rests tonight')), 'ghost small'))),
      queue.length ? node('ul', 'pg-lines', queue.map(line)) : el('p', 'hint', tr('No le has dejado nada.', 'You left nothing for it.')),
      failed.length ? node('ul', 'pg-lines', failed.map(one => node('li', '', node('div', 'pg-title', el('b', '', `${tr('No ha salido', 'Not delivered')}: ${one.title}`), one.reason ? el('small', '', text(one.reason)) : null)))) : null, decided].filter(Boolean));
  }
  keep(box, load, 20);
  setInterval(() => { if (box.isConnected && root.hidden && !document.hidden) load(); }, 60000);
}
