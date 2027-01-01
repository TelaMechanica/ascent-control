/* Trusted first-party catalog UI. Package metadata is text, never markup/assets. */
(function (global) {
  'use strict';
  const paths = Object.freeze({status:'/api/widgets/local/catalog', rescan:'/api/widgets/local/rescan', open:'/api/widgets/local/open-folder'});
  const phases = new Set(['NOT_STARTED','SCANNING','SCAN_DELAYED','FAILED','COMPLETE','CLOSED']);
  const packageStates = Object.freeze({
    VALIDATED_PREVIEW:'Locally validated preview', PACKAGE_REJECTED:'Package rejected',
    UNSAFE_NAME:'Filename refused', UNSAFE_ENTRY:'File type refused', FILE_CHANGED:'File changed during scan',
    FILE_UNAVAILABLE:'File could not be read', PACKAGE_TOO_LARGE:'Package exceeds size limit',
    SOURCE_NAME_CONFLICT:'Filename conflicts with another entry', DUPLICATE_COPY:'Duplicate package copy',
    VERSION_CONFLICT:'Conflicting content for this version', INSPECTION_FAILED:'Package check failed'
  });
  const folderStates = Object.freeze({
    FOLDER_MISSING:'Widgets folder was not found. Use Open Widgets folder to request it.',
    FOLDER_UNSAFE:'Widgets folder is not an ordinary local folder. Folder discovery was refused.',
    FOLDER_UNAVAILABLE:'Widgets folder could not be read.', FOLDER_CHANGED:'Folder changed during the scan. Rescan to check again.',
    ENTRY_LIMIT:'Folder has too many entries. No complete catalog is available.',
    PACKAGE_LIMIT:'Folder has too many ZIP packages. No complete catalog is available.',
    BYTE_LIMIT:'Package bytes exceed the scan limit. No complete catalog is available.'
  });
  function sameReceiver(receiver, target){
    return !!target&&typeof receiver?.device_name==='string'&&!!receiver.device_name&&
      typeof receiver.serial_number==='string'&&!!receiver.serial_number&&
      receiver.device_name===target.device_name&&receiver.serial_number===target.serial_number&&
      receiver.hardware===target.hardware&&receiver.firmware===target.firmware;
  }
  function receiverBoot(report){
    const id=report?.receiver?.device_id,session=report?.receiver_session;
    return typeof id==='string'&&id&&session?.receiver_id===id&&typeof session.boot_id==='string'&&
      /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(session.boot_id) ? session.boot_id : null;
  }
  function boundWidgets(report){
    const lifecycle=report?.lifecycle,boot=receiverBoot(report);
    if(report?.ok!==true||!boot||lifecycle?.schema!=='ascent.widget.lifecycle.v1'||
       !sameReceiver(lifecycle.receiver,report.receiver)||lifecycle.receiver.device_id!==report.receiver.device_id||
       lifecycle.receiver_session?.receiver_id!==report.receiver.device_id||lifecycle.receiver_session?.boot_id!==boot||
       !lifecycle.widgets||typeof lifecycle.widgets!=='object'||Array.isArray(lifecycle.widgets))return null;
    return lifecycle.widgets;
  }
  // Rebuild the downloadable document from fixed fields. Never serialize the
  // receiver, its session or an arbitrary host diagnostic into a support report.
  function legacyReview(report){
    const source=report?.legacy_max;
    if(source?.schema!=='ascent.legacy-max.v1'||source.recovery_allowed!==false||
       !/^ascent_vrx_max_(wf|hf)$/i.test(report.receiver.device_name))return null;
    const {state,reason}=source;
    const reasons={legacy:'LEGACY_SHARED_LAYOUT',mixed:'UNVERIFIED_LAYOUT',unavailable:'INSPECTION_UNAVAILABLE'};
    if(typeof state!=='string'||!Object.hasOwn(reasons,state)||reason!==reasons[state])return null;
    const evidence={};
    if(state!=='unavailable'){
      for(const key of ['manifest_verified','startup_present','mirror_matches','independent_picker_present','mapster_receipt_present']){
        const value=source.evidence?.[key];
        if(typeof value!=='boolean')return null;
        evidence[key]=value;
      }
      for(const key of ['engine','bridge','picker']){
        const value=source.evidence?.[key];
        if(!['legacy_path','absent','other','multiple'].includes(value))return null;
        evidence[key]=value;
      }
    }
    return {schema:'ascent.legacy-max.v1',state,reason,evidence,recovery_allowed:false};
  }
  const visionReasons=Object.freeze({
    vision_profile_unsupported:'Unsupported receiver or firmware',
    vision_host_unavailable:'Requires a compatible receiver display host',
    vision_catalog_unavailable:'Visual release catalog unavailable',
    vision_status_unverified:'Visual service could not be verified',
    receiver_state_unverified:'Refresh receiver status'
  });
  const visionWorkers=Object.freeze({
    waiting:'Waiting for video', paused:'Camera suspended', unsupported:'Unsupported video',
    stale:'Stale image', searching:'Searching', offset:'Off-center outline', centered:'Centered outline',
    partial:'Partial outline'
  });
  function visionStatus(row){
    const v=row?.vision;
    if(!v||row.receiver_state!==v.state)return 'Status unverified';
    if(v.state==='unknown')return visionReasons[v.reason]||'Status unverified';
    if(v.state==='interrupted'){
      if(!v.version)return 'Interrupted · No active release';
      if(v.display==='missing')return 'Interrupted · Display host unavailable. Scan again when it returns.';
      return 'Interrupted · Resume tries the active release first, then the saved copy';
    }
    const display=({ready:'Renderer ready',submitted:'Outline submitted',hidden:'Overlay hidden',
      missing:'Display host unavailable'})[v.display];
    if(!display)return 'Status unverified';
    if(v.state==='absent')return 'Unloaded · '+display;
    if(v.state==='runtime_unavailable')return 'Worker stopped · '+display;
    if(v.state!=='running'||!Object.hasOwn(visionWorkers,v.worker))return 'Status unverified';
    return 'Loaded · '+visionWorkers[v.worker]+' · '+display;
  }
  function visualPackage(item){
    return item?.kind==='unified'&&item.vision?.schema==='ascent.vision.view.v1'&&
      typeof item.vision.display_name==='string'&&typeof item.vision.summary==='string'&&
      /^[a-z][a-z0-9-]{2,31}$/.test(item.id)&&/^[a-f0-9]{64}$/.test(item.sha256);
  }
  function compareVersions(a,b){
    const release=/^(\d+\.\d+\.\d+)(?:-([A-Za-z0-9.-]+))?$/;
    const left=release.exec(a.version),right=release.exec(b.version);
    const numeric={numeric:true};
    if(left&&right){
      return right[1].localeCompare(left[1],'en',numeric)||
        Number(!!left[2])-Number(!!right[2])||
        (right[2]||'').localeCompare(left[2]||'','en',numeric);
    }
    // Old packages report a build hash. A hash has no release precedence.
    return Number(!!right)-Number(!!left)||String(b.version).localeCompare(String(a.version),'en',numeric);
  }
  // Only the host's reviewed catalog can nominate Downloads files. Import
  // reopens and verifies each digest. Discovery never issues receiver actions.
  let syncing=null;
  function syncDownloads(request){
    if(syncing)return syncing;
    syncing=(async()=>{
      const discover=()=>request('/api/widgets/packages/discover','GET');
      const first=await discover();
      if(!first?.ok||!Array.isArray(first.automatic_imports)||!first.automatic_imports.length)return first;
      const imported=[],failed=[];
      for(const {source,name,sha256} of first.automatic_imports){
        if(source!=='downloads'||!name||!/^[a-f0-9]{64}$/.test(sha256))continue;
        try{
          const reply=await request('/api/widgets/packages/import','POST',{source,name,sha256});
          if(reply?.ok!==true)throw Error();
          imported.push({name,sha256});
        }catch{failed.push(name);}
      }
      const result=await discover();
      let confirmed=0;
      for(const pkg of imported){
        if(!result?.packages?.some(p=>p.source==='library'&&p.name===pkg.name&&p.sha256===pkg.sha256))
          failed.push(pkg.name);
        else confirmed++;
      }
      return {...result,autoImported:confirmed,autoFailed:failed};
    })().finally(()=>{syncing=null;});
    return syncing;
  }
  function storageRows(storage){
    if(!storage)return [];
    const size=k=>!Number.isSafeInteger(k)||k<0?'Unavailable':
      k>=1048576?(k/1048576).toFixed(1)+' GiB':k>=1024?(k/1024).toFixed(1)+' MiB':k+' KiB';
    const free=value=>value&&Number.isSafeInteger(value.available_kib)&&value.total_kib>0?
      size(value.available_kib)+' available of '+size(value.total_kib):'Unavailable';
    const usage=storage.widgets_kib||{};
    return [['Internal storage',free(storage.internal)],['microSD',storage.sd?.mounted===false?'Not mounted':free(storage.sd)],
      ['RAM',free(storage.ram)],...Object.entries({picker:'Picker',tracker:'Tracker',tracker_preserved:'Tracker saved data',
        mapster:'Mapster and shared files',netrunner:'NetRunner',panel:'Panel service'})
        .map(([k,label])=>[label,size(usage[k])])];
  }
  function mount({root, document, request, advanced=false, onLoadedWidgets, onReceiverReport, selectedTarget=null, connected=false, receiverFamily=null, schedule=global.setTimeout, cancel=global.clearTimeout}) {
    let closed=false, pending=false, epoch=0, timer=null, observation=null, error='', actionResult='';
    const node=(tag,text,cls)=>{const value=document.createElement(tag);if(text!==undefined)value.textContent=text;if(cls)value.className=cls;return value;};
    root.replaceChildren();
    root.appendChild(node('h2','WIDGET MANAGER','page-head'));
    const packagesPanel=node('div',undefined,'panel');
    const packagesBody=node('div',undefined,'panel-body');
    packagesPanel.appendChild(packagesBody);root.appendChild(packagesPanel);
    packagesBody.appendChild(node('h3','WIDGET PACKAGES'));
    const actions=node('div',undefined,'toolbar');packagesBody.appendChild(actions);
    const rescan=node('button','Scan for widgets','secondary');rescan.type='button';actions.appendChild(rescan);
    const open=node('button','Open Widgets folder','secondary');open.type='button';actions.appendChild(open);
    const packageStatus=node('p');packageStatus.setAttribute('role','status');packagesBody.appendChild(packageStatus);
    const update=node('details');
    update.appendChild(node('summary','Review a signed widget update'));
    update.appendChild(node('p','Place the ZIP, catalog.json, catalog.json.sig and publisher.pub in Downloads. Verify the publisher fingerprint through a separate trusted channel. After approval, restart and import to use the desktop code. Loading or upgrading on the VRX is a separate action.'));
    const filename=node('input'),publisher=node('input');
    for(const [field,label] of [[filename,'ZIP filename'],[publisher,'Trusted publisher fingerprint (SHA256)']]){
      const wrapper=node('label',label);
      field.type='text';field.autocomplete='off';field.spellcheck=false;
      field.setAttribute('aria-label',label);
      wrapper.appendChild(field);update.appendChild(wrapper);
    }
    const check=node('button','Verify update','secondary'),approve=node('button','Approve update','secondary');
    const outcome=node('p');outcome.setAttribute('role','status');
    for(const control of [check,approve]){control.type='button';update.appendChild(control);}
    update.appendChild(outcome);packagesBody.appendChild(update);
    let checked=null,checking=false;
    function resetUpdate(){
      checked=null;approve.hidden=true;outcome.textContent='';
    }
    resetUpdate();
    filename.oninput=publisher.oninput=resetUpdate;
    async function reviewUpdate(commit){
      if(closed||checking||(commit&&!checked))return;
      const name=filename.value.trim(),fingerprint=publisher.value.trim();
      const body={name,fingerprint};
      if(commit){
        if(name!==checked.name||fingerprint!==checked.fingerprint){resetUpdate();return;}
        Object.assign(body,{confirmed:true,sha256:checked.sha256,catalog_sha256:checked.catalog_sha256});
      }
      checking=true;
      resetUpdate();
      for(const field of [filename,publisher,check,approve])field.disabled=true;
      outcome.textContent='Checking signature, package and compatibility…';
      try{
        const result=await request('/api/widgets/packages/'+(commit?'approve-update':'review-update'),'POST',body);
        if(closed)return;
        if(result?.ok!==true||result.name!==name||result.fingerprint!==fingerprint||
           result.approved!==commit||!['sha256','catalog_sha256','provider_sha256','receiver_sha256'].every(k=>/^[a-f0-9]{64}$/.test(result[k]))||
           (commit&&(result.sha256!==body.sha256||result.catalog_sha256!==body.catalog_sha256)))throw Error();
        if(commit){
          outcome.textContent='Approved '+name+'. Restart Ascent Control, then import the ZIP in Widget Packages. The VRX has not changed.';
        }else{
          if(!/^[0-9]+[.][0-9]+[.][0-9]+$/.test(result.receiver_version))throw Error();
          checked=result;
          outcome.textContent='Verified '+name+' · Desktop provider '+result.provider_sha256.slice(0,10)+
            ' · VRX component '+result.receiver_version+' ('+result.receiver_sha256.slice(0,10)+
            ') · Package SHA-256 '+result.sha256+' · Publisher '+fingerprint+'. Approve only if you trust both components.';
          approve.hidden=false;
        }
      }catch{
        if(!closed)outcome.textContent=commit?'Approval unconfirmed. Verify again before continuing.':
          'Verification failed. Check the four files, fingerprint and compatibility with this build.';
      }finally{
        checking=false;
        for(const field of [filename,publisher,check,approve])field.disabled=false;
      }
    }
    check.onclick=()=>reviewUpdate(false);
    approve.onclick=()=>reviewUpdate(true);
    const packageTable=node('table');
    packageTable.style.tableLayout='fixed';
    function packageHeader(receiver=false){
      const header=node('thead'),row=node('tr');
      for(const label of (receiver?['Widget','Imported version','VRX version','VRX status','']:['Widget','Package version','Location','Library status',''])){
        const cell=node('th',label);cell.setAttribute('scope','col');
        if(!label)cell.setAttribute('aria-label','Widget actions');
        row.appendChild(cell);
      }
      header.appendChild(row);
      return header;
    }
    packageTable.appendChild(packageHeader());
    const packageRows=node('tbody');packageTable.appendChild(packageRows);packagesBody.appendChild(packageTable);
    const result=node('p');result.setAttribute('role','status');packagesBody.appendChild(result);
    const details=node('details',undefined,'panel');
    details.appendChild(node('summary','Package validation details','panel-title'));
    const body=node('div',undefined,'panel-body');details.appendChild(body);
    if(advanced)root.appendChild(details);
    const status=node('p');status.setAttribute('role','status');status.setAttribute('aria-live','polite');body.appendChild(status);
    const time=node('p',undefined,'muted');body.appendChild(time);
    const table=node('table');table.style.tableLayout='fixed';const header=node('thead');const heading=node('tr');
    for(const label of ['Package','Version','File','Package check']){const column=node('th',label);column.setAttribute('scope','col');heading.appendChild(column);}
    header.appendChild(heading);table.appendChild(header);const rows=node('tbody');table.appendChild(rows);body.appendChild(table);
    body.appendChild(node('p','Publisher identity and receiver installation have not been verified.','notice'));
    const sources={library:'Widgets library', downloads:'Downloads',
      application:'AC / AC+ folder',application_widgets:'AC / AC+ Widgets folder'};
    const titles=Object.assign(Object.create(null),{tracker:'Tracker',picker:'Picker',netrunner:'NetRunner',mapster:'Mapster'});
    function packageRow(name, build, state, entries, filename, destination=packageRows, location,tone){
      const row=node('tr');
      if(destination===packageRows&&filename)row.title=filename;
      row.appendChild(node('td',name));
      if(destination===receiverRows)row.appendChild(node('td',location));
      row.appendChild(node('td',build));
      if(destination===packageRows)row.appendChild(node('td',location));
      const stateClass=destination===receiverRows?(tone??{Loaded:'good',Unloaded:'muted'}[state]):undefined;
      row.appendChild(node('td',state,stateClass));
      const actions=node('td',undefined,'widget-package-actions');row.appendChild(actions);
      if(destination===packageRows && entries.length===1 && entries[0].action==='import'){
        const entry=entries[0];
        const button=node('button','IMPORT','secondary');button.type='button';
        button.setAttribute('aria-label',entry.label);
        button.title=entry.label;
        button.onclick=()=>refreshPackages(entry.action,entry.body);
        actions.appendChild(button);
      }else if(entries.length){
        const menu=node('div',undefined,'widget-package-menu-items');
        menu.id=(destination===packageRows?'widget-package-menu-':'receiver-widget-menu-')+destination.children.length;
        menu.setAttribute('popover','auto');
        const gear=node('button','⚙','secondary widget-package-gear');gear.type='button';
        gear.setAttribute('aria-label','Actions for '+name);
        gear.setAttribute('popovertarget',menu.id);
        gear.title='Actions for '+name;
        gear.onclick=()=>{
          const bounds=gear.getBoundingClientRect();
          menu.style.left=Math.max(8,bounds.right-240)+'px';
          menu.style.top=Math.max(8,Math.min(bounds.bottom+6,global.innerHeight-150))+'px';
        };
        if(filename)menu.appendChild(node('bdi',filename,'widget-package-filename'));
        for(const entry of entries){
          if(entry.detail){menu.appendChild(node('p',entry.detail,'muted'));continue;}
          const button=node('button',entry.label,'secondary');button.type='button';
          button.onclick=()=>entry.run?entry.run():refreshPackages(entry.action,entry.body);menu.appendChild(button);
        }
        actions.appendChild(gear);actions.appendChild(menu);
      }
      destination.appendChild(row);
      return row;
    }
    const receiverRows=node('tbody');
    const receiverNotice=node('p');
    const importedVersions=new Map(), desktopOnly=new Set(), observations=new Map(), incoming=new Map();
    let verifiedReport=null;
    const recoveryBox=node('div');
    let review=null,repair=null;
    const repairBox=node('div',undefined,'max-repair');
    repairBox.setAttribute('role','status');
    const repairSteps={
      original:'Repair will restart the receiver. Keep it connected.',
      restart_required:'Restarting receiver…',
      ready:'Ready to finish the repair.',
      partial:'Repair was interrupted. Try again.',
      quarantined:'Ready to finish the repair.',
      restoring:'Restoration is incomplete. Check the receiver connection.',
      restored_restart_required:'Waiting for the receiver to restart.',
      restored:'The previous widgets are restored.',
      blocked:'Check the USB connection and Service Mode, then try again.'
    };
    const repairBoots=new Set();
    let repairTimer=null,repairError='';
    function cancelRepairCheck(){
      if(repairTimer!==null)cancel(repairTimer);
      repairTimer=null;
    }
    function repairStatus(report){
      if(!report?.max_repair||!/^ascent_vrx_max_(wf|hf)$/i.test(report.receiver.device_name))return null;
      const {state,backup_verified,automatic}=report.max_repair;
      if(state==='install'||state==='complete')return null;
      if(typeof state!=='string'||!Object.hasOwn(repairSteps,state)||typeof backup_verified!=='boolean'||
         !Number.isSafeInteger(report.selection_epoch)||report.selection_epoch<0||
         (state!=='original'&&!backup_verified))return {state:'blocked'};
      if(state==='original'&&review?.state!=='legacy')return {state:'blocked'};
      return {state,automatic:automatic===true};
    }
    function repairing(id){
      return (id==='picker'||id==='mapster')&&repair&&repair.state!=='restored';
    }
    function requestRepair(report,snapshot){
      if(closed||receiverBusy||!snapshot||repair!==snapshot||verifiedReport!==report)return;
      repairError='';
      if(!report||!['original','restart_required','ready','partial','quarantined'].includes(snapshot.state))
        return refreshReceiver();
      // Mark every attempted boot, including manual retries, before dispatch.
      repairBoots.add(receiverBoot(report));
      return refreshReceiver(null,null,{action:'repair',confirm:true,expected_state:snapshot.state,
        expected_target:report.receiver,expected_boot_id:receiverBoot(report),expected_selection_epoch:report.selection_epoch});
    }
    function canResume(report){
      return !!report&&repair?.state==='ready'&&repair.automatic&&!repairError&&!repairBoots.has(receiverBoot(report));
    }
    function resumeRepair(){
      if(closed||receiverBusy||packageBusy||repairError||!repair?.automatic)return;
      const report=verifiedReport,snapshot=repair;
      // Only a fresh status for the same receiver can resume an opted-in repair.
      if(canResume(report)){
        void requestRepair(report,snapshot);
      }else if(snapshot.state==='restart_required'&&repairTimer===null){
        repairTimer=schedule(()=>{
          repairTimer=null;
          if(!closed&&!receiverBusy&&!packageBusy&&repair===snapshot&&verifiedReport===report)
            void refreshReceiver();
        },15000);
      }
    }
    function showRepair(report,busy=false){
      repairBox.replaceChildren();
      repairBox.hidden=!repair;
      if(!repair)return;
      const snapshot=repair;
      const {state,automatic}=snapshot;
      const copy=node('div');
      copy.appendChild(node('strong','Mapster and Picker'));
      const message=busy||canResume(report)?'Repairing widgets… Keep the VRX connected.':
        repairError||(!automatic&&state==='restart_required'?'Resume repair to restart the receiver.':repairSteps[state]);
      copy.appendChild(node('p',message));
      repairBox.appendChild(copy);
      if(busy||canResume(report)||state==='restored'||state==='restored_restart_required'||
         (!repairError&&automatic&&state==='restart_required'))return;
      const button=node('button','Repair','action');
      button.type='button';
      button.onclick=()=>requestRepair(report,snapshot);
      repairBox.appendChild(button);
    }

    function reviewing(id){
      return (review?.state==='legacy'||review?.state==='mixed')&&(id==='picker'||id==='mapster');
    }
    function showRecovery(report){
      review=['install','complete'].includes(report?.max_repair?.state)?null:legacyReview(report);
      repair=repairStatus(report);
      if(!repair){repairError='';showRepair(null);}
      recoveryBox.replaceChildren();
      recoveryBox.hidden=!review||!!repair;
      if(!review||repair)return;
      const summary={
        legacy:'Mapster and Picker share an older installation. AC+ cannot verify the original release.',
        mixed:'Mapster and Picker files do not match a single known installation.',
        unavailable:'AC+ could not check for a shared Mapster and Picker installation.'
      };
      const message=node('p',summary[review.state],'notice warn');
      message.setAttribute('role','status');
      recoveryBox.appendChild(message);
      const details=node('details');
      details.appendChild(node('summary','Review Mapster and Picker recovery'));
      details.appendChild(node('p',review.state==='unavailable'
        ?'Check USB and Service Mode, then check again. If the problem persists, save the report for support.'
        :'Save the report for support. Preserve the existing widgets, maps and settings before changing firmware. Only use Repair when AC+ offers it for this installation.'));
      if(review.state!=='unavailable'){
        const locations={legacy_path:'running from the shared folder',absent:'not running',
          multiple:'multiple processes',other:'running from another location'};
        const checks=node('ul');
        for(const [name,key] of [['Mapster engine','engine'],['Runtime bridge','bridge'],['Picker overlay','picker']])
          checks.appendChild(node('li',name+' · '+locations[review.evidence[key]]));
        checks.appendChild(node('li',review.evidence.manifest_verified
          ?'Five files match the local manifest.':'The five shared files could not be verified.'));
        details.appendChild(checks);
      }
      details.appendChild(node('p','This diagnostic contains only installation checks. It omits device identifiers and cannot restore files.','muted'));
      const text=JSON.stringify(review,null,2);
      details.appendChild(node('pre',text));
      recoveryBox.appendChild(details);
      const bar=node('div',undefined,'toolbar');
      const save=node('button','Save recovery report','secondary');
      const retry=node('button','Check again','secondary');
      const result=node('span');result.setAttribute('role','status');
      const current=()=>!closed&&!receiverBusy&&verifiedReport===report;
      save.type=retry.type='button';
      retry.onclick=()=>{if(current())return refreshReceiver();};
      save.onclick=()=>{
        if(!current())return;
        try{
          const url=global.URL.createObjectURL(new global.Blob([text],{type:'application/json'}));
          try{
            const link=node('a');
            link.href=url;
            link.download='ascent-max-widget-recovery.json';
            link.click();
            result.textContent='Download requested. Nothing was uploaded.';
          }finally{global.setTimeout(()=>global.URL.revokeObjectURL(url),1000);}
        }catch{
          details.open=true;
          result.textContent='Download unavailable. Copy the report above.';
        }
      };
      for(const item of [save,retry,result])bar.appendChild(item);
      recoveryBox.appendChild(bar);
    }
    function pendingUpgrade(id,observed){
      const pkg=incoming.get(id), report=verifiedReport;
      if(!pkg||!observed||!report||!sameReceiver(report.receiver,selectedTarget))return null;
      const row=boundWidgets(report)?.[id];
      if(!['running','present'].includes(row?.receiver_state)||
         !row.importable_upgrades?.includes(pkg.version)||!observed.version||
         compareVersions(pkg,{version:observed.version})>=0||
         observed.entries.some(item=>item.action==='update'&&item.version===pkg.version))return null;
      return {label:'Import and upgrade to '+pkg.version,action:'update',version:pkg.version,
        run:()=>upgradeFromDisk(id,pkg,report)};
    }
    async function upgradeFromDisk(id,pkg,report){
      if(closed||packageBusy||receiverBusy||incoming.get(id)!==pkg||verifiedReport!==report)return;
      const original=boundWidgets(report)?.[id];
      const operation=await refreshPackages('import',{source:pkg.source,name:pkg.name,sha256:pkg.sha256},true);
      if(closed||!operation)return;
      if(!operation.packages.some(item=>item.id===id&&item.source==='library'&&item.name===pkg.name&&
          item.kind==='unified'&&item.sha256===pkg.sha256&&item.version===pkg.version)){
        receiverNotice.textContent='Import could not be verified. Rescan the packages before upgrading.';
        return;
      }
      // Import alone grants no receiver authority. Require a new, exact host offer.
      await refreshReceiver(null,{id,version:pkg.version,original,report});
    }
    function observe(id, version, status, entries, importedOnly=false, tone){
      observations.set(id,{version,status,entries,importedOnly,tone});
    }
    const storageBox=node('details');
    function renderStatus(){
      const sizes=storageRows(verifiedReport?.receiver_storage);
      storageBox.hidden=!sizes.length;
      storageBox.replaceChildren();
      if(sizes.length){
        storageBox.appendChild(node('summary','Widget storage · '+sizes[0][1]+' internally'));
        for(const [name,value] of sizes)storageBox.appendChild(node('p',name+' · '+value,'muted'));
        storageBox.appendChild(node('p','Internal file sizes may exceed compressed disk usage.','muted'));
      }
      receiverRows.replaceChildren();
      const showTracker=!['classic','pro'].includes(receiverFamily);
      const ids=new Set([...importedVersions.keys(),...observations.keys()]);
      if(!showTracker)ids.delete('tracker');
      if(reviewing('mapster')){ids.add('mapster');ids.add('picker');}
      for(const id of [...ids].sort()){
        if(repairing(id))continue;
        if(reviewing(id)){
          packageRow(titles[id],'—',review.state==='legacy'?'Legacy · Shared installation':'Unverified · Review required',
            [],null,receiverRows,importedVersions.get(id)??'—');
          continue;
        }
        const observed=observations.get(id);
        if(observed?.importedOnly&&!importedVersions.has(id))continue;
        const fallback=desktopOnly.has(id)?'Desktop only':selectedTarget||connected?'Unknown':'Offline';
        const upgrade=pendingUpgrade(id,observed);
        const entries=upgrade?[upgrade,...observed.entries]:observed?.entries??[];
        const status=id!=='netrunner'&&entries.some(entry=>entry.action==='update')?(observed?.status??fallback)+' · Upgrade available':observed?.status??fallback;
        packageRow(Object.hasOwn(titles,id)?titles[id]:id,observed?.version??'—',
          status,entries,null,receiverRows,importedVersions.get(id)??'—',status===observed?.status?observed.tone:undefined);
      }
    }
    function syncImports(items){
      importedVersions.clear();
      desktopOnly.clear();
      const releases=new Map();
      for(const item of items){
        if(item.source!=='library'||!['unified','host','preview','monitor'].includes(item.kind)||
           typeof item.version!=='string'||!item.version)continue;
        if(item.kind==='preview'&&Object.hasOwn(titles,item.id))continue;
        const current=releases.get(item.id);
        if(!current||item.kind==='unified'&&current.kind==='host'||current.kind==='monitor'&&item.kind!=='monitor'||
           current.kind===item.kind&&compareVersions(item,current)<0)releases.set(item.id,item);
      }
      for(const [id,item] of releases){
        if(item.kind==='preview')desktopOnly.add(id);
        importedVersions.set(id,item.kind==='monitor'?'Build '+item.version:item.version);
      }
      renderStatus();
    }
    let receiverBusy=false, refreshAfterImport=false, lastUnload=null, lastPickerUnload=null;
    {
      const receiverPanel=node('div',undefined,'panel');
      const receiverBody=node('div',undefined,'panel-body');
      receiverBody.appendChild(node('h3','WIDGET STATUS'));
      receiverBody.appendChild(node('p',selectedTarget?selectedTarget.device_name+' · Serial '+selectedTarget.serial_number:connected?'VRX STATUS UNKNOWN':'VRX DISCONNECTED','muted'));
      receiverNotice.setAttribute('role','status');
      if(!selectedTarget)receiverNotice.textContent=connected
        ?'Receiver status is unavailable. Check the selected device and Service Mode.'
        :'Offline tools remain available in the sidebar. Connect a VRX to check installed widgets.';
      receiverBody.appendChild(receiverNotice);
      receiverBody.appendChild(repairBox);
      receiverBody.appendChild(recoveryBox);
      const receiverTable=node('table');
      receiverTable.style.tableLayout='fixed';
      receiverTable.appendChild(packageHeader(true));
      receiverTable.appendChild(receiverRows);
      receiverBody.appendChild(receiverTable);
      receiverBody.appendChild(storageBox);
      receiverPanel.appendChild(receiverBody);
      root.appendChild(receiverPanel);
    }
    let finishWait=null;
    function waitForStatus(delay){
      return new Promise(resolve=>{
        const token=schedule(()=>{finishWait=null;resolve();},delay);
        finishWait=()=>{cancel(token);finishWait=null;resolve();};
      });
    }
    const labels={recover:'Resume',install:'Load',update:'Upgrade',rollback:'Roll back',unload:'Unload',show:'Show overlay',hide:'Hide overlay'};
    async function refreshReceiver(operation,afterImport,repairRequest){
      if(!selectedTarget||closed||receiverBusy||reviewing(operation?.widget_id))return;
      receiverBusy=true;
      cancelRepairCheck();
      const priorReport=verifiedReport,priorRepair=repair;
      verifiedReport=null;
      if(!repair)showRecovery(null);
      else if(repairRequest)showRepair(null,true);
      observations.clear();renderStatus();
      receiverNotice.textContent=operation?'Applying receiver widget change…':repair?'':'Reading receiver widgets…';
      let actionProblem='',panelNotice='',restartRequired=false;
      try{
        if(repairRequest){
          const reply=await request('/api/widgets/manager/repair','POST',repairRequest).catch(()=>null);
          if(closed)return;
          if(reply?.ok===true&&reply.state==='restart_required'){
            // A restart interrupts USB. Delay the first status read and discard all
            // write authority until the new boot and receiver are verified.
            repair={state:reply.state,automatic:true};
            showRepair(null);
            return;
          }
          if(reply?.ok!==true){
            const failures={
              MAX_REPAIR_PACKAGES_REQUIRED:'Import Mapster and Picker, then try again.',
              MAX_REPAIR_RESTART_REQUIRED:'The receiver needs to restart. Try again.',
              DEVICE_BUSY:'The VRX is busy. Try again in a moment.',
              RECEIVER_BINDING_CHANGED:'Reconnect the same VRX and try again.',
              WIDGET_BOOT_CHANGED:'The VRX restarted. Check the connection and try again.'
            };
            repairError=Object.hasOwn(failures,reply?.error)?failures[reply.error]:
              'Repair could not be confirmed. Check the connection and try again.';
          }
        }
        if(operation){
          const {version,...body}=operation;
          const reply=await request('/api/widgets/manager/action','POST',body).catch(()=>null);
          if(closed)return;
          restartRequired=reply?.ok===true&&reply.reboot_required===true;
          if(operation.widget_id==='tracker'&&operation.action==='unload'&&
             reply?.ok===true&&reply.warning==='TRACKER_UNLOADED_PANEL_UNCONFIRMED')
            panelNotice='Front panel status could not be confirmed. Check the display before any further panel operation.';
          else if(reply?.ok!==true){
            if(priorReport?.lifecycle?.widgets?.[operation.widget_id]?.vision)
              actionProblem=reply?.error==='WIDGET_ARCHIVE_INVALID'?'Import the verified visual package before loading.':
                'The visual service could not confirm this change. Check the refreshed status before retrying.';
            else if(operation.widget_id==='mapster'&&['MAPSTER_REVIEWED_PACKAGE_REQUIRED','WIDGET_PROVIDER_ARCHIVE_UNVERIFIED','WIDGET_ARCHIVE_INVALID'].includes(reply?.error))
              actionProblem='Import the verified Mapster ZIP and retry.';
            else if(reply?.error==='TRACKER_PACKAGE_REQUIRED')
              actionProblem='Import the reviewed Tracker package before unloading.';
            else if(reply?.error==='TRACKER_PREFLIGHT_UNCONFIRMED')
              actionProblem='Tracker did not confirm readiness. No change was sent. Check the refreshed receiver status.';
            else if(reply?.error==='TRACKER_RESTORE_SPACE')
              actionProblem='Tracker needs more internal storage. Free space on the receiver before trying again.';
            else if(reply?.error==='TRACKER_REHEARSAL_UNCONFIRMED')
              actionProblem='Tracker could not confirm the restore check. No stop request was sent. Refresh receiver status.';
            else if(reply?.error==='TRACKER_ROLLED_BACK_DRAIN')
              actionProblem='Tracker restarted. A process, socket or the display port was still busy during shutdown.';
            else if(reply?.error==='TRACKER_ROLLED_BACK_BRIDGE')
              actionProblem='Tracker restarted. The receiver bridge did not stop.';
            else if(reply?.error?.startsWith('TRACKER_ROLLED_BACK_'))
              actionProblem='Tracker could not finish unloading. The previous station restarted. Refresh receiver status.';
            else if(reply?.error==='TRACKER_UNLOAD_UNCONFIRMED')
              actionProblem='Tracker passed the restore check, but the receiver did not confirm removal. Check the refreshed startup and display status before retrying.';
            else if(reply?.error==='TRACKER_INSTALL_UNCONFIRMED')
              actionProblem='Tracker installation was not confirmed. Keep the saved copy and check the refreshed receiver status.';
            else if(reply?.error==='TRACKER_RECOVERY_UNVERIFIED')
              actionProblem='Tracker recovery could not be verified. Keep the saved copy and refresh this receiver.';
            else if(reply?.error==='PICKER_REVIEWED_PACKAGE_REQUIRED'||reply?.error==='WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
              actionProblem='Import the current Picker ZIP into the Widgets library.';
            else if(reply?.error==='PICKER_RECEIVER_LOCK_HELD')
              actionProblem='Picker is locked. Let the current operation finish. After an interruption, retry in six minutes. If still locked, check the receiver.';
            else if(['PICKER_LOCK_UNCONFIRMED','PICKER_LOCK_RELEASE_UNCONFIRMED'].includes(reply?.error))
              actionProblem='Picker could not verify the receiver lock. Refresh the receiver status before retrying.';
            else if(reply?.error==='PICKER_PAYLOAD_REQUIRED'||reply?.error==='PICKER_PAYLOAD_UNVERIFIED')
              actionProblem='Import the current Picker ZIP before loading.';
            else if(['NETRUNNER_RELEASE_UNVERIFIED','NETRUNNER_RECEIPT_UNVERIFIED','NETRUNNER_RECEIPT_UNCONFIRMED'].includes(reply?.error))
              actionProblem='NetRunner could not verify the paired release. Check the imported ZIP and refresh receiver status.';
            else if(reply?.error==='NETRUNNER_CARD_CHANGED')
              actionProblem='The microSD card state changed. Check the card and review the refreshed NetRunner status.';
            else if(reply?.error==='NETRUNNER_CARD_BUSY')
              actionProblem='NetRunner needs an idle Wi-Fi radio and writable microSD card.';
            else if(reply?.error==='NETRUNNER_CARD_UNCONFIRMED')
              actionProblem='NetRunner could not confirm the card change. Check receiver status before retrying.';
            else if(reply?.error==='NETRUNNER_RECOVERY_CONFLICT')
              actionProblem='Recovery could not verify the earlier update. Check the package and receiver before retrying.';
            else if(reply?.error==='WIDGET_BOOT_CHANGED')
              actionProblem='The receiver restarted. Review the refreshed widget status before trying again.';
            else {
              const reasons={
                WIDGET_HOST_SETUP_UNCONFIRMED:'Shared widget startup files were not confirmed.',
                MAPSTER_CLASSIC_STARTUP_UNCONFIRMED:'Mapster startup could not be attached.',
                MAPSTER_CLASSIC_ACTION_UNCONFIRMED:'Mapster runtime change was not confirmed.',
                MAPSTER_PAIR_MISMATCH:'Mapster files and the receiver release record do not match.',
                MAPSTER_CLASSIC_OWNERSHIP_UNVERIFIED:'The existing Mapster installation could not be identified.',
                PICKER_CLASSIC_STEP_UNCONFIRMED:'The Picker change was not confirmed by the receiver. Refresh the receiver status before retrying.',
                PICKER_LOAD_UNCONFIRMED:'Picker did not confirm startup. Refresh Widget Status and use Load if the runtime is still unavailable.',
                PICKER_CLASSIC_LAYOUT_UNVERIFIED:'The shared Picker layout could not be verified. Refresh the receiver status before retrying.',
                DEVICE_BUSY:'Another receiver operation is in progress.'
              };
              const code=typeof reply?.error==='string'&&/^(?:MAPSTER|PICKER|TRACKER|NETRUNNER|WIDGET|SERVICE|SSH|RECEIVER|DEVICE)_[A-Z_]{1,64}$/.test(reply.error)?reply.error:'';
              const reason=reasons[code]||'The receiver did not verify the widget change.';
              actionProblem=titles[operation.widget_id]+' · '+labels[operation.action]+' — '+reason+(code?' ('+code+')':'');
            }
          }
        }
        let report,bootId;
        const unload=operation?.action==='unload'&&!actionProblem&&Number.isSafeInteger(priorReport?.selection_epoch);
        for(let attempt=0; ;attempt++){
          // An overlapping clock check or panel read owns the device. Retry
          // only a refused read. No action or timed-out request is replayed.
          let transientReads=0;
          const restarting=priorRepair?.automatic&&priorRepair.state==='restart_required'&&!repairRequest;
          const delays=restarting?[0,5000,10000,15000,15000,15000,15000]:[0,750,2000,4000,8000,12000,12000];
          for(const delay of delays){
            if(delay){
              if(!priorRepair)receiverNotice.textContent=report?.error==='DEVICE_BUSY'
                ? 'Receiver busy. Waiting to read widget status…'
                : 'Receiver connection interrupted. Retrying widget status…';
              await waitForStatus(delay);
              if(closed||refreshAfterImport&&!operation)return;
            }
            report=await request('/api/widgets/manager/status','GET');
            if(closed||refreshAfterImport&&!operation)return;
            if(report?.ok===true)break;
            if(report?.error==='DEVICE_BUSY')continue;
            if(!['RECEIVER_CHANNEL_FAILED','SSH_OBSERVATION_TIMEOUT','WIDGET_STATUS_UNAVAILABLE'].includes(report?.error)
                ||(!restarting&&++transientReads>=2))break;
          }
          if(report?.ok!==true){
            const reason=report?.error;
            if(reason==='DESKTOP_HOST_SESSION_REQUIRED')throw Error('Desktop session unavailable. Restart Ascent Control to reconnect Widget Manager.');
            if(reason==='RECEIVER_CHANNEL_FAILED')throw Error('Receiver connection failed. Check USB networking and refresh widget status.');
            if(reason==='DEVICE_BUSY')throw Error('Receiver is still busy. Refresh widget status when the current operation finishes.');
            if(reason==='WIDGET_BOOT_CHANGED'||reason==='RECEIVER_BINDING_CHANGED')
              throw Error('Receiver session changed. Refresh the selected receiver.');
            if(reason==='Error: Widget Manager request timed out.')
              throw Error('Widget status timed out. Check the connection and refresh widget status.');
            if(typeof reason==='string'&&/^(?:WIDGET|SSH|RECEIVER|SERVICE|ENROLLMENT)_[A-Z_]{1,60}$/.test(reason))
              throw Error('Widget status unavailable ('+reason+'). Check the connection and Service Mode.');
          }
          if(report?.ok!==true||!sameReceiver(report.receiver,selectedTarget))throw Error('Could not verify widgets on the selected receiver.');
          bootId=receiverBoot(report);
          if(!bootId)throw Error('Could not verify the receiver boot.');
          if(operation&&Number.isSafeInteger(operation.expected_selection_epoch)&&
             (report.selection_epoch!==operation.expected_selection_epoch||
              report.receiver.device_id!==operation.expected_target.device_id||
              bootId!==operation.expected_boot_id||!boundWidgets(report)))
            throw Error('Receiver session changed. Refresh the selected receiver.');
          if(!unload)break;
          const row=report.lifecycle.widgets[operation.widget_id];
          if(row?.receiver_state!=='absent'||row.operations?.load?.available===true||
             (operation.widget_id==='tracker'&&report.tracker_inventory?.station_reason==='access_denied'))break;
          if(attempt===2){
            actionProblem='Unloaded. LOAD is unavailable. Check the package and refresh receiver status.';
            break;
          }
          receiverNotice.textContent='Unloaded. Checking LOAD availability…';
          await waitForStatus(attempt===0?750:1500);
          if(closed)return;
        }
        const receiverActionTarget={expected_target:report.receiver,expected_boot_id:bootId};
        if(operation&&!actionProblem&&operation.expected_boot_id!==bootId)
          actionProblem='The receiver restarted before the widget change could be verified.';
        onReceiverReport?.(report);
        const widgets=boundWidgets(report);
        if(widgets){verifiedReport=report;showRecovery(report);}
        if(priorRepair&&!widgets){
          repair={state:'blocked'};
          repairError='Reconnect the same VRX and try again.';
          recoveryBox.replaceChildren();recoveryBox.hidden=true;
        }
        if(afterImport){
          const {id,version,original,report:prior}=afterImport;
          const row=widgets?.[id], update=row?.operations?.update;
          const offers=update?.available===true&&Array.isArray(update.offers)?update.offers.filter(
            entry=>entry?.receiver_payload_version===version&&typeof entry.release_id==='string'):[];
          if(!reviewing(id)&&!repairing(id)&&offers.length===1&&receiverBoot(prior)===bootId&&prior.receiver.device_id===report.receiver.device_id&&
             Number.isSafeInteger(report.selection_epoch)&&report.selection_epoch===prior.selection_epoch&&
             row.receiver_state===original.receiver_state&&row.receiver_payload_version===original.receiver_payload_version){
            receiverBusy=false;
            return await refreshReceiver({widget_id:id,action:'update',version,confirm:true,...receiverActionTarget,
              expected_selection_epoch:report.selection_epoch,
              release_id:offers[0].release_id});
          }
          actionProblem='Imported. VRX unchanged. Review the receiver and package compatibility before upgrading.';
        }
        const netrunner=widgets?.netrunner;
        if(lastUnload&&(lastUnload.bootId!==bootId||netrunner?.receiver_state!=='absent'))lastUnload=null;
        const loaded=netrunner?.receiver_state==='present';
        const installed=loaded&&typeof netrunner.receiver_payload_version==='string'?netrunner.receiver_payload_version:null;
        const picker=widgets?.picker;
        const receiverPicker=picker?.page_source==='receiver';
        const pickerState=receiverPicker?picker.receiver_state:null;
        const pickerVersion=receiverPicker&&typeof picker.receiver_payload_version==='string'?picker.receiver_payload_version:null;
        if(lastPickerUnload&&(lastPickerUnload.bootId!==bootId||pickerState!=='absent'))lastPickerUnload=null;
        if(operation&&!actionProblem){
          if(priorReport?.lifecycle?.widgets?.[operation.widget_id]?.vision){
            const row=widgets?.[operation.widget_id];
            const before=priorReport.lifecycle.widgets[operation.widget_id];
            const verified=operation.action==='unload'?row?.receiver_state==='absent':
              operation.action==='recover'&&before.receiver_state==='interrupted'?
                row?.receiver_state===(before.receiver_payload_version?'running':'absent')&&
                  (row.receiver_payload_version===before.receiver_payload_version||
                    (before.receiver_payload_version&&row.receiver_payload_version===before.vision.pending&&
                      before.vision.pending===operation.version))&&
                  (!before.receiver_payload_version||['ready','submitted','hidden'].includes(row.vision?.display)):
              row?.receiver_state==='running'&&row.receiver_payload_version===operation.version&&
                (operation.action!=='hide'||row.vision?.display==='hidden')&&
                (operation.action!=='show'||['ready','submitted'].includes(row.vision?.display));
            if(!verified)actionProblem='The receiver did not confirm the requested visual service state.';
          }else if(operation.widget_id==='tracker'){
            const state=widgets?.tracker;
            if(operation.action==='unload'){
              if(state?.receiver_state!=='absent'||report.tracker_inventory?.station_action!=='install')
                actionProblem='Tracker removal or the saved copy could not be verified.';
            }else if(state?.receiver_state!=='running'||!state.startup||
                     (operation.version==='Legacy'?state.legacy!==true:state.receiver_payload_version!==operation.version))
              actionProblem='Tracker startup could not be verified.';
          }else if(operation.widget_id==='mapster'){
            const state=widgets?.mapster;
            if(operation.action==='unload'){
              if(state?.receiver_state!=='absent'||report.mapster_inventory?.files_present!==false)
                actionProblem='The receiver did not verify Mapster removal.';
            }else if(restartRequired&&state?.receiver_state==='runtime_unavailable'&&
                     state.receiver_payload_version===operation.version){
              actionProblem='Restart the receiver to finish Mapster setup. Runtime unconfirmed.';
            }else if(state?.receiver_state!=='running'||state.receiver_payload_version!==operation.version||
                     report.mapster_inventory?.runtime_verified!==true)
              actionProblem='The receiver did not verify the Mapster runtime.';
          }else if(operation.widget_id==='picker'){
            const observed=report.picker_inventory;
            if(['unload','recover'].includes(operation.action)){
              if(pickerState==='absent'&&observed?.state==='Absent')lastPickerUnload={bootId,version:operation.version};
              else actionProblem='The receiver did not verify Picker removal.';
            }else if(operation.action==='show'||operation.action==='hide'){
              if(pickerState!=='running'||pickerVersion!==operation.version||observed?.visible!==(operation.action==='show'))
                actionProblem='The receiver did not verify Picker visibility.';
            }else if(pickerState==='running'&&pickerVersion===operation.version&&
                     observed?.state==='Loaded'&&observed.version===operation.version){
              lastPickerUnload=null;
            }else actionProblem='The receiver did not verify the Picker runtime.';
          }else if(operation.action==='unload'||(operation.action==='recover'&&
                   (operation.release_id.endsWith('@clear')||operation.release_id.startsWith('netrunner-classic-')))){
            if(netrunner?.receiver_state==='absent'&&report.files_present===false)lastUnload={bootId,version:operation.version};
            else actionProblem='The receiver did not verify removal.';
          }else if(installed===operation.version){
            lastUnload=null;
          }else actionProblem='The receiver did not verify the requested version.';
        }
        function lifecycleActions(widgetId){
          const operations=widgets?.[widgetId]?.operations;
          const interrupted=widgets?.[widgetId]?.receiver_state==='interrupted';
          const recoveryLabel=interrupted&&widgets[widgetId].vision?
            (widgets[widgetId].receiver_payload_version?'Resume interrupted update':'Discard incomplete install'):null;
          const actions=interrupted?[['recover','recover'],['rollback','rollback']]:[['load','install'],['update','update'],['rollback','rollback'],['unload','unload']];
          if(widgetId==='picker'&&pickerState==='running'){
            actions.unshift(['show','show'],['hide','hide']);
          }
          if(widgets?.[widgetId]?.vision&&widgets[widgetId].receiver_state!=='interrupted'){
            actions.unshift(['show','show'],['hide','hide'],['recover','recover']);
          }
          return actions.flatMap(([name,action])=>{
            const entry=operations?.[name];
            if(entry?.available!==true||!Array.isArray(entry.offers))return [];
            return entry.offers.filter(offer=>typeof offer?.release_id==='string'&&typeof offer.receiver_payload_version==='string')
              .map(offer=>({
                action,version:offer.receiver_payload_version,
                label:action==='recover'&&recoveryLabel?recoveryLabel:
                  widgetId==='tracker'&&offer.receiver_payload_version==='Legacy'&&action!=='rollback'?labels[action]:
                  ['install','update','rollback','recover'].includes(action)?labels[action]+' '+offer.receiver_payload_version:labels[action],
                run:()=>refreshReceiver({widget_id:widgetId,action,confirm:true,...receiverActionTarget,
                  expected_selection_epoch:report.selection_epoch,
                  release_id:offer.release_id,version:offer.receiver_payload_version})
              }));
          });
        }
        for(const [id,row] of Object.entries(widgets||{})){
          if(!row?.vision||typeof row.display_name!=='string')continue;
          titles[id]=row.display_name;
          const entries=Number.isSafeInteger(report.selection_epoch)?lifecycleActions(id):[];
          observe(id,row.receiver_payload_version||'—',visionStatus(row),entries);
        }
        const archives=Array.isArray(report.release_archives)?report.release_archives:[];
        const imported=archives.find(item=>item?.state==='verified'&&typeof item.version==='string');
        const showNetRunner=loaded||lastUnload||imported||report.files_present;
        const storage=netrunner&&report.receiver?.device_name==='Ascent_VRX'?report.widget_storage:null;
        const wifiProblem=({insert_sd:'Insert a microSD card for Wi-Fi',check_mount:'Check the microSD mount',
          check_wifi_assets:'Check Wi-Fi files on the microSD card'})[storage?.netrunner_wifi];
        const cardHint=({radio_busy:'Turn off Wi-Fi before changing NetRunner',
          check_radio:'Wi-Fi state unavailable · Refresh receiver status',
          low_space:'Load requires 5 MiB free on the microSD card',
          check_space:'Check available microSD space'})[storage?.netrunner_change];
        if(netrunner?.receiver_state==='interrupted'){
          const actions=lifecycleActions('netrunner');
          observe('netrunner','—',actions.length?'Interrupted':'Recovery required',actions);
          if(!actions.length&&!actionProblem)actionProblem=cardHint||
            (storage?.sd_writable===false?'NetRunner recovery requires a writable microSD card.':
              'NetRunner could not verify its files. Keep the backup and refresh receiver status.');
        }else if(storage?.sd_mounted===true){
          const card=storage.sd_writable===false?'microSD read-only':
            storage.sd_writable===true?'microSD mounted':'Check microSD access';
          const space=Number.isSafeInteger(storage.sd_free_mib)&&storage.sd_free_mib>=0?
            ' · '+storage.sd_free_mib+' MiB free':'';
          const files=storage.wifi_assets==='verified'?'Wi-Fi files verified':
            storage.wifi_assets==='absent'?'Wi-Fi files missing':'Wi-Fi files unverified';
          const actions=lifecycleActions('netrunner');
          const detail=[cardHint,wifiProblem,files,card+space].filter(Boolean).join(' · ');
          if(installed){
            observe('netrunner',installed,'Loaded',[...actions,{detail}]);
          }else{
            const state=netrunner.receiver_state==='absent'?'Unloaded':'Unknown';
            observe('netrunner','—',state,[...actions,{detail}]);
          }
        }else if(!loaded&&wifiProblem){
          observe('netrunner','—',wifiProblem,[]);
        }else if(showNetRunner||netrunner?.receiver_state==='absent')
          observe('netrunner',installed??'—',
            loaded?'Loaded':netrunner?.receiver_state==='absent'&&!report.files_present?'Unloaded':'Unknown',
            lifecycleActions('netrunner'),!showNetRunner);
        if(receiverPicker){
          const actions=lifecycleActions('picker');
          const needed=picker.required_package_version;
          const packageHint=picker.operations?.load?.reason==='classic_picker_package_missing'&&/^\d+\.\d+\.\d+$/.test(needed)
            ?' · Download Picker '+needed+' and scan for widgets to manage this receiver.':'';
          if(pickerState==='running'||pickerState==='runtime_unavailable'){
            const status=pickerState==='running'?'Loaded':'Runtime unavailable';
            const reason=picker.operations?.unload?.reason;
            const blocked={
              picker_overlay_in_use:'The receiver has the Picker display library open. This can happen even with the OSD hidden.',
              picker_uart_in_use:'The receiver is using the Picker serial library.',
              picker_libraries_in_use:'The receiver is still using Picker files.',
              picker_package_required:'Import the matching Picker package before unloading.'
            };
            if(picker.operations?.unload?.available===false&&Object.hasOwn(blocked,reason)){
              actions.push({action:'unload',label:labels.unload,run:()=>{
                if(!closed&&!receiverBusy&&verifiedReport===report)
                  receiverNotice.textContent='Cannot unload Picker. '+blocked[reason];
              }});
            }
            observe('picker',pickerVersion??'—',status+packageHint,actions);
          }else if(pickerState==='interrupted'){
            observe('picker','—','Removal interrupted',actions);
          }else if(pickerState==='absent'){
            const load=actions.find(entry=>entry.action==='install');
            observe('picker','—','Unloaded'+packageHint,actions,!packageHint&&!lastPickerUnload&&!load);
          }else{
            const reason=picker.operations?.load?.reason;
            const version=picker.required_package_version;
            const required=/^\d+\.\d+\.\d+$/.test(version)?'Picker '+version:'Picker';
            const hint=reason==='classic_picker_package_missing'?' · Download '+required+' and scan for widgets to check receiver status.':
              reason==='classic_picker_startup_package_missing'?' · Download '+required+' and scan for widgets to restore startup files.':
              reason==='classic_picker_startup_unverified'?' · Picker startup could not be verified.':'';
            observe('picker','—','Unknown'+hint,[]);
          }
        }
        const tracker=widgets?.tracker;
        if((tracker?.legacy===true||typeof tracker?.receiver_payload_version==='string')&&typeof tracker.startup==='boolean'&&
           ['running','runtime_unavailable'].includes(tracker.receiver_state)){
          const runtime=tracker.receiver_state==='running'?'Loaded':'Runtime unavailable';
          const entries=Number.isInteger(report.selection_epoch)?lifecycleActions('tracker'):[];
          const hint=tracker.operations?.unload?.reason==='tracker_package_required'
            ? tracker.legacy?' · Import Tracker to unload':
              ' · Import Tracker '+tracker.receiver_payload_version+' for recovery before unloading or upgrading'
            : '';
          observe('tracker',tracker.legacy?'Legacy':tracker.receiver_payload_version,runtime+' · Startup '+(tracker.startup?'on':'off')+hint,entries);
        }else if(tracker?.receiver_state==='interrupted'){
          const entries=Number.isInteger(report.selection_epoch)?lifecycleActions('tracker'):[];
          observe('tracker',report.tracker_inventory?.package_action?'—':'Legacy','Interrupted · Resume to restore Tracker',entries,!entries.length);
        }else if(tracker?.receiver_state==='absent'){
          const entries=Number.isInteger(report.selection_epoch)?lifecycleActions('tracker'):[];
          observe('tracker','—',entries.length&&!report.tracker_inventory?.package_action?'Unloaded · Recovery saved':'Unloaded',entries,!entries.length);
        }
        const mapster=widgets?.mapster;
        let mapsterNotice='';
        if(mapster?.legacy===true&&mapster.receiver_state==='running'){
          const upgrades=lifecycleActions('mapster').filter(entry=>entry.action==='update'&&
            Number.isInteger(report.selection_epoch));
          observe('mapster','Legacy',upgrades.length?'Upgrade restarts Mapster and Picker':
            'Engine running · Industrial AC migration required',upgrades);
        }else if(mapster?.receiver_state==='runtime_unavailable'&&mapster.receiver_payload_version===null){
          const entries=lifecycleActions('mapster').filter(entry=>entry.action==='install');
          observe('mapster','—','Industrial AC stopped · Load starts Mapster and Picker',entries,!entries.length);
        }else if(['running','runtime_unavailable'].includes(mapster?.receiver_state)){
          const version=mapster.receiver_payload_version;
          const inventory=report.mapster_inventory;
          const running=mapster.receiver_state==='running';
          const status=[running?'Loaded':'Runtime unavailable'];
          if(inventory?.ok===true&&inventory.installed_version===version&&inventory.files_present===true){
            if(running&&inventory.map_file_missing===true)status.push('Map file missing');
            if(inventory.overlay_failed===true){
              status.push('Display overlay failed');
              mapsterNotice='Mapster is installed. The receiver fell back to its stock display.';
            }else if(inventory.overlay_attached===false)status.push('Overlay not confirmed');
            if(running&&inventory.map_file_missing===true&&!mapsterNotice)
              mapsterNotice='Open Mapster to load a map.';
          }
          if(typeof version==='string'&&version)
            observe('mapster',version,status.join(' · '),
              lifecycleActions('mapster').filter(entry=>entry.action==='unload'?
                entry.version===version:['install','update','rollback'].includes(entry.action)));
        }else if(mapster?.receiver_state==='absent'){
          const actions=lifecycleActions('mapster').filter(entry=>entry.action==='install');
          observe('mapster','—','Unloaded',actions,!actions.length);
        }
        showRepair(verifiedReport);
        renderStatus();
        receiverNotice.textContent=[actionProblem,panelNotice].filter(Boolean).join(' ')||(restartRequired?'Restart the receiver to finish applying widget changes.':
          review||repair?'':mapsterNotice&&(!operation||operation.widget_id==='mapster')?mapsterNotice:
          pickerState==='unknown'?'Picker status could not be verified.':
          operation?'Widget status verified.':receiverRows.children.length?'':'No receiver widgets found.');
      }catch(problem){
        if(!closed){
          onReceiverReport?.(null);
          if(priorRepair){
            verifiedReport=null;
            repair={state:'blocked'};
            repairError='Reconnect the same VRX and try again.';
            showRepair(null);
            receiverNotice.textContent='';
            return;
          }
          receiverNotice.textContent=[actionProblem,panelNotice,problem.message||'Receiver widget status is unavailable.'].filter(Boolean).join(' ');
        }
      }finally{
        receiverBusy=false;
        if(refreshAfterImport){refreshAfterImport=false;void refreshReceiver();}
        else resumeRepair();
      }
    }
    // Presentation only. Keep the complete discovery result for the sidebar and receiver.
    function conflictingBuild(versions,key){return versions.get(key)?.size>1;}
    function displayPackages(items,incompatible=[]){
      const copies=new Map(), versions=new Map(), prefixes=new Map();
      for(const item of items){
        if(!item||typeof item.name!=='string'||typeof item.id!=='string'||!Object.hasOwn(sources,item.source))continue;
        if(visualPackage(item))titles[item.id]=item.vision.display_name;
        const digest=/^[a-f0-9]{64}$/.test(item.sha256)?item.sha256:null;
        const versionKey=JSON.stringify([item.id,item.kind,item.version,item.variant]);
        const key=JSON.stringify([versionKey,digest||item.name]);
        if(!copies.has(key))copies.set(key,{item,digest,versionKey,locations:[]});
        const group=copies.get(key);
        group.locations.push(sources[item.source]+' · '+item.name);
        if(item.source==='library')group.item=item;
        if(!digest)continue;
        if(!versions.has(versionKey))versions.set(versionKey,new Set());
        versions.get(versionKey).add(digest);
        const prefix=digest.slice(0,10);
        if(!prefixes.has(prefix))prefixes.set(prefix,new Set());
        prefixes.get(prefix).add(digest);
      }
      const groups=[...copies.values()];
      incoming.clear();
      for(const {item,digest,versionKey} of groups){
        if(!digest||item.kind!=='unified'||item.source==='library'||conflictingBuild(versions,versionKey)||
           groups.some(g=>g.item.source==='library'&&g.item.id===item.id&&g.item.kind==='unified'&&compareVersions(g.item,item)<=0))continue;
        if(!incoming.has(item.id)||compareVersions(item,incoming.get(item.id))<0)incoming.set(item.id,item);
      }
      syncImports(groups.filter(g=>!conflictingBuild(versions,g.versionKey)).map(group=>group.item));
      for(const item of incompatible){
        if(item?.reason!=='package_verification_failed'||!Object.hasOwn(titles,item.id)||!Object.hasOwn(sources,item.source))continue;
        packageRow(titles[item.id],item.version,'INCOMPATIBLE · Package verification failed. Download a fresh ZIP.',
          [],item.name,packageRows,sources[item.source]);
      }
      const unifiedIds=new Set(groups.filter(({item})=>item.kind==='unified'&&item.source==='library').map(({item})=>item.id));
      const bundledPages=new Set(groups.filter(({item,versionKey})=>item.source==='library'&&
        item.kind==='unified'&&item.desktop_name&&!conflictingBuild(versions,versionKey))
        .map(({item})=>JSON.stringify([item.id,item.desktop_name])));
      const widgets=new Map();
      for(const group of groups){
        const {item,digest,versionKey}=group;
        if(unifiedIds.has(item.id)&&item.source==='library'&&['receiver','monitor'].includes(item.kind)&&
           (!item.receiver_page||group.locations.length===1&&bundledPages.has(JSON.stringify([item.id,item.name])))&&
           !conflictingBuild(versions,versionKey))continue;
        if(digest){
          group.conflict=conflictingBuild(versions,versionKey);
          const matches=[...prefixes.get(digest.slice(0,10))].filter(other=>other!==digest);
          let length=10;
          while(matches.some(other=>other.startsWith(digest.slice(0,length))))length++;
          group.prefix=digest.slice(0,length);
        }
        if(!widgets.has(item.id))widgets.set(item.id,[]);
        widgets.get(item.id).push(group);
      }
      for(const id of [...widgets.keys()].sort()){
        const name=Object.hasOwn(titles,id)?titles[id]:id;
        const releases=new Set(),older=[];
        for(const group of widgets.get(id).sort((a,b)=>compareVersions(a.item,b.item))){
          const {item,digest,conflict,locations,prefix}=group;
          releases.add(item.version);
          const inLibrary=item.source==='library';
          const body={source:item.source,name:item.name};
          if(digest)body.sha256=digest;
          const fileActions=inLibrary||conflict?[]:[{label:'Import '+name,action:'import',body}];
          const state=inLibrary?'IMPORTED':'ON DISK ONLY';
          const row=packageRow(name,item.version,state,fileActions,item.name,packageRows,sources[item.source]);
          if(item.variant){
            const variant=node('small',item.variant,'muted');
            variant.style.display='block';variant.style.overflowWrap='anywhere';
            row.children[0].appendChild(variant);
          }
          if(prefix){
            const hash=node('small',prefix,'muted');
            hash.style.display='block';hash.style.overflowWrap='anywhere';
            hash.title='SHA-256';hash.setAttribute('aria-label','SHA-256 prefix '+prefix);
            row.children[1].appendChild(hash);
          }
          if(conflict){
            const warning=node('div','VERSION CONFLICT');
            warning.title='Different files share this version. Review the copies before importing.';
            row.children[3].appendChild(warning);
          }
          if(locations.length>1){
            const details=node('details');
            details.appendChild(node('summary',locations.length+' copies'));
            for(const location of locations){
              const copy=node('div',location);copy.style.overflowWrap='anywhere';details.appendChild(copy);
            }
            row.children[2].replaceChildren(details);
          }
          if(releases.size>3&&!conflict){row.hidden=true;older.push(row);}
        }
        if(!older.length)continue;
        const row=node('tr'),cell=node('td'),toggle=node('button',undefined,'secondary');
        toggle.type='button';cell.colSpan=5;
        function expand(show){
          for(const previous of older)previous.hidden=!show;
          toggle.setAttribute('aria-expanded',String(show));
          toggle.textContent=show?'Hide older '+name+' packages':'Show older '+name+' packages ('+older.length+')';
        }
        toggle.onclick=()=>expand(older[0].hidden);
        expand(false);cell.appendChild(toggle);row.appendChild(cell);packageRows.appendChild(row);
      }
    }
    let packageBusy=false;
    async function refreshPackages(action, body,upgrade=false){
      if(closed||packageBusy)return;
      packageBusy=true;rescan.disabled=true;packageStatus.textContent='Scanning for widget packages…';
      packageRows.replaceChildren();
      try{
        if(action){
          const result=await request('/api/widgets/packages/'+action,'POST',body);
          if(closed)return;
          if(!result?.ok)throw Error('Widget action did not complete.');
          if(action==='import'&&!upgrade){
            if(receiverBusy)refreshAfterImport=true;
            else void refreshReceiver();
          }
        }
        const result=action?await request('/api/widgets/packages/discover','GET'):await syncDownloads(request);
        if(closed)return;
        if(result?.ok!==true||!Array.isArray(result.packages))throw Error('Widget packages are unavailable.');
        const declarative=Array.isArray(result.declarative)?result.declarative:[];
        const monitors=Array.isArray(result.monitors)?result.monitors:[];
        onLoadedWidgets?.({tracker:result.tracker,declarative,monitors,packages:result.packages});
        if(result.autoImported){
          if(receiverBusy)refreshAfterImport=true;
          else void refreshReceiver();
        }
        packageStatus.textContent=result.autoFailed?.length?'Could not verify automatic import of '+result.autoFailed.join(', ')+'. Scan again.':
          result.autoImported?'Verified packages imported automatically. The VRX has not changed.':
          action==='import'?'Package imported. The VRX has not changed.':
          result.packages.length?'':'No supported widget ZIPs found.';
        displayPackages(result.packages,Array.isArray(result.incompatible)?result.incompatible:[]);
        return result;
      }catch(problem){
        if(!closed){
          incoming.clear();syncImports([]);
          packageStatus.textContent=problem.message||'Widget package action was not confirmed.';
        }
      }finally{packageBusy=false;if(!closed){draw();resumeRepair();}}
    }
    function valid(doc){
      if(!doc||doc.schema!=='ascent.widget_catalog_host.v0'||!phases.has(doc.phase)||
         !Number.isSafeInteger(doc.generation)||doc.generation<0||doc.registration_performed!==false||
         doc.activation_performed!==false||doc.installation_checked!==false)return false;
      if(doc.phase==='COMPLETE'){
        const report=doc.result;
        if(!report||report.schema!=='ascent.widget_catalog.v0'||report.read_only!==true||
           report.registration_performed!==false||report.activation_performed!==false||
           report.installation_checked!==false||!Array.isArray(report.entries)||report.entries.length>64)return false;
        if(report.status==='OK'&&report.complete!==true)return false;
        if(report.status!=='OK'&&report.entries.length)return false;
      }
      return true;
    }
    const label=(labels,key,fallback)=>typeof key==='string'&&Object.prototype.hasOwnProperty.call(labels,key)?labels[key]:fallback;
    const text=(value,limit)=>typeof value==='string'&&value.length<=limit?value:'Not reported';
    function say(value){if(status.textContent!==value)status.textContent=value;}
    function draw(){
      open.disabled=pending;rescan.disabled=packageBusy||pending;
      result.textContent=actionResult;
      if(!advanced)return;
      rows.replaceChildren();time.textContent='';
      if(error){say(error);return;}
      if(!observation){say(pending?'Reading catalog status…':'Catalog has not been read.');return;}
      const phase=observation.phase;
      if(phase==='SCANNING')say('Checking widget packages…');
      else if(phase==='SCAN_DELAYED')say('Folder scan is taking longer than expected.');
      else if(phase==='FAILED')say('Catalog scan failed. Rescan to check again.');
      else if(phase==='CLOSED')say('Catalog host is closing.');
      else if(phase==='NOT_STARTED')say('Catalog scan has not started.');
      else {
        const report=observation.result;
        say(report.status==='OK'?(report.entries.length?'Widget package checks completed.':'No ZIP widget packages found.'):
          label(folderStates,report.status,'Catalog result is unavailable.'));
        if(typeof observation.observed_at==='string'&&observation.observed_at.length<=64&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(observation.observed_at)&&Number.isFinite(Date.parse(observation.observed_at)))
          time.textContent='Last scan completed at '+new Date(observation.observed_at).toISOString();
        for(const entry of report.entries){
          const row=node('tr');
          const verified=['VALIDATED_PREVIEW','DUPLICATE_COPY','VERSION_CONFLICT'].includes(entry?.status)&&entry.package?.validated===true&&
            entry.package.executable===false&&entry.package.publisher_verified===false;
          const values=[verified?text(entry.package.id,64):'Not validated',verified?text(entry.package.version,64):'Not established',
            text(entry?.source_name,255),label(packageStates,entry?.status,'Package check unavailable')];
          if(entry?.status==='VALIDATED_PREVIEW'&&!verified)values[3]='Package check unavailable';
          for(const [index,value] of values.entries()){const cell=node('td');cell.style.overflowWrap='anywhere';if(index<3)cell.className='mono';const isolated=node('bdi',value);cell.appendChild(isolated);row.appendChild(cell);}
          rows.appendChild(row);
        }
      }
    }
    function clearTimer(){if(timer!==null){cancel(timer);timer=null;}}
    function failure(code,action){
      if(code==='DESKTOP_HOST_SESSION_REQUIRED')return 'This catalog requires the desktop host session.';
      if(code==='FOLDER_OPEN_UNSUPPORTED')return 'Folder opening is available in the Windows desktop application.';
      if(code==='FOLDER_OPEN_REFUSED')return 'Folder opening was not confirmed. Check the Widgets folder before retrying.';
      if(code==='CATALOG_NOT_STARTED')return 'Catalog host is not available.';
      return action==='open'?'Folder-opening request did not finish. Check whether the folder opened before retrying.':
        action==='rescan'?'Rescan request did not finish. Catalog state is not established.':'Catalog status could not be read.';
    }
    async function read(action){
      if(closed||pending||observation?.phase==='CLOSED')return;
      clearTimer();pending=true;const serial=++epoch;error='';actionResult='';
      if(action)observation=null;
      draw();
      let actionAccepted=false;
      try{
        let reply=await request(action?paths[action]:paths.status,action?'POST':'GET');
        if(closed||serial!==epoch)return;
        if(reply?.error)throw {code:reply.error};
        if(action==='open'){
          if(reply?.ok!==true||reply.open_requested!==true)throw {code:'OPEN_NOT_CONFIRMED'};
          actionAccepted=true;actionResult='Folder opening requested.';
          if(!advanced)return;
          reply=await request(paths.status,'GET');
          if(closed||serial!==epoch)return;
          if(reply?.error)throw {code:reply.error};
        }
        if(!valid(reply))throw {code:'INVALID_CATALOG_REPLY'};
        observation=reply;
      }catch(problem){
        if(closed||serial!==epoch)return;
        observation=null;error=failure(problem?.code,actionAccepted?null:action);
        if(!advanced)actionResult=error;
      }finally{
        if(!closed&&serial===epoch){
          pending=false;draw();
          if(observation&&['SCANNING','SCAN_DELAYED'].includes(observation.phase))
            timer=schedule(()=>{timer=null;read();},750);
        }
      }
    }
    open.onclick=()=>read('open');
    rescan.onclick=()=>{if(advanced)read('rescan');return Promise.all([refreshPackages(),refreshReceiver()]);};
    draw();
    if(advanced)read();
    refreshPackages();
    refreshReceiver();
    return {close(){closed=true;epoch++;finishWait?.();clearTimer();cancelRepairCheck();}};
  }
  global.AscentWidgetCatalog=Object.freeze({mount,storageRows,boundWidgets,compareVersions,syncDownloads,
    visualPackage,visionStatus});
})(globalThis);
