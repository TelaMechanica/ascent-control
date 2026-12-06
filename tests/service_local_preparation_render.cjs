const assert=require('assert');
const {boot}=require('./public_ui_render_check.cjs');
const ctx=boot(),ui=ctx.__ui;
ui.state.app={};assert.equal(ui.localServicePanel(),'');
ui.state.app={local_credential_preparation:true};
ui.state.capabilities={connection_state:'connected_recognized',role:'ground'};
ui.state.activeConnection={connected:true,serial_identity:{device_name:'Ascent_VRX_Max',firmware:'19.2.14'}};
const normal=ui.localServicePanel();
assert(/>SERVICE MODE<\//.test(normal));
assert(normal.includes('ACTIVATE SERVICE MODE'));
assert(!normal.includes('id="serviceActivate" disabled'));
assert(!normal.includes('Credential type'));
assert(!normal.includes('receiver fingerprint'));
ui.state.serviceEnrollment={identity:JSON.stringify([true,null,null,null,null,'Ascent_VRX_Max','19.2.14',null]),label:'ENROLLMENT SAVED'};
assert(ui.localServicePanel().includes('ENROLLMENT SAVED'));
assert(!ui.localServicePanel().includes('id="serviceActivate"'));
ui.state.serviceEnrollment.label='INACTIVE';
assert(ui.localServicePanel().includes('id="serviceActivate"'));

ui.localServiceState().busy=true;
assert(ui.localServicePanel().includes('id="serviceActivate" disabled'));
ui.localServiceState().busy=false;
ctx.document.querySelector('#advanced').checked=true;
let html=ui.localServicePanel();
assert(html.includes('Not checked'));
assert(html.includes('id="serviceLocalCreate" disabled'));
assert(html.includes('Manual enrollment and SSH checks'));
assert(!html.includes('Receiver setup is not available'));
ui.localServiceState().doc={local_credential:{credential_present:false}};
html=ui.localServicePanel();assert(html.includes('Not prepared'));
assert(!html.includes('id="serviceLocalCreate" disabled'));
ui.localServiceState().doc={local_credential:{credential_present:true,fingerprint:'<synthetic>'}};
html=ui.localServicePanel();assert(html.includes('Protected for your Windows account'));
assert(html.includes('&lt;synthetic&gt;'));
assert(html.includes('id="serviceLocalCreate" disabled'));
assert(!html.includes('Receiver connected'));
ui.localServiceState().busy=true;assert(ui.localServicePanel().includes('id="serviceLocalCheck" disabled'));
console.log('Local preparation render and scope checks passed');

ui.localServiceState().busy=false;
ui.localServiceState().observation={receiver_name:'<synthetic receiver>',firmware:'synthetic',host_fingerprint:'<synthetic fingerprint>'};
html=ui.localServicePanel();
assert(html.includes('&lt;synthetic receiver&gt;')&&html.includes('&lt;synthetic fingerprint&gt;'));
assert(html.includes('SSH authentication has not been established'));
ui.localServiceState().receiverResult={receiver_name:'<synthetic result>'};
html=ui.localServicePanel();assert(html.includes('not a live session'));
assert(html.includes('&lt;synthetic result&gt;'));

ui.localServiceState().keyType='ed25519';
ui.localServiceState().observation.compatible_client_key_types=['ecdsa'];
html=ui.localServicePanel();
assert(html.includes('This receiver requires ECDSA P-256'));
assert(html.includes('id="serviceReceiverVerify" disabled'));

const content=ctx.document.querySelector('#content');
ui.state.capabilities={connection_state:'connected_recognized',role:'ground'};
ui.state.activeConnection={connected:true,serial_identity:{device_name:'Ascent_VRX_Max',firmware:'19.2.14'}};
ui.renderDevice();
assert(content.innerHTML.includes('id="serviceActivate"'));
assert(!content.innerHTML.includes('id="backgroundChoose"'));
ui.renderSettings();
assert(!content.innerHTML.includes('id="serviceActivate"'));
assert(content.innerHTML.includes('id="backgroundChoose"'));
ui.state.activeConnection=null;
ui.state.capabilities={connection_state:'no_device'};
ctx.document.querySelector('#advanced').checked=false;
ui.renderSettings();
assert(!content.innerHTML.includes('id="serviceLocalCheck"'));
ctx.document.querySelector('#advanced').checked=true;
ui.renderSettings();
assert(!content.innerHTML.includes('id="serviceReceiverInspect"'));
assert(!content.innerHTML.includes('id="serviceActivate"'));
assert(content.innerHTML.includes('id="serviceLocalCheck"'));
assert(content.innerHTML.includes('id="backgroundChoose"'));


async function checkActivationProgress(){
  let complete;
  let pending=new Promise(resolve=>{complete=resolve;});
  const run=boot({
    window:{confirm:()=>true},
    fetch:(path,request)=>{
      assert.equal(path,'/api/service-mode/local/activate');
      assert.equal(request.method,'POST');
      assert.equal(request.body,'{}');
      return pending;
    }
  });
  require('vm').runInContext('render=()=>{};',run);
  const flow=run.__ui;
  flow.state.app={local_credential_preparation:true};
  flow.state.capabilities={connection_state:'connected_recognized',role:'ground'};
  flow.state.activeConnection={connected:true,serial_identity:{device_name:'Ascent_VRX_Max',firmware:'19.2.14'}};
  const activation=flow.localServiceActivate();
  const busy=flow.localServicePanel();
  assert(busy.includes('id="serviceActivate" disabled'));
  assert(busy.includes('<progress aria-label="Activating Service Mode"></progress>'));
  complete({ok:true,json:async()=>({ok:true,verification:{receiver_name:'synthetic'}})});
  await activation;
  const finished=flow.localServicePanel();
  assert(!finished.includes('<progress'));
  assert(finished.includes('Set up and verified'));
  pending=Promise.resolve({ok:false,json:async()=>({
    ok:false,stage:'INITIAL_ACCESS',failure_class:'INITIAL_ACCESS_UNAVAILABLE',
    detail:'Automatic setup is not qualified.',
    steps:[{step:'INITIAL_ACCESS',status:'BLOCKED',reason:'first access is unproven on this firmware and was not acknowledged as unproven on this request'}],
    verification:{receiver_name:'synthetic'},modification_state:'untouched'
  })});
  await flow.localServiceActivate();
  const blocked=flow.localServicePanel();
  // An untested-but-supported path: AC+ declined (receiver untouched) and offers a warned attempt.
  assert(blocked.includes('untested for automatic Service Mode'));
  assert(blocked.includes('AC+ did not attempt first access'));
  // The contradiction is gone: it no longer says "may fail" alongside "stopped before attempting".
  assert(!/Activation may fail\. AC\+ stopped before attempting first access\./.test(blocked));
  assert(blocked.includes('id="serviceProceed"'));

  // A firmware with no supported automatic path: state the specific blocker, offer no attempt.
  pending=Promise.resolve({ok:false,json:async()=>({
    ok:false,stage:'INITIAL_ACCESS',failure_class:'INITIAL_ACCESS_UNAVAILABLE',
    detail:'Not available.',
    steps:[{step:'INITIAL_ACCESS',status:'BLOCKED',reason:'first access is not qualified on this firmware, and this platform has no first-access evidence of its own'}],
    modification_state:'untouched'
  })});
  await flow.localServiceActivate();
  const noPath=flow.localServicePanel();
  assert(noPath.includes('Automatic Service Mode setup is not available'));
  assert(!noPath.includes('id="serviceActivate"'));
  assert(!noPath.includes('id="serviceProceed"'));

}
checkActivationProgress().catch(error=>{console.error(error);process.exitCode=1;});


async function checkKeyModeInvalidatesEnrollment(){
  const run=boot({fetch:async()=>({json:async()=>({ok:true,service_key_mode:'windows_protected'})})});
  const vm=require('vm');
  vm.runInContext(`renderSettings=()=>{};
    state.serviceKeyMode='portable';
    state.serviceEnrollment={label:'ENROLLMENT SAVED'};`,run);
  await vm.runInContext("setServiceKeyMode('windows_protected')",run);
  assert.equal(run.__ui.state.serviceKeyMode,'windows_protected');
  assert.equal(run.__ui.state.serviceEnrollment,null);
}
checkKeyModeInvalidatesEnrollment().catch(error=>{console.error(error);process.exitCode=1;});

async function checkChangedReceiverIdentity(){
  const vm=require('vm');
  const run=boot({window:{confirm:()=>true},fetch:async path=>{
    const doc=path.endsWith('/inspect')
      ?{ok:true,trust_recovery:true,receiver_name:'Synthetic receiver',host_fingerprint:'SHA256:synthetic',observation_id:'observation'}
      :{ok:false,error:'SSH_READINESS_NOT_VERIFIED'};
    return {ok:doc.ok,json:async()=>doc};
  }});
  vm.runInContext('render=()=>{};',run);
  const ui=run.__ui;
  ui.state.app={local_credential_preparation:true};
  ui.state.capabilities={connection_state:'connected_recognized',role:'ground'};
  ui.state.activeConnection={connected:true,serial_identity:{device_name:'Ascent_VRX_Max',firmware:'19.2.14'}};
  run.document.querySelector('#advanced').checked=true;
  ui.localServiceState().doc={local_credential:{credential_present:true,public_key:'ssh-ed25519 synthetic'}};
  ui.state.serviceEnrollment={identity:vm.runInContext('vendorRfIdentity()',run),label:'ENROLLMENT SAVED'};
  await vm.runInContext("receiverServiceRequest('inspect')",run);
  let html=ui.localServicePanel();
  assert(html.includes('RECEIVER IDENTITY CHANGED'));
  assert(!html.includes('>ACTIVE<'));
  assert(!html.includes('id="serviceActivate"'));
  assert(html.includes('saved record is preserved'));
  assert(html.includes('COPY PUBLIC KEY'));
  let copied=null;
  run.navigator={clipboard:{writeText:async value=>{copied=value;}}};
  vm.runInContext('bindLocalServicePanel()',run);
  await run.document.querySelector('#serviceCopyPublicKey').onclick();
  assert.equal(copied,'ssh-ed25519 synthetic');
  await vm.runInContext("receiverServiceRequest('verify')",run);
  html=ui.localServicePanel();
  assert(html.includes('RECEIVER IDENTITY CHANGED'));
  assert(html.includes('does not authorize it on the receiver'));
  assert(!html.includes('>ACTIVE<'));
  assert.match(vm.runInContext("humanError('SSH_PUBLIC_KEY_REJECTED')",run),/receiver rejected the selected PC public key/i);
  assert.match(vm.runInContext("humanError('SSH_READINESS_NOT_VERIFIED')",run),/connection may have failed/i);
  ui.state.activeConnection.serial_identity.device_name='Other receiver';
  html=ui.localServicePanel();
  assert(!html.includes('RECEIVER IDENTITY CHANGED'));
}
checkChangedReceiverIdentity().catch(error=>{console.error(error);process.exitCode=1;});

async function checkExistingRecordHostKeyError(){
  const vm=require('vm');
  const run=boot({fetch:async path=>{
    const doc=path.includes('view=enrollment')?{ok:true,enrolled:true}:{ok:false,error:'HOST_KEY_CHANGED'};
    return {ok:doc.ok,json:async()=>doc};
  }});
  vm.runInContext('render=()=>{};',run);
  const ui=run.__ui;
  ui.state.app={local_credential_preparation:true};
  ui.state.capabilities={connection_state:'connected_recognized',role:'ground'};
  ui.state.activeConnection={connected:true,serial_identity:{device_name:'Ascent_VRX_Max',firmware:'19.2.17'}};
  vm.runInContext('loadServiceEnrollment()',run);
  await new Promise(resolve=>setImmediate(resolve));
  let html=ui.localServicePanel();
  assert(html.includes('ENROLLMENT SAVED'));
  assert(!html.includes('>ACTIVE<'));
  await vm.runInContext("receiverServiceRequest('inspect')",run);
  html=ui.localServicePanel();
  assert(html.includes('RECEIVER IDENTITY CHANGED'));
  assert(!html.includes('ENROLLMENT SAVED'));
  assert(!html.includes('id="serviceActivate"'));
}
checkExistingRecordHostKeyError().catch(error=>{console.error(error);process.exitCode=1;});

async function checkSelectionTransitions(){
  const vm=require('vm');
  let resolveFetch;
  const run=boot({fetch:()=>new Promise(resolve=>{resolveFetch=resolve;})});
  vm.runInContext('render=()=>{};',run);
  const ui=run.__ui;
  ui.state.app={local_credential_preparation:true};
  ui.state.capabilities={connection_state:'connected_recognized',role:'ground'};
  run.document.querySelector('#advanced').checked=true;
  vm.runInContext("setActiveConnection({connected:true,serial_identity:{device_name:'Receiver A',serial_number:'synthetic-a'}})",run);
  const a=ui.localServiceState();
  a.doc={local_credential:{credential_present:true,public_key:'ssh-ed25519 synthetic-public'}};
  a.observation={receiver_name:'stale observation'};
  a.receiverResult={receiver_name:'stale result'};
  a.activation={ok:true,verification:{receiver_name:'stale activation'}};
  a.error='stale receiver error';
  vm.runInContext("setActiveConnection({connected:true,serial_identity:{device_name:'Receiver B',serial_number:'synthetic-b'}})",run);
  let html=ui.localServicePanel();
  for(const stale of ['stale observation','stale result','stale activation','stale receiver error'])assert(!html.includes(stale));
  assert(html.includes('ssh-ed25519 synthetic-public'));
  const pending=vm.runInContext("receiverServiceRequest('inspect')",run);
  vm.runInContext("setActiveConnection({connected:true,serial_identity:{device_name:'Receiver A',serial_number:'synthetic-a'}})",run);
  vm.runInContext("setActiveConnection({connected:true,serial_identity:{device_name:'Receiver B',serial_number:'synthetic-b'}})",run);
  resolveFetch({ok:true,json:async()=>({ok:true,trust_recovery:true,receiver_name:'stale in-flight result',host_fingerprint:'synthetic',observation_id:'synthetic'})});
  await pending;
  html=ui.localServicePanel();
  assert(!html.includes('stale in-flight result'));
  assert(!html.includes('RECEIVER IDENTITY CHANGED'));
  assert(html.includes('ssh-ed25519 synthetic-public'));
}
checkSelectionTransitions().catch(error=>{console.error(error);process.exitCode=1;});
