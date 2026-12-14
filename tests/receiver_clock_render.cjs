const assert = require('assert');
const {boot} = require('./public_ui_render_check.cjs');
const ctx = boot(), ui = ctx.__ui;
ui.state.app = {};
ui.state.capabilities = {connection_state: 'connected_recognized', role: 'ground'};
ui.state.activeConnection = {connected: true, serial_identity: {device_name: 'Ascent_VRX_Max'}};
for (const [state, wording] of [
  ['syncing', 'SYNCHRONIZING UTC'],
  ['synchronized', 'RTC POWER-OFF RETENTION NOT VERIFIED'],
  ['needs_enrollment', 'RECEIVER SSH ENROLLMENT REQUIRED'],
  ['pc_clock_invalid', 'PC CLOCK IS NOT VALID'],
  ['write_unconfirmed', 'CLOCK CHANGE NOT CONFIRMED'],
]) {
  ui.state.connections = {clock_sync: {state}};
  ui.renderDevice();
  const html = ctx.document.querySelector('#content').innerHTML;
  assert(html.includes('id="receiverClockStatus"'), state);
  assert(html.includes(wording), state);
  assert(!html.includes('&lt;span id="receiverClockStatus"'), state);
}
