// Render check for BUILD A PRODUCT VARIANT. Executes the real runtime/www/app.js in
// a DOM shim against plan documents of the exact shape the backend returns.
//
// WHAT THIS IS DEFENDING. The panel previously stated a model that was backwards:
// it reported the donor's LACK of Z camera code as a reason the image could not be
// built. A variant is a normal donor PLUS added files, so a normal donor contains no
// camera code by definition -- that is the correct input, not a fault. These checks
// pin the corrected reading in the rendered output, where an operator meets it.
//
// It also pins three things that were contradicting each other on screen:
//   * two independent blockers are shown AS two, each with what would clear it;
//   * the per-donor plan beats the donor-neutral gate sentence, so the panel cannot
//     say "one thing is in the way" directly above "there are TWO separate reasons";
//   * no I ACCEPT THIS RISK control while the feature is blocked, because accepting
//     cannot unlock it and the backend refuses on BLOCKED before it reads the
//     acknowledgement at all.
//
// Run via tests/test_firmware_variant.py, or directly:
//   node tests/firmware_variant_render_check.cjs
// Paths resolve from the repo root, so run it from there.
const fs = require('fs'), vm = require('vm');

let failed = 0, passed = 0;
function ok(cond, what) {
  if (cond) { passed++; console.log('ok   ' + what); }
  else { failed++; console.log('FAIL ' + what); }
}

function classList() {
  const s = new Set();
  return { add: c => s.add(c), remove: c => s.delete(c), contains: c => s.has(c),
           has: c => s.has(c),
           toggle: (c, o) => { o === undefined ? (s.has(c) ? s.delete(c) : s.add(c))
                                               : (o ? s.add(c) : s.delete(c)); } };
}
function mk(e) {
  const el = { innerHTML: '', textContent: '', className: '', dataset: {}, style: {},
               options: [], value: '', checked: false, disabled: false, onclick: null, onchange: null,
               addEventListener(type,listener) { this['on'+type]=listener; }, removeAttribute() {}, querySelector() { return mk(); },
               parentElement: { querySelector() { return mk(); }, classList: classList() } };
  el.classList = classList();
  return Object.assign(el, e || {});
}

function boot(options={}) {
  const nodes = new Map();
  const ctx = {
    document: { querySelector(s) { if (!nodes.has(s)) nodes.set(s, mk()); return nodes.get(s); },
                querySelectorAll() { return []; }, createElement() { return Object.assign(mk(), {setAttribute(name, value) { this[name]=value; }}); },
                body: { classList: classList() }, addEventListener() {},
                documentElement: mk() },
    window: options.window || {}, console,
    localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
    fetch: options.fetch || (async () => ({ ok: true, json: async () => ({}) })),
    AbortController, atob: value=>Buffer.from(value,'base64').toString('binary'),
    URL: { createObjectURL: () => 'blob:', revokeObjectURL() {} }, Blob: class {},
    setInterval: options.setInterval || (() => 0), clearInterval() {}, setTimeout: options.setTimeout || (() => 0), clearTimeout: options.clearTimeout || (() => {}),
    Number, Math, Object, Array, String, JSON, Boolean, Date, isNaN, parseInt,
    parseFloat, Error, RegExp, Promise, Set, Map,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync('runtime/www/i18n.js', 'utf8'), ctx, { filename: 'i18n.js' });
  vm.runInContext(require(require('path').join(process.cwd(),'tests/helpers/ui_source.js'))() +
                  '\n;globalThis.__ui={state,syncLoadedWidgetMenu,renderAppBrand,localServiceActivate,localServicePanel,localServiceState,localServiceRequest,fwVariantPanel,fwVariantBuildGate,netState,reloadDeviceHistory,backgroundImagePanel,prepareBackgroundImage,backgroundImageState,saveBackgroundImage,advancedOn,renderDevice,renderFirmware,renderFleet,renderSettings,renderDiagnostics,renderLive,liveState,startLivePoll,paintLiveTelemetry,paintLiveVideoStatus,setMode,setNav,pageVisible,renderWidgetManager,renderWidgetLayout,render};\n',
                  ctx, { filename: 'app.js' });
  return ctx;
}


