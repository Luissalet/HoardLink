// What the assistant beside the page knows of the calendar (agenda.js draws it): the day, the chosen thing, a form half filled.
(() => {
  'use strict';
  const page = () => window.hubAgenda;
  window.HubFacets.register('today', {
    placement: 'top', order: 10, label: {es: 'Agenda', en: 'Calendar'}, mount() {},
    copilot: {context: () => page()?.context() || {active_objects: [], view: {section: 'today'}, pending_forms: []}, refresh: () => page()?.stale()},
  });
})();
