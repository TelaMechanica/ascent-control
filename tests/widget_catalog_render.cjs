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
 if(picker?.state==='Absent'&&picker.load_available)offer('picker','load','picker-max-1.2.9','1.2.9');
 if(['Loaded','Runtime unavailable'].includes(picker?.state)&&['1.2.1','1.2.9'].includes(picker.version))
  offer('picker','unload','picker-max-'+picker.version,picker.version);
 if(picker?.state==='Loaded'&&picker.version==='1.2.1'&&picker.load_available)
  offer('picker','update','picker-max-1.2.9','1.2.9');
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
     : path.endsWith('/widgets/manager/status')
       ? Promise.resolve(request(path,method,body)).then(managerReport)
       : request(path,method,body);
 const page=ctx.AscentWidgetCatalog.mount({root,document,request:requestWithPackages,advanced:true,...options,
   schedule:callback=>{const token=++id;timers.set(token,callback);return token;},cancel:token=>timers.delete(token)});
 return {root,timers,page};
}
(async()=>{
 {
  const sync=ctx.AscentWidgetCatalog.syncDownloads;
  const pkg=name=>({source:'downloads',name,sha256:'a'.repeat(64)});
  const plan=['first.zip','second.zip','third.zip'].map(pkg);
  const writes=[];let scans=0;
  const request=async(path,method,body)=>{
   if(method==='GET'){
    assert.strictEqual(path,'/api/widgets/packages/discover');
    return ++scans===1?{ok:true,automatic_imports:plan}:
     {ok:true,packages:[{...plan[1],source:'library'}],automatic_imports:[]};
   }
   writes.push({path,method,...body});
   if(body.name==='first.zip')throw Error('download changed');
   return {ok:true};
  };
  const startup=sync(request);
  assert.strictEqual(sync(request),startup);
  const result=await startup;
  assert.deepStrictEqual(writes,plan.map(p=>({path:'/api/widgets/packages/import',method:'POST',...p})));
  assert.deepStrictEqual([...result.autoFailed],['first.zip','third.zip']);
  assert.strictEqual(result.autoImported,1);
  await sync(request);
  assert.strictEqual(scans,3);
  assert.strictEqual(writes.length,3);
 }
 if(process.argv[2]==='--mapster-import'){
  const {pkg,before,done,ready,changed}=JSON.parse(fs.readFileSync(0,'utf8'));
  for(const next of [ready,changed,before]){
   let imports=0,writes=0;
   const view=mount(async(path,method,body)=>{
    if(path.endsWith('/discover'))return {ok:true,packages:imports?[pkg,{...pkg,source:'library'}]:[pkg]};
    if(path.endsWith('/import')){
     assert.equal(body.sha256,pkg.sha256);assert.equal(body.name,pkg.name);
     imports++;return {ok:true};
    }
    if(path.endsWith('/action')){
     writes++;assert.equal(imports,1);assert.equal(next,ready);assert.equal(method,'POST');
     assert.equal(body.widget_id,'mapster');assert.equal(body.action,'update');
     assert.equal(body.release_id,'mapster-max-'+pkg.version);
     assert.equal(body.expected_selection_epoch,before.selection_epoch);
     assert.equal(body.expected_boot_id,before.receiver_session.boot_id);
     return {ok:true};
    }
    assert(path.endsWith('/manager/status'));
    return writes?done:imports?next:before;
   },{advanced:false,observePackages:true,selectedTarget:before.receiver});
   await flush();
   const upgrade=button(view.root,'Import and upgrade to '+pkg.version);
   assert(upgrade);await upgrade.onclick();await flush();
   assert.equal(imports,1);assert.equal(writes,next===ready?1:0);
   assert(view.root.textContent.includes(writes?'Widget status verified.':'VRX unchanged'));
   view.page.close();
  }
  process.stdout.write('verified');return;
 }
 if(process.argv[2]==='--vision-recover'){
  const scenarios=JSON.parse(fs.readFileSync(0,'utf8')),actions=[];
  for(const [before,after,expected,valid,missing] of scenarios){
    const writes=[];
    let snapshot=missing||before;
    const view=mount(async(path,method,body)=>{
      if(path.endsWith('/manager/action')){
        assert.equal(method,'POST');writes.push(body);return {ok:true};
      }
      assert.equal(path,'/api/widgets/manager/status');
      return writes.length?after:snapshot;
    },{advanced:false,selectedTarget:before.receiver});
    await flush();
    const row=before.lifecycle.widgets.outline;
    const interrupted=row.receiver_state==='interrupted';
    if(missing){
      assert(view.root.textContent.includes('Display host unavailable. Scan again when it returns.'));
      assert(!button(view.root,'Resume interrupted update')&&!button(view.root,'Resume '+expected));
      assert(!button(view.root,'Unload'));
      snapshot=before;
      await button(view.root,'Scan for widgets').onclick();await flush();
      assert.equal(writes.length,0);
    }
    if(interrupted)assert(!button(view.root,'Resume '+expected));
    const resume=button(view.root,interrupted?
      (row.receiver_payload_version?'Resume interrupted update':'Discard incomplete install'):'Resume '+expected);
    assert(resume,view.root.textContent);
    assert(!button(view.root,'Show overlay')&&!button(view.root,'Hide overlay'));
    if(before.lifecycle.widgets.outline.receiver_state==='interrupted'){
      assert(!button(view.root,'Unload'));
    }
    await resume.onclick();await flush();
    assert.equal(writes.length,1);
    assert.equal(writes[0].action,'recover');
    assert(view.root.textContent.includes(valid?'Widget status verified.':
      'The receiver did not confirm the requested visual service state.'),view.root.textContent);
    const result=after.lifecycle.widgets.outline;
    if(valid&&result.receiver_payload_version){
      assert(view.root.textContent.includes(result.receiver_payload_version));
    }
    actions.push(writes[0]);
    view.page.close();
  }
  process.stdout.write(JSON.stringify(actions));
  return;
 }
 if(process.argv[2]==='--vision-host'){
  const snapshots=JSON.parse(fs.readFileSync(0,'utf8')),actions=[];
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert.equal(method,'POST');actions.push(body);return {ok:true};
   }
   assert.equal(path,'/api/widgets/manager/status');
   return snapshots[actions.length];
  },{advanced:false,selectedTarget:snapshots[0].receiver});
  await flush();
  for(const label of ['Load 0.1.0','Hide overlay','Show overlay','Unload']){
   assert(view.root.textContent.includes('OUTLINE'),view.root.textContent);
   const control=button(view.root,label);
   assert(control,'Missing visual widget offer '+label+': '+view.root.textContent);
   assert.equal(button(view.root,label==='Show overlay'?'Hide overlay':'Show overlay'),undefined);
   await control.onclick();await flush();
   assert(view.root.textContent.includes('Widget status verified.'),view.root.textContent);
  }
  assert(button(view.root,'Load 0.1.0'));
  view.page.close();
  process.stdout.write(JSON.stringify(actions));
  return;
 }
 if(process.argv[2]==='--mapster-host'){
  const snapshots=JSON.parse(fs.readFileSync(0,'utf8')),actions=[];
  const version=snapshots[1].lifecycle.widgets.mapster.receiver_payload_version;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert.equal(method,'POST');actions.push(body);return {ok:true};
   }
   assert.equal(path,'/api/widgets/manager/status');
   return snapshots[actions.length];
  },{advanced:false,selectedTarget:snapshots[0].receiver});
  await flush();
  for(const label of ['Upgrade '+version,'Unload','Load '+version]){
   const control=button(view.root,label);
   assert(control,'Missing host offer for Mapster '+label);
   await control.onclick();await flush();
   assert(view.root.textContent.includes('Widget status verified.'));
  }
  view.page.close();
  process.stdout.write(JSON.stringify(actions));
  return;
 }
 {
  const writes=[],name='ascent-picker-1.2.12.zip',fingerprint='SHA256:'+'a'.repeat(43);
  const view=mount(async(path,method,body)=>{
   if(!path.endsWith('-update'))return doc('COMPLETE',blank());
   writes.push({path,body});
   return {ok:true,name,fingerprint,sha256:'b'.repeat(64),catalog_sha256:'c'.repeat(64),
           provider_sha256:'d'.repeat(64),receiver_sha256:'e'.repeat(64),receiver_version:'1.2.1',
           approved:path.endsWith('approve-update')};
  });
  await flush();
  const input=label=>walk(view.root).find(el=>el.attrs['aria-label']===label);
  const file=input('ZIP filename'),pin=input('Trusted publisher fingerprint (SHA256)');
  const check=button(view.root,'Verify update'),approve=button(view.root,'Approve update');
  file.value=name;pin.value=fingerprint;
  assert(approve.hidden);
  await check.onclick();
  assert(!approve.hidden);
  assert(view.root.textContent.includes('Desktop provider dddddddddd'));
  assert(view.root.textContent.includes('VRX component 1.2.1 (eeeeeeeeee)'));
  file.oninput();
  await approve.onclick();
  assert(approve.hidden&&writes.length===1);
  await check.onclick();
  await approve.onclick();
  assert.equal(writes.length,3);
  assert.equal(writes[2].path,'/api/widgets/packages/approve-update');
  assert.equal(writes[2].body.confirmed,true);
  assert.equal(writes[2].body.sha256,'b'.repeat(64));
  assert.equal(writes[2].body.catalog_sha256,'c'.repeat(64));
  assert(view.root.textContent.includes('Restart Ascent Control'));
  view.page.close();
 }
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
   ['Widget','Package version','Location','Library status','','Widget','Imported version','VRX version','VRX status','']);
 assert(netrunner.root.textContent.includes('NetRunner 2.10.2 Downloads ON DISK ONLY'));
 const importButton=walk(netrunner.root).find(node=>node.attrs['aria-label']==='Import NetRunner');
 assert.equal(importButton.textContent,'IMPORT');
 assert(!importButton.attrs.popovertarget);
 assert(!button(netrunner.root,'Load'));
 await importButton.onclick();
 assert.equal(scanPaths.filter(path=>path.endsWith('/packages/import')).length,1);
 netrunner.page.close();

 const sha256='a'.repeat(64);
 const text='<img src=x onerror=synthetic()>';
 const unverified=mount(async()=>doc(),{advanced:false,connected:true});
 await flush();
 assert(unverified.root.textContent.includes('VRX STATUS UNKNOWN'));
 assert(!unverified.root.textContent.includes('DISCONNECTED'));
 unverified.page.close();
 const packages=[
  {source:'library',name:'fixture.zip',id:'fixture',version:'0.1.0',kind:'preview',sha256},
  {source:'library',name:'tracker.zip',id:'tracker',version:'0.1.5',kind:'host'},
  {source:'downloads',name:'tracker.zip',id:'tracker',version:'0.1.5',kind:'host'},
  {source:'library',name:'picker.zip',id:'picker',version:'1.2.7',kind:'monitor'}
 ];
 let navigation;
 const writes=[];
 const catalog=mount(async(path,method)=>{
   if(method==='POST')writes.push(path);
   if(path.endsWith('/packages/discover'))return {ok:true,packages,
    declarative:[{...packages[0],display_name:'Fixture',text}],
    tracker:{loaded:true,name:'tracker.zip',url:'http://127.0.0.1:43210/'},
    monitors:[{id:'picker',name:'picker.zip',url:'http://127.0.0.1:43211/'}]};
   return doc();
 },{advanced:false,observePackages:true,onLoadedWidgets:value=>{navigation=value;}});
 await flush();
 assert.equal(walk(catalog.root).filter(n=>n.tagName==='table').length,2);
 assert.deepEqual(walk(catalog.root).filter(n=>n.tagName==='h3').map(n=>n.textContent),['WIDGET PACKAGES','WIDGET STATUS']);
 assert(catalog.root.textContent.includes('VRX DISCONNECTED'));
 assert(walk(catalog.root).some(node=>node.tagName==='tr'&&node.textContent.includes('fixture')&&
  node.textContent.includes('Desktop only')));
 assert.equal(walk(catalog.root).filter(n=>n.tagName==='td'&&n.textContent==='IMPORTED').length,3);
 assert(!/PC widget tools|Open Tracker|Close Tracker|desktop view|preview|127\.0\.0\.1/i.test(catalog.root.textContent));
 assert(!catalog.root.textContent.includes(text));
 assert(!walk(catalog.root).some(n=>n.tagName==='img'));
 assert.equal(navigation.declarative[0].text,text);
 assert.equal(navigation.tracker.name,'tracker.zip');
 assert.equal(navigation.monitors[0].id,'picker');
 assert.deepEqual(writes,[]);
 catalog.page.close();

 const bootId='12345678-1234-1234-1234-123456789abc';
 const receiver_session={receiver_id:'fixture-id',boot_id:bootId};
 const receiver={device_id:'fixture-id',device_name:'Ascent_VRX_max_WF',serial_number:'fixture',hardware:'fixture',firmware:'fixture'};
 {
  const evidence={manifest_verified:true,startup_present:true,mirror_matches:true,
    independent_picker_present:false,mapster_receipt_present:false,
    engine:'legacy_path',bridge:'legacy_path',picker:'legacy_path'};
  const shared={schema:'ascent.legacy-max.v1',state:'legacy',reason:'LEGACY_SHARED_LAYOUT',
    recovery_allowed:false,evidence};
  const response={ok:true,receiver,receiver_session,selection_epoch:3,installed_version:'2.10.20',
    picker_inventory:{state:'Absent',load_available:true},
    mapster_inventory:{ok:true,files_present:false,load_available:true}};
  let report={...response,legacy_max:{...shared,debug:'private',evidence:{...evidence,serial:'private'}}};
  const calls=[],files=[],revoked=[],clicks=[];
  const view=mount(async(path,method)=>{calls.push([path,method]);return report;},
    {advanced:false,selectedTarget:receiver,receiverFamily:'max'});
  await flush();
  assert(view.root.textContent.includes('Mapster and Picker share an older installation'));
  assert.equal(walk(view.root).filter(n=>n.textContent==='Legacy · Shared installation').length,2);
  assert(view.root.textContent.includes('2.10.20'));
  assert(!view.root.textContent.includes('private'));
  assert(!walk(view.root).some(n=>['Actions for Picker','Actions for Mapster'].includes(n.title)));
  const save=button(view.root,'Save recovery report'),retry=button(view.root,'Check again');
  assert(save&&retry);
  save.onclick();
  assert(view.root.textContent.includes('Download unavailable'));
  const timeout=ctx.setTimeout;
  ctx.setTimeout=fn=>fn();
  ctx.Blob=Blob;
  ctx.URL={createObjectURL:data=>{files.push(data);return 'blob:fixture';},
           revokeObjectURL:url=>revoked.push(url)};
  Element.prototype.click=function(){clicks.push([this.tagName,this.href,this.download]);};
  save.onclick();
  assert.deepEqual(clicks,[['a','blob:fixture','ascent-max-widget-recovery.json']]);
  assert.deepEqual(revoked,['blob:fixture']);
  assert.equal(files[0].type,'application/json');
  assert.deepStrictEqual(JSON.parse(await files[0].text()),shared);
  assert.equal(calls.length,1);
  report={...response,legacy_max:{...shared,state:'mixed',reason:'UNVERIFIED_LAYOUT',
    evidence:{...evidence,picker:'multiple',mirror_matches:false}}};
  await retry.onclick();
  assert(view.root.textContent.includes('Unverified · Review required'));
  save.onclick();retry.onclick();
  assert.equal(files.length,1);
  assert.equal(calls.length,2);
  report={...response,legacy_max:{...shared,state:'unavailable',reason:'INSPECTION_UNAVAILABLE',evidence:{}}};
  await button(view.root,'Check again').onclick();
  assert(view.root.textContent.includes('Check USB and Service Mode'));
  const late=button(view.root,'Save recovery report');
  view.page.close();
  late.onclick();
  assert.equal(files.length,1);
  assert(calls.every(([path,method])=>path==='/api/widgets/manager/status'&&method==='GET'));
  delete Element.prototype.click;delete ctx.Blob;delete ctx.URL;ctx.setTimeout=timeout;
  for(const invalid of [
   {legacy_max:{...shared,state:'clear',reason:'NO_LEGACY_EVIDENCE',evidence:{}}},
   {legacy_max:{...shared,state:'mixed'}},
   {legacy_max:{...shared,recovery_allowed:true}},
   {legacy_max:{...shared,evidence:{...evidence,bridge:'private'}}},
   {legacy_max:shared,receiver:{...receiver,serial_number:'different'}},
   {legacy_max:shared,receiver_session:{...receiver_session,receiver_id:'different'}},
   {legacy_max:shared,lifecycle:null}
  ]){
   const bad=mount(async()=>({...response,...invalid}),{advanced:false,selectedTarget:receiver});
   await flush();
   assert(!button(bad.root,'Save recovery report'));
   bad.page.close();
  }
 }

 {
  const legacy_max={schema:'ascent.legacy-max.v1',state:'legacy',reason:'LEGACY_SHARED_LAYOUT',recovery_allowed:false,
   evidence:{manifest_verified:true,startup_present:true,mirror_matches:true,independent_picker_present:false,
    mapster_receipt_present:false,engine:'legacy_path',bridge:'legacy_path',picker:'legacy_path'}};
  const nextBoot={...receiver_session,boot_id:'87654321-1234-1234-1234-123456789abc'};
  const options={advanced:false,selectedTarget:receiver,receiverFamily:'max'};
  const writes=[];
  let stage='original',automatic=false,boot=receiver_session,epoch=9,outcome='ok',readError=false;
  function status(){
   const max_repair={state:stage,automatic,backup_verified:stage!=='original',
    rollback_allowed:['ready','partial','quarantined','restoring'].includes(stage)};
   const report={ok:true,receiver,receiver_session:boot,selection_epoch:epoch,max_repair};
   if(stage==='original'||stage==='restart_required')report.legacy_max=legacy_max;
   if(stage==='clean')delete report.max_repair;
   if(['install','complete','clean'].includes(stage)){
    report.mapster_inventory={ok:true,files_present:false,load_available:true};
    report.picker_inventory={state:'Absent',load_available:true};
    report.lifecycle=managerReport(report).lifecycle;
    report.lifecycle.widgets.mapster.receiver_state='absent';
   }
   return report;
  }
  let offline=0;
  const request=async(path,method,body)=>{
   if(method==='GET'&&offline>0){offline--;return {ok:false,error:'RECEIVER_CHANNEL_FAILED'};}
   if(method==='GET')return readError?{ok:false,error:'RECEIVER_BINDING_CHANGED'}:status();
   writes.push(JSON.parse(JSON.stringify({path,method,body})));
   if(outcome==='lost')throw Error('timeout');
   if(outcome!=='ok')return {ok:false,error:outcome};
   automatic=true;
   stage=['original','restart_required'].includes(stage)?'restart_required':'clean';
   return {ok:true,state:stage};
  };
  const expected=state=>({path:'/api/widgets/manager/repair',method:'POST',
   body:{action:'repair',confirm:true,expected_state:state,expected_target:receiver,expected_boot_id:boot.boot_id,
    expected_selection_epoch:epoch}});
  let view=mount(request,options);
  const repair=()=>button(view.root,'Repair');
  const poll=async()=>{
   assert.equal(view.timers.size,1);
   const [[token,callback]]=view.timers;
   view.timers.delete(token);callback();await flush();await flush();
  };
  await flush();
  assert(repair());
  assert.equal(writes.length,0);
  assert(!/backup|back up|roll back|restore previous|save recovery|check again|shared installation|Legacy ·/i.test(view.root.textContent));
  assert.equal(walk(view.root).filter(n=>n.tagName==='td'&&['Mapster','Picker'].includes(n.textContent)).length,0);
  const first=repair();
  const sent=first.onclick();
  assert(view.root.textContent.includes('Repairing widgets'));
  await first.onclick();await sent;await flush();
  assert.deepStrictEqual(writes,[expected('original')]);
  assert(!repair());
  assert(view.root.textContent.includes('Restarting receiver…'));
  await poll();
  assert.equal(writes.length,1);
  offline=3;
  for(let i=0;i<3;i++){await poll();assert.equal(writes.length,1);}
  stage='ready';boot=nextBoot;epoch++;
  await poll();
  assert.deepStrictEqual(writes[1],expected('ready'));
  assert.equal(writes.length,2);
  assert(!repair());
  assert(button(view.root,'Load 1.2.2')&&button(view.root,'Load 1.2.9'));
  assert(!view.root.textContent.includes('Repair'));
  assert.equal(view.timers.size,0);
  assert.equal(writes.length,2);
  view.page.close();

  // Resume a verified opt-in across page remounts. A lost reply must stop here.
  stage='ready';outcome='lost';
  view=mount(request,options);await flush();await flush();
  assert.equal(writes.length,3);
  assert.deepStrictEqual(writes[2],expected('ready'));
  assert(view.root.textContent.includes('Repair could not be confirmed'));
  assert.equal(view.timers.size,0);
  await button(view.root,'Scan for widgets').onclick();await flush();
  assert.equal(writes.length,3);
  outcome='ok';
  await repair().onclick();await flush();
  assert.equal(writes.length,4);
  view.page.close();
  stage='restart_required';view=mount(request,options);await flush();
  assert.equal(view.timers.size,1);
  const late=[...view.timers.values()][0];
  view.page.close();
  assert.equal(view.timers.size,0);
  late();await flush();assert.equal(writes.length,4);

  // Older journals and interruptions require one fresh, deliberate click.
  for(const s of ['original','ready','restart_required','partial','quarantined']){
   stage=s;automatic=['partial','quarantined'].includes(s);
   const count=writes.length;
   view=mount(request,options);await flush();await flush();
   assert.equal(writes.length,count);
   assert(repair(),s);
   await repair().onclick();await flush();
   assert.deepStrictEqual(writes[count],expected(s));
   assert.equal(writes.length,count+1);
   view.page.close();
  }

  stage='restart_required';automatic=true;
  view=mount(request,options);await flush();await flush();
  readError=true;await poll();
  const last=writes.length;
  assert.equal(view.timers.size,0);
  assert(repair());
  readError=false;
  await repair().onclick();await flush();
  assert.equal(writes.length,last);
  view.page.close();

  for(stage of ['install','complete','clean']){
   view=mount(request,options);await flush();
   assert(!repair());
   assert(button(view.root,'Load 1.2.2')&&button(view.root,'Load 1.2.9'));
   assert.equal(writes.length,last);
   view.page.close();
  }

  // Repeated host observations of the same ready boot do not replay a write.
  stage='ready';
  view=mount(async(path,method,body)=>{
   if(method==='GET')return status();
   writes.push(body);
   return {ok:true};
  },options);
  await flush();
  assert.equal(writes.length,last+1);
  await button(view.root,'Scan for widgets').onclick();await flush();
  assert.equal(writes.length,last+1);
  view.page.close();
  const before=writes.length;
  for(const invalid of [{selection_epoch:null},{receiver_session:{...boot,receiver_id:'other'}},
      {max_repair:{state:'ready',automatic:true,backup_verified:false}},
      {max_repair:{state:'blocked',automatic:true,backup_verified:true}},
      {max_repair:{state:'original',automatic:true,backup_verified:false}},
      {max_repair:{state:'ready',automatic:'true',backup_verified:true}},{lifecycle:null}]){
   const bad=mount(async(path,method,body)=>{
    if(method==='POST')writes.push(body);
    return {...status(),...invalid};
   },options);
   await flush();
   assert.equal(writes.length,before);
   bad.page.close();
  }
 }
 {
  let reads=0;
  const view=mount(async(path,method)=>{
   assert.equal(method,'GET');
   return ++reads===1?{ok:false,error:'DEVICE_BUSY'}:
     {ok:true,receiver,receiver_session,installed_version:'2.10.12',files_present:true};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(view.root.textContent.includes('Receiver busy.'));
  const [resume]=view.timers.values();
  resume();await flush();
  assert.equal(reads,2);
  assert(view.root.textContent.includes('2.10.12'));
  view.page.close();
  const stale=mount(async()=>({ok:false,error:'WIDGET_BOOT_CHANGED'}),{advanced:false,selectedTarget:receiver});
  await flush();
  assert(stale.root.textContent.includes('Receiver session changed.'));
  assert.equal(stale.timers.size,0);
  stale.page.close();
 }
 {
  let reads=0;
  const view=mount(async(path,method)=>{
   assert.equal(method,'GET');
   reads++;
   return {ok:false,error:'RECEIVER_CHANNEL_FAILED'};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(view.root.textContent.includes('Retrying widget status'));
  const [resume]=view.timers.values();
  resume();await flush();
  assert.equal(reads,2);
  assert(view.root.textContent.includes('Check USB networking'));
  assert(!button(view.root,'Load'));
  view.page.close();
 }
 const lifecycleWidgets=mount(async()=>({ok:true,receiver_session,receiver,installed_version:'2.10.2',
  available_releases:[{id:'old-unload',version:'2.10.2',action:'unload'}],
  lifecycle:{schema:'ascent.widget.lifecycle.v1',receiver,widgets:{netrunner:{receiver_state:'present',receiver_payload_version:'2.10.2',operations:{
   unload:{available:false,offers:[]},update:{available:true,offers:[
    {release_id:'reviewed-update',receiver_payload_version:'2.10.3'}]}
  }}}}}),{advanced:false,selectedTarget:receiver});
 await flush();
 assert(!button(lifecycleWidgets.root,'Unload'));
 assert(button(lifecycleWidgets.root,'Upgrade 2.10.3'));
 lifecycleWidgets.page.close();
 const offeredActions={netrunner:{receiver_state:'present',receiver_payload_version:'2.10.2',
  operations:{unload:{available:true,offers:[{release_id:'reviewed-unload',receiver_payload_version:'2.10.2'}]}}},
  picker:{page_source:'receiver',receiver_state:'running',receiver_payload_version:'1.2.1',
   operations:{show:{available:true,offers:[{release_id:'reviewed-overlay',receiver_payload_version:'1.2.1'}]}}}};
 const bound={schema:'ascent.widget.lifecycle.v1',receiver,receiver_session,widgets:offeredActions};
 const verified={ok:true,receiver,receiver_session,lifecycle:bound};
 for(const authorized of [true,false]){
  const recoveryCalls=[];
  const interrupted={...verified,files_present:true,lifecycle:{...bound,widgets:{
   ...offeredActions,netrunner:{receiver_state:'interrupted',operations:{
    ...offeredActions.netrunner.operations,recover:{available:authorized,
     offers:[{release_id:'reviewed@transaction',receiver_payload_version:'2.10.2'}]}}}}}};
  const view=mount(async(path,method,body)=>{
   if(method==='POST'){ recoveryCalls.push(body);return {ok:true}; }
   return interrupted;
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(view.root.textContent.includes(authorized?'Interrupted':'Recovery required'));
  assert(!button(view.root,'Unload'));
  assert(button(view.root,'Show overlay'));
  const resume=button(view.root,'Resume 2.10.2');
  assert.equal(!!resume,authorized);
  if(resume){
   await resume.onclick();await flush();
   assert.equal(recoveryCalls[0].action,'recover');
   assert.equal(recoveryCalls[0].expected_boot_id,receiver_session.boot_id);
   assert.equal(recoveryCalls[0].release_id,'reviewed@transaction');
  }
  view.page.close();
 }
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
   assert.equal(walk(widgets.root).some(node=>node.textContent==='Unloaded'&&node.className==='muted'),removed);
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

 for(const [reason,warning] of [
  ['picker_libraries_in_use','still using Picker files'],
  ['picker_overlay_in_use','even with the OSD hidden'],
  ['picker_uart_in_use','using the Picker serial library'],
  ['picker_package_required','Import the matching Picker package']
 ]){
  let writes=0;
  const manager=mount(async(path,method)=>{
   if(method==='POST')writes++;
   return {ok:true,receiver,receiver_session,lifecycle:{
    schema:'ascent.widget.lifecycle.v1',receiver,receiver_session,widgets:{picker:{
     page_source:'receiver',receiver_state:'running',receiver_payload_version:'1.2.20',
     operations:{unload:{available:false,offers:[],reason}}
    }}}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(walk(manager.root).some(n=>n.tagName==='td'&&n.textContent==='Loaded'&&n.className==='good'));
  assert(!manager.root.textContent.includes(warning));
  const before=writes;
  await button(manager.root,'Unload').onclick();
  assert(manager.root.textContent.includes(warning));
  assert.equal(writes,before);
  manager.page.close();
 }

 for(const [reason,expected] of [
   ['classic_picker_package_missing','Unknown · Download Picker 1.2.11 and scan for widgets to check receiver status.'],
   ['classic_picker_startup_package_missing','Unknown · Download Picker 1.2.11 and scan for widgets to restore startup files.'],
   ['classic_picker_startup_unverified','Unknown · Picker startup could not be verified.'],
   ['receiver_state_unverified','Unknown']
 ]){
  const classic={...receiver,device_name:'Ascent_VRX',firmware:'19.2.17'};
  const manager=mount(async()=>({ok:true,receiver:classic,receiver_session,lifecycle:{
   schema:'ascent.widget.lifecycle.v1',receiver:classic,receiver_session,widgets:{picker:{
    page_source:'receiver',receiver_state:'unknown',required_package_version:'1.2.11',
    operations:{load:{available:false,offers:[],reason}}
   }}}}),{advanced:false,selectedTarget:classic});
  await flush();
  assert(walk(manager.root).some(node=>node.textContent===expected),expected);
  assert(!walk(manager.root).some(node=>node.textContent==='Load'));
  manager.page.close();
 }

 for(const [state,label] of [['absent','Unloaded'],['running','Loaded']]){
  const classic={...receiver,device_name:'Ascent_VRX',firmware:'19.2.17'};
  const manager=mount(async()=>({ok:true,receiver:classic,receiver_session,lifecycle:{
   schema:'ascent.widget.lifecycle.v1',receiver:classic,receiver_session,widgets:{picker:{
    page_source:'receiver',receiver_state:state,required_package_version:'1.2.11',
    operations:{load:{available:false,offers:[],reason:'classic_picker_package_missing'}}
   }}}}),{advanced:false,selectedTarget:classic});
  await flush();
  assert(manager.root.textContent.includes(label+' · Download Picker 1.2.11 and scan for widgets to manage this receiver.'));
  assert(!walk(manager.root).some(node=>['Load','Unload'].includes(node.textContent)));
  manager.page.close();
 }

 const pickerStatus=(page,receiverState)=>({page_source:page,receiver_state:receiverState,
  receiver_payload_version:'bound-version',operations:{load:{available:true,offers:[
   {release_id:'bound-picker-package',receiver_payload_version:'offered-version'}]}}});
 for(const [page,receiverState,label,version] of [
  ['receiver','running','Loaded','bound-version'],['receiver','runtime_unavailable','Runtime unavailable','bound-version'],
  ['receiver','unknown','Unknown','—'],['receiver','absent','Unloaded','—'],['local_preview','running',null,null],
 ]){
  const manager=mount(async()=>({ok:true,receiver,receiver_session,
   picker_inventory:{state:'Loaded',version:'unbound-version'},
   lifecycle:{...bound,widgets:{picker:pickerStatus(page,receiverState)}}}),{advanced:false,selectedTarget:receiver});
  await flush();
  const row=walk(manager.root).find(node=>node.tagName==='tr'&&node.textContent.startsWith('Picker'));
  if(label){assert.equal(row.children[2].textContent,version);assert.equal(row.children[3].textContent,label);}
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
  assert.equal(walk(pickerWidgets.root).some(node=>node.textContent==='Unloaded'&&node.className==='muted'),finalState==='Absent');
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
   return {ok:true,receiver_session,receiver,picker_inventory:action?{state:finalState,version:'1.2.9'}:
    {state:'Absent',load_available:true}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(manager.root.textContent.includes('Unloaded'));
  await button(manager.root,'Load 1.2.9').onclick();
  assert.equal(action.widget_id,'picker');
  assert.equal(action.action,'install');
  assert.equal(action.expected_target.serial_number,receiver.serial_number);
   assert.equal(action.expected_boot_id,bootId);
  assert.equal(walk(manager.root).some(node=>node.textContent==='Loaded'&&node.className==='good'),finalState==='Loaded');
  if(finalState!=='Loaded')assert(manager.root.textContent.includes('The receiver did not verify the Picker runtime.'));
  manager.page.close();
 }

 for(const [family,model,visible] of [['classic','Ascent_VRX',false],['pro','Ascent_VRX_Pro',false],
     ['max','Ascent_VRX_max_WF',true],['max','Ascent_VRX_max_HF',true]]){
   const target={...receiver,device_name:model};
   const page=mount(async path=>path.endsWith('/packages/discover')?
     {ok:true,packages:packages.filter(pkg=>pkg.id==='tracker')}:
     {ok:true,receiver_session,receiver:target,files_present:false},
     {selectedTarget:target,receiverFamily:family,observePackages:true,advanced:false});
   await flush();
   const [library,status]=walk(page.root).filter(n=>n.tagName==='table');
   assert(library.textContent.includes('Tracker'));
   assert.equal(status.textContent.includes('Tracker'),visible,model);
   page.page.close();
 }
 let failureCode='PICKER_REMOVAL_UNCONFIRMED';
 let failedAction=false, readsAfterFailure=0;
 const failed=mount(async(path)=>{
  if(path.endsWith('/manager/action')){
   failedAction=true;
   return {ok:false,error:failureCode};
  }
  if(failedAction&&path.endsWith('/manager/status'))readsAfterFailure++;
  return {ok:true,receiver_session,receiver,installed_version:'2.10.2',
   picker_inventory:{state:'Loaded',version:'1.2.1'}};
 },{advanced:false,selectedTarget:receiver});
 await flush();
 await button(failed.root,'Unload').onclick();
 assert.equal(readsAfterFailure,1);
 assert(failed.root.textContent.includes('Unload'));
 assert(failed.root.textContent.includes('PICKER_REMOVAL_UNCONFIRMED'));
 failureCode='untrusted device string';
 await button(failed.root,'Unload').onclick();
 assert(!failed.root.textContent.includes(failureCode));
 assert.equal(walk(failed.root).filter(node=>node.textContent==='Loaded'&&node.className==='good').length,2);
 assert(button(failed.root,'Unload'));
 failureCode='PICKER_RECEIVER_LOCK_HELD';
 await button(failed.root,'Unload').onclick();
 assert(failed.root.textContent.includes('Picker is locked.'));
 assert(failed.root.textContent.includes('six minutes'));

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
 {
  const requests=[];
  const client=mount(async(path,method,body)=>{
   if(method==='POST'){requests.push(body);return {ok:true};}
   const current=requests.length?'2.10.20':'2.10.18';
   const update={available:true,offers:[{release_id:'netrunner-classic-2.10.1@2.10.20',receiver_payload_version:'2.10.20'}]};
   return {...verified,receiver:classic,files_present:true,installed_version:current,selection_epoch:15,
     widget_storage:{sd_mounted:true,sd_writable:true,sd_free_mib:28000,wifi_assets:'verified'},
     lifecycle:{...bound,receiver:classic,widgets:{netrunner:{
       receiver_state:'present',receiver_payload_version:current,operations:requests.length?{}:{update}}}}};
  },{advanced:false,selectedTarget:classic});
  await flush();
  assert(walk(client.root).some(n=>n.textContent==='Loaded'&&n.className==='good'));
  assert(!client.root.textContent.includes('Loaded ·'));
  await button(client.root,'Upgrade 2.10.20').onclick(); await flush();
  assert.equal(requests.length,1);
  assert.equal(requests[0].action,'update');
  assert.equal(requests[0].release_id,'netrunner-classic-2.10.1@2.10.20');
  assert(!button(client.root,'Upgrade 2.10.20'));
  client.page.close();
 }

 {
  const requests=[];
  const client=mount(async(path,method,body)=>{
   if(method==='POST'){requests.push(body);return {ok:true};}
   const cleared=requests.length>0;
   const recover={available:true,offers:[{release_id:'netrunner-classic-2.10.1@2.10.12',receiver_payload_version:'2.10.12'}]};
   return {...verified,receiver:classic,files_present:!cleared,selection_epoch:15,
     widget_storage:{sd_mounted:true,sd_writable:true,wifi_assets:'absent',netrunner_wifi:'check_wifi_assets'},
     lifecycle:{...bound,receiver:classic,widgets:{netrunner:{
       receiver_state:cleared?'absent':'interrupted',operations:cleared?{load:recover}:{recover}}}}};
  },{advanced:false,selectedTarget:classic});
  await flush();
  await button(client.root,'Resume 2.10.12').onclick();await flush();
  assert.equal(requests.length,1);
  assert.equal(requests[0].action,'recover');
  assert.equal(requests[0].expected_selection_epoch,15);
  assert(!client.root.textContent.includes('did not verify'));
  assert(button(client.root,'Load 2.10.12'));
  client.page.close();
 }
 for(const [condition,expected] of [['insert_sd','Insert a microSD'],['check_mount','Check the microSD'],
                                  ['check_wifi_assets','Check Wi-Fi files']]){
  const client=mount(async()=>({ok:true,receiver_session,receiver:classic,widget_storage:{netrunner_wifi:condition},
   lifecycle:{...bound,receiver:classic,widgets:{netrunner:{receiver_state:'unknown',operations:{}}}}}),
   {advanced:false,selectedTarget:classic});
  await flush();
  assert(client.root.textContent.includes(expected));
  assert(!button(client.root,'Load'));
  client.page.close();
 }
 for(const [reason,state,expected] of [
   ['radio_busy','present','Turn off Wi-Fi'],
   ['radio_busy','interrupted','Turn off Wi-Fi'],
   ['check_radio','absent','Wi-Fi state unavailable'],
   ['low_space','absent','5 MiB free'],
   ['check_space','absent','Check available microSD space']
 ]){
  const client=mount(async()=>({...verified,receiver:classic,
   widget_storage:{sd_mounted:true,sd_writable:true,netrunner_change:reason,
     wifi_assets:state==='present'?'verified':'absent'},
   lifecycle:{...bound,receiver:classic,widgets:{netrunner:{
    receiver_state:state,receiver_payload_version:state==='present'?'2.10.12':null,operations:{}}}}}),
   {advanced:false,selectedTarget:classic});
  await flush();
  assert(client.root.textContent.includes(expected));
  assert(!client.root.textContent.includes('could not verify its files'));
  assert(!button(client.root,'Load')&&!button(client.root,'Unload')&&!button(client.root,'Resume'));
  client.page.close();
 }
 for(const writable of [true,false]){
  const client=mount(async()=>({...verified,receiver:classic,installed_version:'2.10.15',
   widget_storage:{sd_mounted:true,sd_writable:writable,sd_free_mib:100,wifi_assets:'verified'},
   lifecycle:{...bound,receiver:classic,widgets:{netrunner:{
    receiver_state:'present',receiver_payload_version:'2.10.15',operations:{}}}}}),
   {advanced:false,selectedTarget:classic});
  await flush();
  const row=walk(client.root).find(n=>n.textContent==='Loaded');
  assert(row); assert.equal(row.className,'good');
  assert(client.root.textContent.includes(writable?'microSD mounted':'microSD read-only'));
  client.page.close();
 }
 for(const [assets,free,label] of [['unverified',123,'unverified'],['verified',0,'verified'],['absent',null,'missing']]){
  const client=mount(async()=>({ok:true,receiver_session,receiver:classic,
   widget_storage:{sd_mounted:true,sd_writable:false,sd_free_mib:free,wifi_assets:assets},
   lifecycle:{...bound,receiver:classic,widgets:{netrunner:{
    receiver_state:assets==='verified'?'present':'unknown',operations:{}}}}}),
   {advanced:false,selectedTarget:classic});
  await flush();
  assert(client.root.textContent.includes('Wi-Fi files '+label+' · microSD read-only'));
  assert.equal(client.root.textContent.includes('MiB free'),free!==null);
  assert(!client.root.textContent.includes('Insert a microSD'));
  assert(!button(client.root,'Load')&&!button(client.root,'Unload'));
  client.page.close();
 }
 for(const [state,rawHandoff] of [['present',false],['unknown',true]]){
  const classicWidgets=mount(async()=>({ok:true,receiver_session,receiver:classic,
   installed_version:null,classic_handoff_verified:rawHandoff,available_releases:[],
   release_archives:[{state:'verified',version:'fixture-local-version'}],
   lifecycle:{...bound,receiver:classic,widgets:{netrunner:{receiver_state:state,receiver_payload_version:null,operations:{}}}}}),
   {advanced:false,selectedTarget:classic});
  await flush();
  assert.equal(walk(classicWidgets.root).some(node=>node.textContent==='Loaded'&&node.className==='good'),state==='present');
  const row=walk(classicWidgets.root).find(node=>node.tagName==='tr'&&node.textContent.startsWith('NetRunner'));
  assert.equal(row.textContent.includes('fixture-local-version'),false);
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
 const tables=walk(consolidated.root).filter(node=>node.tagName==='table');
 assert.equal(walk(tables[0]).filter(node=>node.tagName==='td'&&node.textContent==='Picker').length,1);
 assert(walk(tables[1]).some(row=>row.tagName==='tr'&&row.textContent.includes('Picker 1.2.1 — Offline')));
 assert(!walk(tables[1]).some(node=>node.tagName==='button'));
 consolidated.page.close();
 const statusRows=root=>walk(walk(root).filter(n=>n.tagName==='table')[1])
  .filter(n=>n.tagName==='tr').slice(1).map(row=>row.children.slice(0,4).map(cell=>cell.textContent));
 for(const [state,expected] of [['running','Loaded'],['runtime_unavailable','Runtime unavailable']]){
  const view=mount(async()=>({...verified,lifecycle:{...bound,widgets:{mapster:{
   receiver_state:state,receiver_payload_version:'1.2.3',operations:{}}}}}),
   {advanced:false,selectedTarget:receiver});
  await flush();
  assert.deepEqual(statusRows(view.root),[['Mapster','—','1.2.3',expected]]);
  assert(!button(view.root,'Unload'));
  view.page.close();
 }
 for(const id of ['tracker','picker','mapster','netrunner']){
  for(const outcome of ['ready','busy','close','reselect','reboot','denied','lost','unconfirmed',...(id==='tracker'?['panel','drain','bridge']:[])]){
   let writes=0,reads=0;
   const view=mount(async(path,method,body)=>{
    if(path.endsWith('/manager/action')){
     writes++;assert.equal(body.widget_id,id);assert.equal(body.action,'unload');
     if(['drain','bridge'].includes(outcome))return {ok:false,error:'TRACKER_ROLLED_BACK_'+outcome.toUpperCase()};
     if(outcome==='panel')return {ok:true,warning:'TRACKER_UNLOADED_PANEL_UNCONFIRMED'};
     if(outcome==='lost')throw new Error('lost response');
     if(outcome==='unconfirmed')return {ok:false,error:id==='tracker'?'TRACKER_PREFLIGHT_UNCONFIRMED':'WIDGET_OPERATION_UNCONFIRMED'};
     return {ok:true};
    }
    if(writes)reads++;
    if(reads&&outcome==='denied'&&id!=='tracker')return {ok:false,error:'ACCESS_DENIED'};
    const present=!writes, ready=reads>1&&outcome!=='busy';
    const offer={available:true,offers:[{release_id:'sample',receiver_payload_version:'1.2.3'}]};
    const session=reads>1&&outcome==='reboot'?{...receiver_session,boot_id:'87654321-1234-1234-1234-123456789abc'}:receiver_session;
    const row={receiver_state:present?(id==='netrunner'?'present':'running'):'absent',
     receiver_payload_version:present?'1.2.3':null,page_source:'receiver',legacy:id==='tracker'&&present,startup:present,
     operations:present?{unload:offer}:ready?{load:offer}:{}};
    return {...verified,receiver_session:session,selection_epoch:reads>1&&outcome==='reselect'?13:12,
     files_present:present,tracker_inventory:{station_reason:outcome==='denied'?'access_denied':null,station_action:ready?'install':null},
     mapster_inventory:{files_present:present},picker_inventory:{state:present?'Loaded':'Absent'},
     lifecycle:{...bound,receiver_session:session,widgets:{[id]:row}}};
   },{advanced:false,selectedTarget:receiver});
   await flush();
   const done=button(view.root,'Unload').onclick();
   await flush();
   if(outcome==='close')view.page.close();
   for(let count=0;count<2&&view.timers.size;count++){
    const [key,run]=view.timers.entries().next().value;
    view.timers.delete(key);run();await flush();
   }
   await done;
   assert.equal(writes,1);
   assert.equal(reads,['close','denied','lost','unconfirmed','drain','bridge'].includes(outcome)?1:outcome==='busy'?3:2,id+' '+outcome);
   assert.equal(view.timers.size,0);
   if(outcome==='unconfirmed'&&id==='tracker')assert(view.root.textContent.includes('No change was sent.'));
   if(outcome==='drain')assert(view.root.textContent.includes('display port was still busy'));
   if(outcome==='bridge')assert(view.root.textContent.includes('bridge did not stop'));
   if(outcome==='panel')assert(view.root.textContent.includes('Front panel status could not be confirmed.'));
   if(outcome==='ready'||outcome==='panel')assert(button(view.root,'Load 1.2.3'),id);
   if(outcome==='reselect'||outcome==='reboot'){
    assert(view.root.textContent.includes('Receiver session changed.'));
    assert(!button(view.root,'Load')&&!button(view.root,'Load 1.2.3'));
   }
   view.page.close();
  }
 }
 {
  const view=mount(async()=>({...verified,receiver:classic,selection_epoch:17,
    lifecycle:{...bound,receiver:classic,widgets:{mapster:{legacy:true,receiver_state:'running',
     receiver_payload_version:null,operations:{}}}}}),{advanced:false,selectedTarget:classic});
  await flush();
  assert(view.root.textContent.includes('Industrial AC migration required'));
  assert(!button(view.root,'Unload')&&!button(view.root,'Load 1.2.5'));
  view.page.close();
 }
 for(const unknownPicker of [false,true]) for(const upgrade of [false,true]){
  let action;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){assert(!action);action=body;return {ok:true};}
   const offer={available:true,offers:[{release_id:'mapster-classic-industrial-1.2.6',receiver_payload_version:'1.2.6'}]};
   return {...verified,receiver:classic,selection_epoch:17,
    mapster_inventory:{files_present:true,runtime_verified:!!action},
    lifecycle:{...bound,receiver:classic,widgets:{picker:unknownPicker?{page_source:'receiver',receiver_state:'unknown',operations:{}}:undefined,mapster:{legacy:upgrade&&!action,receiver_state:action||upgrade?'running':'runtime_unavailable',
     receiver_payload_version:action?'1.2.6':null,operations:action?{}:upgrade?{update:offer}:{load:offer}}}}};
  },{advanced:false,selectedTarget:classic});
  await flush();
  assert(view.root.textContent.includes(upgrade?'Upgrade restarts Mapster and Picker':'Load starts Mapster and Picker'));
  await button(view.root,upgrade?'Upgrade 1.2.6':'Load 1.2.6').onclick();await flush();
  assert.equal(action.action,upgrade?'update':'install');
  assert.equal(action.release_id,'mapster-classic-industrial-1.2.6');
  assert.equal(action.expected_boot_id,bootId);
  assert.equal(view.root.textContent.includes('Widget status verified.'),!unknownPicker);
  assert.equal(view.root.textContent.includes('Picker status could not be verified.'),unknownPicker);
  view.page.close();
 }
 for(const failed of [false,true]){
  let action;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert(!action);action=body;return {ok:true};
   }
   const present=!!action;
   const offer={available:true,offers:[{release_id:'mapster-classic-stock-1.2.6',receiver_payload_version:'1.2.6'}]};
   return {...verified,receiver:classic,selection_epoch:17,
    mapster_inventory:{ok:true,files_present:present,runtime_verified:present,installed_version:present?'1.2.6':null,
     map_file_missing:true,overlay_attached:false,overlay_failed:failed},
    lifecycle:{...bound,receiver:classic,widgets:{mapster:{receiver_state:present?'running':'absent',
     receiver_payload_version:present?'1.2.6':null,operations:{[present?'unload':'load']:offer}}}}};
  },{advanced:false,selectedTarget:classic});
  await flush();
  await button(view.root,'Load 1.2.6').onclick();await flush();
  assert(view.root.textContent.includes('Loaded · Map file missing'));
  assert(view.root.textContent.includes(failed?'Display overlay failed':'Overlay not confirmed'));
  assert(view.root.textContent.includes(failed?'stock display':'Open Mapster to load a map.'));
  assert(!view.root.textContent.includes('did not verify'));
  assert(button(view.root,'Unload'));
  view.page.close();
 }
 for(const stock of [true,false])for(const loaded of [true,false]){
  let action;
  const release_id=stock?'mapster-classic-stock-1.2.5':'mapster-classic-1.2.5';
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert(!action);action=body;return {ok:true,reboot_required:stock};
   }
   const present=action?!loaded:loaded;
   const offer={available:true,offers:[{release_id,receiver_payload_version:'1.2.5'}]};
   return {...verified,receiver:classic,selection_epoch:17,
    mapster_inventory:{files_present:present,runtime_verified:present,stock},
    lifecycle:{...bound,receiver:classic,widgets:{mapster:{receiver_state:present?'running':'absent',
     receiver_payload_version:present?'1.2.5':null,operations:{[present?'unload':'load']:offer}}}}};
  },{advanced:false,selectedTarget:classic});
  await flush();
  await button(view.root,loaded?'Unload':'Load 1.2.5').onclick();await flush();
  assert.equal(action.release_id,release_id);
  assert.equal(action.expected_selection_epoch,17);
  assert.equal(action.expected_boot_id,bootId);
  assert(view.root.textContent.includes(stock?'Restart the receiver':'Widget status verified.'));
  view.page.close();
 }
 for(const version of ['1.2.3','1.2.4','1.2.5','1.3.0'])for(const loaded of [true,false]){
  let action;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    action=body;
    return {ok:true};
   }
   const present=action?!loaded:loaded;
   const offer={available:true,offers:[{release_id:'mapster-max-'+version,receiver_payload_version:version}]};
   return {...verified,mapster_inventory:{files_present:present,runtime_verified:present},
    lifecycle:{...bound,widgets:{mapster:{receiver_state:present?'running':'absent',
     receiver_payload_version:present?version:null,operations:{[present?'unload':'load']:offer}}}}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  const control=button(view.root,loaded?'Unload':'Load '+version);
  assert(control,'Missing Mapster '+(loaded?'Unload':'Load')+' for '+version);
  await control.onclick();
  assert.equal(action.widget_id,'mapster');
  assert.equal(action.release_id,'mapster-max-'+version);
  assert.equal(action.action,loaded?'unload':'install');
  assert.equal(action.expected_boot_id,bootId);
  assert(view.root.textContent.includes('Widget status verified.'));
  assert.equal(statusRows(view.root)[0][3],loaded?'Unloaded':'Loaded');
  view.page.close();
 }
 // Importing a newer desktop must not make the UI report a successful update
 // until the receiver confirms the exact same release and a running engine.
 for(const outcome of ['matched','old','inactive','unavailable']){
  let action;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){
    assert(!action);action=body;return {ok:true};
   }
   const version=action&&outcome!=='old'?'1.2.5':'1.2.4';
   const update={available:outcome!=='unavailable',offers:[{
    release_id:'mapster-max-1.2.5',receiver_payload_version:'1.2.5'}]};
   return {...verified,mapster_inventory:{files_present:true,runtime_verified:!action||outcome!=='inactive'},
    lifecycle:{...bound,widgets:{mapster:{receiver_state:'running',
     receiver_payload_version:version,operations:action?{}:{update}}}}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  const upgrade=button(view.root,'Upgrade 1.2.5');
  if(outcome==='unavailable')assert(!upgrade);
  else{
   assert(upgrade);await upgrade.onclick();await flush();
   assert.equal(action.action,'update');
   assert.equal(action.release_id,'mapster-max-1.2.5');
   assert.equal(action.expected_boot_id,bootId);
   assert(view.root.textContent.includes(outcome==='matched'?'Widget status verified.':
    'The receiver did not verify the Mapster runtime.'));
  }
  view.page.close();
 }
 for(const epoch of [17,19,undefined])for(const rollback of [false,true]){
  let action,writes=0;
  const [from,to]=rollback?['2.10.13','2.10.12']:['2.10.12','2.10.13'];
  const operation=rollback?'rollback':'update';
  const release_id='netrunner-max-2.10.2@'+to;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){writes++;action=body;return {ok:true};}
   const offer={available:true,offers:[{release_id,receiver_payload_version:to}]};
   return {...verified,selection_epoch:action?epoch:17,files_present:true,lifecycle:{...bound,widgets:{
    netrunner:{receiver_state:'present',receiver_payload_version:action?to:from,
     operations:action?{}:{[operation]:offer}}}}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  await button(view.root,(rollback?'Roll back ':'Upgrade ')+to).onclick();await flush();
  assert.equal(writes,1);
  assert.equal(action.expected_selection_epoch,17);
  assert.equal(action.expected_boot_id,bootId);
  assert.equal(action.release_id,release_id);
  assert.equal(action.action,operation);
  assert.equal(view.root.textContent.includes('Widget status verified.'),epoch===17);
  if(epoch!==17)assert(view.root.textContent.includes('Receiver session changed.'));
  view.page.close();
 }
 {
  const view=mount(async()=>({...verified,selection_epoch:12,lifecycle:{...bound,widgets:{tracker:{
    receiver_state:'running',startup:true,receiver_payload_version:'0.2.1',
    operations:{unload:{available:false,reason:'tracker_package_required'}}}}}}),
   {advanced:false,selectedTarget:receiver});
  await flush();
  assert(view.root.textContent.includes('Import Tracker 0.2.1 for recovery before unloading or upgrading'));
  assert(!button(view.root,'Unload'));
  view.page.close();
 }
 for(const loaded of [true,false]){
  let action;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){action=body;return {ok:true};}
   const present=action?!loaded:loaded;
   const offer={available:true,offers:[{release_id:'tracker-max-wf-station',receiver_payload_version:'Legacy'}]};
   return {...verified,selection_epoch:12,tracker_inventory:{station_action:present?'unload':'install'},
    lifecycle:{...bound,widgets:{tracker:{receiver_state:present?'running':'absent',
      legacy:present,startup:present,operations:{[present?'unload':'load']:offer}}}}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(!view.root.textContent.includes('Tracker-compatible firmware'));
  await button(view.root,loaded?'Unload':'Load').onclick();
  assert.equal(action.widget_id,'tracker');
  assert.equal(action.release_id,'tracker-max-wf-station');
  assert.equal(action.expected_selection_epoch,12);
  assert.equal(action.action,loaded?'unload':'install');
  assert.equal(action.expected_boot_id,bootId);
  assert(view.root.textContent.includes('Widget status verified.'));
  assert.equal(statusRows(view.root)[0][3],loaded?'Unloaded · Recovery saved':'Loaded · Startup on');
  view.page.close();
 }
 {
  let action;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/manager/action')){action=body;return {ok:true};}
   const offer={available:true,offers:[{release_id:'tracker-max-wf-station',receiver_payload_version:'Legacy'}]};
   return {...verified,selection_epoch:12,tracker_inventory:{station_action:action?'unload':'recover'},
    lifecycle:{...bound,widgets:{tracker:{receiver_state:action?'running':'interrupted',
      legacy:true,startup:!!action,operations:{[action?'unload':'recover']:offer}}}}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(!button(view.root,'Load')&&!button(view.root,'Unload'));
  await button(view.root,'Resume').onclick();
  assert.equal(action.widget_id,'tracker');
  assert.equal(action.action,'recover');
  assert.equal(action.expected_selection_epoch,12);
  assert.equal(action.expected_boot_id,bootId);
  assert(button(view.root,'Unload'));
  assert(view.root.textContent.includes('Widget status verified.'));
  view.page.close();
 }
 for(const mode of ['verified','stale','wrong-version']){
  const pkg={id:'tracker',name:'ascent-tracker-0.2.0.zip',sha256:'c'.repeat(64),source:'downloads',kind:'unified',version:'0.2.0'};
  let imported=false,posts=0;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/discover'))return {ok:true,packages:imported?[pkg,{...pkg,source:'library'}]:[pkg]};
   if(path.endsWith('/import')){imported=true;return {ok:true};}
   if(path.endsWith('/action')){
    assert(imported);posts++;
    assert.equal(body.expected_selection_epoch,12);
    assert.equal(body.action,'update');
    assert.equal(body.release_id,'tracker-max-wf-0.2.0');
    return {ok:true};
   }
   const update={available:true,offers:[{release_id:'tracker-max-wf-0.2.0',receiver_payload_version:'0.2.0'}]};
   return {...verified,selection_epoch:imported&&mode==='stale'?13:12,lifecycle:{...bound,widgets:{tracker:{
    receiver_state:'running',startup:true,legacy:!posts,receiver_payload_version:posts?(mode==='wrong-version'?'0.1.9':'0.2.0'):null,
    importable_upgrades:['0.2.0'],operations:imported&&!posts?{update}:{}}}}};
  },{advanced:false,observePackages:true,selectedTarget:receiver});
  await flush();
  await button(view.root,'Import and upgrade to 0.2.0').onclick();await flush();
  assert.equal(posts,mode==='stale'?0:1);
  assert(view.root.textContent.includes(mode==='verified'?'Widget status verified.':mode==='stale'?'VRX unchanged':'could not be verified'));
  view.page.close();
 }
 {
  let sent;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/action')){sent=body;return {ok:true};}
   const rollback={available:true,offers:['0.2.1','0.2.0'].map(version=>({
    release_id:'tracker-max-wf-'+version,receiver_payload_version:version
   }))};
   return {...verified,selection_epoch:12,lifecycle:{...bound,widgets:{tracker:{
    receiver_state:'running',startup:true,receiver_payload_version:sent?'0.2.0':'0.2.2',
    operations:sent?{}:{rollback}}}}};
  },{advanced:false,selectedTarget:receiver});
  await flush();
  assert(button(view.root,'Roll back 0.2.1'));
  await button(view.root,'Roll back 0.2.0').onclick();await flush();
  assert.equal(sent.release_id,'tracker-max-wf-0.2.0');
  assert(view.root.textContent.includes('Widget status verified.'));
  view.page.close();
 }
 const legacy=mount(async()=>({...verified,lifecycle:{...bound,widgets:{tracker:{
   receiver_state:'running',legacy:true,startup:false,receiver_payload_version:null,operations:{}}}}}),
   {advanced:false,selectedTarget:receiver});
 await flush();
 assert.deepEqual(statusRows(legacy.root),[['Tracker','—','Legacy','Loaded · Startup off']]);
 assert(!button(legacy.root,'Unload'));
 legacy.page.close();
 // The bundled Mapster desktop is still available to the sidebar. Only
 // its redundant library row disappears. A loose page remains visible.
 for(const source of ['downloads','library']){
  const provider={id:'mapster',source:'library',kind:'monitor',receiver_page:true,
   name:'provider.zip',version:'6aad8ce',sha256:'a'.repeat(64)};
  const packages=[provider,{...provider,name:'other.zip',version:'545bc90',sha256:'b'.repeat(64)},
   {id:'mapster',source,kind:'unified',version:'1.2.6',desktop_name:provider.name,
    name:'mapster.zip',sha256:'c'.repeat(64)}];
  const view=mount(async()=>({ok:true,packages}),{advanced:false,observePackages:true});
  await flush();
  const table=walk(view.root).find(n=>n.tagName==='table');
  assert.equal(table.textContent.includes('6aad8ce'),source==='downloads');
  assert(table.textContent.includes('545bc90')&&table.textContent.includes('1.2.6'));
  view.page.close();
 }
 const inventory=[
  ...['2.10.9','2.10.10','2.10.11'].map((version,i)=>({id:'netrunner',name:version+'.zip',
   source:i===2?'downloads':'library',version,kind:'unified'})),
  {id:'mapster',name:'old.zip',version:'abc1234',kind:'monitor',source:'library'},
  {id:'mapster',name:'new.zip',version:'1.2.13',kind:'unified',source:'downloads'},
  ...['0.1.5','0.1.5-beta','face123'].map(version=>({id:'tracker',name:version+'.zip',version,kind:'host',source:'library'}))
 ];
 for(const slow of ['discover','manager/status']){
  let release;
  const wait=new Promise(resolve=>{release=resolve;});
  const view=mount(async path=>{
   if(path.endsWith(slow))await wait;
   return path.endsWith('discover')?{ok:true,packages:inventory}:verified;
  },{advanced:false,observePackages:true,selectedTarget:receiver});
  await flush();release();await flush();
  assert.deepEqual(statusRows(view.root),[
   ['Mapster','Build abc1234','—','Unknown'],['NetRunner','2.10.10','2.10.2','Loaded'],
   ['Picker','—','1.2.1','Loaded'],['Tracker','0.1.5','—','Unknown']]);
  assert(!button(view.root,'Upgrade 2.10.11'));
  assert(view.root.textContent.includes('abc1234'));
  view.page.close();
 }
 let imported=false;
 const offline=mount(async(path,method,body)=>{
  if(method==='POST'){
   assert(path.endsWith('/packages/import'));assert.equal(body.name,'2.10.11.zip');
   imported=true;return {ok:true};
  }
  assert(path.endsWith('/packages/discover'));
  return {ok:true,packages:inventory.slice(0,3).map(item=>imported?{...item,source:'library'}:item)};
 },{advanced:false,observePackages:true});
 await flush();
 assert.deepEqual(statusRows(offline.root),[['NetRunner','2.10.10','—','Offline']]);
 await button(offline.root,'IMPORT').onclick();
 assert.deepEqual(statusRows(offline.root),[['NetRunner','2.10.11','—','Offline']]);
 assert(!walk(offline.root).some(n=>n.className?.includes('widget-package-gear')));
 offline.page.close();

 // An import during the initial scan invalidates the outstanding offers.
 for(const disconnect of [true,false]){
  let finish,reads=0,changed=false;
  const reports=[];
  const pending=mount(async(path,method)=>{
   if(method==='POST'){
    assert(path.endsWith('/packages/import'));
    changed=true;return {ok:true};
   }
   if(path.endsWith('discover'))return {ok:true,packages:inventory.slice(0,3)
     .map(item=>changed?{...item,source:'library'}:item)};
   if(++reads===1)await new Promise(resolve=>{finish=resolve;});
   return verified;
  },{advanced:false,observePackages:true,selectedTarget:receiver,onReceiverReport:r=>reports.push(r)});
  await flush();
  await button(pending.root,'IMPORT').onclick();
  if(disconnect)pending.page.close();
  finish();await flush();
  assert.equal(reads,disconnect?1:2);
  assert.equal(reports.length,disconnect?0:1);
  assert.deepEqual(statusRows(pending.root)[0],disconnect
    ?['NetRunner','2.10.11','—','Unknown']:['NetRunner','2.10.11','2.10.2','Loaded']);
  pending.page.close();
 }

 // A pending desktop import is never permission to write to a receiver.
 for(const scenario of ['verified','boot','selection','no-offer','conflict','offline','incompatible']){
  const pkg={id:'picker',name:'ascent-picker-1.2.9.zip',sha256:'c'.repeat(64),source:'downloads',kind:'unified',version:'1.2.9'};
  let added=false,written=false;
  const view=mount(async(path,method,body)=>{
   if(path.endsWith('/discover')){
    if(scenario==='incompatible')return {ok:true,packages:[],incompatible:[{...pkg,reason:'package_verification_failed'}]};
    const packages=[pkg];
    if(scenario==='conflict')packages.push({...pkg,sha256:'d'.repeat(64)});
    if(added)packages.push({...pkg,source:'library'});
    return {ok:true,packages};
   }
   if(path.endsWith('/import')){
    assert.deepEqual(JSON.parse(JSON.stringify(body)),{source:'downloads',name:pkg.name,sha256:pkg.sha256});
    added=true;
    return {ok:true};
   }
   if(path.endsWith('/action')){
    assert.equal(scenario,'verified');
    assert.equal(body.action,'update');assert.equal(body.release_id,'picker-max-1.2.9');
    assert.equal(body.expected_boot_id,bootId);
    assert(added);written=true;
    return {ok:true};
   }
   const session=added&&scenario==='boot'?{...receiver_session,boot_id:'87654321-1234-1234-1234-123456789abc'}:receiver_session;
   const version=written?'1.2.9':'1.2.1';
   const update={available:true,offers:[{release_id:'picker-max-1.2.9',receiver_payload_version:pkg.version}]};
   return {...verified,selection_epoch:added&&scenario==='selection'?9:7,receiver_session:session,
    picker_inventory:{state:'Loaded',version},lifecycle:{...bound,receiver_session:session,widgets:{
     picker:{receiver_state:'running',page_source:'receiver',receiver_payload_version:version,
      importable_upgrades:['1.2.9'],operations:added&&!written&&scenario!=='no-offer'?{update}:{}}}}};
  },{advanced:false,observePackages:true,selectedTarget:scenario==='offline'?null:receiver});
  await flush();
  const upgrade=button(view.root,'Import and upgrade to 1.2.9');
  if(['conflict','offline','incompatible'].includes(scenario)){
   assert(!upgrade);
   if(scenario==='incompatible'){
    assert(view.root.textContent.includes('INCOMPATIBLE'));
    assert(!button(view.root,'IMPORT'));
   }
  }else{
   assert(upgrade);await upgrade.onclick();await flush();
   assert(added);assert.equal(written,scenario==='verified');
   assert(view.root.textContent.includes(written?'Widget status verified.':'VRX unchanged'));
  }
  view.page.close();
 }
 // Only byte-identical packages collapse. Ranking is numeric and per widget.
 const makePackage=(version,digest,source='downloads',name=version+'.zip')=>({
  id:'tracker',version,source,name,kind:'host',sha256:digest
 });
 const firstHash='a'.repeat(64),secondHash='a'.repeat(10)+'b'.repeat(54);
 const copies=[makePackage('1.0.10',firstHash),makePackage('1.0.10',firstHash,'library','renamed.zip'),
   makePackage('1.0.10',firstHash,'application'),makePackage('1.0.9',secondHash),
   makePackage('1.0.11','c'.repeat(64)),makePackage('1.0.8','d'.repeat(64)),
   makePackage('1.0.7','e'.repeat(64)),makePackage('1.0.6','1'.repeat(64)),
   makePackage('1.0.6','2'.repeat(64)),{...makePackage('0.1.1','3'.repeat(64)),id:'example',kind:'preview'}];
 let copied;
 const crowded=mount(async(path,method,body)=>{
  if(method==='POST'){copied=body;return {ok:true};}
  return {ok:true,packages:copies};
 },{advanced:false,observePackages:true});
 await flush();
 const packageTable=walk(crowded.root).find(n=>n.tagName==='table');
 const entries=walk(packageTable).filter(n=>n.tagName==='tr'&&n.children[0]?.tagName==='td'&&n.children.length===5);
 assert.equal(entries.length,8);
 assert.equal(entries.filter(n=>n.hidden).length,2);
 const merged=entries.find(row=>row.textContent.includes('1.0.10'));
 assert(merged.textContent.includes('3 copies'));
 assert(merged.textContent.includes('renamed.zip')&&merged.textContent.includes('Downloads'));
 assert(merged.textContent.includes('IMPORTED')&&!button(merged,'IMPORT'));
 assert(merged.textContent.includes('aaaaaaaaaaa')&&!merged.textContent.includes(firstHash));
 assert(entries.find(row=>row.textContent.includes('1.0.11')).textContent.includes('cccccccccc'));
 const conflicting=entries.filter(row=>row.textContent.includes('VERSION CONFLICT'));
 assert.equal(conflicting.length,2);
 assert(conflicting.every(row=>!row.hidden&&!button(row,'IMPORT')));
 assert.deepEqual(entries.filter(row=>row.hidden).map(row=>row.children[1]._text),['1.0.8','1.0.7']);
 button(packageTable,'Show older Tracker packages (2)').onclick();
 assert(entries.every(row=>!row.hidden));
 button(packageTable,'Hide older Tracker packages').onclick();
 assert.equal(entries.filter(row=>row.hidden).length,2);
 await button(entries.find(row=>row.textContent.includes('1.0.9')),'IMPORT').onclick();
 assert.deepEqual({...copied},{source:'downloads',name:'1.0.9.zip',sha256:secondHash});
 crowded.page.close();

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