module.exports={boot};
if(require.main===module){
const ctx=boot(),ui=ctx.__ui;
const discovery=vm.runInContext('discoveryStatus',ctx);
ok(discovery(null)==='NO DEVICE','Disconnected USB has no retry claim');
ok(discovery({identity_error:'serial write failed (Win32 121)'})==='USB TIMEOUT · RETRYING AUTOMATICALLY',
   'A timed-out identity request differs from initial identification');
ok(discovery({identity_error:'other'}).startsWith('IDENTITY UNAVAILABLE'),'Other failures are not labeled timeouts');
ok(discovery({identity_error:'old',identity_probe_in_progress:true}).startsWith('IDENTIFYING'),
   'A fresh attempt supersedes the previous error');
{
  const failed=boot();
  Object.assign(failed.__ui.state,{fw:{},fwStage:'confirm',fwError:{
    error:'FIRMWARE_RECONNECT_IDENTITY_UNVERIFIED',stage:'verify_clean',
    evidence:{observed_hardware:'fixture-board'}}});
  vm.runInContext('renderFirmware()',failed);
  const html=failed.document.querySelector('#content').innerHTML;
  ok(html.includes('No image was transferred')&&html.includes('fixture-board')&&
     !html.includes('CONFIRM FIRMWARE UPGRADE')&&html.includes('id="fwDone"'),
     'Failed clean-mode verification cannot show the previous flash confirmation');
}
for(const [edition,title] of [['acplus','Ascent Control+'],['ac','Ascent Control'],['unknown','Ascent Control']]){
 ui.state.app={edition,version:'fixture'};
 ui.renderAppBrand();
 ok(ctx.document.title===title && ctx.document.querySelector('.brand-title').textContent===title.toUpperCase(),
    'Desktop brand matches the backend edition '+edition);
}
ui.state.app=null;
for(const fn of ['renderDevice','renderFleet','renderSettings','renderDiagnostics','renderWidgetLayout']){
 try{ui[fn]();ok(ctx.document.querySelector('#content').innerHTML.length>10,fn+' renders');}
 catch(error){ok(false,fn+': '+error.stack);}
}
for(const edition of ['ac','acplus']){
 const fleet=boot(),manager=fleet.__ui;
 manager.state.app={edition};
 const fleetHtml=()=>{manager.renderFleet();return fleet.document.querySelector('#content').innerHTML;};
 ok(!fleetHtml().includes('fleetAircraftRead'),edition+' offline enrollment guidance');
 manager.state.activeConnection={connected:true,serial_identity:{port:'COM7',device_name:'Ascent_GT_pro'}};
 manager.state.capabilities={connection_state:'connected_recognized',role:'air'};
 ok(fleetHtml().includes('id="fleetAircraftRead"'),edition+' connected aircraft ID reader');
 manager.state.activeConnection=null;
 manager.state.enroll={result:{bb_id:['01','23','45','67'].join(':')}};
 ok(fleetHtml().includes('id="fleetAircraftSave"'),edition+' can name aircraft after USB serial disappears');
 manager.state.enroll={saved:true};
 ok(fleetHtml().includes('AIRCRAFT SAVED'),edition+' enrollment confirmation');
 const device=boot(),screen=device.__ui;
 screen.state.app={edition};
 screen.state.status={link:'LINKED'};
 screen.state.fw={};
 for(const advanced of [false,true,false]){
  device.document.querySelector('#advanced').checked=advanced;
  screen.renderFirmware();
  const firmware=device.document.querySelector('#content').innerHTML;
  ok(firmware.includes('MANAGE FIRMWARE')&&firmware.includes('BUILD A PRODUCT VARIANT')===advanced&&
     firmware.includes('Building a product variant below')===advanced,edition+' variant visibility '+advanced);
 }
 for(const role of ['receiver','air']){
  screen.state.capabilities={connection_state:'connected_recognized',role};
  for(const advanced of [false,true,false]){
   device.document.querySelector('#advanced').checked=advanced;
   screen.renderDevice();
   const info=device.document.querySelector('#content').innerHTML;
   ok(info.includes('LINKED')&&info.includes('LINK AND TRANSPORT')===advanced&&
      info.includes('Bound source')===advanced&&
      info.includes('SERVICES')===(advanced&&role==='receiver')&&
      info.includes('Control UDP')===(advanced&&role==='receiver'),
      edition+' '+role+' Device Info keeps link status and scopes diagnostics to Advanced '+advanced);
  }
 }
}
const html=fs.readFileSync('runtime/www/index.html','utf8');
ok(html.includes('id="modeConfiguration"')&&html.includes('id="modeLive"'),'Config and Live remain present');
for(const view of ['device','firmware','rf','hub','rc','fleet'])ok(html.includes('data-view="'+view+'"'),view+' navigation retained');
const advancedMenu=html.match(/<div id="advancedMenu"[^>]*>([\s\S]*?)<\/div>/)?.[1]||'';
ok(advancedMenu.includes('data-view="recovery"')&&!ui.pageVisible('recovery'),
   'VTX Recovery is listed under Advanced and hidden while Advanced is off');
ctx.document.querySelector('#advanced').checked=true;
ui.state.capabilities={connection_state:'no_device'};
ok(ui.pageVisible('recovery'),'VTX Recovery is reachable from Advanced without a connected device');
ui.state.recoveryLoading=true;
ui.setNav('recovery');
ui.state.recovery={windows:true,artifacts_ok:false,artifacts:[],bootrom:{state:'NOT_DETECTED',device_count:0}};
ui.render();
const kitUnavailable=ctx.document.querySelector('#content').innerHTML;
ok(kitUnavailable.includes('LOCAL RECOVERY KIT')&&kitUnavailable.includes('data-recovery-action="launch_tool" disabled'),
   'Recovery shows kit status and blocks tool launch while the kit is missing');
ctx.document.querySelector('#advanced').checked=false;
ui.render();
ok(ui.state.view==='device','Closing Advanced returns from VTX Recovery to Device Info');
ok(html.includes('data-view="widgetmanager"'),'read-only Widget Manager navigation present');
for(const view of ['maps','netrunner','picker'])ok(!html.includes('data-view="'+view+'"'),view+' has no fixed navigation entry');
const widgetsMenuMarkup=html.match(/<div id="widgetsMenu"[^>]*>([\s\S]*?)<\/div>/)?.[1]||'';
ok(widgetsMenuMarkup.includes('data-view="widgetlayout"')&&!advancedMenu.includes('data-view="widgetlayout"'),
   'Widget Layout is under Widgets');
ui.state.activeConnection=null;
ok(!ui.pageVisible('widgetlayout'),'Widget Layout is hidden with no receiver');
const priorCaps=ui.state.capabilities;
for(const [device_name,family,firmware] of [
 ['Ascent_VRX','classic','Ascent_G_Gnd_19_2_14'],['Ascent_VRX','classic','Ascent_G_Gnd_19_2_17'],
 ['Ascent_VRX_max_WF','max'],['Ascent_VRX_max_HF','max'],['Ascent_VRX_pro','pro']]){
 ui.state.activeConnection={connected:true,serial_identity:{device_name,firmware}};
 ui.state.capabilities={product:{raw:device_name},receiver_profile:{family}};
 ok(ui.pageVisible('widgetlayout'),'Show Widget Layout for '+device_name);
 ui.state.capabilities.product.raw='stale';
 ok(!ui.pageVisible('widgetlayout'),'Ignore stale profile for '+device_name);
}
ui.state.capabilities=priorCaps;
ui.state.activeConnection=null;
const menu=ctx.document.querySelector('#widgetsMenu'),items=[];
menu.querySelectorAll=()=>items.slice();
menu.appendChild=item=>{items.push(item);item.remove=()=>items.splice(items.indexOf(item),1);};
ui.syncLoadedWidgetMenu({tracker:{loaded:false},declarative:[]});
ok(items.length===0,'no widget names appear before a view is loaded');
const widgetText='<img src=x onerror=synthetic()>';
ui.syncLoadedWidgetMenu({tracker:{loaded:true,url:'http://127.0.0.1:43210/'},
 declarative:[{id:'fixture',display_name:'Fixture',text:widgetText}]});
ok(items.map(item=>item.textContent).join(',')==='TRACKER,FIXTURE'&&!items[0].href,
 'Tracker uses an in-app navigation button');
const widgetContent=ctx.document.querySelector('#content');
widgetContent.querySelector=()=>null;
widgetContent.replaceChildren=(...children)=>{widgetContent.children=children;};
items[0].onclick();
ok(ui.state.view==='loaded-widget:tracker'&&widgetContent.children[0]?.src==='http://127.0.0.1:43210/',
 'Running Tracker opens inside the app');
items[1].onclick();
ok(ui.state.view==='loaded-widget:fixture'&&widgetContent.children[0].textContent==='FIXTURE'&&widgetContent.children[1].textContent===widgetText,
 'loaded SDK view opens its own page and renders literal text');
ui.syncLoadedWidgetMenu({tracker:{loaded:false},declarative:[]});
ok(items.length===0&&ui.state.view==='device','Unload removes the navigation entry and clears the selected view');
ui.syncLoadedWidgetMenu({tracker:{loaded:false},monitors:[
 {id:'picker',url:'http://127.0.0.1:43212/'},{id:'netrunner',url:'https://example.invalid/'}],
 declarative:[{id:'picker',display_name:'Picker SDK preview',text:'Fixture'}]});
ok(items.length===1&&items[0].textContent==='PICKER'&&typeof items[0].onclick==='function'&&!items[0].href,
 'reviewed loopback desktop views get one navigation button and foreign URLs are refused');
widgetContent.querySelector=()=>null;
items[0].onclick();
const [widgetFrame]=widgetContent.children;
ok(ui.state.view==='loaded-widget:picker'&&widgetFrame.src==='http://127.0.0.1:43212/'&&
   widgetFrame.dataset.widgetFrame===''&&widgetFrame.sandbox?.includes('allow-scripts')&&
   !widgetFrame.sandbox.includes('allow-popups'),'reviewed view opens in a sandboxed pane without pop-ups');
ui.syncLoadedWidgetMenu({tracker:{loaded:false},monitors:[],declarative:[]});

const netrunnerMonitor={id:'netrunner',url:'http://127.0.0.1:43213/'};
ui.syncLoadedWidgetMenu({monitors:[netrunnerMonitor]});
ok(!items.some(item=>item.dataset.view==='loaded-widget:netrunner'),'Running desktop view alone does not expose NetRunner');
const widgetTarget={device_id:'fixture-device',device_name:'Ascent_VRX_max_WF',serial_number:'fixture',hardware:'fixture',firmware:'fixture'};
const bootId='12345678-1234-1234-1234-123456789abc';
const reportFor=(receiver,{network='unknown',picker='unknown',source='receiver'}={})=>{
  const session={receiver_id:receiver.device_id,boot_id:bootId};
  return {ok:true,receiver,receiver_session:session,lifecycle:{schema:'ascent.widget.lifecycle.v1',
    receiver:{...receiver},receiver_session:{...session},widgets:{
      netrunner:{receiver_state:network},picker:{page_source:source,receiver_state:picker}}}};
};
const accept=vm.runInContext('acceptWidgetReceiverReport',ctx);
const connect=vm.runInContext('setActiveConnection',ctx);
const activeNetRunner=()=>vm.runInContext("loadedWidgetPages.get('loaded-widget:netrunner')",ctx);
const selectedPicker=()=>vm.runInContext("loadedWidgetPages.get('loaded-widget:picker')",ctx);
ui.state.app={service_mode_available:true};
ui.state.capabilities={role:'receiver'};
connect({connected:true,serial_identity:widgetTarget});
accept(reportFor({...widgetTarget,serial_number:'other'},{network:'present'}));
ok(!activeNetRunner(),'A report for another receiver does not expose NetRunner');
accept(reportFor(widgetTarget,{network:'present'}));
ok(items.some(item=>item.dataset.view==='loaded-widget:netrunner'&&item.textContent==='NETRUNNER'),'Verified receiver installation exposes NetRunner');
ok(!activeNetRunner()?.url,'An unbound NetRunner page cannot represent a verified receiver');
const oldNetRunnerPackage={id:'netrunner',kind:'monitor',source:'library',name:'old-netrunner.zip'};
const currentNetRunnerPackage={...oldNetRunnerPackage,name:'current-netrunner.zip',preferred:true};
ui.syncLoadedWidgetMenu({packages:[oldNetRunnerPackage]});
ok(!activeNetRunner()?.packageName,'NetRunner does not start a package that cannot bind to the receiver');
ui.syncLoadedWidgetMenu({packages:[oldNetRunnerPackage,currentNetRunnerPackage]});
ok(activeNetRunner()?.packageName===currentNetRunnerPackage.name,'NetRunner selects the receiver-bound desktop package');
ui.syncLoadedWidgetMenu({monitors:[{...netrunnerMonitor,receiver:{...widgetTarget,device_id:'other'}}]});
ok(!activeNetRunner()?.url,'NetRunner does not reuse a page bound to another device ID');
ui.syncLoadedWidgetMenu({monitors:[{...netrunnerMonitor,receiver:widgetTarget}]});
ok(activeNetRunner()?.url===netrunnerMonitor.url,'NetRunner embeds the page bound to the selected receiver');
const pairedReport=version=>{
  const result=reportFor(widgetTarget,{network:'present'});
  Object.assign(result.lifecycle.widgets.netrunner,{receiver_payload_version:version,receiver_component_version:'2.10.2'});
  return result;
};
const pairedOld={...currentNetRunnerPackage,release_required:true,release_version:'2.10.11',release_sha256:'a'.repeat(64)};
const pairedNew={...pairedOld,name:'updated-netrunner.zip',release_version:'2.10.12',release_sha256:'b'.repeat(64)};
const runningOld={...netrunnerMonitor,...pairedOld,receiver:widgetTarget};
const mixedNetRunner={monitors:[runningOld],packages:[pairedNew,pairedOld]};
ui.syncLoadedWidgetMenu(mixedNetRunner);
accept(pairedReport('2.10.11'));
ok(activeNetRunner()?.url===runningOld.url,'Importing a newer package preserves the verified older receiver pairing');
const previewReport=pairedReport('2.10.11');
previewReport.lifecycle.widgets.netrunner.upgrade_view_version='2.10.12';
accept(previewReport);
ok(!activeNetRunner()?.url&&activeNetRunner()?.releaseDigest===pairedNew.release_sha256,
   'Verified same-bundle preview replaces a stale monitor before receiver upgrade');
ui.syncLoadedWidgetMenu({monitors:[runningOld],packages:[pairedOld]});
ok(activeNetRunner()?.url===runningOld.url,'Missing preview ZIP retains matched receiver page');
ui.syncLoadedWidgetMenu(mixedNetRunner);
accept(pairedReport('2.10.12'));
ok(!activeNetRunner()?.url&&activeNetRunner()?.packageName===pairedNew.name&&
   activeNetRunner()?.releaseDigest===pairedNew.release_sha256,'Upgrade reopens with the exact newly verified provider');
ui.syncLoadedWidgetMenu({monitors:[{...runningOld,...pairedNew,release_sha256:pairedOld.release_sha256}],packages:[pairedNew]});
ok(!activeNetRunner()?.url,'Stale NetRunner URL with the wrong package digest cannot resume');
ui.syncLoadedWidgetMenu({monitors:[runningOld],packages:[pairedOld,{...pairedNew,release_sha256:undefined}]});
ok(!activeNetRunner()?.url&&!activeNetRunner()?.packageName,'Missing matching NetRunner release cannot fall back to a loose provider');
accept({...reportFor(widgetTarget),installed_version:'2.10.2',classic_handoff_verified:true});
ok(!activeNetRunner(),'Raw installation and handoff fields cannot override an unknown lifecycle state');
accept(reportFor(widgetTarget,{network:'present'}));
connect(null);
ok(!activeNetRunner(),'Disconnect clears the NetRunner entry');
const classicTarget={...widgetTarget,device_name:'Ascent VRX',serial_number:'classic-fixture',device_id:'classic-id'};
connect({connected:true,serial_identity:classicTarget});
ui.syncLoadedWidgetMenu({monitors:[{...netrunnerMonitor,name:currentNetRunnerPackage.name,receiver:classicTarget}],packages:[currentNetRunnerPackage]});
accept(reportFor(classicTarget,{network:'present'}));
ok(activeNetRunner()?.url===netrunnerMonitor.url,'A bound Classic handoff can use the host-recognized model spelling');
connect({connected:true,serial_identity:widgetTarget});
ok(!activeNetRunner(),'Switching away clears Classic NetRunner before the new receiver replies');

const pickerPackage={id:'picker',kind:'monitor',source:'library',name:'current-picker.zip',preferred:true};
const pickerMonitor={id:'picker',name:pickerPackage.name,url:'http://127.0.0.1:43214/',receiver:widgetTarget};
const preview={id:'picker',display_name:'Picker SDK preview',text:'Fixture'};
ui.syncLoadedWidgetMenu({packages:[pickerPackage],monitors:[pickerMonitor],declarative:[preview]});
ok(!selectedPicker(),'Pending receiver observation hides both the receiver page and its host fallback');
accept(reportFor(widgetTarget,{picker:'running'}));
ok(selectedPicker()?.url===pickerMonitor.url,'Loaded MAX opens only its bound Picker page');
ui.syncLoadedWidgetMenu({packages:[pickerPackage]});
ok(selectedPicker()?.packageName===pickerPackage.name,'Loaded MAX can open the current Picker package from the sidebar');
const pickerPair=reportFor(widgetTarget,{picker:'running'});
Object.assign(pickerPair.lifecycle.widgets.picker,{receiver_payload_version:'1.2.9',receiver_component_version:'1.2.1'});
const pickerOld={...pickerPackage,release_version:'1.2.9'};
const pickerNew={...pickerPackage,name:'next-picker.zip',release_version:'1.2.10'};
accept(pickerPair);
ui.syncLoadedWidgetMenu({packages:[pickerNew,pickerOld]});
ok(selectedPicker()?.packageName===pickerOld.name,'Importing a newer Picker leaves the paired provider selected');
ui.syncLoadedWidgetMenu({packages:[pickerNew],monitors:[pickerMonitor]});
ok(!selectedPicker()?.url&&!selectedPicker()?.packageName,'A missing pair never enables a mismatched Picker');
pickerPair.lifecycle.widgets.picker.receiver_payload_version='1.2.10';
accept(pickerPair);
ui.syncLoadedWidgetMenu({packages:[pickerOld,pickerNew],monitors:[pickerMonitor]});
ok(selectedPicker()?.packageName===pickerNew.name&&!selectedPicker()?.url,'An upgrade retires the old Picker view');
ui.syncLoadedWidgetMenu({packages:[pickerPackage]});

accept({...reportFor(widgetTarget,{picker:'runtime_unavailable'}),picker_inventory:{state:'Loaded'}});
ok(!selectedPicker(),'Unavailable lifecycle state clears the MAX Picker shortcut despite a raw loaded flag');
for(const corrupt of [
  report=>{report.lifecycle.schema='invalid';},
  report=>{report.lifecycle.receiver.device_id='other';},
  report=>{report.lifecycle.receiver.serial_number='other';},
  report=>{report.receiver_session.receiver_id='other';},
  report=>{report.lifecycle.receiver_session.boot_id='87654321-1234-1234-1234-123456789abc';},
  report=>{report.receiver_session.boot_id=report.lifecycle.receiver_session.boot_id='invalid';},
]){
  const bad=reportFor(widgetTarget,{picker:'running',network:'present'});
  corrupt(bad);
  accept(bad);
  ok(!activeNetRunner()&&!selectedPicker(),'Invalid receiver or boot correlation clears both shortcuts');
}
connect({connected:true,serial_identity:classicTarget});
ui.syncLoadedWidgetMenu({packages:[pickerPackage],monitors:[{...pickerMonitor,receiver:classicTarget}]});
accept(reportFor(classicTarget,{picker:'running'}));
ok(selectedPicker()?.url===pickerMonitor.url,'A bound Classic runtime opens the reviewed Picker page');
const proTarget={...widgetTarget,device_name:'Ascent_VRX_Pro',device_id:'pro-fixture',serial_number:'pro-fixture'};
connect({connected:true,serial_identity:proTarget});
ui.syncLoadedWidgetMenu({monitors:[{...pickerMonitor,receiver:proTarget}],declarative:[preview]});
ok(!selectedPicker(),'A newly selected Pro waits for page-source evidence');
accept(reportFor(proTarget,{source:'local_preview',picker:'running'}));
ok(selectedPicker()?.text===preview.text&&!selectedPicker()?.url,'Pro can open a desktop preview without representing a receiver monitor');
connect({connected:true,serial_identity:classicTarget});
connect({connected:true,serial_identity:proTarget});
ok(!selectedPicker(),'Switching away and back invalidates the earlier Pro observation');
ui.state.app={service_mode_available:false};
ui.syncLoadedWidgetMenu({packages:[pickerPackage]});
ok(selectedPicker()?.packageName===pickerPackage.name&&!selectedPicker()?.scope,'AC can launch imported Picker locally from the sidebar');
ui.syncLoadedWidgetMenu({declarative:[preview]});
ok(selectedPicker()?.text===preview.text,'AC keeps its host-only preview with a receiver attached');
ui.syncLoadedWidgetMenu({});

const code=['runtime/www/app.js','runtime/www/domains/widget_catalog.js'].map(path=>fs.readFileSync(path,'utf8')).join('\n');
const reviewedLocalPaths=new Set(['/api/widgets/manager/repair','/api/widgets/map-library','/api/widgets/tracker/home','/api/service-mode/local/status','/api/service-mode/local/prepare','/api/service-mode/local/credential','/api/service-mode/local/restore-portable','/api/service-mode/local/receiver/inspect','/api/service-mode/local/receiver/verify','/api/service-mode/local/activate','/api/service-mode/local/enabled','/api/widgets/local/catalog','/api/widgets/local/rescan','/api/widgets/local/open-folder','/api/widgets/manager','/api/widgets/manager/status','/api/widgets/manager/action','/api/widgets/packages/review-update','/api/widgets/packages/approve-update','/api/widgets/packages/discover','/api/widgets/packages/import','/api/widgets/packages/load','/api/widgets/packages/profile','/api/widgets/packages/simulation','/api/widgets/packages/','/api/widgets/layout','/api/widgets/profiles','/api/widgets/capabilities','/api/widgets/layout/map-status','/api/widgets/layout/discovery','/api/vrx-runtime']);
const restrictedRequests=code.match(/\/api\/(?:service-mode|widgets|picker|netrunner|cot|relay\/press)[A-Za-z0-9_/-]*/g)||[];
ok(restrictedRequests.every(path=>reviewedLocalPaths.has(path)),'Only reviewed desktop host preparation and Widget Manager requests');
const hdpro={target:'hdpro',plan:{target:'hdpro',buildable:true,stage1:{mode:'bundled_support',complete:true}},job:null};
ok(ui.fwVariantBuildGate(hdpro,{state:'AVAILABLE',acknowledged:true}).ok,'HD Pro tester build is enabled after donor check and risk acknowledgement');
ok(!ui.fwVariantBuildGate(hdpro,{state:'AVAILABLE',acknowledged:false}).ok,'HD Pro keeps session risk acknowledgement');
hdpro.plan.buildable=false;
ok(!ui.fwVariantBuildGate(hdpro,{state:'AVAILABLE',acknowledged:true}).ok,'HD Pro retains donor refusal');
const screen=boot({fetch:()=>new Promise(()=>{})}),screenUi=screen.__ui;
const screenHtml=()=>screen.document.querySelector('#content').innerHTML;
screenUi.state.live={doc:{eligibility:{eligible:false}}};
screen.document.querySelector('#advanced').checked=true;
screenUi.renderLive();
ok(screenHtml().includes('LIVE CONTROL PLANE'),'Advanced Live renders without a reported endpoint');
screenUi.state.live={doc:{error:'Read failed'}};
screenUi.renderLive();
ok(screenHtml().includes('Could not read live state.')&&!screenHtml().includes('Reading live state…'),'Live read failure is visible');
vm.runInContext('renderRepeater()',screen);
ok(screenHtml().includes('Reading repeater state…'),'Repeater first read shows progress');
screenUi.state.repeaterLoading=false;
screenUi.state.repeaterError='Read failed';
vm.runInContext('renderRepeater()',screen);
ok(screenHtml().includes('Repeater state is unavailable.'),'Repeater read failure is visible');
screenUi.state.rfBands={available:true,data:{bandA:[4950000,4990000]}};
screen.document.querySelector('#advanced').checked=false;
vm.runInContext('renderRf()',screen);
ok(screenHtml().includes('band-grid')&&!screenHtml().includes('GROUND CONFIGURATION UDP'),'Normal RF preserves band columns and hides raw traffic');
screen.document.querySelector('#advanced').checked=true;
vm.runInContext('renderRf()',screen);
ok(screenHtml().includes('band-grid')&&screenHtml().includes('GROUND CONFIGURATION UDP'),'Advanced RF includes raw traffic alongside the band columns');
const modernMapster={id:'mapster',kind:'monitor',source:'application_widgets',name:'fixture-receiver.zip',receiver_page:true};
const legacyMapster={...modernMapster,name:'fixture-pc.zip',source:'library',preferred:true,receiver_page:false};
const liveView={...modernMapster,receiver:widgetTarget,receiver_boot_id:bootId,selection_epoch:3,url:'http://127.0.0.1:43219/'};
const panel=()=>vm.runInContext("loadedWidgetPages.get('loaded-widget:mapster')",ctx);
const menuFor=monitors=>ui.syncLoadedWidgetMenu({packages:[legacyMapster,modernMapster],monitors});
const liveReport=reportFor(widgetTarget);
liveReport.selection_epoch=3;
liveReport.lifecycle.widgets.mapster={receiver_state:'running',receiver_payload_version:'1.2.3'};
connect({connected:true,serial_identity:widgetTarget});
ui.state.app={service_mode_available:true};
ui.state.capabilities={role:'receiver'};
accept(liveReport);
const mapsterReleases=['1.2.4','1.2.3'].map(release_version=>({...modernMapster,release_version,
  source:'library',name:'fixture-'+release_version+'.zip'}));
ui.syncLoadedWidgetMenu({packages:mapsterReleases,monitors:[]});
ok(panel()?.packageName===mapsterReleases[1].name,'Import keeps the active Mapster release until upgrade');
liveReport.lifecycle.widgets.mapster.receiver_payload_version='1.2.4';
accept(liveReport);
ui.syncLoadedWidgetMenu({packages:mapsterReleases,monitors:[]});
ok(panel()?.packageName===mapsterReleases[0].name,'Verified upgrade switches to the paired Mapster desktop');
liveReport.lifecycle.widgets.mapster.receiver_payload_version='1.2.3';
accept(liveReport);
menuFor([{...legacyMapster,url:'http://127.0.0.1:43218/'}]);
ok(panel()?.packageName===modernMapster.name&&panel()?.boot===bootId,'Receiver-capable Mapster wins over a running legacy library view');
menuFor([{...liveView,receiver:undefined}]);
ok(!panel()?.url,'An offline Mapster view is reopened when the receiver becomes available');
menuFor([liveView]);
ok(panel()?.url===liveView.url,'Receiver Mapster reuses its current verified session');
for(const invalid of [{selection_epoch:1},{receiver_boot_id:'another-boot'},{receiver:classicTarget}]){
 menuFor([{...liveView,...invalid}]);
 ok(!panel()?.url,'Stale Mapster view rejected for '+Object.keys(invalid)[0]);
}
connect(null);
menuFor([liveView]);
ok(panel()?.packageName===modernMapster.name&&!panel()?.url&&!panel()?.scope&&panel()?.offline===true,'Disconnect keeps offline Mapster available without its old receiver view');
ui.syncLoadedWidgetMenu({packages:[legacyMapster,{...modernMapster,source:'downloads'}]});
ok(panel()?.packageName===legacyMapster.name,'A downloaded package cannot replace the imported sidebar entry');
const mapsterName='fixture-mapster.zip';
const mapsterPackage={id:'mapster',kind:'monitor',name:mapsterName,source:'application_widgets',preferred:true};
const mapsterRequests=[];
const mapster=boot({fetch:async(path,args)=>{
 if(!path.startsWith('/api/widgets/packages/'))return new Promise(()=>{});
 mapsterRequests.push([path,args]);
 const reply=path.endsWith('/discover')?{ok:true,packages:[mapsterPackage],
   monitors:[{id:'mapster',name:mapsterName,url:'http://127.0.0.1:43210/'}]}:{ok:true};
 return {ok:true,json:async()=>reply};
}});
const mapsterMenu=mapster.document.querySelector('#widgetsMenu');
const mapsterItems=[];
mapsterMenu.querySelectorAll=()=>[];
mapsterMenu.appendChild=item=>mapsterItems.push(item);
const mapsterContent=mapster.document.querySelector('#content');
mapsterContent.querySelector=()=>null;
mapsterContent.replaceChildren=(...children)=>{mapsterContent.children=children;};
mapster.__ui.syncLoadedWidgetMenu({packages:[
 {...mapsterPackage,name:'fixture-older.zip',source:'library',preferred:false},mapsterPackage]});
ok(mapsterItems.length===1&&mapsterItems[0].textContent==='MAPSTER'&&mapsterRequests.length===0,'Application-folder Mapster is offered without launching it');
mapsterItems[0].onclick();
const receiverUi=boot({fetch:async()=>new Promise(()=>{})});
const rui=receiverUi.__ui, rnode=selector=>receiverUi.document.querySelector(selector);
rui.state.app={edition:'acplus',service_mode_available:true,panel_setup_available:true,nightwitch_enabled:true};
rui.state.activeConnection={connected:true,serial_identity:widgetTarget};
rui.state.capabilities={role:'receiver',live_device:true,connection_state:'connected_recognized',
 raw_device_name:widgetTarget.device_name,normalized:'ascent_vrx_max_wf'};
const ritems=[];
rnode('#widgetsMenu').querySelectorAll=()=>ritems.slice();
rnode('#widgetsMenu').appendChild=item=>{ritems.push(item);item.remove=()=>ritems.splice(ritems.indexOf(item),1);};
receiverUi.reportFor=reportFor;
receiverUi.target=widgetTarget;
vm.runInContext('acceptWidgetReceiverReport({...reportFor(target),tracker_boot:{installed:true,startup:false}})',receiverUi);
ritems.find(item=>item.dataset.view==='loaded-widget:tracker').onclick();
let trackerOverview=rnode('#content').innerHTML;
ok(trackerOverview.includes('>TRACKER<')&&trackerOverview.includes('Installed')&&trackerOverview.includes('Disabled')&&trackerOverview.includes('automatically forwards fresh tracks')&&!trackerOverview.includes('STOPPED - AAT LINKED')&&
  trackerOverview.includes('trackerRefresh')&&!trackerOverview.includes('id="trackerTools"'),
  'AC+ opens installed receiver Tracker without a desktop package and distinguishes startup from installation');
ok(trackerOverview.includes('AAT LINKED')&&trackerOverview.includes('Check existing pair')&&
  trackerOverview.indexOf('Check existing pair')<trackerOverview.indexOf('Only if the MAX needs a new partner')&&
  trackerOverview.includes('Building alone does not update the panel'),
  'Tracker checks the existing link before suggesting a firmware build');
ok(trackerOverview.includes('MAX panel pairing readback')&&trackerOverview.includes('Unavailable'),
  'Older Tracker firmware has unavailable pairing readback');
vm.runInContext("acceptWidgetReceiverReport({...reportFor(target),tracker_boot:{installed:true,startup:false},tracker_pairing:{local:[2, 3, 4, 5, 6, 7].map(n=>n.toString(16).padStart(2,'0')).join(':').toUpperCase(),effective:null,saved:null,saved_state:'absent',linked:false}})",receiverUi);
trackerOverview=rnode('#content').innerHTML;
ok(trackerOverview.includes([2, 3, 4, 5, 6, 7].map(n=>n.toString(16).padStart(2,'0')).join(':').toUpperCase())&&trackerOverview.includes('None configured')&&
  trackerOverview.includes('None saved')&&trackerOverview.includes('No recent acknowledgment'),
  'An unpaired MAX shows its reported station identity without an active wireless link');
const pairResult=(max,aat)=>vm.runInContext('describeTrackerPair('+JSON.stringify(max)+','+JSON.stringify(aat)+')',receiverUi);
const maxRead={local:[2, 0, 0, 0, 0, 1].map(n=>n.toString(16).padStart(2,'0')).join(':').toUpperCase(),effective:[2, 0, 0, 0, 0, 2].map(n=>n.toString(16).padStart(2,'0')).join(':').toUpperCase()};
const aatRead={local:maxRead.effective,saved:maxRead.local};
ok(pairResult(maxRead,aatRead)==='Reciprocal addresses match'&&pairResult(maxRead,{...aatRead,saved:'none'})==='Incomplete pairing'&&
  pairResult(maxRead,{...aatRead,saved:null})==='Elecrow saved partner unavailable'&&
  pairResult(maxRead,{...aatRead,local:maxRead.local})==='Partner addresses differ','Tracker checks both directions before reporting a reciprocal pair');
vm.runInContext("acceptWidgetReceiverReport({...reportFor(target),tracker_boot:{installed:true,startup:true},tracker_pairing:{status_only:true,local:[2, 0, 0, 0, 0, 1].map(n=>n.toString(16).padStart(2,'0')).join(':').toUpperCase(),ready:true,forwarding:true,sources:0,linked:false}})",receiverUi);
trackerOverview=rnode('#content').innerHTML;
ok(trackerOverview.includes('Panel radio')&&trackerOverview.includes('does not report partner addresses')&&
  !trackerOverview.includes('None configured')&&pairResult({...maxRead,status_only:true},aatRead).includes('unverified'),
  'Status-only Tracker cannot prove saved or reciprocal pairing');
vm.runInContext("acceptWidgetReceiverReport({...reportFor(target),tracker_boot:{installed:true,startup:true},panel_updater:{state:'tracker_legacy'}})",receiverUi);
ok(rnode('#content').innerHTML.includes('Pause Tracker for panel maintenance'),'Tracker offers pause for a running legacy bridge');
vm.runInContext("acceptWidgetReceiverReport({...reportFor(target),tracker_boot:{installed:true,startup:false,paused:true},panel_updater:{state:'present'}})",receiverUi);
ok(rnode('#content').innerHTML.includes('Resume Tracker at boot and now'),'Tracker offers resume after a verified pause');
rnode('#trackerFrontPanel').onclick();
ok(rui.state.view==='frontpanel','Tracker opens the qualifying front-panel editor');
rui.state.app.nightwitch_enabled=false;
rui.setNav('loaded-widget:tracker');
ok(!rnode('#content').innerHTML.includes('id="trackerFrontPanel"'),'Tracker respects factory front-panel preference');
receiverUi.target={...widgetTarget,serial_number:'another'};
vm.runInContext('acceptWidgetReceiverReport({...reportFor(target),tracker_boot:{installed:true,startup:true}})',receiverUi);
ok(!ritems.some(item=>item.dataset.view==='loaded-widget:tracker'),'AC+ ignores Tracker readback for a different receiver');

rui.syncLoadedWidgetMenu({tracker:{loaded:true,url:'http://127.0.0.1:43218/'}});
rnode('#content').querySelector=()=>null;
const pane=rnode('#trackerToolsPane');
pane.querySelector=()=>null;
pane.replaceChildren=(...children)=>{pane.children=children;};
rui.setNav('loaded-widget:tracker');
ok(rnode('#content').innerHTML.includes('Panel maintenance and pairing'),'AC+ keeps panel tools accessible from Tracker');
ok(pane.children[0]?.src==='http://127.0.0.1:43218/'&&pane.children[0]?.sandbox.includes('allow-scripts'),
  'Tracker opens directly inside the existing sandbox');
rnode('#trackerOverview').onclick();
ok(rnode('#content').innerHTML.includes('id="trackerManager"'),'Panel maintenance opens the receiver overview');
rnode('#trackerTools').onclick();
ok(rnode('#content').innerHTML.includes('id="trackerToolsPane"'),'Back to Tracker returns to the embedded widget');

const trackerName='ascent-tracker-home-view-d6d41a0.zip';
const trackerPackage={id:'tracker',name:trackerName,source:'library',kind:'host',version:'0.1.5-bench.d6d41a0'};
const trackerPackages=[{...trackerPackage,name:'ascent-tracker-widget-bench-f2310b8.zip',version:'f2310b8'},
  {...trackerPackage,name:'ascent-tracker-widget-max-9e10d47.zip',version:'9e10d47'},
  {...trackerPackage,name:'ascent-tracker-standalone-0.1.4.zip',version:'0.1.4'},trackerPackage];
const trackerRequests=[];
const trackerHost=boot({fetch:async(path,options)=>{
 if(!path.startsWith("/api/widgets/packages/"))return new Promise(()=>{});
 trackerRequests.push([path,options]);
 const reply=path.endsWith('/discover')?{ok:true,packages:[trackerPackage],
   tracker:{loaded:true,name:trackerName,url:'http://127.0.0.1:43214/'}}:{ok:true};
 return {ok:true,json:async()=>reply};
}});
const trackerMenu=trackerHost.document.querySelector('#widgetsMenu');
const trackerItems=[];
trackerMenu.querySelectorAll=()=>[];
trackerMenu.appendChild=item=>trackerItems.push(item);
const trackerContent=trackerHost.document.querySelector('#content');
trackerContent.querySelector=()=>null;
trackerContent.replaceChildren=(...children)=>{trackerContent.children=children;};
trackerHost.__ui.syncLoadedWidgetMenu({packages:trackerPackages,tracker:{
 loaded:true,name:trackerPackages[0].name,url:'http://127.0.0.1:43216/'}});
ok(trackerItems.length===1&&trackerRequests.length===0,'Imported Tracker is available in the sidebar');
trackerItems[0].onclick();
async function checkDesktopPreviewPolicy(){
  const replies=[];
  const host=boot({fetch:path=>new Promise(resolve=>{
    if(path==='/api/device-capabilities')replies.push(doc=>resolve({ok:true,json:async()=>doc}));
  })});
  const menu=host.document.querySelector('#widgetsMenu');
  menu.querySelectorAll=()=>[];menu.appendChild=()=>{};
  const state=host.__ui.state;
  state.app={service_mode_available:true};
  state.capabilities={role:'receiver'};
  const select=vm.runInContext('setActiveConnection',host);
  const read=vm.runInContext('readDeviceCapabilities',host);
  const entry=()=>vm.runInContext("loadedWidgetPages.get('loaded-widget:picker')",host);
  const hint={role:'receiver',product:{raw:proTarget.device_name},picker_page_source:'local_preview'};
  select({connected:true,serial_identity:proTarget});
  host.__ui.syncLoadedWidgetMenu({declarative:[preview]});
  const older=read();
  vm.runInContext('widgetCatalogPage={close(){globalThis.catalogClosed=true;}}',host);
  select({connected:true,serial_identity:classicTarget});
  ok(host.catalogClosed,'Switching devices closes the previous manager before a late inventory reply');
  select({connected:true,serial_identity:proTarget});
  replies.shift()(hint);await older;
  ok(!entry(),'A late desktop preview hint is discarded after switching away and back');
  const first=read(),latest=read();
  const replyFirst=replies.shift(),replyLatest=replies.shift();
  replyLatest({...hint,picker_page_source:'receiver'});await latest;
  replyFirst(hint);await first;
  ok(!entry(),'An older hint cannot replace a newer receiver-owned policy');
  const current=read();
  replies.shift()(hint);await current;
  ok(entry()?.text===preview.text,'A current desktop hint admits the Pro preview without Service Mode inventory');
  const withdraw=read();
  replies.shift()({role:'receiver',product:{raw:proTarget.device_name}});await withdraw;
  ok(!entry(),'A fresh report that omits its page source withdraws the pending preview');
  for(const role of ['air','camera_hub']){
    const target={...proTarget,device_name:'fixture-'+role};
    select({connected:true,serial_identity:target});
    const ready=read();
    replies.shift()({role,connection_state:'connected_recognized',product:{raw:target.device_name}});
    await ready;
    ok(entry()?.text===preview.text,'A recognized '+role+' keeps the local Picker preview');
    const unresolved=read();
    replies.shift()({role:'unknown',connection_state:'connected_unrecognized',product:{raw:target.device_name}});
    await unresolved;
    ok(!entry(),'An unresolved role cannot carry the previous preview');
  }

}
setImmediate(async()=>{
 await checkDesktopPreviewPolicy();
 const [open]=mapsterRequests;
 ok(open?.[0]==='/api/widgets/packages/load'&&JSON.parse(open[1].body).name===mapsterName&&JSON.parse(open[1].body).source==='application_widgets'&&
    mapsterContent.children[0]?.src==='http://127.0.0.1:43210/','Selecting Mapster starts the reviewed package and embeds its pane');
 const [trackerOpen]=trackerRequests;
 ok(trackerOpen?.[0]==='/api/widgets/packages/load'&&
    JSON.stringify(JSON.parse(trackerOpen[1].body))===JSON.stringify({name:trackerName})&&
    trackerContent.children[0]?.src==='http://127.0.0.1:43214/',
    'Selecting Tracker starts it once and embeds the pane');
 process.exitCode=failed?1:0;
});

}
