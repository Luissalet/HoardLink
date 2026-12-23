/* Hoard Hub: tabs whose page is a module: each is read the first time it is opened. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  for (const [id, es, en, order, read] of [['desk', 'Mesa', 'Desk', 29, () => import('/ui/desk_page.js')], ['app_orders', 'Encargos a las apps', 'Orders to the apps', 14, () => import('/ui/app_orders_page.js')], ['map', 'Qué está pasando', 'What is going on', 56, () => import('/ui/map_page.js')], ['can', 'Qué se puede hacer', 'What can be done', 12, () => import('/ui/can_page.js')],
    ['modes', 'Modos', 'Modes', 13, () => import('/ui/modes_page.js')], ['prose', 'Textos y voces', 'Texts and voices', 36, () => import('/ui/texts_page.js')], ['yesterday', 'Versión anterior', 'Earlier version', 60, () => import('/ui/yesterday_page.js')]]) {
    let box = null, page = null;
    H.register(id, {
      placement: 'tab', label: {es, en}, order,
      mount(root) { box = root; },
      async load() {
        if (!page) { page = await read(); page.mount(box); } else page.load?.();
      },
    });
    H.ctx.bus.addEventListener('lang', () => { if (page && box.offsetParent) page.mount(box); });
  }
  // Being here: an absence, for «Desde que te fuiste», is the time that goes by without this (docs/commons/coming-back.md).
  let told = 0;
  const here = () => { if (document.hidden || Date.now() - told < 60000) return; told = Date.now(); H.ctx.api('/api/comeback/here', {}).catch(() => { told = 0; }); };
  here(); for (const type of ['pointerdown', 'keydown', 'visibilitychange']) addEventListener(type, here, {capture: true, passive: true});
})();
