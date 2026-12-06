const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const source = fs.readFileSync('runtime/www/app.js', 'utf8');
const start = source.indexOf('async function receiverServiceRequest(action){');
const end = source.indexOf('\nasync function verifyExistingClassicKey()', start);
assert(start >= 0 && end > start);
const actionCode = source.slice(start, end);

async function trial(choices, action) {
  let calls = [], prompts = [];
  const state = {busy:false, keyType:'ed25519', observation:{trust_recovery:true,
    observation_id:'test', host_fingerprint:'SHA256:synthetic', receiver_name:'test'}};
  const scope = {localServiceState:()=>state, render:()=>{}, humanError:x=>x,
    window:{confirm: prompt=>{prompts.push(prompt); return choices.shift() || false;}},
    fetch:async (url, options)=>{calls.push({url, body:JSON.parse(options.body)});
      return {ok:true, json:async()=>({ok:true})};}};
  vm.createContext(scope);
  vm.runInContext(actionCode, scope);
  await scope.receiverServiceRequest(action);
  return {calls,prompts};
}
(async()=>{
  let result = await trial([false], 'verify-tofu');
  assert.equal(result.calls.length, 0);
  result = await trial([true,false], 'verify-tofu');
  assert.equal(result.calls.length, 0);
  result = await trial([true,true], 'verify-tofu');
  assert.equal(result.calls.length, 1);
  assert.equal(result.calls[0].url, '/api/service-mode/local/receiver/verify');
  assert.equal(result.calls[0].body.confirmed, true);
  assert(result.prompts[0].includes('do not prove'));
  assert(result.prompts[1].includes('without an independent reference'));
  result = await trial([true], 'verify');
  assert.equal(result.calls.length, 1);
  assert(result.prompts[0].includes('matches your trusted reference'));
  console.log('TOFU confirmation flow passed');
})().catch(e=>{console.error(e); process.exitCode=1;});
