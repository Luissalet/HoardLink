// «Blender» in the palette of the Hub: its page is one word away.
(() => {
  const es = () => (localStorage.getItem('hub.lang') || navigator.language).startsWith('es');
  const go = () => { location.href = '/blender'; };
  const add = () => window.hoardGestures?.provide?.('blender', async (text) => (text.trim() ? [{
    group: 'Hub', title: 'Blender', detail: es() ? 'Poner la Mesa, lo que hay abierto y lo que ha vuelto' : 'Put the Mesa, what is open and what has come back',
    icon: 'mesh', keywords: 'blender 3d complemento addon instalar install modelar', run: go }] : []));
  if (window.hoardGestures?.provide) add(); else document.addEventListener('hoard-gestures', add, { once: true });
})();
