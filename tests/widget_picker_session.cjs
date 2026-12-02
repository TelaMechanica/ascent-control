const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(process.argv[2], 'widget/picker.js'), 'utf8');
const window = {parent: {}};
const pending = [];
const context = vm.createContext({window, document: {}, pending});
const run = script => vm.runInContext(script, context);
run('const state = {}; const render = () => {}; const fetchJson = () => new Promise(resolve => pending.push(resolve));');
run(source.slice(source.indexOf('function pickerOperationAvailable('), source.indexOf('/* ---- rendering ---- */')));
const setPicker = doc => { context.fixture = doc; run('state.picker = fixture'); };
const offered = () => run("pickerOperationAvailable(state.picker, 'picker.select')");

function report(receiver_id, boot_id, observed_at_unix_ms, available) {
  return {
    acknowledged: true,
    runtime: {},
    runtime_capabilities: {
      schema: 'ascent.widget.runtime-capabilities.v1',
      receiver_session: {receiver_id, boot_id, observed_at_unix_ms},
      operations: available ? {'picker.select': {available: true}} : {},
    },
  };
}

async function main() {
  setPicker(report('receiver-a', 'boot-a', 10, true));
  const old = run('pollPickerRuntime()');
  setPicker(report('receiver-b', 'boot-b', 20, false));
  pending.shift()(report('receiver-a', 'boot-a', 30, true));
  await old;
  assert.equal(offered(), false);

  const olderObservation = run('pollPickerRuntime()');
  pending.shift()(report('receiver-b', 'boot-b', 19, true));
  await olderObservation;
  assert.equal(offered(), false);

  const reboot = run('pollPickerRuntime()');
  pending.shift()(report('receiver-b', 'boot-c', 21, true));
  await reboot;
  assert.equal(run('state.picker'), null);
  assert.equal(offered(), false);

  setPicker(report('receiver-b', 'boot-c', 22, true));
  assert.equal(offered(), true);
  const missing = run('pollPickerRuntime()');
  pending.shift()(report('receiver-b', 'boot-c', 23, false));
  await missing;
  assert.equal(offered(), false);
  console.log('Picker rejected stale replies and withdrew operations on reboot or missing binding');
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
