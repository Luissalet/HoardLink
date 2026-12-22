// Faustus's hands on the tabs: the controller, the relay and the person's turns are Faustus's own files (copied by
// scripts/sync_extension.py from its browser-extension/). This one starts them here and keeps the quiet sites out of
// their reach unless the person hands that tab over.
import { ACTIONS, BrowserCommandError, BrowserController } from './controller.js';
import { BrowserRelay } from './relay.js';
import { quietReason } from '../lib/quiet.js';

class CarefulController extends BrowserController {
  constructor(api, lists) { super(api); this.lists = lists; }
  async ceded(tabId) { const turn = this.hasJourneyStore ? (await this.journeys.tabTurns())[tabId] : null; return turn?.kind === 'adoption' && turn.status === 'continued'; }
  async quiet(tab) { const why = quietReason(tab.url || tab.pendingUrl, await this.lists()); return why && why !== 'page' && !(await this.ceded(tab.id)) ? why : ''; }
  async attach(context) {
    const why = await this.quiet(await this.chrome.tabs.get(context.tabId));
    if (why) throw new BrowserCommandError('quiet_site', `This tab is ${why === 'mail' ? 'mail' : why === 'bank' ? 'a bank or a payment' : 'on the person\'s list of sites to leave alone'}: it is not read or used. Only the person can hand it over, in the extension's panel (Pestañas, Ceder esta pestaña).`);
    return super.attach(context);
  }
  async run(args) {
    const reply = await super.run(args);
    if (args?.action === 'tabs' && reply.ok) {
      for (const tab of reply.result.tabs) { const why = await this.quiet(tab); if (why) { tab.title = ''; try { tab.url = new URL(tab.url).origin; } catch { tab.url = ''; } tab.left_alone = why; } }
    }
    return reply;
  }
}

/** Starts it; `lists` gives the person's own sites, `onState({state, message})` hears about the connection. */
export function startAgent({ lists, onState }) {
  const controller = new CarefulController(chrome, lists); let on = false; let last = { state: 'off', message: '' };
  const relay = new BrowserRelay({ controller, extensionId: chrome.runtime.id, WebSocket, onState: (state) => { last = on ? state : { state: 'off', message: '' }; onState(last); } });
  chrome.debugger.onDetach.addListener((source) => controller.onDetach(source));
  chrome.debugger.onEvent.addListener((source, method, params) => controller.onEvent(source, method, params));
  chrome.tabs.onUpdated.addListener((tabId, change) => controller.onTabUpdated(tabId, change));
  chrome.tabs.onRemoved.addListener((tabId) => controller.onTabRemoved(tabId));
  return {
    controller, state: () => last, actions: ACTIONS,
    connect() { on = true; relay.connect(); },
    stop() { on = false; if (relay.retry !== null) { clearTimeout(relay.retry); relay.retry = null; } if (relay.connection) { relay.scheduleRetry = () => {}; relay.lose(relay.connection, 'off'); delete relay.scheduleRetry; } last = { state: 'off', message: '' }; onState(last); },
    panel: () => controller.journeys.panel(), person: (message) => controller.journeys.person(message), ceded: (tabId) => controller.ceded(tabId),
  };
}
