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
 const widgets={netrunner:{operations:{},receiver_payload_version:report.installed_version??null,
  receiver_state:report.installed_version?'present':report.files_present===false?'absent':'unknown'}};
 function offer(widget,action,release_id,receiver_payload_version){
  widgets[widget]??={operations:{}};
  widgets[widget].operations[action]={available:true,offers:[{release_id,receiver_payload_version}]};
 }
 for(const item of report.available_releases??[])
  offer('netrunner',item.action==='install'?'load':item.action,item.id,item.version);
 const picker=report.picker_inventory;
 if(picker)widgets.picker={page_source:'receiver',operations:{},receiver_payload_version:picker.version??null,
  receiver_state:({Loaded:'running',Absent:'absent','Runtime unavailable':'runtime_unavailable'})[picker.state]??'unknown'};
 if(picker?.state==='Absent'&&picker.load_available)offer('picker','load','picker-max-1.2.1','1.2.1');
 if(['Loaded','Runtime unavailable'].includes(picker?.state)&&picker.version==='1.2.1')
  offer('picker','unload','picker-max-1.2.1',picker.version);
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
   ['Name','Version','Status','']);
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
 await button(monitor.root,'Load desktop view').onclick();
 assert.equal(monitorNavigation.monitors[0].id,'picker');
 assert(!walk(monitor.root).some(node=>node.tagName==='a'&&node.href==='http://127.0.0.1:43211/'));
 await button(monitor.root,'Open desktop view').onclick();
 assert.equal(openedMonitor,'picker');
 assert(!button(monitor.root,'Unload'));
 await button(monitor.root,'Close desktop view').onclick();
 assert(!monitorNavigation.monitors.length);
 monitor.page.close();

 const bootId='12345678-1234-1234-1234-123456789abc';
 const receiver_session={receiver_id:'fixture-id',boot_id:bootId};
 const receiver={device_id:'fixture-id',device_name:'Ascent_VRX_max_WF',serial_number:'fixture',hardware:'fixture',firmware:'fixture'};
 const lifecycleWidgets=mount(async()=>({ok:true,receiver_session,receiver,installed_version:'2.10.2',
  available_releases:[{id:'old-unload',version:'2.10.2',action:'unload'}],
  lifecycle:{schema:'ascent.widget.lifecycle.v1',receiver,widgets:{netrunner:{receiver_state:'present',receiver_payload_version:'2.10.2',operations:{
   unload:{available:false,offers:[]},update:{available:true,offers:[
    {release_id:'reviewed-update',receiver_payload_version:'2.10.3'}]}
  }}}}}),{advanced:false,selectedTarget:receiver});
 await flush();
 assert(!button(lifecycleWidgets.root,'Unload'));
 assert(button(lifecycleWidgets.root,'Update 2.10.3'));
 lifecycleWidgets.page.close();
 const offeredActions={netrunner:{receiver_state:'present',receiver_payload_version:'2.10.2',
  operations:{unload:{available:true,offers:[{release_id:'reviewed-unload',receiver_payload_version:'2.10.2'}]}}},
  picker:{page_source:'receiver',receiver_state:'running',receiver_payload_version:'1.2.1',
   operations:{show:{available:true,offers:[{release_id:'reviewed-overlay',receiver_payload_version:'1.2.1'}]}}}};
 const bound={schema:'ascent.widget.lifecycle.v1',receiver,receiver_session,widgets:offeredActions};
 const verified={ok:true,receiver,receiver_session,lifecycle:bound};
 const {boundWidgets}=ctx.AscentWidgetCatalog;
 assert.strictEqual(boundWidgets(verified),offeredActions);
 for(const invalid of [null,{...verified,ok:false},{...verified,receiver_session:null},
  {...verified,receiver_session:{...receiver_session,receiver_id:'other-id'}},
  {...verified,lifecycle:{...bound,schema:'another-schema'}},
  {...verified,lifecycle:{...bound,widgets:[]}},
  {...verified,lifecycle:{...bound,receiver:{...receiver,device_name:'another-model'}}},
  {...verified,lifecycle:{...bound,receiver:{...receiver,hardware:'another-board'}}},
  {...verified,lifecycle:{...bound,receiver:{...receiver,firmware:'another-version'}}}])
  assert.strictEqual(boundWidgets(invalid),null);
 const invalidSession={receiver_id:receiver.device_id,boot_id:'malformed'};
 assert.strictEqual(boundWidgets({...verified,receiver_session:invalidSession,
  lifecycle:{...bound,receiver_session:invalidSession}}),null);
 for(const lifecycle of [null,{...bound,receiver:{...receiver,serial_number:'another-unit'}},
  {...bound,receiver:{...receiver,device_id:'another-id'}},
  {...bound,receiver_session:{...receiver_session,receiver_id:'another-id'}},
  {...bound,receiver_session:{...receiver_session,boot_id:'87654321-1234-1234-1234-123456789abc'}}]){
  const view=mount(async()=>({ok:true,receiver,receiver_session,lifecycle,installed_version:'2.10.2',
   files_present:true,picker_inventory:{state:'Loaded',version:'1.2.1',visible:false},
   available_releases:[{id:'old-unload',version:'2.10.2',action:'unload'}]}),
   {advanced:false,selectedTarget:receiver});
  await flush();
  const row=walk(view.root).find(node=>node.tagName==='tr'&&node.textContent.startsWith('NetRunner'));
  assert(row?.textContent.includes('Unknown'));
  assert(!button(view.root,'Unload'));
  assert(!button(view.root,'Show overlay'));
  assert(!walk(view.root).some(node=>node.tagName==='tr'&&node.textContent.startsWith('Picker')));
  view.page.close();
 }

 for(const scenario of ['removed','unconfirmed','wrong receiver','restarted']){
  let action,removed=false,rebooted=false;
  const widgets=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert.equal(method,'POST');action=body;removed=scenario==='removed';return {ok:true};
   }
   const session=rebooted||(action&&scenario==='restarted')
     ? {...receiver_session,boot_id:'87654321-1234-1234-1234-123456789abc'} : receiver_session;
   return {ok:true,receiver_session:session,receiver:scenario==='wrong receiver'?{...receiver,serial_number:'other'}:receiver,
    installed_version:removed?null:'2.10.2',files_present:!removed,
    available_releases:removed?[]:[{id:'netrunner-max-2.10.2',version:'2.10.2',action:'unload'}]};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  if(scenario==='wrong receiver'){
   assert(!button(widgets.root,'Unload'));
   assert(widgets.root.textContent.includes('Could not verify widgets on the selected receiver.'));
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
   if(removed){
    rebooted=true;
    await button(widgets.root,'Scan for widgets').onclick();
    assert(!walk(widgets.root).some(node=>node.textContent==='Unloaded'));
   }
  }
  widgets.page.close();
 }

 for(const state of ['Loaded','Runtime unavailable','Unknown']){
  const pickerWidgets=mount(async()=>({ok:true,receiver_session,receiver,
   picker_inventory:{state,version:'1.2.1'}}),{advanced:false,selectedTarget:receiver});
  await flush();
  assert(walk(pickerWidgets.root).some(node=>node.textContent==='Picker'));
  assert(walk(pickerWidgets.root).some(node=>node.textContent===state));
  pickerWidgets.page.close();
 }

 const pickerStatus=(page,receiverState)=>({page_source:page,receiver_state:receiverState,
  receiver_payload_version:'bound-version',operations:{load:{available:true,offers:[
   {release_id:'bound-picker-package',receiver_payload_version:'offered-version'}]}}});
 for(const [page,receiverState,label,version] of [
  ['receiver','running','Loaded','bound-version'],['receiver','runtime_unavailable','Runtime unavailable','bound-version'],
  ['receiver','unknown','Unknown','—'],['receiver','absent','Imported','offered-version'],['local_preview','running',null,null],
 ]){
  const manager=mount(async()=>({ok:true,receiver,receiver_session,
   picker_inventory:{state:'Loaded',version:'unbound-version'},
   lifecycle:{...bound,widgets:{picker:pickerStatus(page,receiverState)}}}),{advanced:false,selectedTarget:receiver});
  await flush();
  const row=walk(manager.root).find(node=>node.tagName==='tr'&&node.textContent.startsWith('Picker'));
  if(label){assert.equal(row.children[1].textContent,version);assert.equal(row.children[2].textContent,label);}
  else assert(!row);
  if(!label||label==='Unknown')assert(!button(manager.root,'Load offered-version'));
  manager.page.close();
 }

 for(const finalState of ['Absent','Unknown']){
  let action,rebooted=false;
  const pickerWidgets=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert.equal(method,'POST');
    action=body;
    return {ok:true};
   }
   const session=rebooted?{...receiver_session,boot_id:'87654321-1234-1234-1234-123456789abc'}:receiver_session;
   return {ok:true,receiver_session:session,receiver,picker_inventory:action?{state:finalState}:{state:'Loaded',version:'1.2.1'}};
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
  if(finalState==='Absent'){
   rebooted=true;
   await button(pickerWidgets.root,'Scan for widgets').onclick();
   assert(!walk(pickerWidgets.root).some(node=>node.textContent==='Unloaded'));
  }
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
  const action=pickerVisible?'hide':'show';
  return {ok:true,receiver_session,receiver,picker_inventory:{state:'Loaded',version:'fixture-version',visible:pickerVisible},
   lifecycle:{...bound,widgets:{picker:{page_source:'receiver',receiver_state:'running',receiver_payload_version:'fixture-version',operations:{[action]:{available:true,offers:[
    {release_id:'reviewed-overlay',receiver_payload_version:'fixture-version'}]}}}}}};
 },{advanced:false,selectedTarget:receiver});
 await flush();
 await button(visibility.root,'Hide overlay').onclick();
 assert.equal(visibilityAction.action,'hide');
 assert.equal(visibilityAction.expected_target.serial_number,receiver.serial_number);
 assert.equal(visibilityAction.release_id,'reviewed-overlay');
 assert.equal(visibilityAction.expected_boot_id,bootId);
 assert(button(visibility.root,'Show overlay'));
 await button(visibility.root,'Show overlay').onclick();
 assert.equal(visibilityAction.action,'show');
 assert(button(visibility.root,'Hide overlay'));
 visibility.page.close();

 failed.page.close();

 const classic={...receiver,device_name:'Ascent_VRX'};
 for(const [state,rawHandoff] of [['present',false],['unknown',true]]){
  const classicWidgets=mount(async()=>({ok:true,receiver_session,receiver:classic,
   installed_version:null,classic_handoff_verified:rawHandoff,available_releases:[],
   release_archives:[{state:'verified',version:'fixture-local-version'}],
   lifecycle:{...bound,receiver:classic,widgets:{netrunner:{receiver_state:state,receiver_payload_version:null,operations:{}}}}}),
   {advanced:false,selectedTarget:classic});
  await flush();
  assert.equal(walk(classicWidgets.root).some(node=>node.textContent==='Loaded'&&node.className==='good'),state==='present');
  const row=walk(classicWidgets.root).find(node=>node.tagName==='tr'&&node.textContent.startsWith('NetRunner'));
  assert.equal(row.textContent.includes('fixture-local-version'),state!=='present');
  assert(!button(classicWidgets.root,'Unload'));
  classicWidgets.page.close();
 }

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
