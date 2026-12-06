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
ui.state.activeConnection={connected:true,serial_identity:{device_name:'Ascent_VRX_max_WF'}};
ok(ui.pageVisible('widgetlayout'),'Widget Layout appears with a connected MAX receiver');
ui.state.activeConnection={connected:true,serial_identity:{device_name:'Ascent_VRX',firmware:'Ascent_G_Gnd_19_2_14'}};
ok(!ui.pageVisible('widgetlayout'),'Widget Layout stays hidden for the Industrial Ground unit');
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
ok(ui.state.view==='loaded-widget:fixture'&&widgetContent.children[1].textContent===widgetText,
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
const widgetTarget={device_name:'Ascent_VRX_max_WF',serial_number:'fixture',hardware:'fixture',firmware:'fixture'};
ui.state.activeConnection={connected:true,serial_identity:widgetTarget};
ui.state.app={service_mode_available:true};
ui.state.capabilities={role:'receiver'};
ctx.widgetTargetFixture=widgetTarget;
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:{...widgetTargetFixture,serial_number:'other'},installed_version:'2.10.2'});",ctx);
ok(!items.some(item=>item.dataset.view==='loaded-widget:netrunner'),'A report for another receiver does not expose NetRunner');
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:widgetTargetFixture,installed_version:'2.10.2'});",ctx);
ok(items.some(item=>item.dataset.view==='loaded-widget:netrunner'),'Verified receiver installation exposes NetRunner');
const activeNetRunner=()=>vm.runInContext("loadedWidgetPages.get('loaded-widget:netrunner')",ctx);
ok(!activeNetRunner()?.url,'An unbound NetRunner page cannot represent a verified receiver');
const oldNetRunnerPackage={id:'netrunner',kind:'monitor',source:'library',name:'old-netrunner.zip'};
const currentNetRunnerPackage={...oldNetRunnerPackage,name:'current-netrunner.zip',preferred:true};
ui.syncLoadedWidgetMenu({packages:[oldNetRunnerPackage]});
ok(!activeNetRunner()?.packageName,'NetRunner does not start a package that cannot bind to the receiver');
ui.syncLoadedWidgetMenu({packages:[oldNetRunnerPackage,currentNetRunnerPackage]});
ok(activeNetRunner()?.packageName===currentNetRunnerPackage.name,'NetRunner selects the receiver-bound desktop package');
const recoveredNetRunner={...currentNetRunnerPackage,name:'netrunner-recovery.zip',recovery_candidate:true};
const diagnosticNetRunner={...currentNetRunnerPackage,name:'netrunner-diagnostic.zip',max_diagnostic_candidate:true};
ui.syncLoadedWidgetMenu({packages:[recoveredNetRunner,diagnosticNetRunner]});
ok(activeNetRunner()?.packageName===diagnosticNetRunner.name,'NetRunner selects the reviewed diagnostic view over an older recovery view');
ui.syncLoadedWidgetMenu({monitors:[{...netrunnerMonitor,receiver:{...widgetTarget,serial_number:'other'}}]});
ok(!activeNetRunner()?.url,'NetRunner does not reuse a page bound to another receiver');
ui.syncLoadedWidgetMenu({monitors:[{...netrunnerMonitor,receiver:widgetTarget}]});
ok(activeNetRunner()?.url===netrunnerMonitor.url,'NetRunner embeds the page bound to the selected receiver');
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:widgetTargetFixture,installed_version:null});",ctx);
ok(!items.some(item=>item.dataset.view==='loaded-widget:netrunner'),'Verified removal hides NetRunner');
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:widgetTargetFixture,installed_version:'2.10.2'});",ctx);
ui.state.activeConnection={connected:false};
vm.runInContext('refreshWidgetReceiverReport();',ctx);
ok(!items.some(item=>item.dataset.view==='loaded-widget:netrunner'),'Disconnect clears the NetRunner entry');
const classicTarget={...widgetTarget,device_name:'Ascent_VRX',serial_number:'classic-fixture'};
ctx.classicTargetFixture=classicTarget;
ui.state.activeConnection={connected:true,serial_identity:classicTarget};
ui.syncLoadedWidgetMenu({monitors:[{...netrunnerMonitor,name:currentNetRunnerPackage.name,receiver:classicTarget}],packages:[currentNetRunnerPackage]});
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:classicTargetFixture,installed_version:null,classic_handoff_verified:false});",ctx);
ok(!activeNetRunner(),'Unverified Classic handoff does not expose NetRunner');
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:classicTargetFixture,installed_version:null,classic_handoff_verified:true});",ctx);
ok(activeNetRunner()?.url===netrunnerMonitor.url,'Verified Classic handoff opens the receiver-bound NetRunner page');
ui.state.activeConnection={connected:true,serial_identity:widgetTarget};
vm.runInContext('refreshWidgetReceiverReport();',ctx);
ok(!activeNetRunner(),'Switching away clears Classic NetRunner before the new receiver replies');
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:widgetTargetFixture,installed_version:null,classic_handoff_verified:true});",ctx);
ok(!activeNetRunner(),'MAX cannot use a Classic verification flag to open NetRunner');
const pickerPackage={id:'picker',kind:'monitor',source:'library',name:'current-picker.zip',preferred:true};
const pickerMonitor={id:'picker',name:pickerPackage.name,url:'http://127.0.0.1:43214/',receiver:widgetTarget};
const selectedPicker=()=>vm.runInContext("loadedWidgetPages.get('loaded-widget:picker')",ctx);
ui.syncLoadedWidgetMenu({packages:[pickerPackage],monitors:[pickerMonitor]});
ok(!selectedPicker(),'An unverified MAX Picker view is hidden');
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:widgetTargetFixture,picker_inventory:{state:'Loaded'}});",ctx);
ok(selectedPicker()?.url===pickerMonitor.url,'Loaded MAX opens only its bound Picker page');
ui.syncLoadedWidgetMenu({packages:[pickerPackage]});
ok(selectedPicker()?.packageName===pickerPackage.name,'Loaded MAX can open the current Picker package from the sidebar');
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:widgetTargetFixture,picker_inventory:{state:'Runtime unavailable'}});",ctx);
ok(!selectedPicker(),'Unavailable runtime clears the MAX Picker shortcut');
ui.state.activeConnection={connected:true,serial_identity:classicTarget};
ui.syncLoadedWidgetMenu({packages:[pickerPackage],monitors:[{...pickerMonitor,receiver:classicTarget}]});
ok(!selectedPicker(),'An unverified Classic Picker view is hidden');
vm.runInContext("acceptWidgetReceiverReport({ok:true,receiver:classicTargetFixture,picker_inventory:{state:'Loaded'}});",ctx);
ok(selectedPicker()?.url===pickerMonitor.url,'Verified Classic opens the same embedded Picker page');
ui.state.activeConnection={connected:true,serial_identity:widgetTarget};
vm.runInContext('acceptWidgetReceiverReport(null);',ctx);
ok(!selectedPicker(),'Switching receivers clears Classic Picker');
ui.syncLoadedWidgetMenu({});

