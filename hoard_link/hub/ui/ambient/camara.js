/* What Baird sees, one picture every few seconds. The capture is never started from here. */
let address = '';
export default {
  name: {es: 'Cámara o equipo', en: 'Camera or computer'}, every: 5, events: ['baird.*'],
  async load(ctx) {
    const seen = await ctx.api('/api/screens/feed?view=camara');
    if (!seen.live) return seen;
    const res = await fetch('/api/screens/camera.jpg');
    if (!res.ok) return {...seen, live: false};
    const bytes = await res.arrayBuffer(), sum = [...new Uint8Array(await crypto.subtle.digest('SHA-1', bytes))].join('');
    if (sum !== address.split(' ')[0]) { if (address) URL.revokeObjectURL(address.split(' ')[1]); address = `${sum} ${URL.createObjectURL(new Blob([bytes], {type: 'image/jpeg'}))}`; }
    return {...seen, picture: address.split(' ')[1]};
  },
  paint(root, data, ctx) {
    const {el, tr} = ctx;
    if (data.live) { const img = el('img', 'foto'); img.alt = data.name || tr('Lo que ve Baird', 'What Baird sees'); img.src = data.picture; root.append(ctx.tame(img)); return; }
    const why = !data.up ? tr('Baird está apagado', 'Baird is off') : ['no_signal', 'waiting'].includes(data.state) ? tr('No llega imagen', 'No picture arrives') : tr('Baird no está capturando', 'Baird is not capturing');
    root.append(el('div', 'pila', el('p', 'gris', why), data.name ? el('p', 'menor tenue', data.name) : null));
  },
};
