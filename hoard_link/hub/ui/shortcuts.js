/* Hoard Hub: «Atajos» (facet shortcuts). The page is in shortcuts_list.js. */
(() => {
  'use strict';
  const H = window.HubFacets;
  if (!H) return;
  const page = import('/ui/shortcuts_list.js');
  H.register('shortcuts', {
    placement: 'tab', label: {es: 'Atajos', en: 'Shortcuts'}, order: 10,
    mount: root => { page.then(module => module.mount(root)); },
    load: () => { page.then(module => module.load()); },
  });
})();