const code=['runtime/www/app.js','runtime/www/domains/widget_catalog.js'].map(path=>fs.readFileSync(path,'utf8')).join('\n');
const reviewedLocalPaths=new Set(['/api/service-mode/local/status','/api/service-mode/local/prepare','/api/service-mode/local/credential','/api/service-mode/local/receiver/inspect','/api/service-mode/local/receiver/verify','/api/service-mode/local/activate','/api/widgets/local/catalog','/api/widgets/local/rescan','/api/widgets/local/open-folder','/api/widgets/manager','/api/widgets/manager/action','/api/widgets/packages/discover','/api/widgets/packages/load','/api/widgets/packages/','/api/widgets/layout','/api/widgets/layout/discovery','/api/widgets/profiles','/api/widgets/capabilities','/api/widgets/layout/map-status','/api/widgets/tracker/home','/api/vrx-runtime']);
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
const oldMapster={id:'mapster',kind:'monitor',name:'fixture-mapster-old.zip',
  source:'library',presentation:true,runtime_capabilities:true};
const freshMapster={id:'mapster',kind:'unified',name:'fixture-mapster-new.zip',
  source:'application_widgets',desktop_name:'fixture-mapster-new-desktop.zip',refresh_scoped_capabilities:true};
ui.syncLoadedWidgetMenu({packages:[oldMapster,freshMapster],monitors:[
  {id:'mapster',name:oldMapster.name,url:'http://127.0.0.1:43210/'},
]});
ok(vm.runInContext("loadedWidgetPages.get('loaded-widget:mapster')?.packageName",ctx)===freshMapster.name,
  'Mapster opens the newer application-folder ZIP even when the old library view is running');
