'use strict';
// Nothing is seen here. It only knows whether what comes with the button pressed is something that can be dropped: then the tray
// comes out. A text being selected or a slider being moved bring nothing.
const holds = (e) => [...(e.dataTransfer?.types || [])].some((x) => ['Files', 'text/uri-list', 'text/plain', 'text/html', 'application/x-hoard-thing'].includes(x));
let told = false;
for (const type of ['dragenter', 'dragover']) {
  addEventListener(type, (e) => {
    if (!holds(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
    if (!told) { told = true; window.hoardOutside.say('caught'); }
  });
}
window.hoardOutside.on(() => { told = false; });
window.hoardOutside.say('ready');
