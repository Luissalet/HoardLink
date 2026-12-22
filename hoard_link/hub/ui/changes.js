/* Hoard Hub: «Cambios» (facet changes). What the agents did in the person's things and undoing any of it. The page itself is a
   module (changes_page.js); this only gives it its place among the Hub's screens. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  let page = null, box = null;
  const open = async () => { page ||= import('/ui/changes_page.js'); (await page).show(box); };
  H.register('changes', {
    placement: 'tab', order: 12, label: {es: 'Cambios', en: 'Changes'},
    mount(host) { box = host; },
    load: open,
    copilot: {context: async () => page ? (await page).context() : {active_objects: [], view: {section: 'changes'}}},
  });
  window.addEventListener('hashchange', () => { if (page && /^#hub\/changes\b/.test(location.hash)) open(); });
})();
