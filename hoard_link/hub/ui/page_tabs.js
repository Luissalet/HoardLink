/* Hoard Hub: tabs whose page is a module: each is read the first time it is opened. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  for (const [id, es, en, order, file] of [['app_orders', 'Encargos a las apps', 'Orders to the apps', 14, 'app_orders_page.js'], ['map', 'Qué está pasando', 'What is going on', 56, 'map_page.js'], ['can', 'Qué se puede hacer', 'What can be done', 12, 'can_page.js'],
    ['modes', 'Modos', 'Modes', 13, 'modes_page.js'], ['prose', 'Textos y voces', 'Texts and voices', 36, 'texts_page.js'], ['yesterday', 'Versión anterior', 'Earlier version', 60, 'yesterday_page.js']]) {
    let box = null, page = null;
    H.register(id, {
      placement: 'tab', label: {es, en}, order,
      mount(root) { box = root; },
      async load() {
        if (!page) { page = await import('/ui/' + file); page.mount(box); } else page.load?.();
      },
    });
    H.ctx.bus.addEventListener('lang', () => { if (page && box.offsetParent) page.mount(box); });
  }
})();