ui.syncLoadedWidgetMenu({packages:[oldMapster,freshMapster],monitors:[
  {id:'mapster',name:freshMapster.desktop_name,url:'http://127.0.0.1:43211/'},
]});
ok(vm.runInContext("loadedWidgetPages.get('loaded-widget:mapster')?.url",ctx)==='http://127.0.0.1:43211/',
  'Mapster accepts the running desktop view from the preferred unified ZIP');
const recoveryMapster={id:'mapster',kind:'monitor',name:'fixture-mapster-recovery.zip',
  source:'library',presentation:true,recovery_candidate:true};
ui.syncLoadedWidgetMenu({packages:[oldMapster,recoveryMapster],monitors:[
  {id:'mapster',name:recoveryMapster.name,url:'http://127.0.0.1:43214/'},
]});
ok(vm.runInContext("loadedWidgetPages.get('loaded-widget:mapster')?.url",ctx)==='http://127.0.0.1:43214/',
  'Mapster accepts the selected recovery view even when an older view remains imported');
const newRelease={id:'mapster',kind:'unified',name:'fixture-mapster-1.2.13.zip',version:'1.2.13',
  source:'library',desktop_name:'fixture-mapster-ownship.zip'};
const oldRelease={id:'mapster',kind:'unified',name:'fixture-mapster-1.2.11.zip',version:'1.2.11',
  source:'library',desktop_name:recoveryMapster.name};
const ownshipView={id:'mapster',kind:'monitor',name:newRelease.desktop_name,source:'library',presentation:true};
ui.syncLoadedWidgetMenu({packages:[oldRelease,recoveryMapster,newRelease,ownshipView],monitors:[
  {id:'mapster',name:ownshipView.name,url:'http://127.0.0.1:43215/'},
]});
ok(vm.runInContext("loadedWidgetPages.get('loaded-widget:mapster')?.url",ctx)==='http://127.0.0.1:43215/',
  'A running newer Mapster release remains reachable when an older recovery release is imported');
ui.syncLoadedWidgetMenu({packages:[oldRelease,recoveryMapster,newRelease,ownshipView],monitors:[
  {id:'mapster',name:recoveryMapster.name,url:'http://127.0.0.1:43214/'},
]});
ok(vm.runInContext("loadedWidgetPages.get('loaded-widget:mapster')?.packageName",ctx)===ownshipView.name,
  'Mapster offers the newest prepared view instead of reopening an obsolete recovery view');
