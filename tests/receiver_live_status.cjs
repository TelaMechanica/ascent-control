const assert = require('node:assert/strict');
const vm = require('node:vm');
const {boot} = require('./public_ui_render_check.cjs');
(async () => {
  const ctx=boot();
  await new Promise(resolve=>setImmediate(resolve));
  const ui=ctx.__ui, doc=ctx.document, state=ui.state;
  const run=code=>vm.runInContext(code,ctx);
  for(const [name,css] of Object.entries({LINKED:'good',UNLINKED:'bad',SEARCHING:'warnc',OFFLINE:'muted'})){
    assert.match(run("kv('Link',groundLinkValue('"+name+"'),false)"),new RegExp('class="'+css+'">'+name+'<'));
  }
  state.app={edition:'acplus'};
  const identity={device_name:'Ascent_VRX',firmware:'Ascent_G_Gnd_19_2_17'};
  state.activeConnection={connected:true,serial_identity:identity};
  state.capabilities={product:{raw:identity.device_name},receiver_profile:{family:'classic'}};
  state.status={link:'LINKED'};
  const panel=()=>doc.querySelector('#content').innerHTML;
  assert.equal(ui.pageVisible('rf'),false);
  state.capabilities=null;
  for(const name of ['Ascent_VRX','Ascent VRX','Ascent_G_Gnd','ASCENT_G_GND','Ascent_Gnd485']){
    identity.device_name=name;
    assert.equal(ui.pageVisible('rf'),false,name);
    ui.setNav('rf');
    assert.notEqual(state.view,'rf');
  }
  for(const name of ['Ascent_VRX_Max_HF','Ascent_VRX_Max_WF','Ascent_VRX_Pro']){
    identity.device_name=name;
    assert.equal(ui.pageVisible('rf'),true,name);
  }
  identity.device_name='Ascent_VRX';
  const l=ui.liveState();
  l.doc={eligibility:{eligible:true,profiles:{usbc:{rtsp_url:'rtsp:\/\/192.0.2.1/live.ch01'}}},
    ground:{link:'LINKED'},queries:{},self_test:{verdict:'no_reply',queries_sent:3,replies:[]}};
  state.mode='live';
  ui.renderLive();
  assert.match(panel(),/NO REPLY/);
  assert.match(panel(),/class="good">LINKED/);
  assert.doesNotMatch(panel(),/LIVE READINGS|nothing answered|Check that the unit is powered/);
  assert.match(panel(),/VIDEO \(RTSP\)/);
  assert.doesNotMatch(panel(),/REMOTE CONTROLS/);
  assert.match(panel(),/id="liveAdvOn"/);
  run('setAdvanced(true)');
  assert.match(panel(),/REMOTE CONTROLS · NO REPLY/);
  run('setAdvanced(false)');
  assert.doesNotMatch(panel(),/REMOTE CONTROLS/);
  l.doc.self_test.replies=['status'];
  assert.match(run('liveHeaderPanel()'),/PARTIAL REPLY/);
  l.doc.self_test.replies.push('power_index','channel_hop');
  assert.match(run('liveHeaderPanel()'),/RESPONDING/);
  state.fwVariant={features:[],target:'sky',skyLedAvailable:true,donor:'stock.img',sources:{}};
  const html=ui.fwVariantPanel();
  assert.match(html,/value="normal" selected/);
  assert.match(html,/Blackout after 60 seconds/);
  run('bindFwVariant()');
  state.fwVariant.plan={buildable:true};
  doc.querySelector('#fwVarLedPolicy').onchange({target:{value:'blackout_60s'}});
  assert.equal(state.fwVariant.plan,null);
  assert.match(ui.fwVariantPanel(),/value="blackout_60s" selected/);
  state.fwVariant.skyLedAvailable=false;
  assert.doesNotMatch(ui.fwVariantPanel(),/fwVarLedPolicy/);
})().catch(e=>{console.error(e);process.exitCode=1;});
