const assert=require('assert');
const {boot}=require('./public_ui_render_check.cjs');
const vm=require('vm');
const ctx=boot(),ui=ctx.__ui;
const manual=vm.runInContext('manualServiceState',ctx);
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
ui.localServiceState().busy=true;
assert(ui.localServicePanel().includes('id="serviceActivate" disabled'));
ui.localServiceState().busy=false;
ctx.document.querySelector('#advanced').checked=true;
let html=ui.localServicePanel();
assert(html.includes('Not checked'));
assert(html.includes('id="serviceLocalCreate" disabled'));
assert(html.includes('Manual enrollment and SSH checks'));
assert(!html.includes('Receiver setup is not available'));
manual().doc={local_credential:{credential_present:false}};
html=ui.localServicePanel();assert(html.includes('Not prepared'));
assert(!html.includes('id="serviceLocalCreate" disabled'));
manual().doc={local_credential:{credential_present:true,fingerprint:'<synthetic>'}};
html=ui.localServicePanel();assert(html.includes('Protected for your Windows account'));
assert(html.includes('&lt;synthetic&gt;'));
assert(html.includes('id="serviceLocalCreate" disabled'));
assert(!html.includes('Receiver connected'));
ui.localServiceState().busy=true;assert(ui.localServicePanel().includes('id="serviceLocalCheck" disabled'));
console.log('Local preparation render and scope checks passed');

ui.localServiceState().busy=false;
manual().observation={receiver_name:'<synthetic receiver>',firmware:'synthetic',host_fingerprint:'<synthetic fingerprint>'};
html=ui.localServicePanel();
assert(html.includes('&lt;synthetic receiver&gt;')&&html.includes('&lt;synthetic fingerprint&gt;'));
assert(html.includes('SSH authentication has not been established'));
manual().receiverResult={receiver_name:'<synthetic result>'};
html=ui.localServicePanel();assert(html.includes('not a live session'));
assert(html.includes('&lt;synthetic result&gt;'));

manual().keyType='ed25519';
manual().observation.compatible_client_key_types=['ecdsa'];
html=ui.localServicePanel();
assert(html.includes('The selected credential type is incompatible with this receiver'));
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

