// A change of «Cambios», the before against the after in a window: words, tables, pictures, pages, sound or solids, whatever it is. The
// comparing is the family's (<hoard-compare>, docs/commons/compare.md), which takes the look of the page it is in.
import {api, dialog, el, node, placeName, segment, tr, when} from '/ui/page_parts.js';

async function piece() {
  if (customElements.get('hoard-compare')) return;
  window.hoardGestures ||= {off: true};                    // only the piece: this page has its own palette and its own keys
  const family = await import('/api/family/gestures.js');
  await family.styled; await customElements.whenDefined('hoard-compare');
}
const side = (steps, key) => steps.length === 1 ? steps[0][key] ?? null : Object.fromEntries(steps.map((step, i) => [placeName(step.label) || String(i + 1), step[key] ?? '']));
/** What the Hub kept of the thing from before this change, or null. */
async function earlier(uri, at) {
  const answer = await api('/api/things/versions?uri=' + encodeURIComponent(uri)).catch(() => null);
  return (answer?.versions || []).filter(one => !one.now && one.revision && Date.parse(one.since) / 1000 <= at + 1).sort((a, b) => Date.parse(b.since) - Date.parse(a.since))[0] || null;
}

export async function compareChange(change, title) {
  const uri = change.things.length === 1 ? change.things[0].uri : '', [old] = await Promise.all([uri ? earlier(uri, change.at) : null, piece()]);
  let full = change;
  if (change.count > change.steps.length) { const whole = await api('/api/changes/one?id=' + encodeURIComponent(change.id)).catch(() => null); if (whole?.ok) full = whole.change || whole; }
  dialog(title, body => {
    const place = el('div', 'pg-compare');
    const show = which => {
      const made = document.createElement('hoard-compare'); made.style.height = '100%';
      const now = which === 'now'; made.setAttribute('before-label', now ? when(old.since) : tr('Antes', 'Before')); made.setAttribute('after-label', now ? tr('Ahora', 'Now') : tr('Después', 'After'));
      if (now) { made.setAttribute('before', `${uri}?revision=${encodeURIComponent(old.revision)}`); made.setAttribute('after', uri); } else made.data = {before: side(full.steps, 'before'), after: side(full.steps, 'after')};
      place.replaceChildren(made);
    };
    if (old) body.append(node('div', 'tab-tools', segment(tr('Qué comparar', 'What to compare'), [['change', tr('Este cambio', 'This change')], ['now', tr('Todo, antes y ahora', 'All of it, before and now')]], 'change', show)));
    body.append(place); show('change');
  }).classList.add('pg-wide');
}
