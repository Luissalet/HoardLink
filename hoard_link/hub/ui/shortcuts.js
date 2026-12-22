// «Atajos»: what runs on its own, in one page (#hub/shortcuts). The page itself is in shortcuts_page.js and shortcuts_edit.js.
(() => {
  'use strict';
  const {el} = window.HubFacets.ctx;
  const css = el('link'); css.rel = 'stylesheet'; css.href = '/ui/shortcuts.css'; document.head.append(css);
  let box = null, page = null;
  const here = () => /^#hub\/(shortcuts|automation)\b/.test(location.hash);
  const open = () => { if (box && here()) (page ||= import('/ui/shortcuts_page.js')).then(m => m.show(box)); };
  window.HubFacets.register('shortcuts', {
    placement: 'tab', label: {es: 'Atajos', en: 'Shortcuts'}, order: 10,
    mount(container) { box = container; box.classList.add('at'); },
    load: open,
    tick() { if (here()) page?.then(m => m.tick()); },
  });
})();