async function checkManualProfile(){
  const requests=[];
  const run=boot({fetch:(path,options)=>new Promise(resolve=>{
    if(path==='/api/device-capabilities'||path.startsWith('/api/service-mode/local/'))requests.push({path,options,resolve});
  })});
  vm.runInContext('render=()=>{}',run);
  const {setActiveConnection,readDeviceCapabilities,bindLocalServicePanel,receiverServiceRequest}=
    vm.runInContext('({setActiveConnection,readDeviceCapabilities,bindLocalServicePanel,receiverServiceRequest})',run);
  const flow=run.__ui;
  flow.state.app={local_credential_preparation:true};
  flow.state.capabilities={connection_state:'connected_recognized',role:'receiver'};
  run.document.querySelector('#advanced').checked=true;
  const receiver=(device_name,serial_number)=>({connected:true,candidate_id:'fixture-port',
    serial_identity:{device_name,serial_number,firmware:'19.2.14'}});
  const classic=receiver('Fixture receiver','fixture-A'),other=receiver('Fixture receiver','fixture-B');
  const doc=(algorithm,raw='Fixture receiver')=>({role:'receiver',product:{raw},
    receiver_profile:{status:'matched',service_client_key_type:algorithm}});
  function reply(path,data){
    const index=requests.findIndex(request=>request.path===path);
    assert.notEqual(index,-1,path);
    requests.splice(index,1)[0].resolve({ok:true,json:async()=>data});
  }
  async function read(document){
    const read=readDeviceCapabilities();
    reply('/api/device-capabilities',document);
    await read;
  }
  function selected(algorithm){
    assert(flow.localServicePanel().includes('value="'+algorithm+'" selected'));
  }
  function choose(value){
    bindLocalServicePanel();
    run.document.querySelector('#serviceKeyType').onchange({target:{value}});
  }

  setActiveConnection(classic);
  await read(doc('ecdsa','Different receiver'));
  selected('ed25519');
  await read(doc('ecdsa'));
  selected('ecdsa');
  choose('unsupported');selected('ecdsa');
  const status=flow.localServiceRequest();
  assert.equal(JSON.parse(requests[0].options.body).key_type,'ecdsa');
  reply('/api/service-mode/local/credential',{ok:true,local_credential:{credential_present:true,fingerprint:'fixture-key'}});
  await status;
  assert(flow.localServicePanel().includes('fixture-key'));
  setActiveConnection({...classic});
  await read(doc('ecdsa'));
  assert(flow.localServicePanel().includes('fixture-key'));

  choose('ed25519');
  await read(doc('ecdsa'));
  selected('ed25519');
  assert(!flow.localServicePanel().includes('fixture-key'));

  bindLocalServicePanel();
  const oldCheck=run.document.querySelector('#serviceLocalCheck').onclick;
  const inspect=receiverServiceRequest('inspect');
  setActiveConnection(other);
  await read(doc('ecdsa'));
  selected('ecdsa');
  reply('/api/service-mode/local/receiver/inspect',{ok:true,receiver_name:'old-target',host_fingerprint:'old-fingerprint'});
  await inspect;
  assert(!flow.localServicePanel().includes('old-fingerprint'));
  oldCheck();
  assert.equal(requests.length,0);

  const stale=readDeviceCapabilities();
  setActiveConnection(null);
  setActiveConnection(other);
  reply('/api/device-capabilities',doc('ecdsa'));
  await stale;
  selected('ed25519');
  await read(doc('unexpected'));selected('ed25519');
  await read(doc('ecdsa'));selected('ecdsa');
  await read({role:'receiver',product:{raw:'Fixture receiver'}});selected('ed25519');
  setActiveConnection({...classic,network_target:{id:'ethernet-fixture'}});
  await read(doc('ecdsa'));selected('ed25519');

  console.log('Manual credential defaults, overrides and selection changes passed');
}
checkManualProfile().catch(error=>{console.error(error);process.exitCode=1;});

async function checkDesktopServiceMode(){
  const run=boot({fetch:async(path,options)=>{
    assert.equal(path,'/api/service-mode/local/enabled');
    assert.equal(options.method,'POST');
    return {ok:true,json:async()=>({ok:true,enabled:JSON.parse(options.body).enabled})};
  }});
  vm.runInContext('render=()=>{}; refreshWidgetReceiverReport=()=>{};',run);
  const toggle=vm.runInContext('setDesktopServiceMode',run);
  const flow=run.__ui;
  flow.state.app={local_credential_preparation:true,service_mode_enabled:true,service_mode_available:true};
  flow.state.capabilities={connection_state:'connected_recognized',role:'receiver'};
  flow.state.activeConnection={connected:true,serial_identity:{device_name:'Ascent_VRX_Max_WF',serial_number:'fixture'}};
  assert(flow.localServicePanel().includes('DISABLE SERVICE MODE'));
  flow.state.serviceEnrollment={label:'ACTIVE'};
  flow.state.manualService={observation:{id:'old'}};
  await toggle(false);
  assert.equal(flow.state.serviceEnrollment,null);
  assert.equal(flow.state.manualService,null);
  const disabled=flow.localServicePanel();
  assert(disabled.includes('ENABLE SERVICE MODE'));
  assert(!disabled.includes('ACTIVATE SERVICE MODE'));
  await toggle(true);
  assert(flow.localServicePanel().includes('ACTIVATE SERVICE MODE'));
  assert(!flow.localServicePanel().includes('Already set up'));
}
checkDesktopServiceMode().catch(error=>{console.error(error);process.exitCode=1;});

