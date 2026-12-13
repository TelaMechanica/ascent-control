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
  function mount({root, document, request, advanced=false, onLoadedWidgets, onOpenMonitor, onReceiverReport, selectedTarget=null, schedule=global.setTimeout, cancel=global.clearTimeout}) {
    let closed=false, pending=false, epoch=0, timer=null, observation=null, error='', actionResult='';
    const node=(tag,text,cls)=>{const value=document.createElement(tag);if(text!==undefined)value.textContent=text;if(cls)value.className=cls;return value;};
    root.replaceChildren();
    root.appendChild(node('h2','WIDGET MANAGER','page-head'));
    const packagesPanel=node('div',undefined,'panel');
    const packagesBody=node('div',undefined,'panel-body');
    packagesPanel.appendChild(packagesBody);root.appendChild(packagesPanel);
    const actions=node('div',undefined,'toolbar');packagesBody.appendChild(actions);
    const rescan=node('button','Scan for widgets','secondary');rescan.type='button';actions.appendChild(rescan);
    const open=node('button','Open Widgets folder','secondary');open.type='button';actions.appendChild(open);
    const packageStatus=node('p');packageStatus.setAttribute('role','status');packagesBody.appendChild(packageStatus);
    const packageTable=node('table');
    packageTable.style.tableLayout='fixed';
    function packageHeader(){
      const header=node('thead'),row=node('tr');
      for(const label of ['Name','Version','Status','']){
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
    const titles={tracker:'Tracker',picker:'Picker',netrunner:'NetRunner',mapster:'Mapster'};
    function packageRow(name, build, state, entries, filename, destination=packageRows){
      const row=node('tr');
      if(destination===packageRows&&filename)row.title=filename;
      row.appendChild(node('td',name));
      row.appendChild(node('td',build));
      const stateClass=destination===receiverRows?{Loaded:'good',Unloaded:'bad',Imported:'muted'}[state]:undefined;
      row.appendChild(node('td',state,stateClass));
      const actions=node('td',undefined,'widget-package-actions');row.appendChild(actions);
      if(destination===desktopRows){
        for(const entry of entries){
          const button=node('button',entry.label,'secondary');button.type='button';
          button.onclick=()=>entry.run?entry.run():refreshPackages(entry.action,entry.body);
          actions.appendChild(button);
        }
      }else if(destination===packageRows && entries.length===1 && entries[0].action==='import'){
        const entry=entries[0];
        const button=node('button','↓','secondary widget-package-gear');button.type='button';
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
          const button=node('button',entry.label,'secondary');button.type='button';
          button.onclick=()=>entry.run?entry.run():refreshPackages(entry.action,entry.body);menu.appendChild(button);
        }
        actions.appendChild(gear);actions.appendChild(menu);
      }
      destination.appendChild(row);
    }
    const receiverRows=node('tbody');
    const receiverNotice=node('p');
    let receiverBusy=false, lastUnload=null, lastPickerUnload=null;
    if(selectedTarget){
      const receiverPanel=node('div',undefined,'panel');
      const receiverBody=node('div',undefined,'panel-body');
      receiverBody.appendChild(node('h3','VRX widgets'));
      receiverBody.appendChild(node('p',selectedTarget.device_name+' · Serial '+selectedTarget.serial_number,'muted'));
      receiverNotice.setAttribute('role','status');
      receiverBody.appendChild(receiverNotice);
      const receiverTable=node('table');
      receiverTable.style.tableLayout='fixed';
      receiverTable.appendChild(packageHeader());
      receiverTable.appendChild(receiverRows);
      receiverBody.appendChild(receiverTable);
      receiverPanel.appendChild(receiverBody);
      root.appendChild(receiverPanel);
    }
    const desktopRows=node('tbody');
    const desktopPanel=node('div',undefined,'panel');
    const desktopBody=node('div',undefined,'panel-body');
    const desktopTable=node('table');
    desktopTable.style.tableLayout='fixed';
    desktopTable.appendChild(packageHeader('Version'));
    desktopTable.appendChild(desktopRows);
    desktopBody.appendChild(node('h3','PC widget tools'));
    desktopBody.appendChild(desktopTable);
    desktopPanel.appendChild(desktopBody);
    let desktopAttached=false;
    async function refreshReceiver(operation){
      if(!selectedTarget||closed||receiverBusy)return;
      receiverBusy=true;
      receiverRows.replaceChildren();
      receiverNotice.textContent=operation?'Applying receiver widget change…':'Reading receiver widgets…';
      let actionProblem='';
      try{
        if(operation){
          const {version,...body}=operation;
          const reply=await request('/api/widgets/manager/action','POST',body).catch(()=>null);
          if(closed)return;
          if(reply?.ok!==true){
            if(reply?.error==='PICKER_REVIEWED_PACKAGE_REQUIRED'||reply?.error==='WIDGET_PROVIDER_ARCHIVE_UNVERIFIED')
              actionProblem='Import the current Picker ZIP into the Widgets library.';
            else if(reply?.error==='PICKER_PAYLOAD_REQUIRED'||reply?.error==='PICKER_PAYLOAD_UNVERIFIED')
              actionProblem='Import the current Picker ZIP before loading.';
            else if(reply?.error==='WIDGET_BOOT_CHANGED')
              actionProblem='The receiver restarted. Review the refreshed widget status before trying again.';
            else actionProblem='The receiver did not verify the widget change.';
          }
        }
        const report=await request('/api/widgets/manager','GET');
        if(closed)return;
        if(report?.ok!==true||!sameReceiver(report.receiver,selectedTarget))throw Error('Could not verify widgets on the selected receiver.');
        const bootId=receiverBoot(report);
        if(!bootId)throw Error('Could not verify the receiver boot.');
        const receiverActionTarget={expected_target:report.receiver,expected_boot_id:bootId};
        if(operation&&!actionProblem&&operation.expected_boot_id!==bootId)
          actionProblem='The receiver restarted before the widget change could be verified.';
        onReceiverReport?.(report);
        const widgets=boundWidgets(report);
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
          if(operation.widget_id==='picker'){
            const observed=report.picker_inventory;
            if(operation.action==='unload'){
              if(pickerState==='absent'&&observed?.state==='Absent')lastPickerUnload={bootId,version:operation.version};
              else actionProblem='The receiver did not verify Picker removal.';
            }else if(operation.action==='show'||operation.action==='hide'){
              if(pickerState!=='running'||pickerVersion!==operation.version||observed?.visible!==(operation.action==='show'))
                actionProblem='The receiver did not verify Picker visibility.';
            }else if(pickerState==='running'&&pickerVersion===operation.version&&
                     observed?.state==='Loaded'&&observed.version===operation.version){
              lastPickerUnload=null;
            }else actionProblem='The receiver did not verify the Picker runtime.';
          }else if(operation.action==='unload'){
            if(netrunner?.receiver_state==='absent'&&report.files_present===false)lastUnload={bootId,version:operation.version};
            else actionProblem='The receiver did not verify removal.';
          }else if(installed===operation.version){
            lastUnload=null;
          }else actionProblem='The receiver did not verify the requested version.';
        }
        const labels={install:'Load',update:'Update',rollback:'Roll back',unload:'Unload',show:'Show overlay',hide:'Hide overlay'};
        function lifecycleActions(widgetId){
          const operations=widgets?.[widgetId]?.operations;
          const actions=[['load','install'],['update','update'],['rollback','rollback'],['unload','unload']];
          if(widgetId==='picker'&&pickerState==='running'){
            actions.unshift(['show','show'],['hide','hide']);
          }
          return actions.flatMap(([name,action])=>{
            const entry=operations?.[name];
            if(entry?.available!==true||!Array.isArray(entry.offers))return [];
            return entry.offers.filter(offer=>typeof offer?.release_id==='string'&&typeof offer.receiver_payload_version==='string')
              .map(offer=>({
                action,version:offer.receiver_payload_version,
                label:['install','update','rollback'].includes(action)?labels[action]+' '+offer.receiver_payload_version:labels[action],
                run:()=>refreshReceiver({widget_id:widgetId,action,confirm:true,...receiverActionTarget,
                  release_id:offer.release_id,version:offer.receiver_payload_version})
              }));
          });
        }
        const archives=Array.isArray(report.release_archives)?report.release_archives:[];
        const imported=archives.find(item=>item?.state==='verified'&&typeof item.version==='string');
        if(loaded||lastUnload||imported||report.files_present)
          packageRow('NetRunner',loaded?(installed??'—'):(lastUnload?.version??imported?.version??'—'),
            loaded?'Loaded':report.files_present?'Unknown':lastUnload?'Unloaded':'Imported',
            lifecycleActions('netrunner'),null,receiverRows);
        if(receiverPicker){
          const actions=lifecycleActions('picker');
          if(pickerState==='running'||pickerState==='runtime_unavailable'){
            packageRow('Picker',pickerVersion??'—',pickerState==='running'?'Loaded':'Runtime unavailable',actions,null,receiverRows);
          }else if(pickerState==='absent'){
            const load=actions.find(entry=>entry.action==='install');
            if(lastPickerUnload||load)
              packageRow('Picker',lastPickerUnload?.version??load.version,lastPickerUnload?'Unloaded':'Imported',actions,null,receiverRows);
          }else{
            packageRow('Picker','—','Unknown',[],null,receiverRows);
          }
        }
        receiverNotice.textContent=actionProblem||(operation?'Widget status verified.':receiverRows.children.length?'':'No receiver widgets found.');
      }catch(problem){
        if(!closed){
          onReceiverReport?.(null);
          receiverNotice.textContent=[actionProblem,problem.message||'Receiver widget status is unavailable.'].filter(Boolean).join(' ');
        }
      }finally{receiverBusy=false;}
    }
    let packageBusy=false;
    async function refreshPackages(action, body){
      if(closed||packageBusy)return;
      packageBusy=true;rescan.disabled=true;packageStatus.textContent='Scanning for widget packages…';
      packageRows.replaceChildren();desktopRows.replaceChildren();desktopPanel.hidden=true;
      try{
        if(action){
          const result=await request('/api/widgets/packages/'+action,'POST',body);
          if(closed)return;
          if(!result?.ok)throw Error('Widget action did not complete.');
          if(action==='import')void refreshReceiver();
        }
        const result=await request('/api/widgets/packages/discover','GET');
        if(closed)return;
        if(result?.ok!==true||!Array.isArray(result.packages))throw Error('Widget packages are unavailable.');
        const declarative=Array.isArray(result.declarative)?result.declarative:[];
        const monitors=Array.isArray(result.monitors)?result.monitors:[];
        onLoadedWidgets?.({tracker:result.tracker,declarative,monitors,packages:result.packages});
        const isPreviewAction=typeof body?.sha256==='string';
        packageStatus.textContent=action==='import'?'Package is in the Widgets library.':
          action==='load'?(isPreviewAction?'Widget preview loaded.':'Desktop view loaded.'):
          action==='unload'?(isPreviewAction?'Widget preview unloaded.':'Desktop view unloaded.'):
          (result.packages.length||result.tracker?.loaded||declarative.length||monitors.length)?'':'No supported widget ZIPs found.';
        const packages=new Map();
        for(const item of result.packages){
          if(!item||typeof item.name!=='string'||typeof item.id!=='string'||!Object.hasOwn(sources,item.source))continue;
          const key=JSON.stringify([item.name,item.sha256||null]);
          if(!packages.has(key)||item.source==='library')packages.set(key,item);
        }
        const activeTracker=result.tracker?.loaded===true?result.tracker:null;
        const trackerActions=activeTracker?[{label:'Close Tracker',action:'unload',body:{}}]:[];
        if(typeof activeTracker?.url==='string'&&/^http:\/\/127\.0\.0\.1:\d{1,5}\/$/.test(activeTracker.url))
          trackerActions.unshift({label:'Open Tracker',run:()=>onOpenMonitor?.('tracker')});
        let trackerListed=false;
        const listedPreviews=new Set();
        const listedMonitors=new Set();
        function monitorActions(view){
          const actions=[{label:'Close desktop view',action:'unload',body:{name:view.name}}];
          if(view.id!=='netrunner'&&typeof view.url==='string'&&/^http:\/\/127\.0\.0\.1:\d{1,5}\/$/.test(view.url))
            actions.unshift({label:'Open desktop view',run:()=>onOpenMonitor?.(view.id)});
          return actions;
        }
        const unifiedIds=new Set([...packages.values()].filter(item=>item.kind==='unified').map(item=>item.id));
        for(const item of packages.values()){
          if(unifiedIds.has(item.id)&&item.kind!=='unified')continue;
          const inLibrary=item.source==='library';
          const actions=[];
          const preview=declarative.find(view=>view?.id===item.id&&view.name===item.name&&view.sha256===item.sha256);
          const tracker=inLibrary&&item.kind==='host'&&activeTracker?.name===item.name;
          const monitor=inLibrary&&item.kind==='monitor'&&monitors.find(view=>view?.name===item.name);
          const name=preview?.display_name||(Object.hasOwn(titles,item.id)?titles[item.id]:item.id);
          const state=inLibrary?'Imported':'Available in '+sources[item.source];
          const fileActions=inLibrary?[]:[{label:'Import to Widgets',action:'import',body:{source:item.source,name:item.name}}];
          packageRow(name,item.version,state,fileActions,item.name);
          if(!inLibrary)continue;

          let desktopState='Ready';
          if(tracker){
            desktopState='Open';trackerListed=true;actions.push(...trackerActions);
          }else if(item.kind==='host'&&item.id==='tracker'){
            actions.push({label:'Open Tracker',run:async()=>{
              const loaded=await refreshPackages('load',{name:item.name});
              if(loaded?.tracker?.loaded===true&&loaded.tracker.name===item.name)
                onOpenMonitor?.('tracker');
            }});
          }else if(monitor){
            desktopState='Open';listedMonitors.add(monitor);actions.push(...monitorActions(monitor));
          }else if(item.kind==='monitor'&&item.id!=='netrunner'){
            actions.push({label:'Load desktop view',action:'load',body:{name:item.name}});
          }else if(preview){
            desktopState='Preview loaded';listedPreviews.add(preview);
            actions.push({label:'Unload preview',action:'unload',body:{id:preview.id,sha256:preview.sha256}});
          }else if(item.kind==='preview'&&/^[a-f0-9]{64}$/.test(item.sha256)
            &&!declarative.some(view=>view?.id===item.id)){
            actions.push({label:'Load preview',action:'load',body:{name:item.name,sha256:item.sha256}});
          }
          if(actions.length)packageRow(name,item.version,desktopState,actions,null,desktopRows);
        }
        if(activeTracker&&!trackerListed)packageRow('Tracker','','Open',trackerActions,null,desktopRows);
        for(const view of monitors){
          if(view&&Object.hasOwn(titles,view.id)&&!listedMonitors.has(view)&&!unifiedIds.has(view.id))
            packageRow(titles[view.id],view.build,'Open',monitorActions(view),null,desktopRows);
        }
        for(const view of declarative){
          if(!view||typeof view.id!=='string'||typeof view.text!=='string'||typeof view.display_name!=='string'
            ||!/^[a-f0-9]{64}$/.test(view.sha256))continue;
          if(!listedPreviews.has(view))
            packageRow(view.display_name,view.version,'Preview loaded',[
              {label:'Unload preview',action:'unload',body:{id:view.id,sha256:view.sha256}}],null,desktopRows);
        }
        if(desktopRows.children.length){
          if(!desktopAttached){root.appendChild(desktopPanel);desktopAttached=true;}
          desktopPanel.hidden=false;
        }
        return result;
      }catch(problem){
        if(!closed)packageStatus.textContent=problem.message||'Widget package action was not confirmed.';
      }finally{packageBusy=false;if(!closed)draw();}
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
    return {close(){closed=true;epoch++;clearTimer();}};
  }
  global.AscentWidgetCatalog=Object.freeze({mount,boundWidgets});
})(globalThis);
