const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(process.argv[2], 'widget/netrunner.js'), 'utf8');
const window = {};
window.parent = window;
const pending = [];
const context = vm.createContext({window, pending});
vm.runInContext(source.split('const viewTheme =')[0], context);
const run = script => vm.runInContext(script, context);

function report(receiver_id, boot_id, available) {
  return {ok: true, data: {reachable: true, runtime_capabilities: {
    schema: 'ascent.widget.runtime-capabilities.v1',
    receiver_session: {receiver_id, boot_id},
    operations: available ? {'wifi.client.scan': {available: true}} : {},
  }}};
}

async function main() {
  run('render = () => {}; getJson = () => new Promise(resolve => pending.push(resolve));');
  const old = run('reloadNetrunner()');
  run('invalidateNetrunnerRead()');
  const current = run('reloadNetrunner()');

  pending[1](report('fixture-b', 'boot-b', false));
  await current;
  pending[0](report('fixture-a', 'boot-a', true));
  await old;
  assert.equal(run('state.netrunner.runtime_capabilities.receiver_session.receiver_id'), 'fixture-b');
  assert.equal(run("wifiOperation(state.netrunner, 'wifi.client.scan', true)"), false);

  const rebooted = run('reloadNetrunner()');
  pending[2](report('fixture-b', null, true));
  await rebooted;
  assert.equal(run("wifiOperation(state.netrunner, 'wifi.client.scan', true)"), false);
  assert.equal(run('state.netrunnerLoading'), false);
  console.log('NetRunner discarded stale receiver capabilities and withheld unverified controls');
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
