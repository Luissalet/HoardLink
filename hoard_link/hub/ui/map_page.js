// «Qué está pasando»: what every app does now and for whom, what is under way or did not come out and why, and the same at any
// earlier hour (GET /api/map, docs/facets/live-map.md).
import {api, appIcon, button, choice, dialog, el, empty, heading, input, keep, many, node, notice, openThing, said, text, tr, when} from '/ui/page_parts.js';

const STATE = {running: ['En marcha', 'Running'], stopped: ['Parada', 'Stopped'], asleep: ['En reposo', 'Asleep'], down: ['No responde', 'Not answering'], starting: ['Arrancando', 'Starting'], working: ['Trabajando', 'Working']};
const KIND = {call: ['pide', 'asks'], turn: ['pide al modelo', 'asks the model'], news: ['avisa de algo', 'tells something'], rule: ['pone en marcha una regla', 'sets off a rule'], thing: ['cambia cosas', 'changes things'], wait: ['espera tu respuesta', 'waits for your answer'], power: ['arranca o para', 'starts or stops'], made: ['hace algo', 'makes something']};
let now = null, apps = null, model = null, before = null, was = '', data = null;
export function mount(root) {
  now = el('div', 'pg-section'); model = el('div', 'pg-section'); apps = el('div', 'pg-section'); before = el('div', 'pg-section'); was = '';
  root.replaceChildren(now, model, apps, before);
  past(); load(); keep(root, load, 5);
}
const nameOf = id => id === 'you' ? tr('Tú', 'You') : id === 'hub' ? 'Hub' : id === 'model' ? tr('El modelo', 'The model') : id === 'agora' ? tr('Ágora', 'Agora') : id === 'faustus' ? 'Faustus' : data?.places[id]?.name || id;
export async function load() {
  const answer = await api('/api/map').catch(() => null);
  if (!answer?.ok) { now.replaceChildren(empty(said(answer))); return; }
  data = answer;
  const signature = JSON.stringify([answer.say, answer.flows, answer.turns, answer.way, answer.trouble, answer.waiting, answer.model, answer.machines, Object.values(answer.places).map(one => [one.state, one.work]), tr('es', 'en')]);
  if (signature === was) return; was = signature;
  const under = [...answer.turns.map(one => ['', text(one.x || one.title), one.app || 'faustus', one]), ...answer.flows.map(one => [text(one.text || one.x || one.w), '', one.a, one])];
  now.replaceChildren(el('p', '', text(answer.say)), node('ul', 'pg-lines', [
    ...under.map(([what, title, who, one]) => node('li', '', node('div', 'pg-line', el('span', '', [nameOf(who), one.b ? '→ ' + nameOf(one.b) : '', what || title].filter(Boolean).join(' ')), one.session ? button(tr('Parar', 'Stop'), async () => { const done = await api('/api/map/stop-run', {session: one.session}); if (!done.ok) notice(said(done), {bad: true}); load(); }, 'ghost small') : null))),
    ...answer.trouble.map(one => node('li', '', node('div', 'pg-title', el('b', 'err', [nameOf(one.app || one.a), text(one.x || one.title)].filter(Boolean).join(': ')), el('small', '', text(one.why || one.e))))),
    ...answer.way.slice(0, 12).map(one => node('li', '', node('div', 'pg-line', node('div', 'pg-title', el('b', '', text(one.x)), el('small', '', [text(one.why), when(one.t)].filter(Boolean).join(' · '))), one.u ? button(tr('Abrir', 'Open'), () => openThing(one.u, text(one.x)), 'ghost small') : null)))]));
  const use = (rows, title) => rows?.length ? node('div', 'pg-title', el('b', '', title), el('small', '', rows.map(one => `${nameOf(one.who)}: ${many(one.n, 'petición', 'peticiones', 'request', 'requests')}`).join(' · '))) : null;
  const m = answer.model || {};
  model.replaceChildren(heading(tr('Modelo y máquinas', 'Model and machines')), node('div', 'pg-card', el('b', '', m.name || tr('Ningún modelo cargado', 'No model loaded')), m.busy || m.waiting ? el('small', 'hint', tr(`${m.busy} en marcha, ${m.waiting} esperando`, `${m.busy} running, ${m.waiting} waiting`)) : null, use(m.use?.hour, tr('La última hora', 'The last hour')), use(m.use?.day, tr('El último día', 'The last day')),
    el('small', 'hint', (answer.machines || []).map(one => `${one.name}: ${one.on ? many(one.apps || 0, 'app', 'apps', 'app', 'apps') : tr('apagada', 'off')}`).join(' · '))));
  const rows = [];
  for (const wing of answer.floors.flat()) for (const id of wing.apps) if (answer.places[id]) rows.push([id, answer.places[id], text(wing.name)]);
  for (const [id, one] of Object.entries(answer.places)) if (!rows.some(row => row[0] === id) && one.state) rows.push([id, one, '']);
  apps.replaceChildren(heading(tr('Aplicaciones', 'Applications')), node('div', 'pg-list', rows.sort((a, b) => (b[1].work?.length || 0) - (a[1].work?.length || 0) || (a[1].state === 'running' ? 0 : 1) - (b[1].state === 'running' ? 0 : 1)).map(([id, one, wing]) => {
    const last = (one.things || [])[0];
    return node('article', 'pg-card', node('div', 'pg-head', appIcon(id), node('div', 'pg-title', el('strong', '', one.name), el('small', '', [wing, one.where && one.where !== 'PC' ? one.where : '', ...(one.work || []).map(job => text(job.x || job.title || job))].filter(Boolean).join(' · ')), last ? el('small', '', `${tr('Lo último: ', 'Last: ')}${last.x} · ${when(last.t)}`) : null),
      el('span', 'chip ' + (one.state === 'running' || one.state === 'working' ? 'on' : one.state === 'down' ? 'bad' : ''), tr(...(STATE[one.state] || [one.state, one.state]))), button(tr('Quién le pide qué', 'Who asks it what'), () => detail(id, one.name), 'ghost small')));
  })));
}
function detail(id, name) {
  dialog(name, async body => {
    const answer = await api('/api/map/app?id=' + encodeURIComponent(id));
    if (!answer.ok) { body.append(empty(said(answer))); return; }
    body.append(answer.calls?.length ? node('ul', 'pg-lines', answer.calls.map(one => node('li', '', node('div', 'pg-title', el('b', '', one.way === 'in' ? `${nameOf(one.with)} → ${name}` : `${name} → ${nameOf(one.with)}`), el('small', '', [text(one.text), many(one.n, 'vez', 'veces', 'time', 'times'), one.bad ? tr(`${one.bad} fallaron`, `${one.bad} failed`) : '', when(one.last)].filter(Boolean).join(' · ')), one.why ? el('small', 'err', text(one.why)) : null)))) : empty(tr('Nadie le ha pedido nada en el último día.', 'Nobody asked it anything in the last day.')));
  });
}
function past() {
  const at = new Date(Date.now() - 36e5), local = new Date(at - at.getTimezoneOffset() * 6e4).toISOString().slice(0, 16);
  const moment = input('datetime-local', local, {required: true}), form = el('form', 'tab-tools'), out = el('div'); moment.setAttribute('aria-label', tr('Día y hora', 'Day and time'));
  let span = '1800';
  form.append(moment, choice(tr('Cuánto rato', 'How long'), [['600', tr('10 minutos', '10 minutes')], ['1800', tr('Media hora', 'Half an hour')], ['7200', tr('Dos horas', 'Two hours')]], span, value => { span = value; }), el('button', 'small', tr('Ver', 'See')));
  form.onsubmit = async event => {
    event.preventDefault();
    const answer = await api('/api/map/at?' + new URLSearchParams({t: new Date(moment.value).getTime() / 1000, span}));
    const rows = answer.moves || [];
    out.replaceChildren(rows.length ? node('div', 'pg-card', node('ul', 'pg-lines', rows.slice(0, 40).map(one => node('li', '', node('div', 'pg-title', el('span', '', `${nameOf(one.a)} ${tr(...(KIND[one.k] || KIND.call))}${one.b && one.b !== one.a ? ' → ' + nameOf(one.b) : ''}`), el('small', '', [many(one.n, 'vez', 'veces', 'time', 'times'), one.bad ? tr(`${one.bad} fallaron`, `${one.bad} failed`) : ''].filter(Boolean).join(' · '))))))) : empty(answer.ok ? tr('No pasó nada en ese rato.', 'Nothing happened then.') : said(answer)));
  };
  before.replaceChildren(heading(tr('Qué pasó a una hora', 'What happened at a time')), form, out);
}
