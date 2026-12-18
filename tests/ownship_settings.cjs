const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict');
const path=require('node:path');
const app=fs.readFileSync(path.join(__dirname,'../runtime/www/app.js'),'utf8');
const scope=app.slice(app.indexOf('function ownshipSelection()'),app.indexOf('function renderSettings()'));
const root={dataset:{}}, els={'#ownshipSettings':root};
Object.defineProperties(root,{
  innerHTML:{set(html){this.html=html; for(const id of Object.keys(els))if(els[id]!==this)delete els[id];
    for(const match of html.matchAll(/id="([^"]+)"/g))els['#'+match[1]]={};}},
  textContent:{set(text){this.innerHTML=text;}}
});
let selected={device_name:'Demo',serial_number:'Example',hardware:'Demo',firmware:'Demo'};
const requests=[];
const context=vm.createContext({state:{},widgetSelectionKey:()=>null,
  selectedWidgetTarget:()=>selected,widgetReceiverKey:x=>x?.serial_number,widgetReceiverReport:null,
  $:id=>els[id],esc:String,kv:(key,value)=>value,
  rfPost:(path,body)=>new Promise(resolve=>requests.push({path,body,resolve}))});
vm.runInContext(scope,context);
const reply={ok:true,data:{ok:true,state:'running',enabled:false,callsign:'',stale_seconds:30,
  boot_id:'fake',selection_epoch:1,revision:'old'}};
(async()=>{
  context.bindOwnshipSettings();
  const pending=els['#ownshipRead'].onclick();
  context.bindOwnshipSettings();
  requests[0].resolve(reply);
  await pending;
  assert(!els['#ownshipForm']);
  const reading=els['#ownshipRead'].onclick();
  requests[1].resolve(reply);
  await reading;
  assert.match(root.html,/VRX serial/);
  assert.match(root.html,/CoT callsign/);
  els['#ownshipCallsign'].value='  Demo One ';
  els['#ownshipTimeout'].value='30';
  els['#ownshipEnabled'].checked=true;
  els['#ownshipForm'].onsubmit({preventDefault(){}});
  assert.equal(requests[2].path,'/api/settings/ownship');
  assert.equal(requests[2].body.changes.callsign,'Demo One');
  assert.equal(requests[2].body.selection_epoch,1);
  requests[2].resolve({ok:false});
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(root.html,/unconfirmed/);
  assert(!els['#ownshipForm']);
  const again=els['#ownshipRead'].onclick();
  const stopped={...reply.data,state:'stopped',enabled:true};
  requests[3].resolve({ok:true,data:stopped});
  await again;
  assert(!els['#ownshipUpgrade']);
  const probe=els['#ownshipInspect'].onclick();
  assert.equal(requests[4].body.startup,'inspect');
  assert.equal(requests[4].body.expected_startup,null);
  requests[4].resolve({ok:true,data:{...stopped,startup:'legacy',startup_package:true}});
  await probe;
  assert.match(root.html,/broadcast your location/);
  assert(!els['#ownshipRollback']);
  const upgrade=els['#ownshipUpgrade'].onclick();
  assert.equal(requests[5].body.startup,'upgrade');
  assert.equal(requests[5].body.expected_startup,'legacy');
  assert.equal(requests[5].body.revision,'old');
  assert(!requests[5].body.changes);
  requests[5].resolve({ok:true,data:{...stopped,startup:'independent',startup_package:true}});
  await upgrade;
  assert(!els['#ownshipUpgrade']);
  const rollback=els['#ownshipRollback'].onclick();
  assert.equal(requests[6].body.startup,'rollback');
  requests[6].resolve({ok:false});
  await rollback;
  assert.match(root.html,/Startup unconfirmed/);
  assert(!els['#ownshipRollback']);
  const readEmpty=els['#ownshipRead'].onclick();
  requests[7].resolve({ok:true,data:{ok:true,state:'absent',install_available:true,boot_id:'boot',selection_epoch:4}});
  await readEmpty;
  const install=els['#ownshipInstall'].onclick();
  assert.equal(requests[8].body.startup,'install');
  assert.strictEqual(requests[8].body.revision,null);
  requests[8].resolve({ok:true,data:{...stopped,startup:'standalone',enabled:false}});
  await install;
  assert(!els['#ownshipRollback']&&!els['#ownshipUpgrade']);
  for(const [data,expected] of [
    [{error:'DEVICE_BUSY'},/receiver is busy/],
    [{error:'OWNSHIP_CONFIG_INVALID'},/configuration is invalid/],
    [{error:'<unsafe>'},/could not verify the Ownship response/],
    [{ok:true,state:'absent',install_issue:'telemetry'},/telemetry mirror/],
    [{ok:true,state:'absent',install_issue:'profile'},/receiver and firmware/]
  ]){
    const read=els['#ownshipRead'].onclick();
    requests.at(-1).resolve({ok:!!data.ok,data});
    await read;
    assert.match(root.html,expected);
    assert.doesNotMatch(root.html,/unsafe|Check Service Mode/);
    assert(!els['#ownshipInstall']&&!els['#ownshipForm']);
  }
  selected=null;
  context.bindOwnshipSettings();
  assert(!els['#ownshipRead']);
  console.log('Ownship session isolation, callsign editing and unconfirmed save passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
