const assert = require('node:assert/strict');
const fs = require('node:fs');
const {boot} = require('./public_ui_render_check.cjs');

async function main() {
  let deployable=false, releaseFailed=false;
  const optionCalls=[];
  let displayFiles,serviceActive=true;
  let canWrite=false,failRead=false;
  const installed={costume:'C01',factory:'1.18.5',digest:'d'.repeat(64),revision:'a'.repeat(64),generation:7,
    bindings:{up:'mode',down:'wifi',left:'none',right:'tracker.source',center:'netrunner.ip'},
    fields:['tracker.msl','none','receiver.power','receiver.frequency']};
  const stages=[], pushes=[], writes = [], transitions=[], builds=[];
  let rejectSave = false, receiptMode='default', receiptState='verified';
  const context = boot({fetch: async (url, options) => {
    if(url==='/api/front-panel/options'){
      const body=JSON.parse(options.body);
      optionCalls.push(body);
      if(failRead)return {ok:false,json:async()=>({ok:false})};
      const receipt={...installed,writable:canWrite};
      if(body.action==='provision')displayFiles='present';
      if(body.action==='save'){
        Object.assign(receipt,{generation:8,revision:'b'.repeat(64),bindings:body.bindings,fields:body.fields});
      }
      return {ok:true,json:async()=>({ok:true,options:receipt,display_files:displayFiles,service_active:serviceActive})};
    }
    if(url==='/api/front-panel/stage-fields'){
      const body=JSON.parse(options.body);
      stages.push(body);
      return {ok:true,json:async()=>({persistent:true,fields:body.fields})};
    }
    if(url==='/api/settings/panel-button'){
      return {ok:true,json:async()=>({ok:true,...JSON.parse(options.body)})};
    }
    if(url==='/api/settings/panel-costume'){
      return {ok:true,json:async()=>({ok:true,panel_costume:JSON.parse(options.body).costume})};
    }
    if(url==='/api/settings/panel-field'){
      const {line,field}=JSON.parse(options.body);
      assert.equal(line,0);
      return {ok:true,json:async()=>({ok:true,panel_fields:[field,'tracker.link','tracker.forwarding','receiver.mcs']})};
    }
    if(url==='/api/front-panel/build'){
      const body=JSON.parse(options.body);
      if(body.mode==='preview'){
        assert.equal(body.costume,state.app.panel_costume);
        assert.equal(Object.keys(body.bindings).length,5);
        return {ok:true,json:async()=>({ok:true,...body,deployable,sha256:'b'.repeat(64),size_bytes:256})};
      }
      builds.push(body);
      return {ok:true,json:async()=>({ok:true,mode:body.expected_mode||body.mode,sha256:'b'.repeat(64),size_bytes:256,partner:body.partner})};
    }
    if(url==='/api/front-panel/push'){
      pushes.push(JSON.parse(options.body));
      return {ok:true,json:async()=>({ok:true,state:'pending'})};
    }
    if(url==='/api/front-panel/status'){
      return {ok:true,json:async()=>({ok:true,state:receiptState,mode:receiptMode,sha256:'b'.repeat(64)})};
    }
    if(url==='/api/front-panel/probe'){
      assert.deepEqual(JSON.parse(options.body),{receiver,boot_id:session.boot_id,confirmed:true});
      if(releaseFailed)return {ok:false,status:409,json:async()=>({ok:false,error:'PANEL_UART_RELEASE_UNVERIFIED'})};
      return {ok:true,json:async()=>({ok:true,factory_version:'1.18.4'})};
    }
    if(url==='/api/front-panel/factory'){
      transitions.push(JSON.parse(options.body));
      return {ok:true,json:async()=>({ok:true,factory_version:'1.18.5'})};
    }
    if (url === '/api/settings/nightwitch') {
      const body = JSON.parse(options.body);
      writes.push(body);
      return {ok: !rejectSave, json: async () => rejectSave
        ? {ok: false, message: 'Save failed'}
        : {ok: true, nightwitch_enabled: body.enabled}};
    }
    return new Promise(() => {});
  }});
  context.clearTimeout=clearTimeout;
  context.setTimeout=(fn,ms)=>setTimeout(fn,ms===3000?0:ms);
  const {state, setNav, render} = context.__ui;
  const element = selector => context.document.querySelector(selector);
  const nav = ['device', 'rf', 'frontpanel', 'settings'].map(view => {
    const button = element('[data-view="' + view + '"]');
    button.dataset.view = view;
    return button;
  });
  const groups=['default','tracker'].map(mode=>({dataset:{panelProfile:mode}}));
  context.document.querySelectorAll = selector => selector === '.nav' ? nav :
    selector === '[data-panel-profile]' ? groups : [];
  const tab = nav[2];
  const content = element('#content');
  function selectReceiver(name) {
    state.activeConnection = {connected: true, serial_identity: {device_name: name}};
    state.capabilities = {live_device: true, connection_state: 'connected_recognized',
      role: 'receiver', normalized: name.toLowerCase(), raw_device_name: name};
  }
  const html = fs.readFileSync('runtime/www/index.html', 'utf8');
  assert.match(html, /data-view="rf">MANAGE RF<\/button>\s*<button class="nav hidden" data-view="frontpanel"/);
  state.app = {edition: 'acplus', panel_templates:['default','tracker','C01','C02'], service_mode_available:true, service_mode_enabled:true, nightwitch_enabled: true, front_panel_profiles: {default: {actions: {none: 'Unassigned', wifi: 'Wi-Fi'}, bindings: {up: 'wifi'}}}};
  state.app.front_panel_profiles.tracker={actions:{none:'Unassigned'},bindings:{up:'none'}};
  selectReceiver('Ascent_VRX_Max_HF');
  setNav('device');
  assert.equal(tab.classList.contains('hidden'),true);
  state.app.panel_setup_available=true;
  setNav('frontpanel');
  assert.equal(tab.classList.contains('hidden'), false);
  assert.match(content.innerHTML, /5D JOYSTICK/);
  assert.match(content.innerHTML, /Legacy firmware profile<\/label>.*>Automatic<.*>Default<.*>Tracker</);
  assert.match(content.innerHTML, /Automatic follows receiver startup at build time/);
  assert.match(content.innerHTML, /Build and push firmware to change the panel/);
  assert.match(content.innerHTML, /data-joystick-mode="default" data-button="up"/);
  assert.match(content.innerHTML, /value="wifi" selected/);
  const choice=element('#frontPanelMode'), build=element('#buildFromReceiver');
  assert.equal(build.disabled,true);
  assert.match(content.innerHTML,/id="trackerPartner"/);
  element('#trackerPartner').value=[2, 170, 187, 204, 221, 238].map(n=>n.toString(16).padStart(2,'0')).join(':').toUpperCase();
  for(const mode of ['tracker','default']){
    choice.value=mode;
    choice.onchange();
    assert.deepEqual(groups.filter(group=>!group.hidden).map(group=>group.dataset.panelProfile),[mode]);
    assert.equal(build.disabled,false);
    await build.onclick();
    assert.ok(element('#panelBuildResult').innerHTML.includes(mode==='tracker'?'Nightwitch — Tracker':'Nightwitch — Default'));
  }
  assert.deepEqual(builds,[{mode:'tracker',partner:[2, 170, 187, 204, 221, 238].map(n=>n.toString(16).padStart(2,'0')).join(':').toUpperCase()},{mode:'default'}]);
  render();
  assert.equal(choice.value,'default');
  for(const name of ['Ascent_VRX','Ascent_VRX_Pro','Ascent_VRX_Max']){
    selectReceiver(name);
    render();
    assert.notEqual(state.view,'frontpanel');
    assert.equal(tab.classList.contains('hidden'),true);
    setNav('frontpanel');
    assert.notEqual(state.view,'frontpanel');
  }
  setNav('settings');
  assert.match(content.innerHTML,/id="nightwitchBoot"/);
  selectReceiver('Ascent_VRX_Max_WF');
  setNav('settings');
  assert.match(content.innerHTML,/Use Default Front Panel/);
  const toggle = element('#nightwitchBoot');
  toggle.checked = true;
  await toggle.onchange({currentTarget: toggle});
  assert.deepEqual(writes, [{enabled: false}]);
  assert.equal(tab.classList.contains('hidden'), true);
  rejectSave = true;
  toggle.checked = false;
  await toggle.onchange({currentTarget: toggle});
  assert.equal(toggle.checked, true);
  assert.equal(tab.classList.contains('hidden'), true);
  assert.match(element('#nightwitchStatus').textContent, /Save failed/);
  rejectSave = false;
  toggle.checked = false;
  await toggle.onchange({currentTarget: toggle});
  assert.equal(tab.classList.contains('hidden'), false);
  const vm = require('node:vm');
  state.app.local_credential_preparation=true;
  const setup=()=>vm.runInContext('localServicePanel()',context);
  state.localService={activation:{ok:true},panelTarget:vm.runInContext('widgetSelectionKey(state.activeConnection)',context)};
  assert.match(setup(),/servicePanelSetup/);
  state.localService.activation.ok=false;
  assert.doesNotMatch(setup(),/servicePanelSetup/);
  state.localService.activation.ok=true;
  selectReceiver('Ascent_VRX_Pro');
  assert.doesNotMatch(setup(),/servicePanelSetup/);
  selectReceiver('Ascent_VRX_Max_WF');
  state.localService=null;
  state.app.local_credential_preparation=false;
  const accept = vm.runInContext('acceptWidgetReceiverReport',context);
  state.app.service_mode_available=true;
  const receiver={device_id:'max',device_name:'Ascent_VRX_Max_WF',serial_number:'fixture',hardware:'fixture',firmware:'fixture'};
  state.activeConnection.serial_identity=receiver;
  const session={receiver_id:'max',boot_id:'12345678-1234-1234-1234-123456789abc'};
  const report={ok:true,receiver,receiver_session:session,lifecycle:{schema:'ascent.widget.lifecycle.v1',
    receiver,receiver_session:session,widgets:{netrunner:{receiver_state:'absent'},picker:{receiver_state:'absent'}}}};
  setNav('frontpanel');
  state.app.shared_panel_profile={bindings:{up:'wifi',down:'none',left:'none',right:'none',center:'none'},actions:{none:'Unassigned',mode:'Receiver mode',wifi:'NETRUNNER WiFi','netrunner.ip':'NETRUNNER IP','tracker.source':'TRACKER SOURCES','tracker.elevation':'TRACKER MSL'}};
  state.app.panel_costume='C01';
  state.app.panel_fields=['none','tracker.link','tracker.forwarding','receiver.mcs'];
  state.app.panel_costumes=['C01'];
  render();
  assert.doesNotMatch(content.innerHTML,/>Wild</);
  await element('#checkSharedBuild').onclick();
  assert.match(element('#sharedBuildResult').textContent,/Mild verified locally.*read the installed options/);
  assert.match(content.innerHTML,/id="panelSpriteRow" class="setting-row hidden"/);
  assert.equal(element('#panelCostume').value,'C01');
  assert.match(content.innerHTML,/Refresh panel status/);
  assert.equal(element('#refreshPanelStatus').disabled,false);
  element('#advanced').checked=true;
  state.app.panel_costumes.push('C02');
  render();
  assert.match(content.innerHTML,/id="panelSpriteRow" class="setting-row">/);
  assert.match(content.innerHTML,/Nightwitch Sprite<.*>Mild<.*>Wild</);
  assert.doesNotMatch(content.innerHTML,/>C0[12]</);
  const costume=element('#panelCostume');
  costume.value='C02';
  await costume.onchange();
  const live={...report,lifecycle:{...report.lifecycle,widgets:{...report.lifecycle.widgets,
    tracker:{receiver_state:'running'},netrunner:{receiver_state:'present'}}},panel_selection_epoch:4,tracker_boot:{installed:true,startup:false},panel_updater:{state:'tracker'},
    tracker_pairing:{status_only:true,ready:true,linked:false,forwarding:false,sources:0}};
  accept(live);
  const inspect=element('#inspectPanelOptions'),save=element('#savePanelOptions');
  const summary=element('#installedPanelOptions'),optionStatus=element('#installedPanelStatus');
  assert.equal(inspect.disabled,false);
  assert.equal(save.disabled,true);
  const original=JSON.stringify(state.app.shared_panel_profile);
  await inspect.onclick();
  assert.deepEqual(optionCalls[0],{receiver,boot_id:session.boot_id,selection_epoch:4,action:'inspect'});
  assert.equal(save.disabled,true);
  assert.match(optionStatus.textContent,/Read only/);
  assert.equal(summary.textContent.includes(installed.digest),vm.runInContext("!!advancedOn()",context));
  assert.match(summary.textContent,/C01.*1.18.5.*Generation 7/);
  assert.match(summary.textContent,/UP · Receiver mode.*DOWN.*LEFT.*RIGHT.*CENTER · NETRUNNER IP/);
  assert.match(summary.textContent,/1 · Tracker · MSL.*2 · Blank.*3 · POWER.*4 · FREQ/);
  assert.equal(JSON.stringify(state.app.shared_panel_profile),original);
  assert.equal(state.app.panel_costume,'C02');
  assert.equal(state.app.panel_fields[0],'none');
  canWrite=true;
  await inspect.onclick();
  assert.equal(save.disabled,false);
  context.window.confirm=()=>assert.fail("Ordinary panel saves must not open a dialog");
  await save.onclick();
  assert.deepEqual(optionCalls[2],{receiver,boot_id:session.boot_id,selection_epoch:4,action:'save',
    revision:installed.revision,confirmed:true,fields:state.app.panel_fields,
    bindings:state.app.shared_panel_profile.bindings});
  assert.match(optionStatus.textContent,/Saved and verified/);
  assert.match(summary.textContent,/Generation 8/);
  accept({...live,panel_selection_epoch:5});
  assert.equal(summary.textContent,'');
  assert.equal(save.disabled,true);
  accept(live);
  const late=inspect.onclick();
  accept(null);
  accept(live);
  await late;
  assert.equal(save.disabled,true);
  assert.equal(summary.textContent,'');
  failRead=true;
  await inspect.onclick();
  assert.match(optionStatus.textContent,/Options unavailable/);
  failRead=false;
  const direct={...live,tracker_boot:{installed:false,startup:false},panel_updater:{state:'present'}};
  accept(direct);
  assert.equal(inspect.disabled,false);
  assert.equal(save.disabled,true);
  await inspect.onclick();
  assert.equal(save.disabled,false);
  await save.onclick();
  assert.match(optionStatus.textContent,/Saved and verified/);
  assert.equal(optionCalls.at(-1).action,'save');
  const fileInstall=element('#installPanelStatus');
  assert.equal(fileInstall.hidden,true);
  displayFiles='absent';
  await inspect.onclick();
  assert.equal(fileInstall.hidden,false);
  assert.match(optionStatus.textContent,/Install independent display files.*Start panel service/);
  assert.doesNotMatch(optionStatus.textContent,/Panel service running/);
  const oldConfirm=context.window.confirm;
  context.window.confirm=()=>false;
  await fileInstall.onclick();
  assert.equal(optionCalls.at(-1).action,'inspect');
  context.window.confirm=message=>message.includes('independent display files');
  await fileInstall.onclick();
  assert.deepEqual(optionCalls.at(-1),{receiver,boot_id:session.boot_id,selection_epoch:4,
    action:'provision',confirmed:true,revision:installed.revision});
  assert.equal(fileInstall.hidden,true);
  assert.match(optionStatus.textContent,/Independent display files verified/);
  assert.doesNotMatch(optionStatus.textContent,/Install independent display files/);
  context.window.confirm=oldConfirm;
  displayFiles=undefined;
  accept({...direct,tracker_boot:{installed:true,startup:false,paused:true}});
  assert.equal(inspect.disabled,false);
  await inspect.onclick();
  assert.equal(optionCalls.at(-1).action,'inspect');
  accept({...direct,panel_updater:{state:'independent'}});
  assert.equal(inspect.disabled,false);
  assert.equal(summary.textContent,'');
  accept(live);
  assert.equal(save.disabled,true);
  const center=element('#panelButton-center');
  assert.match(content.innerHTML,/5D ASSIGNMENTS[\s\S]*panelButton-center[\s\S]*DISPLAY LINES/);
  assert.doesNotMatch(content.innerHTML,/TRACKER 5D JOYSTICK/);
  for(const key of ['up','down','left','right','center']){
    const options=element('#panelButton-'+key).innerHTML;
    assert.match(options,/<optgroup label="MAX"><option value="mode">Receiver mode<\/option><\/optgroup>/);
    const tracker=options.match(/<optgroup label="Wi-Fi">(.*?)<\/optgroup>/)[1];
    assert.equal((tracker.match(/value="tracker\./g)||[]).length,2);
    assert.match(tracker,/NETRUNNER WiFi/);
    assert.match(tracker,/NETRUNNER IP/);
    assert.match(tracker,/TRACKER MSL/);
    assert.match(tracker,/TRACKER SOURCES/);
    assert.doesNotMatch(tracker,/tracker\.(start|stop|previous|next)/);
  }
  for(const receiver_state of ['absent','unknown','runtime_unavailable']){
    accept({...live,lifecycle:{...live.lifecycle,widgets:{tracker:{receiver_state}}}});
    assert.doesNotMatch(center.innerHTML,/TRACKER MSL|TRACKER SOURCES/);
    assert.doesNotMatch(element('#panelLine0').innerHTML,/tracker[.]/);
  }
  accept(live);
  center.value='tracker.elevation';
  await element('#checkSharedBuild').onclick();
  assert.match(element('#sharedBuildResult').textContent,/Wild verified locally/);
  await center.onchange();
  assert.equal(element('#sharedBuildResult').textContent,'');
  const line=element('#panelLine0');
  assert.match(line.innerHTML,/MODE.*FREQ.*POWER.*MCS.*Tracker · MSL/);
  assert.equal(element('#panelLine3').value,'receiver.mcs');
  assert.match(line.innerHTML,/tracker.sources/);
  line.value='tracker.sources';
  await line.onchange();
  assert.equal(element('#panelValue0').textContent,'0');
  assert.equal(element('#panelValue1').textContent,'No link');
  assert.equal(element('#panelValue2').textContent,'Off');
  for(const missing of [null,report,{...live,tracker_pairing:null},{...live,panel_updater:{state:'present'}},
    {...live,tracker_boot:{installed:true,paused:true}}]){
    accept(missing);
    if(missing?.tracker_boot?.installed&&!missing.tracker_boot.paused){
      assert.doesNotMatch(center.innerHTML,/TRACKER MSL .unavailable./);
      assert.match(center.innerHTML,/TRACKER SOURCES/);
    }else{
      assert.match(center.innerHTML,/TRACKER MSL .unavailable./);
      assert.doesNotMatch(center.innerHTML,/TRACKER SOURCES/);
      assert.match(center.innerHTML,/tracker.elevation. disabled/);
    }
    assert.equal(center.value,'tracker.elevation');
    if(!missing?.tracker_boot?.installed||missing.tracker_boot.paused)
      assert.match(line.innerHTML,/tracker.sources. selected disabled/);
    assert.equal(element('#panelValue0').textContent,'Unavailable');
    assert.equal(state.app.panel_fields[0],'tracker.sources');
    assert.equal(state.app.panel_costume,'C02');
  }
  accept({...live,tracker_pairing:{...live.tracker_pairing,sources:7}});
  assert.doesNotMatch(center.innerHTML,/unavailable/);
  assert.equal(element('#panelValue0').textContent,'7');
  const wifi=element('#panelButton-up');
  for(const active of [false,true]){
    accept({...live,lifecycle:{...live.lifecycle,widgets:{...live.lifecycle.widgets,
      netrunner:{receiver_state:active?'present':'absent'}}}});
    assert.equal(wifi.value,'wifi');
    assert.equal(wifi.innerHTML.includes('NETRUNNER WiFi (unavailable)'),!active);
    assert.equal(wifi.innerHTML.includes('NETRUNNER IP'),active);
    assert.equal(center.value,'tracker.elevation');
    assert.equal(state.app.panel_costume,'C02');
    assert.equal(state.app.panel_fields[0],'tracker.sources');
  }
  const stage=element('#stagePanelFields');
  assert.equal(stage.disabled,false);
  context.window.confirm=()=>assert.fail("Ordinary panel saves must not open a dialog");
  await stage.onclick();
  assert.deepEqual(stages,[{receiver,boot_id:session.boot_id,selection_epoch:4,
    fields:['tracker.sources','tracker.link','tracker.forwarding','receiver.mcs'],confirmed:true}]);
  assert.match(element('#panelPreviewStatus').textContent,/display remains unverified/);
  accept(null);
  assert.equal(stage.disabled,true);
  assert.equal(element('#panelPreviewStatus').textContent,'');
  assert.equal(pushes.length,0);
  assert.equal(builds.length,2);
  const probe=element('#probeFactory');
  accept({...report,tracker_boot:{startup:false},panel_updater:{state:'present'}});
  assert.equal(probe.disabled,false);
  await probe.onclick();
  assert.match(element('#probeResult').textContent,/Factory 1.18.4 answered/);
  const send=element('#pushPanel');
  assert.equal(send.disabled,true);
  choice.value='default';
  choice.onchange();
  await build.onclick();
  assert.equal(send.disabled,false);
  releaseFailed=true;
  await probe.onclick();
  assert.match(element('#probeResult').textContent,/Factory firmware answered.*serial port.*blocked/);
  assert.equal(element('#probeResult').dataset.version,undefined);
  assert.equal(send.disabled,true);
  assert.equal(element('#pushShared').disabled,true);
  assert.equal(probe.disabled,false);
  releaseFailed=false;
  await probe.onclick();
  assert.equal(send.disabled,false);
  context.window.confirm=()=>false;
  await send.onclick();
  assert.equal(pushes.length,0);
  context.window.confirm=()=>true;
  await send.onclick();
  assert.equal(send.disabled,true);
  assert.deepEqual(pushes,[{receiver,boot_id:session.boot_id,confirmed:true,mode:'default',
    partner:null,sha256:'b'.repeat(64),factory_version:'1.18.4'}]);
  await element('#panelReceipt').onclick();
  assert.match(element('#panelProgress').textContent,/Default answered/);
  assert.equal(transitions.length,0);
  const maintenance=element('#trackerMaintenance');
  const paused={...report,tracker_boot:{startup:false,installed:true,paused:true},panel_updater:{state:'present'}};
  choice.value='automatic';
  choice.onchange();
  accept(paused);
  assert.equal(maintenance.hidden,false);
  assert.match(maintenance.textContent,/Automatic will build Default/);
  assert.match(element('#frontPanelStartup').textContent,/Tracker paused/);
  await build.onclick();
  assert.deepEqual(builds.at(-1),{mode:'automatic',expected_mode:'default',receiver,session});
  choice.value='tracker';
  choice.onchange();
  assert.match(maintenance.textContent,/Resume it/);
  await probe.onclick();
  await build.onclick();
  assert.equal(builds.at(-1).mode,'tracker');
  assert.equal(send.disabled,false);
  receiptMode='tracker';
  await element('#panelReceipt').onclick();
  assert.match(element('#panelProgress').textContent,/Resume Tracker at boot and now/);
  accept({...report,tracker_boot:{startup:false},panel_updater:{state:'present'}});
  assert.equal(maintenance.hidden,true);
  assert.equal(send.disabled,true);
  assert.equal(element('#probeResult').dataset.version,undefined);
  accept({...report,tracker_boot:{startup:true},panel_updater:{state:'tracker_legacy'}});
  assert.equal(probe.disabled,true);
  assert.doesNotMatch(element('#probeResult').textContent,/1.18.4/);
  const ready={...live,tracker_boot:{startup:false},panel_updater:{state:'present'}};
  accept(ready);
  await probe.onclick();
  const install=element('#pushShared');
  await element('#checkSharedBuild').onclick();
  assert.equal(install.hidden,false);
  assert.equal(install.disabled,true);
  deployable=true;
  await element('#checkSharedBuild').onclick();
  assert.equal(install.textContent,'Review and flash front panel — Wild');
  assert.equal(install.disabled,false);
  const beforeRejection=pushes.length;
  receiptState='filename_rejected';
  await element('#panelReceipt').onclick();
  assert.match(element('#panelProgress').textContent,/rejected the filename/);
  assert.equal(install.disabled,true);
  await install.onclick();
  assert.equal(pushes.length,beforeRejection);
  receiptState='verified';
  await probe.onclick();
  assert.equal(install.disabled,true);
  await element('#checkSharedBuild').onclick();
  assert.equal(install.disabled,false);
  accept({...ready,panel_selection_epoch:6});
  assert.equal(install.disabled,true);
  await probe.onclick();
  await element('#checkSharedBuild').onclick();
  await install.onclick();
  assert.equal(pushes.at(-1).mode,'C02');
  assert.equal(pushes.at(-1).selection_epoch,6);
  receiptMode='C02';
  await element('#panelReceipt').onclick();
  assert.match(element('#panelProgress').textContent,/Wild answered/);

  // A verified Mild transfer continues through the existing confirmed operations.
  state.app.panel_costume=receiptMode='C01';
  const checkSetup=async (expected,button=element('#panelReceipt'))=>{
    const before=optionCalls.length;
    await button.onclick();
    assert.deepEqual(optionCalls.slice(before).map(call=>call.action),expected);
  };
  displayFiles='absent';
  context.window.confirm=()=>false;
  await checkSetup(['inspect']);
  assert.match(optionStatus.textContent,/Install independent display files.*Start panel service/);
  assert.match(element('#panelProgress').textContent,/setup incomplete/);
  context.window.confirm=message=>message.includes('Install independent');
  await checkSetup(['inspect','provision']);
  assert.match(element('#panelProgress').textContent,/setup incomplete/);
  context.window.confirm=()=>true;
  serviceActive=false;
  await checkSetup(['inspect','start-service']);
  assert.match(optionStatus.textContent,/Start unconfirmed/);
  assert.match(element('#panelProgress').textContent,/setup incomplete/);
  serviceActive=true;
  displayFiles='absent';
  await probe.onclick();
  await element('#checkSharedBuild').onclick();
  assert.equal(install.disabled,false);
  await checkSetup(['inspect','provision','start-service'],install);
  assert.equal(pushes.at(-1).mode,'C01');
  assert.match(element('#panelProgress').textContent,/Panel service running/);
  assert.equal(optionCalls.at(-1).revision,installed.revision);
  assert.equal(optionCalls.at(-1).confirmed,true);
  await checkSetup(['inspect']);
  state.app.panel_costume=receiptMode='C02';
  setNav('settings');
  const label=element('#nightwitchRecovery');
  accept({...report,panel_recovery:{mode:'tracker',stock:'1.18.5'}});
  assert.match(label.textContent,/Tracker running.*1.18.5/);
  assert.doesNotMatch(label.textContent,/hold the joystick/);
  state.app.nightwitch_enabled=false;
  accept({...report,panel_recovery:{mode:'tracker',stock:'1.18.5'}});
  assert.match(label.textContent,/hold the joystick left for three seconds/);
  accept({...report,panel_recovery:{mode:'default',stock:null}});
  assert.match(label.textContent,/Default running.*No supported factory/);
  assert.doesNotMatch(label.textContent,/hold the joystick/);
  accept({...report,receiver:{...receiver,serial_number:'another'},panel_recovery:{mode:'tracker',stock:'1.18.4'}});
  assert.match(label.textContent,/unverified/);
  const restore=element('#nightwitchFactory');
  accept({...report,tracker_boot:{startup:true},panel_updater:{state:'tracker_legacy'}});
  assert.equal(restore.disabled,true);
  assert.match(label.textContent,/bridge cannot report factory recovery/);
  accept({...report,tracker_boot:{startup:true},panel_updater:{state:'tracker'}});
  assert.equal(restore.disabled,true);
  accept({...report,tracker_boot:{startup:false},panel_updater:{state:'present'}});
  assert.equal(restore.disabled,false);
  context.window.confirm=()=>false;
  await restore.onclick({currentTarget:restore});
  assert.equal(transitions.length,0);
  context.window.confirm=()=>true;
  await restore.onclick({currentTarget:restore});
  assert.deepEqual(transitions,[{receiver,boot_id:session.boot_id,confirmed:true}]);
  assert.match(element('#nightwitchStatus').textContent,/1.18.5 answered after restart/);
  assert.equal(restore.hidden,true);
  state.app.edition = 'ac';
  render();
  assert.equal(tab.classList.contains('hidden'), true);
  assert.match(content.innerHTML, /Use Default Front Panel/);
  assert.match(content.innerHTML, /id="nightwitchBoot"[^>]+checked/);
  const transferCount=pushes.length;
  for(const edition of ['ac','acplus']){
    state.app.edition=edition;
    state.app.panel_templates=[];
    state.app.panel_costume='C01';
    state.activeConnection={connected:false};
    state.capabilities=null;
    setNav('settings');
    assert.match(content.innerHTML,/normal ESP32-S3 boot/);
    toggle.checked=false;
    await toggle.onchange({currentTarget:toggle});
    assert.deepEqual(writes.at(-1),{enabled:true});
    assert.equal(tab.classList.contains('hidden'),false);
    setNav('frontpanel');
    assert.match(content.innerHTML,/DISPLAY LINES/);
    assert.equal(element('#checkSharedBuild').disabled,true);
    assert.match(element('#sharedBuildResult').textContent,/does not include/);
    assert.equal(element('#stagePanelFields').disabled,true);
    assert.equal(element('#probeFactory').disabled,true);
    assert.equal(element('#panelReceipt').disabled,true);
    assert.equal(element('#buildFromReceiver').disabled,true);
    assert.match(element('#nightwitchRecovery').textContent,edition==='ac'?/AC\+ and Service Mode/:/Connect/);
    selectReceiver('Ascent_VRX_Max_WF');
    render();
    assert.equal(tab.classList.contains('hidden'),false);
    assert.equal(element('#checkSharedBuild').disabled,true);
    setNav('settings');
    state.activeConnection={connected:false};
    toggle.checked=true;
    await toggle.onchange({currentTarget:toggle});
    assert.equal(tab.classList.contains('hidden'),true);
    assert.equal(writes.at(-1).enabled,false);
    assert.equal(pushes.length,transferCount);
    assert.equal(transitions.length,1);
  }
}

const timeout=setTimeout(()=>{throw new Error("Panel test stalled")},5000);
main().finally(()=>clearTimeout(timeout)).catch(error => { console.error(error); process.exitCode = 1; });
