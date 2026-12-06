// Execute the real first-party DOM/controller; forbid every HTML insertion.
const assert=require('assert'),fs=require('fs'),vm=require('vm');
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.style={};this.attrs={};this._text='';this.disabled=false;}
  set innerHTML(value){throw Error('HTML insertion is forbidden');}
  get innerHTML(){throw Error('HTML serialization is not used');}
  set textContent(value){this._text=String(value);this.children=[];}
  get textContent(){return this._text+this.children.map(child=>child.textContent).join(' ');}
  appendChild(child){this.children.push(child);return child;}
  replaceChildren(...children){this._text='';this.children=children;}
  setAttribute(name,value){this.attrs[name]=value;}
  focus(){document.activeElement=this;}
}
const document={createElement:tag=>new Element(tag)};
const source=fs.readFileSync('runtime/www/domains/widget_catalog.js','utf8');
const ctx={setTimeout,clearTimeout,Date,Number,Set,Object,Array};ctx.globalThis=ctx;vm.createContext(ctx);vm.runInContext(source,ctx);
const blank=(status='OK')=>({schema:'ascent.widget_catalog.v0',status,complete:status==='OK',entries:[],read_only:true,
  registration_performed:false,activation_performed:false,installation_checked:false,scanned_entries:0,ignored_entries:0});
const doc=(phase='COMPLETE',result=blank(),generation=1)=>({schema:'ascent.widget_catalog_host.v0',phase,generation,result,
  registration_performed:false,activation_performed:false,installation_checked:false,observed_at:'2026-11-17T10:11:12+00:00'});