async function checkEnrollmentEvidence(){
  let requests=0;
  const host=boot({
    window:{confirm:()=>{throw new Error('Unexpected popup');}},
    fetch:async(path,options)=>{
      if(path==='/api/app')return new Promise(()=>{});
      if(path.endsWith('?view=enrollment'))return {ok:true,json:async()=>({ok:true,enrolled:true,authenticated:requests===1})};
      assert.equal(path,'/api/service-mode/local/activate');
      assert.equal(options.body,'{}');
      requests++;
      return {ok:true,json:async()=>({ok:true,already_verified:true})};
    }
  });
  vm.runInContext('render=()=>{};',host);
  const flow=host.__ui;
  flow.state.app={local_credential_preparation:true,service_mode_enabled:true};
  flow.state.capabilities={connection_state:'connected_recognized',role:'ground'};
  const receiver={connected:true,serial_identity:{device_name:'Ascent_VRX',firmware:'19.2.17',serial_number:'fixture'}};
  host.setActiveConnection(receiver);
  host.loadServiceEnrollment();
  await new Promise(resolve=>setImmediate(resolve));
  const before=flow.localServicePanel();
  assert(before.includes('SAVED ON THIS PC')&&before.includes('NOT VERIFIED'));
  assert(!before.includes('>ACTIVE<'));
  await flow.localServiceActivate();
  assert.equal(requests,1);
  assert(!flow.localServicePanel().includes('>VERIFIED<'));
  host.loadServiceEnrollment();
  await new Promise(resolve=>setImmediate(resolve));
  assert(flow.localServicePanel().includes('>VERIFIED<'));
  host.setActiveConnection(null);
  host.setActiveConnection(receiver);
  assert(!flow.localServicePanel().includes('>VERIFIED<'));
  const late=flow.localServiceActivate();
  host.setActiveConnection(null);
  host.setActiveConnection(receiver);
  await late;
  assert(!flow.localServicePanel().includes('>VERIFIED<'));
  console.log('Enrollment and live verification remain distinct across reconnection');
}
checkEnrollmentEvidence().catch(error=>{console.error(error);process.exitCode=1;});

async function testLocalPortableRestore(){
  const replies=[{ok:true,cancelled:true},{ok:false,error:'CREDENTIAL_ALREADY_PRESENT'},
    {ok:true,receiver_access:false,fingerprint:'SAMPLE'}];
  const host=boot({fetch:async(path,options)=>{
    assert.equal(path,'/api/service-mode/local/restore-portable');
    assert.equal(options.method,'POST');
    assert.deepStrictEqual(JSON.parse(options.body),{confirmed:true});
    return {json:async()=>replies.shift()};
  }});
  const state=host.__ui.state;
  const panel=vm.runInContext('serviceKeyModePanel',host);
  state.app={edition:'acplus'};
  state.serviceKeyMode='portable';
  host.document.querySelector('#advanced').checked=false;
  assert(!panel().includes('restorePortableKey'));
  host.document.querySelector('#advanced').checked=true;
  state.app.edition='ac';
  assert(!panel().includes('restorePortableKey'));
  state.app.edition='acplus';
  state.serviceKeyMode='windows_protected';
  assert(!panel().includes('restorePortableKey'));
  state.serviceKeyMode='portable';
  assert(panel().includes('restorePortableKey'));
  const restore=vm.runInContext('restorePortableKey',host);
  for(const expected of ['cancelled','No key was replaced','SAMPLE']){
    const previous=state.manualService={target:null,doc:{ok:true}};
    state.serviceEnrollment={verified:true};
    state.localService={activation:{ok:true}};
    const pending=restore();
    assert(panel().includes('restorePortableKey" disabled'));
    await restore();
    await pending;
    assert(panel().includes(expected));
    if(expected==='SAMPLE'){
      assert(!state.manualService&&!state.serviceEnrollment&&!state.localService);
    }else assert.strictEqual(state.manualService,previous);
    assert(host.document.querySelector('#restorePortableResult').textContent.includes(expected));
  }
  assert.equal(replies.length,0);
  console.log('Portable restore visibility, payload and results passed');
}
testLocalPortableRestore().catch(error=>{console.error(error);process.exitCode=1;});
