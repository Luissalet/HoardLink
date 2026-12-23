/* Hoard Hub: «Cambios» (facet changes), what the assistants did and undoing it. The page is in changes_page.js. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const page = () => import('/ui/changes_page.js');
  H.register('changes', {
    placement: 'tab', label: {es: 'Cambios', en: 'Changes'}, order: 32,
    mount: root => { page().then(module => module.mount(root)); },
    load: () => { page().then(module => module.load()); },
  });
  addEventListener('hashchange', () => { if (/^#hub\/changes/.test(location.hash)) page().then(module => module.load()); });
})();
