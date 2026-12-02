const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(process.argv[2], 'widget/mapster.js'), 'utf8');
const start = source.indexOf('function mapsState()');
const end = source.indexOf('async function reloadCot()', start);
const pending = [];
const context = vm.createContext({pending, location: {search: '?view=receiver'}});
vm.runInContext(source.slice(start, end), context);
const run = script => vm.runInContext(script, context);
run('const state = {}; const queueMapBuildPoll = () => {}; const fetchJson = () => new Promise(resolve => pending.push(resolve));');

const report = (receiver_id, boot_id, operations) => ({
  receiver_bound: true,
  runtime_capabilities: {
    schema: 'ascent.widget.runtime-capabilities.v1',
    receiver_session: {receiver_id, boot_id},
    operations,
  },
});
const offered = {'mapster.aircraft': {available: true}};

async function main() {
  const old = run('reloadMaps()');
  const current = run('reloadMaps()');
  pending[1](report('receiver-b', 'boot-b', {}));
  await current;
  pending[0](report('receiver-a', 'boot-a', offered));
  await old;
  assert.equal(run('mapsState().doc.runtime_capabilities.receiver_session.receiver_id'), 'receiver-b');
  assert.equal(run("receiverAction('aircraft')"), false);

  const unverified = run('reloadMaps()');
  pending[2](report('receiver-b', null, offered));
  await unverified;
  assert.equal(run("receiverAction('aircraft')"), false);

  const verified = run('reloadMaps()');
  pending[3](report('receiver-b', 'boot-c', offered));
  await verified;
  assert.equal(run("receiverAction('aircraft')"), true);
  const failed = run('reloadMaps()');
  assert.equal(run("receiverAction('aircraft')"), false);
  pending[4]({ok: false});
  await failed;
  assert.equal(run("receiverAction('aircraft')"), false);
  assert.equal(run('mapsState().doc.runtime_capabilities.receiver_session.boot_id'), 'boot-c');
  console.log('Mapster discarded stale capabilities and required a bound boot and operation');
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
