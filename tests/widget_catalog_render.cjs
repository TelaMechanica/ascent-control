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
  removeAttribute(name){delete this.attrs[name];}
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
function mount(request, options={}){
 const root=new Element('section'),timers=new Map();let id=0;
 const requestWithPackages=(path,method,body)=>path.endsWith('/packages/discover')&&!options.observePackages
     ? Promise.resolve({ok:true,packages:[]})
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
 const netrunner=mount(async path=>{
  scanPaths.push(path);
  if(path.endsWith('/packages/discover'))return {ok:true,packages:[
   {id:'netrunner',version:'2.10.2',source:'downloads',name:'ascent-netrunner-2.10.2-bundle.zip',kind:'receiver',profiles:[
    {profile:'classic',version:'2.10.1',manager_release:null},
    {profile:'max',version:'2.10.2',manager_release:'netrunner-max-2.10.2'},
    {profile:'pro',version:'2.10.1',manager_release:'netrunner-pro-2.10.1'}]}]};
  return doc();
 },{advanced:false,observePackages:true,selectedReceiver:()=> 'Ascent_VRX_max_WF'});
 await flush();
 assert.deepEqual(scanPaths,['/api/widgets/packages/discover']);
 assert(!button(netrunner.root,'Check selected receiver'));
 assert(!netrunner.root.textContent.includes('Last scan completed at'));
 assert(!netrunner.root.textContent.includes('Package validation details'));
 assert.equal(walk(netrunner.root).filter(node=>node.tagName==='button'&&/scan/i.test(node.textContent)).length,1);
 assert(!netrunner.root.textContent.includes('VRX Classic'));
 assert.deepEqual(walk(netrunner.root).filter(node=>node.tagName==='th').map(cell=>cell.textContent),
   ['Name','Version','Status','Compatibility','','Name','Version','Status','']);
 assert(!walk(netrunner.root).some(node=>node.attrs['aria-label']==='Actions for NetRunner'));
 assert(netrunner.root.textContent.includes('NetRunner Receiver bundle 2.10.2 Available in Downloads Compatible'));
 assert(walk(netrunner.root).some(el=>el.textContent==='Compatible'&&el.className==='good'));
 assert(button(netrunner.root,'Import to Widgets'));assert(!button(netrunner.root,'Load'));
 netrunner.page.close();

 const duplicates=mount(async path=>path.endsWith('/packages/discover')?{ok:true,packages:[
   {id:'netrunner',kind:'receiver',name:'local-copy.zip',source:'downloads',version:'2.10.2',sha256:'a'.repeat(64)},
   {id:'netrunner',kind:'receiver',name:'library-release.zip',source:'library',version:'2.10.2',sha256:'a'.repeat(64)},
   {id:'netrunner',kind:'receiver',name:'other-build.zip',source:'downloads',version:'2.10.2',sha256:'b'.repeat(64)}
 ]}:doc(),{observePackages:true,selectedReceiver:()=> 'Ascent_VRX_max_WF'});
 await flush();
 const packageNames=walk(duplicates.root).filter(el=>el.tagName==='td'&&el.title).map(el=>el.title);
 assert.deepEqual(packageNames,['other-build.zip','library-release.zip']);
 duplicates.page.close();

 const sorting=mount(async path=>path.endsWith('/packages/discover')?{ok:true,packages:[
   {id:'picker',version:'1.10.0',source:'downloads',name:'ten.zip',kind:'receiver',profiles:[{profile:'classic'}]},
   {id:'tracker',version:'1.2.0',source:'downloads',name:'two.zip',kind:'host'},
   {id:'mapster',version:'012abcd',source:'downloads',name:'hash.zip',kind:'receiver'}
 ]}:doc(),{advanced:false,observePackages:true,selectedReceiver:()=> 'Ascent_VRX_max_WF'});
 await flush();
 const order=()=>walk(sorting.root).filter(node=>node.tagName==='tr'&&node.children[0]?.tagName==='td')
   .map(row=>row.children[0].children[0].textContent);
 assert.deepEqual(order(),['Mapster','Picker','Tracker']);
 button(sorting.root,'Version').onclick();
 assert.deepEqual(order(),['Tracker','Picker','Mapster']);
 assert.equal(walk(sorting.root).find(node=>node.tagName==='th'&&node.textContent==='Version').attrs['aria-sort'],'ascending');
 button(sorting.root,'Version').onclick();
 assert.deepEqual(order(),['Picker','Tracker','Mapster']);
 assert(sorting.root.textContent.includes('Desktop widget'));
 assert(walk(sorting.root).some(el=>el.title==='Receiver compatibility does not apply to this desktop package.'&&el.textContent==='—'));
 assert(sorting.root.textContent.includes('Unknown'));
 assert(walk(sorting.root).some(el=>el.textContent==='Unknown'&&el.title==='This package has no reviewed receiver-family declaration.'));
 assert(walk(sorting.root).some(el=>el.textContent==='Incompatible'&&el.className==='bad'));
 sorting.page.close();

 for(const advanced of [false,true]){
  const bundle=mount(async path=>path.endsWith('/packages/discover')?{ok:true,packages:[
    {id:'netrunner',version:'2.10.2',source:'library',name:'bundle.zip',kind:'receiver',
      profiles:[{profile:'classic'},{profile:'max',manager_release:'netrunner-max-2.10.2'}]},
    {id:'netrunner',version:'2.10.2',source:'library',name:'netrunner-max-2.10.2.zip',kind:'receiver',
      profiles:[{profile:'max'}]}
  ]}:doc(),{advanced,observePackages:true,selectedReceiver:()=> 'Ascent_VRX_max_WF'});
  await flush();
  assert.equal(walk(bundle.root).filter(el=>el.title==='netrunner-max-2.10.2.zip').length,advanced?1:0);
  assert(bundle.root.textContent.includes('Receiver bundle'));
  bundle.page.close();
 }

 let imported=false, mutation=null, selectedSerial="0123", receiverWidgets, newBundle=false, removedFromLibrary=false, statusUnavailable=false;
 const managed=mount(async(path,method,body)=>{
   if(path.endsWith('/packages/discover'))return {ok:true,packages:removedFromLibrary?[]:[
     {id:'netrunner',kind:'receiver',source:imported?'library':'downloads',name:'bundle.zip',
       version:'2.10.2',profiles:[{profile:'max',manager_release:'netrunner-max-2.10.2'}]},
     ...(newBundle?[{id:'netrunner',kind:'receiver',source:'library',name:'new-bundle.zip',
       version:'2.10.3',profiles:[{profile:'max',manager_release:'netrunner-max-2.10.3'}]}]:[])]};
   if(path.endsWith('/packages/import')){imported=true;return {ok:true};}
   if(path==='/api/widgets/manager')return statusUnavailable?{ok:false,error:'DEVICE_BUSY'}:{ok:true,receiver:{device_name:'Ascent_VRX_max_WF',serial_number:selectedSerial},
     installed_version:mutation&&mutation.action!=='unload'?mutation.release_id.split('-').at(-1):null,
     files_present:!!mutation&&mutation.action!=='unload',
     release_archives:[{id:'netrunner-max-2.10.2',version:'2.10.2',state:'verified'},
       ...(newBundle?[{id:'netrunner-max-2.10.3',version:'2.10.3',state:'verified'}]:[])],
     available_releases:mutation?
       (mutation.action==='install'&&newBundle?[{id:'netrunner-max-2.10.3',version:'2.10.3',action:'update'}]:
        mutation.action==='update'?[{id:'netrunner-max-2.10.3',version:'2.10.3',action:'unload'}]:[]):
       [{id:'netrunner-max-2.10.2',version:'2.10.2',action:'install'}]};
   if(path==='/api/widgets/manager/action'){mutation=body;return {ok:true};}
   return doc();
 },{advanced:false,observePackages:true,receiverActions:true,selectedReceiver:()=> 'Ascent_VRX_max_WF',
   selectedTarget:{model:'Ascent_VRX_max_WF',serial_number:'0123'},
   onLoadedWidgets:value=>{if(value.receiverWidgets)receiverWidgets=value.receiverWidgets;}});
 await flush();
 const widgetTable=label=>walk(managed.root).find(el=>el.tagName==='table'&&el.attrs['aria-label']===label);
 const widths=table=>walk(table).filter(el=>el.tagName==='col').map(el=>el.style.width);
 assert.deepEqual(widths(widgetTable('PC packages')),widths(widgetTable('VRX widgets')));
 assert.equal(widths(widgetTable('VRX widgets')).length,5);
 assert(button(widgetTable('PC packages'),'Import to Widgets'));
 assert(!button(widgetTable('VRX widgets'),'Load'));
 await button(widgetTable('PC packages'),'Import to Widgets').onclick();
 assert(!button(widgetTable('PC packages'),'Import to Widgets'));
 const libraryGear=walk(widgetTable('VRX widgets')).find(el=>el.tagName==='button'&&el.attrs['aria-label']==='Actions for NetRunner');
 assert(libraryGear.attrs.popovertarget);
 const panel=walk(widgetTable('VRX widgets')).find(el=>el.id===libraryGear.attrs.popovertarget);
 assert.equal(panel.attrs.popover,'auto');
 const load=button(panel,'Load');
 assert(load);
 selectedSerial='9999';
 await load.onclick();
 assert.equal(mutation,null);
 assert(!button(managed.root,'Install 2.10.2'));
 selectedSerial='0123';
 await load.onclick();
 assert.equal(mutation.release_id,'netrunner-max-2.10.2');
 assert.equal(mutation.expected_target.serial_number,'0123');
 assert(walk(widgetTable('VRX widgets')).some(el=>el.textContent==='Loaded'&&el.className==='good'));
 assert(!button(panel,'Load'));
 assert(walk(panel).some(el=>!el.hidden&&el.textContent==='Unload is unavailable in this build.'));
 assert.equal(receiverWidgets[0].version,'2.10.2');
 assert.equal(receiverWidgets[0].serial,'0123');
 await button(managed.root,'Scan for widgets').onclick();
 assert(walk(widgetTable('VRX widgets')).some(el=>el.textContent==='Loaded'&&el.className==='good'));
 assert(!walk(widgetTable('VRX widgets')).some(el=>el.tagName==='th'&&el.textContent==='Compatibility'));
 assert.equal(walk(widgetTable('VRX widgets')).find(el=>el.textContent==='Loaded'&&el.tagName==='td').colSpan,2);
 newBundle=true;
 await button(managed.root,'Scan for widgets').onclick();
 const loadedRow=walk(widgetTable('VRX widgets')).find(el=>el.tagName==='tr'&&el.textContent.includes('Loaded'));
 const update=button(loadedRow,'Update to 2.10.3');
 assert(update);
 await update.onclick();
 assert.equal(mutation.action,'update');
 assert.equal(receiverWidgets[0].version,'2.10.3');
 removedFromLibrary=true;
 await button(managed.root,'Scan for widgets').onclick();
 assert(walk(widgetTable('VRX widgets')).some(el=>el.textContent==='Loaded'&&el.className==='good'));
 assert.equal(receiverWidgets[0].version,'2.10.3');
 await button(widgetTable('VRX widgets'),'Unload').onclick();
 assert.equal(mutation.action,'unload');
 assert.equal(mutation.expected_target.serial_number,'0123');
 assert.deepEqual(receiverWidgets,[]);
 assert(managed.root.textContent.includes('Unloaded from receiver 0123.'));
 assert(walk(widgetTable('VRX widgets')).some(el=>el.textContent==='Unloaded'&&el.className==='bad'));
 removedFromLibrary=false;
 statusUnavailable=true;
 await button(managed.root,'Scan for widgets').onclick();
 assert(walk(widgetTable('VRX widgets')).some(el=>el.textContent==='Status unavailable'));
 assert(!button(widgetTable('VRX widgets'),'Load'));
 let pickerRemoved=false,pickerRows=[],pickerMutation=null;
 let pendingPickerMutation=null,pickerActionsSettled=0;
 const pickerTarget={device_name:'Ascent_VRX_max_WF',serial_number:'0123'};
 const pickerManager=mount(async(path,method,body)=>{
   if(path.endsWith('/packages/discover'))return {ok:true,packages:[{id:'picker',kind:'receiver',
     name:'picker-bundle.zip',version:'1.2.1',source:'library',profiles:[{profile:'max'}]}]};
   if(path==='/api/widgets/manager')return {ok:true,receiver:pickerTarget,release_archives:[],
     widget_providers:[{ok:true,id:'picker',receiver:pickerTarget,installed_version:pickerRemoved?null:'1.2.1',
       release_id:'picker-max-1.2.1',can_unload:!pickerRemoved,can_load:pickerRemoved,load_version:'1.2.1',
       unloaded_version:pickerRemoved?'1.2.1':null,files_present:!pickerRemoved}]};
   if(path==='/api/widgets/manager/action'){
     pickerMutation=body;
     pickerRemoved=body.action==='unload';
     if(pendingPickerMutation)await pendingPickerMutation;
     return {ok:true};
   }
   return doc();
 },{observePackages:true,receiverActions:true,selectedReceiver:()=>pickerTarget.device_name,
   selectedTarget:{model:pickerTarget.device_name,serial_number:pickerTarget.serial_number},
   onLoadedWidgets:value=>{if(value.receiverWidgets)pickerRows=value.receiverWidgets;},
   onReceiverActionSettled:()=>{pickerActionsSettled++;}});
 await flush();
 assert.equal(pickerRows[0].id,'picker');
 await button(pickerManager.root,'Unload').onclick();
 assert.equal(pickerMutation.widget_id,'picker');
 assert.equal(pickerMutation.release_id,'picker-max-1.2.1');
 assert.equal(pickerMutation.expected_target.serial_number,'0123');
 assert.deepEqual(pickerRows,[]);
 assert(walk(pickerManager.root).some(el=>el.textContent==='Unloaded'&&el.className==='bad'));
 await button(pickerManager.root,'Load').onclick();
 assert.equal(pickerMutation.action,'install');
 assert.equal(pickerMutation.release_id,'picker-max-1.2.1');
 assert.equal(pickerRows[0].id,'picker');
 assert(pickerManager.root.textContent.includes('Picker loaded on receiver 0123.'));
 let settlePicker;
 pendingPickerMutation=new Promise(resolve=>{settlePicker=resolve;});
 const leavingPage=button(pickerManager.root,'Unload').onclick();
 await flush();
 assert.equal(pickerMutation.action,'unload');
 pickerManager.page.close();
 settlePicker();
 await leavingPage;
 assert.equal(pickerActionsSettled,1);

 const receiverNav=ctx.AscentWidgetCatalog.receiverNavigation;
 const selected={model:pickerTarget.device_name,serial_number:'0123'};
 const inventory={ok:true,receiver:pickerTarget,release_archives:[],widget_providers:[
   {id:'picker',ok:true,installed_version:'1.2.1',receiver:pickerTarget,runtime_active:false},
   {id:'mapster',ok:true,installed_version:'1.2.2',receiver:{...pickerTarget,serial_number:'other'}}]};
 assert.deepEqual(Array.from(receiverNav(inventory,selected)),[]);
 inventory.widget_providers[0].runtime_active=true;
 assert.equal(receiverNav(inventory,selected)[0].id,'picker');
 assert.deepEqual(Array.from(receiverNav(inventory,{...selected,serial_number:'other'})),[]);

 const disconnected=mount(async path=>path.endsWith('/packages/discover')?{ok:true,packages:[
   {id:'netrunner',kind:'receiver',source:'library',name:'bundle.zip',version:'2.10.2'},
   {id:'tracker',kind:'host',source:'downloads',name:'tracker.zip',version:'0.1.3'}
 ]}:doc(),{advanced:false,observePackages:true});
 await flush();
 assert(!walk(disconnected.root).some(el=>el.attrs['aria-label']==='VRX widgets'));
 assert(button(disconnected.root,'Import to Widgets'));
 assert(disconnected.root.textContent.includes('Connect a VRX to manage its widgets.'));
 disconnected.page.close();
 managed.page.close();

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
 await button(preview.root,'Open desktop view').onclick();
 assert(!preview.root.textContent.includes(text));
 assert.equal(navigation.declarative[0].text,text);
 assert(!walk(preview.root).some(node=>node.tagName==='img'));
 assert(!button(preview.root,'Open desktop view'));
 await button(preview.root,'Close desktop view').onclick();
 assert(!preview.root.textContent.includes(text));assert(button(preview.root,'Open desktop view'));
 assert.equal(navigation.declarative.length,0);
 assert(preview.root.textContent.includes('Imported'));
 preview.page.close();

 let trackerLoaded=false;
 const trackerName='ascent-tracker-standalone-0.1.3.zip';
 const tracker=mount(async(path,method,body)=>{
  const item={name:trackerName,id:'tracker',version:'0.1.3',kind:'host'};
  if(path.endsWith('/packages/load')){assert.equal(body.name,trackerName);trackerLoaded=true;return {ok:true};}
  if(path.endsWith('/packages/unload')){assert.deepEqual(Object.keys(body),[]);trackerLoaded=false;return {ok:true};}
  return {ok:true,packages:[{...item,source:'downloads'},{...item,source:'library'}],
    tracker:{loaded:trackerLoaded,name:trackerName,url:'http://127.0.0.1:43210/'}};
 },{advanced:false,observePackages:true});
 await flush();
 const gears=()=>walk(tracker.root).filter(node=>node.attrs['aria-label']==='Actions for Tracker');
 assert.equal(gears().length,0);
 assert(!button(tracker.root,'Import to Widgets'));
 assert(tracker.root.textContent.includes('Tracker Desktop widget 0.1.3 Imported'));
 await button(tracker.root,'Open desktop view').onclick();
 assert.equal(gears().length,0);
 assert(walk(tracker.root).some(node=>node.tagName==='a'&&node.href==='http://127.0.0.1:43210/'));
 assert(tracker.root.textContent.includes('Tracker Desktop widget 0.1.3 Imported · View open'));
 await button(tracker.root,'Close desktop view').onclick();
 assert(tracker.root.textContent.includes('Tracker Desktop widget 0.1.3 Imported'));
 tracker.page.close();


 let monitorLoaded=false,monitorNavigation;
 const monitorName='ascent-picker-bench-e37f654.zip';
 const monitor=mount(async(path,method,body)=>{
  if(path.endsWith('/packages/load')){assert.equal(body.name,monitorName);monitorLoaded=true;return {ok:true};}
  if(path.endsWith('/packages/unload')){assert.equal(body.name,monitorName);monitorLoaded=false;return {ok:true};}
  return {ok:true,packages:[{name:monitorName,id:'picker',version:'e37f654',kind:'monitor',source:'library'}],
   monitors:monitorLoaded?[{id:'picker',name:monitorName,build:'e37f654',url:'http://127.0.0.1:43211/'}]:[]};
 },{advanced:false,observePackages:true,onLoadedWidgets:value=>{monitorNavigation=value;}});
 await flush();
 assert(!monitorNavigation.monitors.length);
 assert(monitor.root.textContent.includes('Picker Desktop widget — Imported'));
 await button(monitor.root,'Open desktop view').onclick();
 assert.equal(monitorNavigation.monitors[0].id,'picker');
 assert(walk(monitor.root).some(node=>node.tagName==='a'&&node.href==='http://127.0.0.1:43211/'));
 await button(monitor.root,'Close desktop view').onclick();
 assert(!monitorNavigation.monitors.length);
 monitor.page.close();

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
