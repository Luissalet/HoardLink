/* Hoard Hub: «Capturar» (facet capture). The page is in capture_page.js. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const page = () => import('/ui/capture_page.js');
  H.register('capture', {
    placement: 'tab', label: {es: 'Capturar', en: 'Capture'}, order: 30,
    mount: root => { page().then(module => module.mount(root)); },
    load: () => { page().then(module => module.load()); },
  });
})();
