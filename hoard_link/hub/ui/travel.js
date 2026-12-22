// «Viaje»: take the Hub and the chosen apps to a Spark, follow the move and bring them back. The page that this PC shows while
// the Hub is away (travel_away.html) draws the same screen.
(() => {
  'use strict';
  const lang = () => { try { return (localStorage.getItem('hub.lang') || document.documentElement.lang || navigator.language || 'es').startsWith('es') ? 'es' : 'en'; } catch (_) { return 'es'; } };
  const tr = (es, en) => lang() === 'es' ? es : en;
  const L = o => o && typeof o === 'object' ? (o[lang()] ?? o.es ?? o.en ?? '') : String(o ?? '');
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  const loc = () => lang() === 'es' ? 'es-ES' : 'en-GB';
  const num = (n, d = 0) => Number(n || 0).toLocaleString(loc(), {maximumFractionDigits: d, useGrouping: 'always'});
  const size = b => b < 1e6 ? num(Math.max(b, 1e5) / 1e6, 1) + ' MB' : b < 9.95e8 ? num(b / 1e6, b < 1e7 ? 1 : 0) + ' MB' : num(b / 1e9, 1) + ' GB';
  const mem = mb => mb < 1000 ? num(mb) + ' MB' : num(mb / 1024, 1) + ' GB';
  const name = n => String(n || '').replace(/['’]s Hoard$/i, '').replace(/ ?Hoard$/i, '') || String(n || '');
  const lasts = s => s < 55 ? tr('menos de un minuto', 'less than a minute') : tr('unos ', 'about ') + (s < 5400 ? `${num(Math.max(1, Math.round(s / 60)))} min` : `${num(s / 3600, 1)} h`);
  const day = v => { const d = new Date(typeof v === 'number' ? v * 1000 : v), n = new Date(); return isNaN(d) ? '' : d.toLocaleDateString(loc(), {day: 'numeric', month: 'short', ...(d.getFullYear() === n.getFullYear() ? {} : {year: 'numeric'})}).replace(/\./g, ''); };
  const when = v => { const d = new Date(v * 1000), n = new Date(), h = d.toLocaleTimeString(loc(), {hour: '2-digit', minute: '2-digit'}); return d.toDateString() === n.toDateString() ? tr('hoy a las ', 'today at ') + h : `${tr('el ', 'on ')}${day(v)} ${tr('a las', 'at')} ${h}`; };
  const device = n => String(n || '').split('-').map(w => w.length < 3 ? w.toUpperCase() : w[0].toUpperCase() + w.slice(1)).join(' ');
  const spark = n => String(n || 'Spark').replace(/^Spark(\d+)$/, 'Spark $1');
  const whole = (n, node) => n ? tr(`El Hub y ${n} ${n === 1 ? 'app' : 'apps'} están en ${node}`, `The Hub and ${n} ${n === 1 ? 'app' : 'apps'} are on ${node}`) : tr(`El Hub está en ${node}`, `The Hub is on ${node}`);
  const mark = app => `<i class="h-canal" style="--hoard-tono:var(--hoard-tono-${app}, var(--hoard-tinta-3))"></i>`;

  const STATE = {
    waiting: ['En cola', 'Queued'], code: ['Enviando el programa', 'Sending the program'], packages: ['Instalando', 'Installing'], trial: ['Probando', 'Trying it'], ready: ['Preparada', 'Ready'],
    stopping: ['Cerrando', 'Closing'], copying: ['Copiando', 'Copying'], checking: ['Comprobando', 'Checking'], copied: ['Copiada', 'Copied'], stays: ['Se queda en el PC', 'Stays on the PC'],
    failed: ['No ha podido', 'Could not'], comparing: ['Comparando', 'Comparing'], brought: ['Traída', 'Brought'], settling: ['Colocando', 'Settling'], settled: ['Colocada', 'Settled'],
    back: ['En el PC', 'On the PC'], conflict: ['Ha cambiado en los dos sitios', 'It changed on both sides'],
  };
  const PHASE = {
    prepare: ['Preparando', 'Getting ready'], copy: ['Copiando las apps', 'Copying the apps'], hub: ['Copiando el Hub', 'Copying the Hub'], start: ['Arrancando en la Spark', 'Starting on the Spark'], back: ['Trayendo los cambios', 'Bringing the changes'],
    publish: ['Dando la dirección al móvil', 'Giving the phone its address'], settle: ['Colocando los cambios', 'Putting the changes in place'], sign: ['Cerrando la vuelta', 'Closing the return'], home: ['Arrancando en el PC', 'Starting on the PC'], away: ['Terminado', 'Finished'],
  };
  const S = {v: null, plan: null, on: null, orders: false, keep: {}, sent: false, said: '', off: 0, box: null, standIn: false, timer: 0};

  async function api(path, body) {
    try {
      const r = await fetch(path, body === undefined ? {cache: 'no-store'} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
      const d = await r.json().catch(() => ({})); if (d.ok === undefined) d.ok = r.ok; return d;
    } catch (_) { return {ok: false, down: true, error: tr('El Hub no responde', 'The Hub is not answering')}; }
  }
  const fail = r => { S.said = L(r.error_es && lang() === 'es' ? r.error_es : r.error) || tr('No se ha podido', 'It could not be done'); draw(); };

  // ---------------------------------------------------------------------------------------------- the phone, with the PC on
  /** This PC from the phone, moving nothing: its Hub and its apps at one address of the person's private network. */
  function phone() {
    const p = S.v.phone; if (!p) return '';
    const url = p.url || '', shown = url.replace(/^https?:\/\//, '').replace(/\/$/, ''), last = [...(p.phones || [])].sort((a, b) => String(b.seen).localeCompare(String(a.seen)))[0];
    const from = !!window.hoardAway;                  // this very page is on the phone: closing it from here would leave the person outside
    const state = p.error ? `<span class="vj-mal">${esc(L(p.error))}</span>` : p.state === 'opening' ? `${tr('Abriendo', 'Opening')}${p.total ? `, ${num(p.done)} ${tr('de', 'of')} ${num(p.total)}` : ''}`
      : p.reached === false ? `<span class="vj-mal">${tr('La dirección no contesta todavía.', 'The address does not answer yet.')}</span>` : '';
    const refused = S.refused ? `<span class="vj-mal">${esc(S.refused)}</span>` : '';
    if (!p.open) return `<section class="vj-movil"><div class="h-crece"><b>${tr('Usar este PC desde el móvil', 'Use this PC from the phone')}</b><span>${tr('El Hub y las apps en tu Tailscale, con el PC encendido. No se mueve nada.', 'The Hub and the apps on your Tailscale, with the PC on. Nothing moves.')}</span>${refused}</div>
      <button type="button" class="h-btn" data-do="phone" ${S.sent ? 'disabled' : ''}>${tr('Abrir al móvil', 'Open to the phone')}</button></section>`;
    return `<section class="vj-movil vj-abierto">${p.state === 'open' && !from ? `<img src="/api/travel/qr.svg?${encodeURIComponent(url)}" alt="${esc(url)}" width="116" height="116">` : ''}<div class="h-crece"><b>${tr('Este PC, en el móvil', 'This PC, on the phone')}</b>
      ${url ? `<span><a href="${esc(url)}" target="_blank" rel="noopener">${esc(shown)}</a>${from ? '' : `<button type="button" class="h-btn h-btn-0 h-btn-s" data-do="copy-phone">${tr('Copiar', 'Copy')}</button>`}</span>` : ''}${state ? `<span>${state}</span>` : ''}
      ${last && !last.online && !from ? `<span>${esc(device(last.name))}, ${tr('sin entrar en Tailscale desde el', 'not on Tailscale since')} ${day(last.seen)}. ${tr('Abre Tailscale en el móvil y entra.', 'Open Tailscale on the phone and sign in.')}</span>` : ''}
      ${p.taken?.length ? `<span class="vj-mal">${tr('Sin dirección: ', 'No address: ')}${p.taken.map(t => `${esc(t.app)} (${tr('puerto', 'port')} ${t.port})`).join(', ')}</span>` : ''}
      <span>${tr('Mientras esté abierto, el PC no se duerme solo.', 'While it is open, the PC does not go to sleep by itself.')}</span>
      ${!p.login?.can ? '' : p.login.on ? `<span>${tr('Si Windows se reinicia, el Hub vuelve cuando alguien entre en la sesión.', 'If Windows restarts, the Hub comes back when somebody signs in.')}</span>`
        : `<span>${tr('Si Windows se reinicia o el Hub se cae, no vuelve solo.', 'If Windows restarts or the Hub falls, it does not come back by itself.')}<button type="button" class="h-btn h-btn-0 h-btn-s" data-do="login" ${S.sent ? 'disabled' : ''}>${tr('Que vuelva solo', 'Make it come back')}</button></span>`}${refused}</div>${from ? '' : `<button type="button" class="h-btn" data-do="phone-off" ${S.sent ? 'disabled' : ''}>${tr('Cerrar', 'Close')}</button>`}</section>`;
  }

  // ---------------------------------------------------------------------------------------------- choosing
  const can = () => (S.plan?.apps || []).filter(a => a.can);
  const chosen = () => can().filter(a => S.on.has(a.id));
  const weight = a => a.hosted ? 12 : a.memory_mb || 150;
  function sums() {
    const l = chosen(), p = S.plan, bytes = l.reduce((s, a) => s + a.bytes, 0) + p.hub.bytes + (S.orders ? p.hub.orders_bytes : 0);
    const mb = l.reduce((s, a) => s + weight(a), 0) + p.memory.hub_mb + Math.max(0, ...l.filter(a => a.hosted).map(a => a.memory_mb || 0));
    const unready = l.filter(a => !a.ready).length + (p.hub.ready ? 0 : 1);
    return {n: l.length, bytes, mb, unready, seconds: bytes / 1e6 / Math.max(p.speed_mb_s || 40, 1) * 1.7 + l.length * 2.5 + 25};
  }
  function choose() {
    const p = S.plan;
    if (!p?.apps) return p?.error ? `<div class="h-vacio"><b>${esc(L(p.error))}</b><button type="button" class="h-btn" data-do="again">${tr('Volver a mirar', 'Look again')}</button></div>`
      : `<div class="vj-esp" aria-busy="true"><p>${tr('Mirando qué puede viajar, cuánto ocupa y si cabe', 'Looking at what can travel, how much it is and whether it fits')}</p>${'<div class="h-esq"></div>'.repeat(12)}</div>`;
    const go = can(), stay = p.apps.filter(a => !a.can), all = go.length && go.every(a => S.on.has(a.id)), soon = p.error ? '' : `<span class="t3">${tr('mirando', 'looking')}</span>`, held = b => b == null ? soon : size(b);
    const row = a => `<tr data-app="${a.id}" ${S.on.has(a.id) ? 'aria-selected="true"' : ''}><td class="vj-c"><input type="checkbox" class="h-cas" data-k="app:${a.id}" ${S.on.has(a.id) ? 'checked' : ''} aria-label="${esc(name(a.name))}"></td>
      <td><span class="vj-n">${mark(a.id)}<b>${esc(name(a.name))}</b></span>${a.loses.length || a.missing?.length ? `<small class="solo-m vj-dos">${esc(without(a))}</small>` : ''}</td><td class="h-num">${held(a.bytes)}</td><td class="h-num no-m">${p.draft ? '' : `${a.measured ? '' : tr('unos ', 'about ')}${mem(a.memory_mb)}`}</td>
      <td class="no-m">${p.draft ? '' : a.ready ? tr('Preparada', 'Ready') : `<span class="t3">${tr('Sin preparar', 'Not ready')}</span>`}</td><td class="no-m vj-no" title="${esc(without(a))}">${esc(without(a))}</td></tr>`;
    return `<div class="vj-dos-col"><section class="vj-lista"><table class="h-tabla vj-t"><thead><tr><th class="vj-c"><input type="checkbox" class="h-cas" data-k="all" ${all ? 'checked' : ''} aria-label="${tr('Todas', 'All')}"></th><th>${tr('App', 'App')}</th><th class="h-num">${tr('Datos', 'Data')}</th>
      <th class="h-num no-m">${tr('Memoria', 'Memory')}</th><th class="no-m">${tr('Estado', 'State')}</th><th class="no-m">${tr('Lo que no hará de viaje', 'What it will not do away')}</th></tr></thead><tbody>
      <tr class="vj-hub"><td class="vj-c"><input type="checkbox" class="h-cas" checked disabled aria-label="Hub"></td><td><span class="vj-n"><i class="h-canal"></i><b>${tr('Hub y Mesa', 'Hub and Desk')}</b></span></td><td class="h-num">${held(p.hub.bytes)}</td><td class="h-num no-m">${mem(p.memory.hub_mb)}</td><td class="no-m">${p.draft ? '' : p.hub.ready ? tr('Preparado', 'Ready') : `<span class="t3">${tr('Sin preparar', 'Not ready')}</span>`}</td><td class="no-m vj-no">${tr('Encargos del Ágora con los agentes del PC.', "The Agora's orders with the PC's agents.")}</td></tr>
      ${go.map(row).join('')}</tbody>
      ${stay.length ? `<tbody class="vj-quedan"><tr><th colspan="6">${tr('Se quedan en el PC', 'They stay on the PC')}</th></tr>${stay.map(a => `<tr><td></td><td><span class="vj-n">${mark(a.id)}<span>${esc(name(a.name))}</span></span><small class="solo-m vj-dos">${esc(L(a.why))}</small></td><td class="no-m vj-no" colspan="4">${esc(L(a.why))}</td></tr>`).join('')}</tbody>` : ''}</table></section>${side()}</div>`;
  }
  const without = a => [...a.loses.map(L), ...(a.missing?.length ? [tr('Sin ', 'Without ') + a.missing.join(', ')] : [])].join(' ');
  function side() {
    if (S.plan.draft) return `<aside class="vj-ficha" aria-label="${tr('Resumen del viaje', 'Trip summary')}" aria-busy="true"><div class="h-dato"><span>${tr('Llevar a', 'Take to')}</span><b>${esc(spark(S.plan.node.name))}</b></div>
      <p>${S.plan.error ? esc(L(S.plan.error)) : tr('Mirando cuánto ocupa y si cabe. Puedes ir eligiendo.', 'Looking at how much it is and whether it fits. You can choose meanwhile.')}</p>
      ${S.plan.error ? `<div class="vj-pie"><button type="button" class="h-btn" data-do="again">${tr('Volver a mirar', 'Look again')}</button></div>` : ''}</aside>`;
    const p = S.plan, s = sums(), n = spark(p.node.name), tight = s.mb > p.memory.free_mb, room = p.memory.model_loaded ? p.memory.free_mb : Math.max(p.memory.free_mb, p.node.free_mb - 2600), full = s.mb > room, disk = s.bytes * 1.2 + 4e9 > p.node.disk_free, held = p.held;
    const phones = p.phones || [], here = phones.filter(d => d.online), last = [...phones].sort((a, b) => String(b.seen).localeCompare(String(a.seen)))[0];
    const net = p.node.tailnet_state === 'ready';
    const wrong = S.v.apps.length ? tr('Primero trae las apps del viaje anterior.', 'First bring the apps of the last trip.') : held ? tr(`En ${n} hay un viaje sin terminar.`, `There is an unfinished trip on ${n}.`) : !net && !p.rig ? tr(`${n} no está en Tailscale: el móvil no podría entrar.`, `${n} is not on Tailscale: the phone could not get in.`)
      : full ? tr('No cabe en la memoria. Quita alguna app.', 'It does not fit in memory. Take an app out.') : disk ? tr('No cabe en el disco.', 'It does not fit on the disk.') : '';
    return `<aside class="vj-ficha" aria-label="${tr('Resumen del viaje', 'Trip summary')}">
      ${p.nodes?.length > 1 ? `<label class="h-dato"><span>${tr('Llevar a', 'Take to')}</span><select class="h-sel" data-k="node">${p.nodes.map(x => `<option value="${esc(x)}" ${x === p.node.name ? 'selected' : ''}>${esc(spark(x))}</option>`).join('')}</select></label>` : `<div class="h-dato"><span>${tr('Llevar a', 'Take to')}</span><b>${esc(n)}</b></div>`}
      <div class="h-dato"><span>${tr('Datos', 'Data')}</span><span>${size(s.bytes)}${p.speed_mb_s ? `, ${lasts(s.seconds)}` : ''}</span></div>
      <div class="h-dato"><span>${tr('Memoria', 'Memory')}</span><span class="vj-med"><span class="h-prog h-neutro ${full ? 'vj-pasa' : ''}" style="--v:${Math.min(1, s.mb / Math.max(1, room))}"></span>${mem(s.mb)} ${tr('de', 'of')} ${mem(room)}</span></div>
      ${tight && !full ? `<p>${tr(`Con el modelo cargado en ${n} no cabría: quedarían ${mem(p.memory.free_mb)}.`, `With the model loaded on ${n} it would not fit: ${mem(p.memory.free_mb)} would be left.`)}</p>` : ''}
      ${s.unready ? `<div class="h-dato"><span>${tr('Sin preparar', 'Not ready')}</span><span>${s.unready}${tr(', añade unos minutos', ', adds a few minutes')}</span></div>` : ''}
      ${p.hub.orders_bytes > 1e7 ? `<label class="vj-op"><input type="checkbox" class="h-cas" data-k="orders" ${S.orders ? 'checked' : ''}><span>${tr('También las piezas de los encargos', 'Also the pieces of the orders')}, ${size(p.hub.orders_bytes)}</span></label>` : ''}
      <h3>${tr('Móvil', 'Phone')}</h3>
      <p>${here.length ? `${esc(device(here[0].name))}, ${tr('conectado a Tailscale', 'connected to Tailscale')}.` : last ? `${esc(device(last.name))}, ${tr('sin entrar en Tailscale desde el', 'not on Tailscale since')} ${day(last.seen)}. ${tr('Abre Tailscale en el móvil y entra antes de irte.', 'Open Tailscale on the phone and sign in before you leave.')}` : tr('No hay ningún móvil en tu Tailscale.', 'There is no phone on your Tailscale.')}</p>
      <h3>${tr('Encender el PC desde fuera', 'Switch the PC on from away')}</h3>${power(p.power)}
      <div class="vj-pie">${S.said ? `<p class="h-error" role="alert">${esc(S.said)}</p>` : ''}${wrong ? `<p class="h-error">${esc(wrong)}</p>` : ''}
      <button type="button" class="h-btn h-btn-1" data-do="go" ${wrong || S.sent ? 'disabled' : ''}>${s.n ? tr(`Llevar el Hub y ${s.n} ${s.n === 1 ? 'app' : 'apps'}`, `Take the Hub and ${s.n} ${s.n === 1 ? 'app' : 'apps'}`) : tr('Llevar solo el Hub', 'Take only the Hub')}</button>
      ${s.unready ? `<button type="button" class="h-btn" data-do="prepare" ${S.sent ? 'disabled' : ''} title="${tr('Envía el programa de cada app y la prueba allí. No mueve datos ni cierra nada.', 'Sends each app’s program and tries it there. It moves no data and closes nothing.')}">${tr('Preparar sin llevar nada', 'Get ready, take nothing')}</button>` : ''}</div></aside>`;
  }
  function power(w) {
    if (!w) return '';
    if (w.can) return `<p>${tr('Se puede, desde esta misma pantalla en el móvil.', 'It can be done, from this same screen on the phone.')}</p>`;
    return `<p>${esc(L(w.why))}</p>${w.steps?.length ? `<details><summary>${tr('Cómo dejarlo listo', 'How to set it up')}</summary><ol>${w.steps.map(x => `<li>${esc(L(x))}</li>`).join('')}</ol></details>` : ''}`;
  }

  // ---------------------------------------------------------------------------------------------- moving
  function moving() {
    const j = S.v.job, rows = Object.entries(j.apps || {}), back = j.kind === 'back', node = spark(j.node);
    const total = rows.reduce((s, [, a]) => s + (a.total || 0), 0), done = rows.reduce((s, [, a]) => s + Math.min(a.done || 0, a.total || 0), 0);
    const step = {prepare: ['ready', 'failed'], copy: ['copied', 'stays', 'failed', 'there'], hub: ['copied', 'stays', 'failed', 'there']}[j.phase] || ['back', 'failed', 'conflict', 'settled'];
    const list = rows.filter(([id]) => j.phase === 'prepare' || back || id !== 'hub'), ended = list.filter(([, a]) => step.includes(a.state)).length;
    const share = j.phase === 'prepare' ? ended / Math.max(1, list.length) : total ? done / total : ended / Math.max(1, list.length);
    const title = j.kind === 'prepare' ? tr(`Preparando ${node}`, `Getting ${node} ready`) : back ? tr(`Volviendo de ${node}`, `Coming back from ${node}`) : tr(`Viaje a ${node}`, `Trip to ${node}`);
    const state = ([id, a]) => {
      const t = a.state === 'there' ? tr(`En ${node}`, `On ${node}`) : L({es: STATE[a.state]?.[0], en: STATE[a.state]?.[1]}) || a.state;
      return `${esc(t)}${a.state === 'copying' && a.total ? ` ${num(100 * a.done / a.total)} %` : ''}${a.why ? `<small class="vj-por">${esc(L(a.why))}</small>` : ''}`;
    };
    return `<section class="vj-marcha"><header><div class="h-crece"><b>${esc(title)}</b><span>${esc(L({es: PHASE[j.phase]?.[0], en: PHASE[j.phase]?.[1]}))}, ${ended} ${tr('de', 'of')} ${list.length}${total && j.phase !== 'prepare' ? `, ${size(done)} ${tr('de', 'of')} ${size(total)}` : ''}</span></div>
      ${['prepare', 'copy', 'hub'].includes(j.phase) && !j.cancel ? `<button type="button" class="h-btn" data-do="cancel">${tr('Cancelar', 'Cancel')}</button>` : ''}</header><div class="h-prog" style="--v:${Math.max(.02, share)}"></div>${window.hoardAway && j.kind === 'go' && S.plan?.node?.tailnet ? `<p>${tr('Cuando termine, sigue aquí: ', 'When it ends, go on here: ')}<a href="https://${esc(S.plan.node.tailnet)}:8810/">${esc(S.plan.node.tailnet)}:8810</a></p>` : ''}
      <table class="h-tabla vj-t"><tbody>${rows.map(([id, a]) => `<tr><td><span class="vj-n">${id === 'hub' ? '<i class="h-canal"></i>' : mark(id)}<b>${id === 'hub' ? tr('Hub y Mesa', 'Hub and Desk') : esc(name(a.name))}</b></span></td><td class="h-num no-m">${a.total ? size(a.total) : ''}</td><td class="${['stays', 'failed', 'conflict'].includes(a.state) ? 'vj-mal' : ''}">${state([id, a])}</td></tr>`).join('')}</tbody></table></section>`;
  }

  // ---------------------------------------------------------------------------------------------- what is left to say or decide
  function notices() {
    const j = S.v.job, out = [];
    if (S.said && (S.v.place === 'node' || S.v.apps.length)) out.push(`<p class="h-error" role="alert">${esc(S.said)}</p>`);
    if (j && ['failed', 'cut'].includes(j.state) && j.kind !== 'prepare') out.push(`<div class="h-aviso"><span class="h-crece">${j.kind === 'back' ? tr('La vuelta no ha terminado', 'The return did not finish') : tr('El viaje no ha salido', 'The trip did not start')}. ${esc(L(j.error))}</span></div>`);
    if (j && j.kind === 'prepare' && j.state !== 'running') {
      const bad = Object.entries(j.apps).filter(([, a]) => a.state === 'failed');
      if (j.state === 'failed' || j.state === 'cut' || bad.length) out.push(`<div class="h-aviso"><span class="h-crece">${bad.length ? tr('No se han podido preparar: ', 'Could not be made ready: ') + bad.map(([, a]) => `${esc(name(a.name))} (${esc(L(a.why))})`).join(', ') : esc(L(j.error))}</span></div>`);
    }
    if (j?.because) out.push(`<div class="h-aviso"><span class="h-crece">${tr(`No arrancó en ${spark(j.node)} y todo ha vuelto al PC`, `It did not start on ${spark(j.node)} and everything came back to the PC`)}. ${esc(L(j.because))}</span></div>`);
    if (j?.kind === 'back' && j.state === 'done' && S.v.place === 'pc' && Date.now() / 1000 - j.finished < 900 && !S.v.apps.length) out.push(`<div class="h-aviso"><span class="h-crece">${tr('Todo ha vuelto al PC con sus cambios', 'Everything is back on the PC with its changes')}.</span></div>`);
    return out.join('');
  }
  function waiting() {       // apps whose data is still on the Spark although the Hub is here, or a return that asks which copy counts
    const j = S.v.job || {}, rows = S.v.apps.map(a => ({...a, ...(j.apps?.[a.id] || {})})), node = spark(S.v.node || j.node);
    if (!rows.length) return '';
    const two = rows.filter(a => a.state === 'conflict');
    return `<section class="vj-marcha vj-faltan"><header><div class="h-crece"><b>${rows.length === 1 ? tr(`Una app sigue en ${node}`, `One app is still on ${node}`) : tr(`${rows.length} apps siguen en ${node}`, `${rows.length} apps are still on ${node}`)}</b></div><button type="button" class="h-btn h-btn-1" data-do="bring" ${two.some(a => !S.keep[a.id]) || S.sent ? 'disabled' : ''}>${tr('Traer ahora', 'Bring now')}</button></header>
      <table class="h-tabla vj-t"><tbody>${rows.map(a => `<tr><td><span class="vj-n">${mark(a.id)}<b>${esc(name(a.name))}</b></span></td><td>${a.state === 'conflict' ? both(a, node) : `<span class="${a.state === 'failed' ? 'vj-mal' : ''}">${esc(L(a.why) || tr(`En ${node}`, `On ${node}`))}</span>`}</td></tr>`).join('')}</tbody></table></section>`;
  }
  const both = (a, node) => `<div class="vj-dos-copias"><span>${tr('Ha cambiado en los dos sitios. Se usa:', 'It changed on both sides. Use:')}</span><div class="h-seg" role="group" aria-label="${esc(name(a.name))}"><button type="button" data-keep="${a.id}:node" aria-pressed="${S.keep[a.id] === 'node'}">${tr('La del viaje', "The trip's")}</button><button type="button" data-keep="${a.id}:pc" aria-pressed="${S.keep[a.id] === 'pc'}">${tr('La del PC', "The PC's")}</button></div><small class="t3">${tr('La otra se guarda aparte.', 'The other is kept aside.')}</small></div>`;

  // ---------------------------------------------------------------------------------------------- away
  function away() {
    const v = S.v, j = v.job || {}, node = spark(v.node), url = v.url || '', just = Date.now() / 1000 - (v.since || 0) < 5400 && j.kind !== 'back', two = v.apps.filter(a => j.apps?.[a.id]?.state === 'conflict').map(a => ({...a, ...j.apps[a.id]}));
    const lost = j.state === 'asks' && j.ask === 'home';
    const hubTwo = j.apps?.hub?.state === 'conflict' ? [{id: 'hub', name: 'Hub'}] : [], stuck = j.state === 'asks' && j.ask === 'arrive', all = [...hubTwo, ...two];
    const main = 'h-btn h-btn-1', other = 'h-btn', open = `<a class="h-btn" href="${esc(url)}" target="_blank" rel="noopener">${tr('Abrir el Hub', 'Open the Hub')}</a>`;
    const bring = c => `<button type="button" class="${c}" data-do="return" ${S.sent || all.some(a => !S.keep[a.id]) ? 'disabled' : ''}>${tr('Traerlo todo al PC', 'Bring everything to the PC')}</button>`;
    return `${notices()}${stuck ? `<div class="h-aviso"><span class="h-crece">${tr(`No se sabe si ${node} ha arrancado: se cortó la conexión`, `Nobody knows whether ${node} started: the connection dropped`)}. ${esc(L(j.error))}</span><button type="button" class="h-btn h-btn-s" data-do="retry">${tr('Volver a intentar', 'Try again')}</button></div>` : ''}
      ${lost ? `<div class="h-aviso"><span class="h-crece">${tr(`${node} dice que ya lo devolvió todo`, `${node} says it already gave everything back`)}.</span><button type="button" class="h-btn h-btn-s" data-do="home">${tr('Seguir con lo del PC', "Go on with the PC's")}</button></div>` : ''}
      ${S.off ? `<div class="h-aviso"><span class="h-crece">${tr('El PC se apaga en', 'The PC goes off in')} <b id="vj-off">${Math.max(0, Math.ceil((S.off - Date.now()) / 1000))}</b> s</span><button type="button" class="h-btn h-btn-s" data-do="stay">${tr('No apagar', 'Do not switch off')}</button></div>` : ''}
      <div class="vj-fuera"><div class="vj-que"><h2>${whole(v.apps.length, node)}</h2><p>${tr('Desde', 'Since')} ${when(v.since)}.</p>
      ${all.length ? `<div class="vj-decide">${all.map(a => `<div><b>${esc(name(a.name))}</b>${both(a, node)}</div>`).join('')}</div>` : ''}
      <div class="vj-botones">${just && !stuck ? `<button type="button" class="${main}" data-do="off" ${S.off ? 'disabled' : ''}>${tr('Apagar el PC', 'Switch the PC off')}</button>` : ''}${just ? open : bring(main)}${just ? bring(other) : open}</div>
      ${j.unpublished ? `<div class="h-aviso"><span class="h-crece">${tr('El móvil aún no tiene dirección', 'The phone has no address yet')}. ${esc(L(j.unpublished))}</span><button type="button" class="h-btn h-btn-s" data-do="retry">${tr('Volver a intentar', 'Try again')}</button></div>` : ''}
      ${j.taken?.length ? `<p class="h-error">${tr('Sin dirección para el móvil: ', 'No address for the phone: ')}${j.taken.map(t => `${esc(t.app)} (${tr('puerto', 'port')} ${t.port})`).join(', ')}</p>` : ''}
      <ul class="vj-apps">${v.apps.map(a => `<li>${v.urls?.[a.id] ? `<a href="${esc(v.urls[a.id])}" target="_blank" rel="noopener">${mark(a.id)}${esc(name(a.name))}</a>` : `${mark(a.id)}${esc(name(a.name))}`}</li>`).join('')}</ul>
      ${stays(j)}</div>
      <figure class="vj-qr"><img src="/api/travel/qr.svg" alt="${esc(url)}" width="208" height="208"><figcaption><b>${tr('Para el móvil', 'For the phone')}</b><a href="${esc(url)}" target="_blank" rel="noopener">${esc(url.replace(/^https?:\/\//, '').replace(/\/$/, ''))}</a><button type="button" class="h-btn h-btn-0 h-btn-s" data-do="copy">${tr('Copiar', 'Copy')}</button><span>${tr('Ábrela con Tailscale encendido y elige «Añadir a pantalla de inicio».', 'Open it with Tailscale on and choose “Add to Home screen”.')}</span></figcaption></figure></div>`;
  }
  const stays = j => { const l = Object.values(j.apps || {}).filter(a => a.state === 'stays' || a.state === 'failed'); return j.kind === 'go' && l.length ? `<p class="vj-quedo">${tr('Se han quedado en el PC: ', 'They stayed on the PC: ')}${l.map(a => `${esc(name(a.name))} (${esc(L(a.why))})`).join(', ')}</p>` : ''; };

  // ---------------------------------------------------------------------------------------------- on the Spark
  function travelling() {
    const v = S.v;
    return `<div class="vj-fuera"><div class="vj-que"><h2>${whole(v.apps.length, spark(v.node))}</h2><p>${tr('Desde', 'Since')} ${when(v.since)}. ${tr('Se vuelve desde el PC: al encenderlo, «Traerlo todo al PC».', 'You come back from the PC: switch it on, then “Bring everything to the PC”.')}</p>
      ${v.wake ? `<div class="vj-botones"><button type="button" class="h-btn" data-do="wake" ${S.sent ? 'disabled' : ''}>${tr('Encender el PC', 'Switch the PC on')}</button></div>` : ''}${S.said ? `<p role="status">${esc(S.said)}</p>` : ''}
      ${Object.keys(v.loses || {}).length ? `<h3>${tr('Lo que no hace de viaje', 'What is not done away')}</h3><ul class="vj-lista-t">${Object.entries(v.loses).map(([id, l]) => `<li><b>${esc(name(v.apps.find(a => a.id === id)?.name || id))}</b> ${esc(l.map(L).join(' '))}</li>`).join('')}</ul>` : ''}
      ${v.stayed?.length ? `<h3>${tr('En el PC', 'On the PC')}</h3><p>${v.stayed.map(a => esc(name(a.name))).join(', ')}</p>` : ''}</div>
      <figure class="vj-qr no-m"><img src="/api/travel/qr.svg" alt="${esc(v.url_phone || '')}" width="208" height="208"><figcaption><b>${tr('Para otro aparato', 'For another device')}</b><a href="${esc(v.url_phone || '')}">${esc(String(v.url_phone || '').replace(/^https?:\/\//, '').replace(/\/$/, ''))}</a></figcaption></figure></div>`;
  }

  // ---------------------------------------------------------------------------------------------- drawing
  function draw() {
    const v = S.v; if (!S.box || !v) return;
    const run = v.job?.state === 'running';
    const html = v.here === 'node' ? travelling() : run ? moving() : v.place === 'node' ? away() : `${notices()}${waiting()}${phone()}${choose()}`;
    if (S.box._h === html) return;
    const at = document.activeElement?.closest?.('.vj') === S.box ? document.activeElement.dataset.k || document.activeElement.dataset.do || document.activeElement.dataset.keep : null, wheel = S.box.querySelector('.vj-lista')?.scrollTop || 0, open = S.box.querySelector('details')?.open;
    S.box.innerHTML = html; S.box._h = html;
    const list = S.box.querySelector('.vj-lista'); if (list) list.scrollTop = wheel;
    if (open) S.box.querySelector('details')?.setAttribute('open', '');
    if (at) S.box.querySelector(`[data-k="${CSS.escape(at)}"],[data-do="${CSS.escape(at)}"],[data-keep="${CSS.escape(at)}"]`)?.focus();
    const some = S.box.querySelector('[data-k="all"]'); if (some) some.indeterminate = !some.checked && S.on.size > 0;
  }

  async function look() {
    const v = await api('/api/travel');
    if (v.down || v.ok === false) return;
    if (S.standIn ? !v.stand_in && v.here !== 'node' : v.stand_in) { if (S.standIn) location.replace('/#hub/travel'); else location.reload(); return; }
    const ended = S.v?.job?.state === 'running' && v.job?.state !== 'running';
    S.v = v; if (v.job?.state === 'running') S.sent = false;
    if (ended) { S.sent = false; S.plan = null; }
    if (v.here === 'pc' && v.place === 'pc' && v.job?.state !== 'running') await plan();
    draw();
  }
  async function plan(again) {
    if (S.plan && !S.plan.busy && !again) return;
    const p = await api('/api/travel/plan' + (again ? `?fresh=1${S.node ? '&node=' + encodeURIComponent(S.node) : ''}` : ''));
    if (p.ok === false && !p.apps) { S.plan = {error: p.error, busy: true}; return; }
    S.plan = p;
    if (p.apps && !S.on) { let kept = null; try { kept = JSON.parse(localStorage.getItem('hub.travel.apps') || 'null'); } catch (_) { /* first time */ } S.on = new Set(p.apps.filter(a => a.can && (kept ? kept.includes(a.id) : a.suggested)).map(a => a.id)); }
  }
  const save = () => { try { localStorage.setItem('hub.travel.apps', JSON.stringify([...S.on])); } catch (_) { /* this page only */ } };
  const every = () => { clearTimeout(S.timer); const busy = S.v?.job?.state === 'running' || S.plan?.busy || S.sent || S.v?.phone?.open && S.v.phone.state === 'opening'; S.timer = setTimeout(async () => { if (S.box?.offsetParent && !document.hidden) await look(); every(); }, busy ? 900 : 5000); };

  async function act(what, e) {
    S.said = '';
    if (what === 'go' || what === 'prepare') { S.sent = true; draw(); const r = await api('/api/travel/' + what, {apps: chosen().map(a => a.id), orders: S.orders}); if (!r.ok) { S.sent = false; return fail(r); } await look(); every(); }
    else if (what === 'cancel') { const r = await api('/api/travel/cancel', {}); if (!r.ok) fail(r); else look(); }
    else if (what === 'return' || what === 'bring') { S.sent = true; draw(); const r = await api('/api/travel/return', {decisions: S.keep}); if (!r.ok) { S.sent = false; return fail(r); } S.keep = {}; await look(); every(); }
    else if (what === 'retry' || what === 'home') { const r = await api('/api/travel/' + what, {}); if (!r.ok) fail(r); else look(); }
    else if (what === 'off') { const r = await api('/api/travel/power-off', {}); if (!r.ok) return fail(r); S.off = Date.now() + (r.in_s || 30) * 1000; draw(); clearInterval(S.count); S.count = setInterval(() => { const n = document.getElementById('vj-off'); if (n) n.textContent = Math.max(0, Math.ceil((S.off - Date.now()) / 1000)); }, 500); }
    else if (what === 'stay') { const r = await api('/api/travel/power-cancel', {}); if (!r.ok) return fail(r); clearInterval(S.count); S.off = 0; draw(); }
    else if (what === 'wake') { S.sent = true; const r = await api('/api/travel/wake', {}); S.sent = false; S.said = r.ok ? tr('Orden enviada. En un par de minutos estará en la pantalla de entrada.', 'Sent. In a couple of minutes it will be at the sign-in screen.') : L(r.error); draw(); }
    else if (what === 'phone' || what === 'phone-off' || what === 'login') { S.sent = true; draw(); const r = await api('/api/travel/phone', what === 'login' ? {login: true} : {open: what === 'phone'}); S.sent = false; S.refused = r.ok ? '' : L(r.error) || tr('No se ha podido', 'It could not be done'); await look(); every(); }
    else if (what === 'again') { S.plan = null; draw(); await plan(true); draw(); every(); }
    else if (what === 'copy' || what === 'copy-phone') { try { await navigator.clipboard.writeText(what === 'copy' ? S.v.url : S.v.phone.url); e.textContent = tr('Copiada', 'Copied'); setTimeout(() => { e.textContent = tr('Copiar', 'Copy'); }, 1800); } catch (_) { /* the address is on screen */ } }
  }
  function change(e) {
    const k = e.target.dataset.k; if (!k) return;
    if (k === 'node') { S.node = e.target.value; S.plan = null; draw(); plan(true).then(() => { draw(); every(); }); return; }
    if (k === 'all') S.on = new Set(e.target.checked ? can().map(a => a.id) : []); else if (k === 'orders') S.orders = e.target.checked;
    else if (k.startsWith('app:')) e.target.checked ? S.on.add(k.slice(4)) : S.on.delete(k.slice(4));
    save(); draw();
  }
  function mount(container, {standIn = false} = {}) {
    if (!document.querySelector('link[href="/ui/travel.css"]')) { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = '/ui/travel.css'; document.head.append(l); }
    S.box = document.createElement('div'); S.box.className = 'vj h'; S.standIn = standIn; container.append(S.box);
    S.box.addEventListener('change', change);
    S.box.addEventListener('click', e => {
      const b = e.target.closest('[data-do],[data-keep]'); if (b) { if (b.dataset.keep) { const [app, side] = b.dataset.keep.split(':'); S.keep[app] = side; draw(); } else act(b.dataset.do, b); return; }
      const row = e.target.closest('tr[data-app]'); if (row && !e.target.closest('input,a,button')) { const c = row.querySelector('input'); c.checked = !c.checked; c.dispatchEvent(new Event('change', {bubbles: true})); }
    });
  }
  async function load() { await look(); every(); }
  window.HubTravel = {mount, load};
  window.HubFacets?.register('travel', {placement: 'tab', label: {es: 'Viaje', en: 'Travel'}, order: 35, mount: box => mount(box), load});
})();
