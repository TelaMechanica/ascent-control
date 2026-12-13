const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const source = fs.readFileSync('runtime/www/app.js', 'utf8');
const start = source.indexOf('async function receiverServiceRequest(action){');
const end = source.indexOf('\nasync function localServiceActivate(acknowledge)', start);
assert(start >= 0 && end > start);
const actionCode = source.slice(source.indexOf('function widgetSelectionKey('),source.indexOf('function acceptWidgetReceiverReport('))
  + source.slice(source.indexOf('function manualServiceState('),source.indexOf('function selectManualServiceKey('))
  + source.slice(start, end);

async function trial(choices, action, switchReceiver=false, recovery=true, prepared=true) {
  let calls = [], prompts = [];
  const state = {busy:false, keyType:'ed25519', observation:{trust_recovery:recovery,
    observation_id:'test', host_fingerprint:'SHA256:synthetic', receiver_name:'test'}};
  state.doc={local_credential:{credential_present:prepared}}; const initial={connected:true,candidate_id:'a'};
  const app={activeConnection:initial};
  const scope = {state:app, widgetReceiverKey:()=>null, pickerPreviewRequest:0,
    closeWidgetCatalogPage:()=>{}, acceptWidgetReceiverReport:()=>{}, localServiceState:()=>state, render:()=>{}, humanError:x=>x,
    window:{confirm: prompt=>{prompts.push(prompt); return choices.shift() || false;}},
    fetch:async (url, options)=>{calls.push({url, body:JSON.parse(options.body)});
      if (switchReceiver) {
        scope.setActiveConnection(switchReceiver==='disconnect'?null:{connected:true,candidate_id:'b'});
        if(switchReceiver==='return')scope.setActiveConnection(initial);
      }
      return {ok:true, json:async()=>({ok:true})};}};
  vm.createContext(scope);
  vm.runInContext(actionCode, scope);
  const original=Object.assign(scope.manualServiceState(),state);
  await scope.receiverServiceRequest(action);
  const current=scope.manualServiceState();
  if(switchReceiver){
    assert.notStrictEqual(current,original);
    assert.strictEqual(original.receiverResult,null);
    if(action==='inspect')assert.strictEqual(original.observation,null);
  }
  return {calls,prompts,state:{...current,busy:state.busy}};
}
(async()=>{
  assert.equal((await trial([true,true], 'verify-tofu', false, false)).calls.length,0);
  assert.equal((await trial([true,true], 'verify-tofu', false, true, false)).calls.length,0);
  let result = await trial([false], 'verify-tofu');
  assert.equal(result.calls.length, 0);
  result = await trial([true,false], 'verify-tofu');
  assert.equal(result.calls.length, 0);
  result = await trial([true,true], 'verify-tofu');
  assert.equal(result.calls.length, 1);
  assert.equal(result.calls[0].url, '/api/service-mode/local/receiver/verify');
  assert.equal(result.calls[0].body.confirmed, true);
  assert.equal(result.state.receiverResult?.ok, true);
  assert.equal(result.state.observation ?? null, null);
  assert(result.prompts[0].includes('do not prove'));
  assert(result.prompts[1].includes('without an independent reference'));
  result = await trial([true], 'verify');
  assert.equal(result.calls.length, 1);
  assert(result.prompts[0].includes('matches your trusted reference'));
  for (const change of ['disconnect','different','return']) for (const action of ['inspect', 'verify', 'verify-tofu']) {
    result = await trial([true, true], action, change);
    assert.equal(result.calls.length, 1);
    assert.equal(result.state.receiverResult ?? null, null);
    assert.equal(result.state.busy, false);
    if (action === 'inspect') assert.equal(result.state.observation ?? null, null);
  }
  console.log('TOFU confirmations and receiver-change checks passed');
})().catch(e=>{console.error(e); process.exitCode=1;});
