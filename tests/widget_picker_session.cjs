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

function report(receiver_id, boot_id, observed_at_unix_ms, available, profile) {
  return {
    acknowledged: true,
    runtime: {},
    runtime_capabilities: {
      schema: 'ascent.widget.runtime-capabilities.v1',
      receiver_session: {receiver_id, boot_id, observed_at_unix_ms},
      ...(profile ? {receiver_profile: profile} : {}),
      operations: available ? {'picker.select': {available: true, reason: null}} : {},
    },
  };
}

async function checkSession(profile) {
  setPicker(report('receiver-a', 'boot-a', 10, true, profile));
  const old = run('pollPickerRuntime()');
  setPicker(report('receiver-b', 'boot-b', 20, false, profile));
  pending.shift()(report('receiver-a', 'boot-a', 30, true, profile));
  await old;
  assert.equal(offered(), false);

  const olderObservation = run('pollPickerRuntime()');
  pending.shift()(report('receiver-b', 'boot-b', 19, true, profile));
  await olderObservation;
  assert.equal(offered(), false);

  const reboot = run('pollPickerRuntime()');
  pending.shift()(report('receiver-b', 'boot-c', 21, true, profile));
  await reboot;
  assert.equal(run('state.picker'), null);
  assert.equal(offered(), false);

  setPicker(report('receiver-b', 'boot-c', 22, true, profile && {status: 'unknown'}));
  assert.equal(offered(), true);
  const missing = run('pollPickerRuntime()');
  pending.shift()(report('receiver-b', 'boot-c', 23, false, profile));
  await missing;
  assert.equal(offered(), false);
  assert.equal(run('state.picker.runtime_capabilities.receiver_profile?.service_client_key_type'),
    profile?.service_client_key_type);
}

async function main() {
  await checkSession();
  await checkSession({
    status: 'matched', family: 'fixture', definition_id: 'example.fixture', definition_revision: 'fixture-1',
  });
  await checkSession({
    status: 'matched', family: 'fixture', definition_id: 'example.fixture', definition_revision: '3',
    service_client_key_type: 'ed25519',
  });
  console.log('Picker honored session and operation withdrawal with and without receiver_profile');
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