const walk=root=>[root,...root.children.flatMap(walk)];
const button=(root,text)=>walk(root).find(node=>node.tagName==='button'&&node.textContent===text);
const flush=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
function managerReport(report){
 if(!report?.receiver_session)return report;
 if(Object.hasOwn(report,'lifecycle')){
  if(!report.lifecycle)return report;
  return {...report,lifecycle:{receiver_session:report.receiver_session,...report.lifecycle}};
 }
 const widgets={};
 function offer(widget,action,release_id,receiver_payload_version){
  widgets[widget]??={operations:{}};
  widgets[widget].operations[action]={available:true,offers:[{release_id,receiver_payload_version}]};
 }
 for(const item of report.available_releases??[])
  offer('netrunner',item.action==='install'?'load':item.action,item.id,item.version);
 const picker=report.picker_inventory;
 if(picker?.state==='Absent'&&picker.load_available)offer('picker','load','picker-max-1.2.1','1.2.1');
 if(['Loaded','Runtime unavailable'].includes(picker?.state)&&picker.version==='1.2.1'&&picker.unload_available!==false)
  offer('picker','unload','picker-max-1.2.1',picker.version);
 if(picker?.unload_available===false&&picker.unload_reason==='picker_unload_not_safe'){
  widgets.picker??={operations:{}};
  widgets.picker.operations.unload={available:false,offers:[],reason:'picker_unload_not_safe'};
 }
 const mapster=report.mapster_inventory,classic=report.receiver.device_name==='Ascent_VRX';
 const version=classic?'1.2.5':'1.2.2',release=classic?'mapster-classic-1.2.5':'mapster-max-1.2.2';
 if(mapster?.ok&&mapster.files_present===false&&mapster.load_available)offer('mapster','load',release,version);
 if(mapster?.ok&&mapster.files_present&&mapster.installed_version===version&&(!classic||mapster.unload_available))
  offer('mapster','unload',release,version);
 return {...report,lifecycle:{schema:'ascent.widget.lifecycle.v1',receiver:report.receiver,receiver_session:report.receiver_session,widgets}};
}
function mount(request, options={}){
 const root=new Element('section'),timers=new Map();let id=0;
 const requestWithPackages=(path,method,body)=>path.endsWith('/packages/discover')&&!options.observePackages
     ? Promise.resolve({ok:true,packages:[]})
     : path.endsWith('/widgets/manager')
       ? Promise.resolve(request(path,method,body)).then(managerReport)
       : request(path,method,body);
 const page=ctx.AscentWidgetCatalog.mount({root,document,request:requestWithPackages,advanced:true,...options,
   schedule:callback=>{const token=++id;timers.set(token,callback);return token;},cancel:token=>timers.delete(token)});
 return {root,timers,page};
}
(async()=>{
 const payload=blank();payload.entries=[{source_name:'<img src=x onerror=synthetic()>',status:'VALIDATED_PREVIEW',
  package:{id:'<script>synthetic()</script>',version:'0.1.0',validated:true,executable:false,publisher_verified:false}}];
 const calls=[];const first=mount(async(path,method)=>{calls.push([path,method]);return doc('COMPLETE',payload);});await flush();
 assert(first.root.textContent.includes('<img src=x onerror=synthetic()>'));
 assert(first.root.textContent.includes('<script>synthetic()</script>'));
 assert(walk(first.root).every(node=>!['script','img','iframe','a','object','embed'].includes(node.tagName)));
 assert(first.root.textContent.includes('receiver installation have not been verified'));
 assert(first.root.textContent.includes('Publisher identity'));
 assert(first.root.textContent.includes('2026-11-17T10:11:12.000Z'));
 assert.equal(calls.length,1);assert.equal(first.timers.size,0);
 assert.equal(button(first.root,'Scan for widgets').disabled,false);first.page.close();

 for(const status of ['DUPLICATE_COPY','VERSION_CONFLICT']){
  const report=blank();report.entries=[{...payload.entries[0],status}];
  const view=mount(async()=>doc('COMPLETE',report));await flush();
  assert(view.root.textContent.includes('<script>synthetic()</script>'));
  assert(view.root.textContent.includes('0.1.0'));assert(!view.root.textContent.includes('Locally validated preview'));view.page.close();
 }
 const empty=mount(async()=>doc());await flush();assert(empty.root.textContent.includes('No ZIP widget packages found'));empty.page.close();
 const missing=mount(async()=>doc('COMPLETE',blank('FOLDER_MISSING')));await flush();
 assert(missing.root.textContent.includes('Widgets folder was not found'));assert(!missing.root.textContent.includes('No ZIP widget packages found'));missing.page.close();
 for(const status of ['FOLDER_UNSAFE','FOLDER_CHANGED','ENTRY_LIMIT','BYTE_LIMIT']){
  const view=mount(async()=>doc('COMPLETE',blank(status)));await flush();
  assert(!view.root.textContent.includes('No ZIP widget packages found'));view.page.close();
 }
 for(const phase of ['SCANNING','SCAN_DELAYED','NOT_STARTED','FAILED','CLOSED']){
  const view=mount(async()=>doc(phase,null));await flush();
  assert(!view.root.textContent.includes('No ZIP widget packages found'));
  assert.equal(view.timers.size,['SCANNING','SCAN_DELAYED'].includes(phase)?1:0);
  view.page.close();assert.equal(view.timers.size,0);
 }
 const denied=mount(async()=>({error:'DESKTOP_HOST_SESSION_REQUIRED'}));await flush();
 assert(denied.root.textContent.includes('desktop host session'));denied.page.close();
 const raw=mount(async()=>{throw Error('synthetic-private-path-error');});await flush();
 assert(!raw.root.textContent.includes('synthetic-private-path-error'));assert(raw.root.textContent.includes('could not be read'));raw.page.close();
 const invalid=doc();invalid.activation_performed=true;
 const bad=mount(async()=>invalid);await flush();assert(bad.root.textContent.includes('could not be read'));bad.page.close();

 let finish;const late=mount(()=>new Promise(resolve=>{finish=resolve;}));const before=late.root.textContent;
 late.page.close();finish(doc());await flush();assert.equal(late.root.textContent,before);assert.equal(late.timers.size,0);

 let count=0;const requests=[];
 const active=mount(async(path,method)=>{requests.push([path,method]);
  if(path.endsWith('open-folder'))return {ok:true,open_requested:true};
  if(path.endsWith('rescan'))return doc('SCANNING',null,2);
  if(path.endsWith('/packages/discover'))return {ok:true,packages:[]};
  return count++===0?doc():doc('COMPLETE',blank(),3);
 },{observePackages:true});await flush();
 await button(active.root,'Scan for widgets').onclick();await flush();assert.equal(active.timers.size,1);
 const poll=[...active.timers.values()][0];active.timers.clear();poll();await flush();assert.equal(active.timers.size,0);
 await button(active.root,'Open Widgets folder').onclick();await flush();assert(active.root.textContent.includes('Folder opening requested'));
 assert.deepEqual(requests,[['/api/widgets/local/catalog','GET'],['/api/widgets/packages/discover','GET'],['/api/widgets/local/rescan','POST'],
  ['/api/widgets/packages/discover','GET'],['/api/widgets/local/catalog','GET'],['/api/widgets/local/open-folder','POST'],['/api/widgets/local/catalog','GET']]);
 active.page.close();

 let reads=0;
 const followup=mount(async path=>{
  if(path.endsWith('open-folder'))return {ok:true,open_requested:true};
  if(++reads>1)throw Error('synthetic-status-failure');
  return doc();
 });await flush();await button(followup.root,'Open Widgets folder').onclick();await flush();
 assert(followup.root.textContent.includes('Folder opening requested'));
 assert(followup.root.textContent.includes('Catalog status could not be read'));
 assert(!followup.root.textContent.includes('Folder-opening request did not finish'));followup.page.close();
 const unknown=mount(async()=>doc('COMPLETE',blank('toString')));await flush();
 assert(unknown.root.textContent.includes('Catalog result is unavailable'));
 assert(!unknown.root.textContent.includes('[native code]'));unknown.page.close();
 const noTime=doc();noTime.observed_at='0';
 const uncertain=mount(async()=>noTime);await flush();assert(!uncertain.root.textContent.includes('Last scan completed at'));uncertain.page.close();

 const scanPaths=[];
 const netrunner=mount(async (path,method,body)=>{
  scanPaths.push(path);
  if(path.endsWith('/packages/import')){
   assert.equal(method,'POST');
   assert.deepEqual({...body},{source:'downloads',name:'ascent-netrunner-2.10.2-bundle.zip'});
   return {ok:true};
  }
  if(path.endsWith('/packages/discover'))return {ok:true,packages:[
   {id:'netrunner',version:'2.10.2',source:'downloads',name:'ascent-netrunner-2.10.2-bundle.zip',kind:'receiver',profiles:[
    {profile:'classic',version:'2.10.1',manager_release:null},
    {profile:'max',version:'2.10.2',manager_release:'netrunner-max-2.10.2'},
    {profile:'pro',version:'2.10.1',manager_release:'netrunner-pro-2.10.1'}]}]};
  return doc();
 },{advanced:false,observePackages:true});
 await flush();
 assert.deepEqual(scanPaths,['/api/widgets/packages/discover']);
 assert(!button(netrunner.root,'Check selected receiver'));
 assert(!netrunner.root.textContent.includes('Last scan completed at'));
 assert(!netrunner.root.textContent.includes('Package validation details'));
 assert.equal(walk(netrunner.root).filter(node=>node.tagName==='button'&&/scan/i.test(node.textContent)).length,1);
 assert(!netrunner.root.textContent.includes('VRX Classic'));
 assert.deepEqual(walk(netrunner.root).filter(node=>node.tagName==='th').map(cell=>cell.textContent),
   ['Name','Package version','Status','']);
 assert(netrunner.root.textContent.includes('NetRunner 2.10.2 Available in Downloads'));
 const importButton=walk(netrunner.root).find(node=>node.attrs['aria-label']==='Import to Widgets');
 assert.equal(importButton.textContent,'↓');
 assert(!importButton.attrs.popovertarget);
 assert(!button(netrunner.root,'Load'));
 await importButton.onclick();
 assert.equal(scanPaths.filter(path=>path.endsWith('/packages/import')).length,1);
 netrunner.page.close();

 const sha256='a'.repeat(64);
 const text='<img src=x onerror=synthetic()>';
 let loaded=false,navigation;
 const preview=mount(async(path,method,body)=>{
  const item={source:'library',name:'fixture.zip',id:'fixture',version:'0.1.0',kind:'preview',sha256};
  if(path.endsWith('/packages/discover'))return {ok:true,packages:[item],
    declarative:loaded?[{id:item.id,name:item.name,version:item.version,display_name:'Fixture',text,sha256}]:[]};
  if(path.endsWith('/packages/load')){
   assert.equal(method,'POST');assert.equal(body.name,item.name);assert.equal(body.sha256,sha256);
   loaded=true;return {ok:true};
  }
  if(path.endsWith('/packages/unload')){
   assert.equal(method,'POST');assert.equal(body.id,item.id);assert.equal(body.sha256,sha256);
   loaded=false;return {ok:true};
  }
  return doc();
 },{advanced:false,observePackages:true,onLoadedWidgets:value=>{navigation=value;}});
 await flush();
 assert(!preview.root.textContent.includes(text));
 await button(preview.root,'Load preview').onclick();
 assert(!preview.root.textContent.includes(text));
 assert.equal(navigation.declarative[0].text,text);
 assert(!walk(preview.root).some(node=>node.tagName==='img'));
 assert(!button(preview.root,'Load preview'));
 await button(preview.root,'Unload preview').onclick();
 assert(!preview.root.textContent.includes(text));assert(button(preview.root,'Load preview'));
 assert.equal(navigation.declarative.length,0);
 preview.page.close();

 let activeTracker=null, openedTracker=0, keepRunning=false;
 const requestedTrackers=[];
 const legacyTracker={name:'ascent-tracker-widget-bench-f2310b8.zip',id:'tracker',version:'f2310b8',kind:'host'};
 const newTracker={...legacyTracker,name:'ascent-tracker-home-view-d6d41a0.zip',version:'0.1.5-bench.d6d41a0'};
 const tracker=mount(async(path,method,body)=>{
  if(path.endsWith('/packages/load')){
    requestedTrackers.push(body.name);
    if(!keepRunning)activeTracker=body.name;
    return {ok:true};
  }
  return {ok:true,packages:[{...legacyTracker,source:'library'},{...newTracker,source:'downloads'},
    {...newTracker,source:'library'}],tracker:activeTracker?{
    loaded:true,name:activeTracker,url:'http://127.0.0.1:43210/'}:{loaded:false}};
 },{advanced:false,observePackages:true,onOpenMonitor:id=>{assert.equal(id,'tracker');openedTracker++;}});
 await flush();
 assert(!button(tracker.root,'Import to Widgets'));
 function openTrackerRow(version){
  const row=walk(tracker.root).find(n=>n.tagName==='tr'&&n.children[1]?.textContent===version&&button(n,'Open Tracker'));
  return button(row,'Open Tracker').onclick();
 }
 await openTrackerRow(newTracker.version);
 assert.deepEqual(requestedTrackers,[newTracker.name]);
 assert.equal(openedTracker,1);
 await openTrackerRow(legacyTracker.version);
 assert.deepEqual(requestedTrackers,[newTracker.name,legacyTracker.name]);
 assert.equal(openedTracker,2);
 keepRunning=true;
 await openTrackerRow(newTracker.version);
 assert.equal(openedTracker,2,'A discovery result for a different running file cannot confirm the requested row');
 tracker.page.close();

 let monitorLoaded=false,monitorNavigation,openedMonitor;
 const monitorName='ascent-picker-bench-e37f654.zip';
 const monitor=mount(async(path,method,body)=>{
  if(path.endsWith('/packages/load')){assert.equal(body.name,monitorName);monitorLoaded=true;return {ok:true};}
  if(path.endsWith('/packages/unload')){assert.equal(body.name,monitorName);monitorLoaded=false;return {ok:true};}
  return {ok:true,packages:[{name:monitorName,id:'picker',version:'e37f654',kind:'monitor',source:'library'}],
   monitors:monitorLoaded?[{id:'picker',name:monitorName,build:'e37f654',url:'http://127.0.0.1:43211/'}]:[]};
 },{advanced:false,observePackages:true,onLoadedWidgets:value=>{monitorNavigation=value;},onOpenMonitor:id=>{openedMonitor=id;}});
 await flush();
 assert(!monitorNavigation.monitors.length);
 await button(monitor.root,'Start Picker on PC').onclick();
 assert.equal(monitorNavigation.monitors[0].id,'picker');
 assert(!walk(monitor.root).some(node=>node.tagName==='a'&&node.href==='http://127.0.0.1:43211/'));
 await button(monitor.root,'Go to Picker').onclick();
 assert.equal(openedMonitor,'picker');
 assert(!button(monitor.root,'Unload'));
 await button(monitor.root,'Stop Picker on PC').onclick();
 assert(!monitorNavigation.monitors.length);
 monitor.page.close();

 let prepared=false, activeDesktop=null;const desktopRequests=[];
 const combined=mount(async(path,method,body)=>{
  desktopRequests.push([path,method,body]);
  if(path.endsWith('/packages/import')){
    assert.deepEqual({...body},{source:'library',name:'ascent-picker-1.2.6.zip'});
    prepared=true;return {ok:true};
  }
  if(path.endsWith('/packages/load')){
    assert.deepEqual({...body},{source:'library',name:'ascent-picker-bench-2f9a278.zip'});
    activeDesktop='ascent-picker-bench-2f9a278.zip';return {ok:true};
  }
  return {ok:true,packages:[{id:'picker',version:'1.2.6',kind:'unified',source:'library',
    name:'ascent-picker-1.2.6.zip',desktop_name:'ascent-picker-bench-2f9a278.zip'},
    ...(prepared?[{id:'picker',version:'2f9a278',kind:'monitor',source:'library',
      name:'ascent-picker-bench-2f9a278.zip',preferred:true}]:[])],
    monitors:activeDesktop?[{id:'picker',name:activeDesktop,build:'2f9a278',url:'http://127.0.0.1:43211/'}]:[]};
 },{advanced:false,observePackages:true});
 await flush();
 assert(button(combined.root,'Prepare Picker on PC'));
 await button(combined.root,'Prepare Picker on PC').onclick();await flush();
 assert(button(combined.root,'Start Picker on PC'));
 await button(combined.root,'Start Picker on PC').onclick();await flush();
 assert(combined.root.textContent.includes('Running on PC'));
 assert(button(combined.root,'Go to Picker'));
 assert(button(combined.root,'Stop Picker on PC'));
 assert(!button(combined.root,'Start Picker on PC'));
 assert(!desktopRequests.some(([path])=>path.endsWith('/manager/action')),'desktop preparation never updates receiver');
 combined.page.close();

 let mapsterDestination;
 const runningMapster=mount(async()=>({ok:true,packages:[
  {id:'mapster',version:'1.2.13',kind:'unified',source:'library',name:'ascent-mapster-1.2.13.zip',desktop_name:'mapster-view.zip'},
  {id:'mapster',version:'fixture',kind:'monitor',source:'library',name:'mapster-view.zip',preferred:true}],
  monitors:[{id:'mapster',name:'mapster-view.zip',build:'fixture',url:'http://127.0.0.1:43212/'}]
 }),{advanced:false,observePackages:true,onOpenMonitor:id=>{mapsterDestination=id;}});
 await flush();
 assert(runningMapster.root.textContent.includes('Running on PC'));
 assert(!button(runningMapster.root,'Start Mapster on PC'));
 await button(runningMapster.root,'Go to Mapster').onclick();
 assert.equal(mapsterDestination,'mapster');
 assert(button(runningMapster.root,'Stop Mapster on PC'));
 runningMapster.page.close();

 let replaced=null;
 const update=mount(async(path,method,body)=>{
   if(path.endsWith('/packages/load')){replaced={...body};return {ok:true};}
   return {ok:true,packages:[{id:'picker',version:'1.2.6',kind:'unified',source:'library',
     name:'ascent-picker-1.2.6.zip',desktop_name:'ascent-picker-bench-2f9a278.zip'},
     {id:'picker',version:'2f9a278',kind:'monitor',source:'library',name:'ascent-picker-bench-2f9a278.zip',preferred:true}],
     monitors:[{id:'picker',name:'old-picker.zip',build:'old',url:'http://127.0.0.1:43211/'}]};
 },{advanced:false,observePackages:true});
 await flush();
 assert(update.root.textContent.includes('PC widget update available'));
 assert(button(update.root,'Go to Picker'));
 assert(button(update.root,'Stop Picker on PC'));
 await button(update.root,'Update Picker on PC').onclick();
 assert.deepEqual(replaced,{name:'ascent-picker-bench-2f9a278.zip',source:'library'});
 update.page.close();

 const bootId='12345678-1234-1234-1234-123456789abc';
 const receiver_session={receiver_id:'fixture-id',boot_id:bootId};
 const receiver={device_id:'fixture-id',device_name:'Ascent_VRX_max_WF',serial_number:'fixture',hardware:'fixture',firmware:'fixture'};
 const independent=mount(async()=>({ok:true,receiver_session,receiver,
   netrunner_status_error:'NETRUNNER_STATUS_UNAVAILABLE',
   picker_inventory:{state:'Loaded',version:'1.2.1'},
   mapster_inventory:{ok:true,files_present:true,installed_version:'1.2.2',runtime_verified:true},
 }),{advanced:false,selectedTarget:receiver});
 await flush();
 assert(independent.root.textContent.includes('NetRunner status is unavailable'));
 assert(independent.root.textContent.includes('Picker'));
 assert(independent.root.textContent.includes('Mapster'));
 independent.page.close();
 const protectedNetRunner=mount(async()=>({ok:true,receiver_session,receiver,installed_version:'2.10.2',
   lifecycle:{schema:'ascent.widget.lifecycle.v1',receiver,widgets:{netrunner:{operations:{
     unload:{available:false,offers:[],reason:'netrunner_unload_not_safe'}}}}}}),
   {advanced:false,selectedTarget:receiver});
 await flush();
 assert(protectedNetRunner.root.textContent.includes('NetRunner cannot be safely unloaded by this version; saved Wi-Fi settings must be preserved.'));
 assert(!button(protectedNetRunner.root,'Unload'));
 protectedNetRunner.page.close();
 const unfamiliarMapster=mount(async()=>({ok:true,receiver_session,receiver,
   mapster_inventory:{ok:true,files_present:true,installed_version:'9.8.7',runtime_verified:false},
 }),{advanced:false,selectedTarget:receiver});
 await flush();
 assert(unfamiliarMapster.root.textContent.includes('Mapster 9.8.7 Unknown'));
 assert(!unfamiliarMapster.root.textContent.includes('No receiver widgets found.'));
 assert(!button(unfamiliarMapster.root,'Unload'));
 unfamiliarMapster.page.close();
 const mappedPicker=mount(async()=>({ok:true,receiver_session,receiver,
   picker_inventory:{state:'Loaded',version:'1.2.1',unload_available:false,
     unload_reason:'picker_unload_not_safe'}}),{advanced:false,selectedTarget:receiver});
 await flush();
 assert(mappedPicker.root.textContent.includes('Picker cannot be safely unloaded by this version; its saved settings and shared telemetry must be preserved.'));
 assert(!button(mappedPicker.root,'Unload'));
 mappedPicker.page.close();
 let checkFailed=true;
 const retry=mount(async()=>checkFailed
   ? {ok:false,error:'NETRUNNER_INVENTORY_UNVERIFIED'}
   : {ok:true,receiver_session,receiver,installed_version:'2.10.2'},
 {advanced:false,selectedTarget:receiver});
 await flush();
 assert(retry.root.textContent.includes('The receiver did not return a verifiable NetRunner inventory.'));
 assert.equal(button(retry.root,'Retry receiver check').hidden,false);
 checkFailed=false;
 button(retry.root,'Retry receiver check').onclick();
 await flush();
 assert.equal(button(retry.root,'Retry receiver check').hidden,true);
 assert(retry.root.textContent.includes('Loaded'));
 retry.page.close();

 const lifecycleWidgets=mount(async()=>({ok:true,receiver_session,receiver,installed_version:'2.10.2',
  available_releases:[{id:'old-unload',version:'2.10.2',action:'unload'}],
  lifecycle:{schema:'ascent.widget.lifecycle.v1',receiver,widgets:{netrunner:{operations:{
   unload:{available:false,offers:[]},update:{available:true,offers:[
    {release_id:'reviewed-update',receiver_payload_version:'2.10.3'}]}
  }}}}}),{advanced:false,selectedTarget:receiver});
 await flush();
 assert(!button(lifecycleWidgets.root,'Unload'));
 assert(button(lifecycleWidgets.root,'Update 2.10.3'));
 lifecycleWidgets.page.close();
 const matched=mount(async()=>({ok:true,receiver_session,receiver,installed_version:'2.10.2',
  lifecycle:{schema:'ascent.widget.lifecycle.v1',receiver,widgets:{netrunner:{
   available_receiver_release:{package_version:'2.10.11',receiver_version:'2.10.2'},operations:{}}}}}),
  {advanced:false,selectedTarget:receiver});
 await flush();
 assert(matched.root.textContent.includes('package 2.10.11 includes VRX 2.10.2 · receiver version matches'));
 assert(!button(matched.root,'Update 2.10.11'));
 matched.page.close();
 for(const lifecycle of [null,{schema:'ascent.widget.lifecycle.v1',receiver,
  receiver_session:{...receiver_session,boot_id:'87654321-1234-1234-1234-123456789abc'},
  widgets:{netrunner:{operations:{unload:{available:true,offers:[
   {release_id:'netrunner-max-2.10.2',receiver_payload_version:'2.10.2'}]}}}}}]){
  const view=mount(async()=>({ok:true,receiver,receiver_session,lifecycle,installed_version:'2.10.2',
   available_releases:[{id:'netrunner-max-2.10.2',version:'2.10.2',action:'unload'}]}),
   {advanced:false,selectedTarget:receiver});
  await flush();assert(!button(view.root,'Unload'));view.page.close();
 }


 for(const scenario of ['removed','unconfirmed','wrong receiver','restarted']){
  let action,removed=false;
  const widgets=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert.equal(method,'POST');action=body;removed=scenario==='removed';return {ok:true};
   }
   const session=action&&scenario==='restarted'
     ? {...receiver_session,boot_id:'87654321-1234-1234-1234-123456789abc'} : receiver_session;
   return {ok:true,receiver_session:session,receiver:scenario==='wrong receiver'?{...receiver,serial_number:'other'}:receiver,
    installed_version:removed?null:'2.10.2',files_present:!removed,
    available_releases:removed?[]:[{id:'netrunner-max-2.10.2',version:'2.10.2',action:'unload'}]};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  if(scenario==='wrong receiver'){
   assert(!button(widgets.root,'Unload'));
   assert(widgets.root.textContent.includes('The widget check returned a different receiver identity.'));
  }else{
   assert(walk(widgets.root).some(node=>node.textContent==='Loaded'&&node.className==='good'));
   await button(widgets.root,'Unload').onclick();
   assert.equal(action.expected_target.serial_number,receiver.serial_number);
   assert.equal(action.expected_boot_id,bootId);
   assert.equal(action.action,'unload');
   assert.equal(action.confirm,true);
   assert.equal(action.release_id,'netrunner-max-2.10.2');
   assert.equal(action.version,undefined);
   assert.equal(walk(widgets.root).some(node=>node.textContent==='Unloaded'&&node.className==='bad'),removed);
   if(scenario==='restarted')
    assert(widgets.root.textContent.includes('The receiver restarted before the widget change could be verified.'));
   else if(!removed)assert(widgets.root.textContent.includes('The receiver did not verify removal.'));
  }
  widgets.page.close();
 }

 const classicPickerTarget={...receiver,device_name:'Ascent_VRX'};
 const classicPicker=mount(async()=>({ok:true,receiver_session,receiver:classicPickerTarget,
  lifecycle:{widgets:{picker:{desktop_package_versions:['1.2.6'],operations:{load:{reason:'classic_picker_lifecycle_unavailable'}}}}}
 }),{advanced:false,selectedTarget:classicPickerTarget});
 await flush();
 assert(classicPicker.root.textContent.includes('Picker load and unload are unavailable for this Classic VRX.'));
 assert(!button(classicPicker.root,'Load'));
 assert(classicPicker.root.textContent.includes('Unknown'));
 assert(!classicPicker.root.textContent.includes('No receiver widgets found.'));
 classicPicker.page.close();

 const absentPicker=mount(async()=>({ok:true,receiver_session,receiver:classicPickerTarget,picker_inventory:{state:'Absent'},
  lifecycle:{widgets:{picker:{desktop_package_versions:['1.2.9'],operations:{load:{reason:'classic_picker_factory_setup_required'}}}}}
 }),{advanced:false,selectedTarget:classicPickerTarget});
 await flush();
 assert(absentPicker.root.textContent.includes('Not installed'));
 assert(absentPicker.root.textContent.includes('cannot install Picker on this Classic yet'));
 absentPicker.page.close();

 for(const [reason,expected] of [
  ['classic_picker_package_missing','no Classic receiver installer'],
  ['classic_picker_startup_package_missing','no Classic startup files'],
  ['classic_picker_startup_unverified','could not verify Picker startup on the receiver']
 ]){
  const view=mount(async()=>({ok:true,receiver_session,receiver:classicPickerTarget,picker_inventory:{state:'Unknown'},
   lifecycle:{widgets:{picker:{desktop_package_versions:['1.2.6'],operations:{load:{available:false,reason}}}}}
  }),{advanced:false,selectedTarget:classicPickerTarget});
  await flush();
  assert(view.root.textContent.includes(expected));
  assert(!view.root.textContent.includes('No receiver widgets found.'));
  view.page.close();
 }

 for(const state of ['Loaded','Runtime unavailable','Unknown']){
  const pickerWidgets=mount(async()=>({ok:true,receiver_session,receiver,
   picker_inventory:{state,version:'1.2.1'}}),{advanced:false,selectedTarget:receiver});
  await flush();
  assert(walk(pickerWidgets.root).some(node=>node.textContent==='Picker'));
  assert(walk(pickerWidgets.root).some(node=>node.textContent===state));
  pickerWidgets.page.close();
 }

 for(const finalState of ['Absent','Unknown']){
  let action;
  const pickerWidgets=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert.equal(method,'POST');
    action=body;
    return {ok:true};
   }
   return {ok:true,receiver_session,receiver,picker_inventory:action?{state:finalState}:{state:'Loaded',version:'1.2.1'}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  await button(pickerWidgets.root,'Unload').onclick();
  assert.equal(action.widget_id,'picker');
  assert.equal(action.release_id,'picker-max-1.2.1');
  assert.equal(action.expected_target.serial_number,receiver.serial_number);
   assert.equal(action.expected_boot_id,bootId);
  assert.equal(action.confirm,true);
  assert.equal(walk(pickerWidgets.root).some(node=>node.textContent==='Unloaded'&&node.className==='bad'),finalState==='Absent');
  if(finalState==='Unknown')assert(pickerWidgets.root.textContent.includes('The receiver did not verify Picker removal.'));
  pickerWidgets.page.close();
 }

 for(const finalState of ['Loaded','Runtime unavailable']){
  let action;
  const manager=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    action=body;
    return {ok:true};
   }
   return {ok:true,receiver_session,receiver,picker_inventory:action?{state:finalState,version:'1.2.1'}:
    {state:'Absent',load_available:true}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(manager.root.textContent.includes('Imported'));
  await button(manager.root,'Load 1.2.1').onclick();
  assert.equal(action.widget_id,'picker');
  assert.equal(action.action,'install');
  assert.equal(action.expected_target.serial_number,receiver.serial_number);
   assert.equal(action.expected_boot_id,bootId);
  assert.equal(walk(manager.root).some(node=>node.textContent==='Loaded'&&node.className==='good'),finalState==='Loaded');
  if(finalState!=='Loaded')assert(manager.root.textContent.includes('The receiver did not verify the Picker runtime.'));
  manager.page.close();
 }

 let failedAction=false, readsAfterFailure=0;
 const failed=mount(async(path)=>{
  if(path.endsWith('/manager/action')){
   failedAction=true;
   return {ok:false,error:'PICKER_REMOVAL_UNCONFIRMED'};
  }
  if(failedAction&&path.endsWith('/manager'))readsAfterFailure++;
  return {ok:true,receiver_session,receiver,installed_version:'2.10.2',
   picker_inventory:{state:'Loaded',version:'1.2.1'}};
 },{advanced:false,selectedTarget:receiver});
 await flush();
 await button(failed.root,'Unload').onclick();
 assert.equal(readsAfterFailure,1);
 assert(failed.root.textContent.includes('The receiver did not verify the widget change.'));
 assert.equal(walk(failed.root).filter(node=>node.textContent==='Loaded'&&node.className==='good').length,2);
 assert(button(failed.root,'Unload'));

 let visibilityAction;
 let pickerVisible=true;
 const visibility=mount(async(path,method,body)=>{
  if(method==='POST'){
   assert.equal(path,'/api/widgets/manager/action');
   visibilityAction=body;
   pickerVisible=body.action==='show';
   return {ok:true};
  }
  return {ok:true,receiver_session,receiver,picker_inventory:{state:'Loaded',version:'1.2.1',visible:pickerVisible}};
 },{advanced:false,selectedTarget:receiver});
 await flush();
 await button(visibility.root,'Hide overlay').onclick();
 assert.equal(visibilityAction.action,'hide');
 assert.equal(visibilityAction.expected_target.serial_number,receiver.serial_number);
 assert(button(visibility.root,'Show overlay'));
 visibility.page.close();

 failed.page.close();

 let mapsterAction;
 const mapsterManager=mount(async(path,method,body)=>{
  if(path.endsWith('/manager/action')){
   mapsterAction=body;
   return {ok:true};
  }
  return {ok:true,receiver_session,receiver,mapster_inventory:mapsterAction?{ok:true,files_present:false}:
   {ok:true,files_present:true,installed_version:'1.2.2',runtime_verified:true}};
 },{advanced:false,selectedTarget:receiver});
 await flush();
 assert(mapsterManager.root.textContent.includes('Mapster'));
 assert(mapsterManager.root.textContent.includes('Loaded'));
 await button(mapsterManager.root,'Unload').onclick();
 assert.equal(mapsterAction.widget_id,'mapster');
 assert.equal(mapsterAction.release_id,'mapster-max-1.2.2');
 assert.equal(mapsterAction.expected_target.serial_number,receiver.serial_number);
 assert(walk(mapsterManager.root).some(node=>node.textContent==='Unloaded'&&node.className==='bad'));
 mapsterManager.page.close();

 for(const runtimeVerified of [true,false]){
  let action;
  const manager=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    action=body;
    return {ok:true};
   }
   return {ok:true,receiver_session,receiver,mapster_inventory:action?
    {ok:true,files_present:true,installed_version:'1.2.2',runtime_verified:runtimeVerified}:
    {ok:true,files_present:false,load_available:true}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(manager.root.textContent.includes('Imported'));
  await button(manager.root,'Load 1.2.2').onclick();
  assert.equal(action.widget_id,'mapster');
  assert.equal(action.action,'install');
  assert.equal(action.expected_target.serial_number,receiver.serial_number);
   assert.equal(action.expected_boot_id,bootId);
  assert.equal(walk(manager.root).some(node=>node.textContent==='Loaded'&&node.className==='good'),runtimeVerified);
  if(!runtimeVerified)assert(manager.root.textContent.includes('The receiver did not verify the Mapster runtime.'));
  manager.page.close();
 }

 const classic={...receiver,device_name:'Ascent_VRX'};
 const classicWidgets=mount(async()=>({ok:true,receiver_session,receiver:classic,
  installed_version:null,classic_handoff_verified:true,available_releases:[]}),
  {advanced:false,selectedTarget:classic});
 await flush();
 assert(walk(classicWidgets.root).some(node=>node.textContent==='Loaded'&&node.className==='good'));
 assert(!button(classicWidgets.root,'Unload'));
 classicWidgets.page.close();

 for(const [storage,assets,message] of [
  [{mounted:false},null,'needs a mounted microSD'],
  [{mounted:true,writable:false},'absent','microSD card is read-only'],
  [{mounted:true,writable:true},'absent','cannot install them on Classic'],
  [null,null,'could not verify the NetRunner files'],
  [{mounted:true,writable:true},'unverified','could not verify the NetRunner files']
 ]){
  const manager=mount(async()=>({ok:true,receiver_session,receiver:classic,classic_handoff_storage:storage,
   classic_handoff_assets:assets,lifecycle:{widgets:{netrunner:{desktop_package_versions:['2.10.10']}}}}),
   {advanced:false,selectedTarget:classic});
  await flush();
  assert(manager.root.textContent.includes(message));
  assert(manager.root.textContent.includes(assets==='absent'?'Not installed':'Unknown'));
  assert(!manager.root.textContent.includes('No receiver widgets found.'));
  assert(!button(manager.root,'Load'));
  manager.page.close();
 }

 for(const runtimeVerified of [true,false]){
  const classicMap=mount(async()=>({ok:true,receiver_session,receiver:classic,mapster_inventory:{
   ok:true,files_present:true,installed_version:'1.2.5',runtime_verified:runtimeVerified
  }}),{advanced:false,selectedTarget:classic});
  await flush();
  assert(classicMap.root.textContent.includes('Mapster'));
  assert(classicMap.root.textContent.includes(runtimeVerified?'Loaded':'Runtime unavailable'));
  assert(!button(classicMap.root,'Unload'));
  classicMap.page.close();
 }

 let classicUnloaded=false;
 const classicActions=[];
 const classicMapManager=mount(async(path,method,body)=>{
  if(path.endsWith('/manager/action')){
   classicActions.push(body);
   classicUnloaded=body.action==='unload';
   return {ok:true,reboot_required:body.action==='install'};
  }
  return {ok:true,receiver_session,receiver:classic,mapster_inventory:classicUnloaded?
   {ok:true,files_present:false,unloaded_version:'1.2.5',load_available:true}:
   {ok:true,files_present:true,installed_version:'1.2.5',runtime_verified:true,unload_available:true}};
 },{advanced:false,selectedTarget:classic});
 await flush();
 await button(classicMapManager.root,'Unload').onclick();
 assert(classicMapManager.root.textContent.includes('Unloaded'));
 await button(classicMapManager.root,'Load 1.2.5').onclick();
 assert(classicMapManager.root.textContent.includes('Loaded'));
 assert(classicMapManager.root.textContent.includes('Restart the receiver to finish applying the Mapster startup change.'));
 assert.deepEqual(classicActions.map(a=>[a.action,a.release_id]),
  [['unload','mapster-classic-1.2.5'],['install','mapster-classic-1.2.5']]);
 assert(classicActions.every(a=>a.expected_target.device_name==='Ascent_VRX'));
 classicMapManager.page.close();

 const consolidated=mount(async()=>({ok:true,packages:[
  {id:'picker',name:'ascent-picker.zip',source:'library',kind:'unified',version:'1.2.1'},
  {id:'picker',name:'ascent-picker-bench-94ba4e3.zip',source:'library',kind:'monitor'},
  {id:'picker',name:'ascent-picker-1.2.1-bundle.zip',source:'library',kind:'receiver'}
 ],monitors:[{id:'picker',name:'ascent-picker-bench-94ba4e3.zip',url:'http://127.0.0.1:43211/'}]}),
 {advanced:false,observePackages:true});
 await flush();
 assert.equal(walk(consolidated.root).filter(node=>node.tagName==='td'&&node.textContent==='Picker').length,1);
 consolidated.page.close();

 const {boot}=require('./public_ui_render_check.cjs');const ui=boot().__ui;
 ui.state.connections={candidates:[]};ui.state.capabilities={pages:{widgetmanager:{visible:false}}};
 assert.equal(ui.pageVisible('widgetmanager'),true);
 ui.state.activeConnection={connected:true,network_target:{kind:'repeater'}};
 assert.equal(ui.pageVisible('widgetmanager'),true);
 const html=fs.readFileSync('runtime/www/index.html','utf8');
 assert(html.indexOf('data-view="widgetmanager"')<html.indexOf('id="advancedMenu"'));
 assert(html.includes('domains/widget_catalog.js'));
 console.log('Widget catalog DOM, truth, request, navigation and late-result checks passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
