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

function report(receiver_id, boot_id, available, profile) {
  return {ok: true, data: {reachable: true, runtime_capabilities: {
    schema: 'ascent.widget.runtime-capabilities.v1',
    receiver_session: {receiver_id, boot_id, observed_at_unix_ms: 100},
    ...(profile ? {receiver_profile: profile} : {}),
    operations: available ? {'wifi.client.scan': {available: true, reason: null}} : {},
  }}};
}

async function checkSession(profile) {
  const old = run('reloadNetrunner()');
  run('invalidateNetrunnerRead()');
  const current = run('reloadNetrunner()');

  const [resolveOld, resolveCurrent] = pending.splice(0, 2);
  resolveCurrent(report('fixture-b', 'boot-b', false, profile));
  await current;
  resolveOld(report('fixture-a', 'boot-a', true, profile));
  await old;
  assert.equal(run('state.netrunner.runtime_capabilities.receiver_session.receiver_id'), 'fixture-b');
  assert.equal(run('state.netrunner.runtime_capabilities.receiver_profile?.service_client_key_type'),
    profile?.service_client_key_type);
  assert.equal(run("wifiOperation(state.netrunner, 'wifi.client.scan', true)"), false);

  const observed = run('reloadNetrunner()');
  pending.shift()(report('fixture-b', 'boot-b', true, profile && {status: 'ambiguous'}));
  await observed;
  assert.equal(run("wifiOperation(state.netrunner, 'wifi.client.scan', true)"), true);

  // Even an inconsistent producer advertising an operation without a boot must fail closed.
  const rebooted = run('reloadNetrunner()');
  pending.shift()(report('fixture-b', null, true));
  await rebooted;
  assert.equal(run("wifiOperation(state.netrunner, 'wifi.client.scan', true)"), false);
  assert.equal(run('state.netrunnerLoading'), false);
}

async function main() {
  run('render = () => {}; getJson = () => new Promise(resolve => pending.push(resolve));');
  await checkSession();
  await checkSession({
    status: 'matched', family: 'fixture', definition_id: 'example.fixture', definition_revision: 'fixture-1',
  });
  await checkSession({
    status: 'matched', family: 'fixture', definition_id: 'example.fixture', definition_revision: '3',
    service_client_key_type: 'ed25519',
  });
  console.log('NetRunner honored session and operation withdrawal with and without receiver_profile');
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
