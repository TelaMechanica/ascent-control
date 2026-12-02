const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync(process.argv[2], 'utf8');
const options = Array.from(
  html.matchAll(/<option data-available="(true|false)" data-reason="([^"]*)">([^<]+)<\/option>/g),
  ([, available, reason, label]) => ({label, dataset: {available, reason}}),
);
assert.equal(options.length, 6);

const handlers = {};
const scenario = {
  selectedOptions: [options[0]],
  addEventListener: (event, handler) => { handlers[event] = handler; },
};
const scan = {
  hidden: true,
  addEventListener: (event, handler) => { handlers[event] = handler; },
};
const status = {textContent: ''};
const elements = {'#scenario': scenario, '#scan': scan, '#status': status};
vm.runInNewContext(html.match(/<script>([\s\S]+)<\/script>/)[1], {
  document: {querySelector: selector => elements[selector]},
});

assert.equal(scan.hidden, false);
handlers.click();
assert.equal(status.textContent, 'Simulated scan complete');

const expected = new Map([
  ['Late reply', 'selection_changed'],
  ['Receiver swap', 'receiver_session_changed'],
  ['Receiver reboot', 'receiver_session_changed'],
  ['Missing binding', 'host_binding_unavailable'],
  ['Unverified boot', 'receiver_session_unverified'],
]);
for (const option of options.slice(1)) {
  assert.ok(expected.has(option.label), option.label);
  scenario.selectedOptions = [option];
  handlers.change();
  assert.equal(scan.hidden, true, option.label);
  assert.equal(status.textContent, expected.get(option.label), option.label);
  expected.delete(option.label);
}
assert.equal(expected.size, 0);
console.log('Widget SDK demo passed all six scenarios');
