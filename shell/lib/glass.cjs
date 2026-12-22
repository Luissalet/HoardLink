'use strict';
// Windows 11 can draw a window over a blurred desktop (acrylic). This decides whether it should, and says why not.
const os = require('node:os');

const FIRST_BUILD = 22621;      // Windows 11 22H2: the first that takes a material for a whole window

/** Pure: what the system and the person's setting give. */
function decide({ platform, release, setting = 'auto', battery = false, reduced = false, contrast = false, depth = 24 }) {
  const none = (why) => ({ material: 'none', why });
  if (setting === 'off') return none('setting');
  if (platform !== 'win32' || Number(String(release).split('.')[2] || 0) < FIRST_BUILD) return none('system');
  if (contrast) return none('contrast');
  if (reduced) return none('transparency');
  if (battery) return none('battery');
  if (depth < 24) return none('remote');
  return { material: 'acrylic', why: '' };
}

/** Follows the battery, the system's transparency switch and the setting. `changed(material, why)` on every change. */
function follow(getSetting, changed) {
  const { nativeTheme, powerMonitor, screen } = require('electron');
  const forced = process.env.HOARD_GLASS_SIM;      // a test without Windows says what the system would give
  const ask = () => {
    if (forced) return getSetting() === 'off' ? { material: 'none', why: 'setting' } : { material: forced, why: '' };
    let battery = false;
    let depth = 24;
    try { battery = powerMonitor.isOnBatteryPower(); } catch { /* no battery to ask about */ }
    try { depth = screen.getPrimaryDisplay().colorDepth || 24; } catch { /* not ready */ }
    return decide({ platform: process.platform, release: os.release(), setting: getSetting(), battery, depth,
      reduced: nativeTheme.prefersReducedTransparency, contrast: nativeTheme.inForcedColorsMode || nativeTheme.shouldUseHighContrastColors });
  };
  let now = ask();
  const look = () => {
    const next = ask();
    if (next.material === now.material && next.why === now.why) return;
    now = next;
    changed(now.material, now.why);
  };
  nativeTheme.on('updated', look);
  for (const event of ['on-battery', 'on-ac', 'resume', 'unlock-screen']) { try { powerMonitor.on(event, look); } catch { /* not on this system */ } }
  return { get material() { return now.material; }, get why() { return now.why; }, look };
}

module.exports = { decide, follow };