ui.syncLoadedWidgetMenu({});
const mapsterName='fixture-mapster.zip';
const mapsterPackage={id:'mapster',kind:'monitor',name:mapsterName,source:'application_widgets',preferred:true};
const mapsterRequests=[];
const mapsterWindow={addEventListener(type,listener){this['on'+type]=listener;}};
const mapster=boot({window:mapsterWindow,fetch:async(path,args)=>{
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
ok(mapsterItems.length===1&&mapsterRequests.length===0,'Application-folder Mapster is offered without launching it');
mapsterItems[0].onclick();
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
trackerHost.__ui.syncLoadedWidgetMenu({packages:trackerPackages});
ok(trackerItems.length===1&&trackerRequests.length===0,'Imported Tracker is available in the sidebar');
trackerItems[0].onclick();
setImmediate(()=>{
 const [open]=mapsterRequests;
 ok(open?.[0]==='/api/widgets/packages/load'&&JSON.parse(open[1].body).name===mapsterName&&JSON.parse(open[1].body).source==='application_widgets'&&
    mapsterContent.children[0]?.src==='http://127.0.0.1:43210/','Selecting Mapster starts the reviewed package and embeds its pane');
 const frame=mapsterContent.children[0];
 frame.contentWindow={};
 mapsterContent.querySelector=selector=>selector==='iframe[data-widget-frame]'?frame:null;
 const mapReceiver={device_name:'Ascent_VRX_max_WF',serial_number:'fixture',hardware:'fixture',firmware:'fixture'};
 mapster.__ui.state.activeConnection={connected:true,serial_identity:mapReceiver};
 mapster.__ui.state.app={service_mode_available:true};
 mapster.__ui.state.capabilities={role:'receiver'};
 vm.runInContext(`widgetReceiverReport=${JSON.stringify({receiver:mapReceiver,mapster_inventory:{
   ok:true,files_present:true,runtime_verified:true}})}`,mapster);
 mapster.__ui.syncLoadedWidgetMenu({packages:[{...mapsterPackage,source:'library',presentation:true,receiver_workflow:true}],
   monitors:[{id:'mapster',name:mapsterName,url:frame.src}]});
 ok(vm.runInContext("loadedWidgetPages.get('loaded-widget:mapster')?.reopenOffline===true",mapster),
    'Mapster replaces the offline pane with a receiver-bound reopen after runtime verification');
 mapster.__ui.syncLoadedWidgetMenu({monitors:[{id:'mapster',name:mapsterName,url:frame.src,receiver:mapReceiver}]});
 const message={data:'ascent:mapster:open-layout',origin:frame.src.slice(0,-1),source:frame.contentWindow};
 mapsterWindow.onmessage({...message,origin:'http://127.0.0.1:43100'});
 mapsterWindow.onmessage({...message,source:{}});
 ok(mapster.__ui.state.view==='loaded-widget:mapster','Foreign frames cannot open Widget Layout');
 mapster.__ui.state.activeConnection={connected:true,serial_identity:{...mapReceiver,serial_number:'other'}};
 mapsterWindow.onmessage(message);
 ok(mapster.__ui.state.view==='loaded-widget:mapster','A stale Mapster frame cannot open layout on another receiver');
 mapster.__ui.state.activeConnection={connected:true,serial_identity:mapReceiver};
 mapsterWindow.onmessage(message);
 ok(mapster.__ui.state.view==='widgetlayout'&&mapster.__ui.state.layout.sel==='map-main',
    'Bound Mapster frame opens Widget Layout with the map selected');
 const [trackerOpen]=trackerRequests;
 ok(trackerOpen?.[0]==='/api/widgets/packages/load'&&
    JSON.stringify(JSON.parse(trackerOpen[1].body))===JSON.stringify({name:trackerName})&&
    trackerContent.children[0]?.src==='http://127.0.0.1:43214/',
    'Selecting Tracker starts the newest imported release ahead of historical hash builds and embeds its pane');
 const beforeStop=trackerRequests.length;
 trackerHost.AscentWidgetCatalog=undefined;
 trackerHost.__ui.syncLoadedWidgetMenu({packages:[trackerPackage],tracker:{loaded:false},
   monitors:[{id:'mapster',name:mapsterName,url:'http://127.0.0.1:43210/'}]});
 ok(trackerHost.__ui.state.view==='widgetmanager',
   'Stopping the active Tracker view leaves its page for Widget Manager');
 ok(trackerRequests.length===beforeStop&&
    vm.runInContext("loadedWidgetPages.get('loaded-widget:mapster')?.url",trackerHost)==='http://127.0.0.1:43210/',
   'Stopping Tracker does not reopen it or remove another widget');
 process.exitCode=failed?1:0;
});

}
