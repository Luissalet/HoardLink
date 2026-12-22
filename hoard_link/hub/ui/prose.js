/* Hoard Hub: «Prosa» (facet prose). A text of the person with what reads as written by a machine at its margin, and their voices.
   The page itself is a module (prose_page.js); this only gives it its place among the Hub's screens. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  let page = null, box = null;
  const open = async () => { page ||= import('/ui/prose_page.js'); (await page).show(box); };
  H.register('prose', {
    placement: 'tab', order: 46, label: {es: 'Prosa', en: 'Prose'},
    mount(host) { box = host; },
    load: open,
    copilot: {context: async () => page ? (await page).context() : {active_objects: [], view: {section: 'prose'}}},
  });
  window.addEventListener('hashchange', () => { if (page && /^#hub\/prose\b/.test(location.hash)) open(); });
})();
