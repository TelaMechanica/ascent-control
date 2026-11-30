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
  const receiverNames=Object.freeze({netrunner:'NetRunner',picker:'Picker',mapster:'Mapster'});
  const receiverStatusTimeoutMs=90000;
  const receiverActionTimeoutMs=250000;
  function matchesSelectedReceiver(info,selectedTarget){
    const target=info?.receiver;
    return info?.ok===true&&!!target&&(!selectedTarget||
      (target.device_name===selectedTarget.model&&target.serial_number===selectedTarget.serial_number));
  }
  function receiverNavigation(info,selectedTarget){
    if(!matchesSelectedReceiver(info,selectedTarget))return [];
    const installed=[];
    const add=(id,version,receiver)=>{
      if(typeof version!=='string'||!version||installed.some(item=>item.id===id))return;
      installed.push({id,name:receiverNames[id],version,serial:receiver.serial_number});
    };
    if(Array.isArray(info.release_archives)&&info.release_archives.some(archive=>archive.version===info.installed_version))
      add('netrunner',info.installed_version,info.receiver);
    for(const provider of Array.isArray(info.widget_providers)?info.widget_providers:[]){
      if(!Object.hasOwn(receiverNames,provider?.id)||provider.id==='netrunner'||provider.runtime_active===false||
        !matchesSelectedReceiver(provider,selectedTarget))continue;
      add(provider.id,provider.installed_version,provider.receiver);
    }
    return installed;
  }
  function mount({root, document, request, advanced=false, selectedReceiver=()=>null, selectedTarget=null, receiverActions=false, onLoadedWidgets, onReceiverActionSettled, schedule=global.setTimeout, cancel=global.clearTimeout}) {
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
    function packageTable(title, emptyLabel, showCompatibility=true){
      const panel=node('section',undefined,'panel');root.appendChild(panel);
      panel.appendChild(node('div',title,'panel-title'));
      const body=node('div',undefined,'panel-body');panel.appendChild(body);
      const table=node('table',undefined,'widget-package-table');table.setAttribute('aria-label',title);body.appendChild(table);
      const columns=node('colgroup');table.appendChild(columns);
      for(const width of ['24%','13%','25%','19%','19%']){
        const column=node('col');column.style.width=width;columns.appendChild(column);
      }
      const head=node('thead'), heading=node('tr');head.appendChild(heading);table.appendChild(head);
      const rows=node('tbody');table.appendChild(rows);
      const empty=node('p',emptyLabel,'muted');body.appendChild(empty);
      const data=[], headers=[];
      let column=0, direction=1;
      const labels=showCompatibility?['Name','Version','Status','Compatibility','']:['Name','Version','Status',''];
      for(const [index,label] of labels.entries()){
        const cell=node('th');cell.setAttribute('scope','col');heading.appendChild(cell);
        if(!showCompatibility&&label==='Status')cell.colSpan=2;
        if(!label){cell.setAttribute('aria-label','Widget actions');continue;}
        const button=node('button',label,'widget-package-sort');button.type='button';
        button.onclick=()=>{direction=column===index?-direction:1;column=index;drawRows();};
        headers.push(cell);cell.appendChild(button);
      }
      const collator=new Intl.Collator(undefined,{numeric:true,sensitivity:'base'});
      function drawRows(){
        for(const [index,header] of headers.entries()){
          if(index===column)header.setAttribute('aria-sort',direction===1?'ascending':'descending');
          else header.removeAttribute('aria-sort');
        }
        const sorted=[...data].sort((a,b)=>{
          const left=a.values[column], right=b.values[column];
          if(column===1&&(!left||!right))return Number(!left)-Number(!right);
          return direction*collator.compare(left,right);
        });
        rows.replaceChildren(...sorted.map(item=>item.row));
        empty.hidden=data.length>0||packageBusy;
      }
      return {title,body,data,drawRows};
    }
    let packageBusy=false;
    const imports=packageTable('PC packages','No packages found.');
    const receiver=selectedReceiver();
    const library=receiver?packageTable('VRX widgets','No receiver packages imported.',false):null;
    const review=node('section',undefined,'notice');review.hidden=true;
    if(library){
      const serial=selectedTarget?.serial_number;
      library.body.appendChild(node('p',selectedTarget?.name
        ?selectedTarget.name+(serial?' · Serial '+serial:'') : receiver,'muted'));
      library.body.appendChild(review);
    }else root.appendChild(node('p','Connect a VRX to manage its widgets.','muted'));
    let receiverBusy=false, desktopViews=null, unloadedVersion=null;
    function drawPackages(){imports.drawRows();library?.drawRows();}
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
    const profileLabels={classic:'Classic',max:'MAX',pro:'Pro'};
    function compatibility(item){
      if(item.kind!=='receiver')return ['—','muted','Receiver compatibility does not apply to this desktop package.'];
      const model=String(selectedReceiver()||'').toLowerCase();
      const receiver={
        ascent_vrx:'classic',ascent_vrx_max:'max',ascent_vrx_max_hf:'max',
        ascent_vrx_max_wf:'max',ascent_vrx_pro:'pro'
      }[model];
      const profiles=(Array.isArray(item.profiles)?item.profiles:[])
        .map(profile=>profile?.profile).filter(profile=>Object.hasOwn(profileLabels,profile));
      if(!receiver)return ['Unknown','muted',model?'This receiver family is not identified by the catalog.':'Connect a receiver to check compatibility.'];
      if(!profiles.length)return ['Unknown','muted','This package has no reviewed receiver-family declaration.'];
      const supported=profiles.includes(receiver);
      const detail='Declared receiver families: '+profiles.map(profile=>profileLabels[profile]).join(', ')+'.';
      return [supported?'Compatible':'Incompatible',supported?'good':'bad',detail];
    }
    function packageRow(name, build, state, item, entries, filename){
      const onReceiver=item.kind==='receiver'&&(item.source==='library'||item.source==='receiver');
      const table=onReceiver?library:imports;
      if(!table)return;
      const row=node('tr');
      const commit=/^[a-f0-9]{7,40}$/i.test(build||'');
      const buildLabel=commit||!build?'—':build;
      const packageType=item.source==='receiver'?'':item.kind==='receiver'?(item.profiles?.length>1?'Receiver bundle':'Receiver package')
        :item.kind==='preview'?'SDK preview':'Desktop widget';
      const nameCell=node('td');
      nameCell.appendChild(node('div',name));
      const variants={
        'ascent-tracker-widget-max-9e10d47.zip':'MAX and CrowPanel',
        'ascent-tracker-widget-bench-d619b80.zip':'CrowPanel flash',
        'ascent-tracker-widget-bench-f2310b8.zip':'Tracker bridge',
        'ascent-tracker-widget-bench-7c2c0a9.zip':'Earlier Tracker bridge'
      };
      const variant=Object.hasOwn(variants,filename)?' · '+variants[filename]:'';
      const commitDetail=advanced&&commit?' · Commit '+build.slice(0,7):'';
      if(packageType||variant||commitDetail)
        nameCell.appendChild(node('small',packageType+variant+commitDetail,'muted'));
      row.appendChild(nameCell);
      row.appendChild(node('td',buildLabel));
      const stateCell=node('td');row.appendChild(stateCell);
      const [label,color,reason]=compatibility(item);
      if(onReceiver)stateCell.colSpan=2;
      else{
        const compatibilityCell=node('td');
        const marker=node('span',label,color);marker.title=reason;
        marker.setAttribute('aria-label',label+'. '+reason);
        compatibilityCell.appendChild(marker);row.appendChild(compatibilityCell);
      }
      if(filename)nameCell.title=filename;
      const actions=node('td',undefined,'widget-package-actions');row.appendChild(actions);
      let receiverLoadActions, unloadNotice, closeMenu, defaultHint;
      if(table===imports){
        for(const entry of entries)appendAction(actions,entry);
      }else{
        const menu=node('div',undefined,'widget-package-menu-items');
        menu.id='widget-package-menu-'+library.data.length;
        menu.setAttribute('popover','auto');
        menu.setAttribute('role','dialog');
        menu.setAttribute('aria-label',name+' actions');
        const gear=node('button','⚙','secondary widget-package-gear');gear.type='button';
        gear.setAttribute('aria-label','Actions for '+name);
        gear.setAttribute('popovertarget',menu.id);
        gear.setAttribute('aria-haspopup','dialog');
        gear.title='Actions for '+name;
        gear.onclick=()=>{
          const bounds=gear.getBoundingClientRect();
          menu.style.left=Math.max(8,bounds.right-240)+'px';
          menu.style.top=Math.max(8,Math.min(bounds.bottom+6,global.innerHeight-150))+'px';
        };
        if(filename)menu.appendChild(node('bdi',filename,'widget-package-filename'));
        if(!entries.length){
          const message=label==='Incompatible'?'This package does not support the selected VRX.':
            label==='Unknown'?reason:'Compatible with the selected VRX. This build cannot load this receiver package.';
          defaultHint=node('p',message,'muted');menu.appendChild(defaultHint);
        }
        receiverLoadActions=node('div');
        closeMenu=()=>menu.hidePopover?.();
        unloadNotice=node('p','Unload is unavailable in this build.','muted');
        menu.appendChild(receiverLoadActions);menu.appendChild(unloadNotice);

        actions.appendChild(gear);actions.appendChild(menu);
      }
      const record={row,item,setState,setActions,values:[name,buildLabel==='—'||commit?'':buildLabel,state,label]};
      table.data.push(record);
      setState(state);
      function setState(value){
        stateCell.textContent=value;record.values[2]=value;
        if(receiverLoadActions){
          unloadNotice.hidden=value!=='Loaded';
        }
        stateCell.className=onReceiver?({'Loaded':'good','Unloaded':'bad'}[value]||'muted'):'';
      }
      function setActions(entries,message){
        if(!receiverLoadActions)return;
        receiverLoadActions.replaceChildren();
        for(const entry of entries)appendAction(receiverLoadActions,entry,closeMenu);
        if(message)receiverLoadActions.appendChild(node('p',message,'muted'));
        if(defaultHint)defaultHint.hidden=!!message||entries.length>0||record.values[2]==='Loaded';
        unloadNotice.hidden=!!message||record.values[2]!=='Loaded'||entries.some(entry=>entry.label==='Unload');
      }
      function appendAction(container,entry,before=()=>{}){
        if(entry.url){
          const link=node('a',entry.label,'secondary');link.href=entry.url;link.target='_blank';
          link.rel='noopener noreferrer';container.appendChild(link);
        }else{
          const button=node('button',entry.label,'secondary');button.type='button';
          button.onclick=()=>{
            before();
            return entry.run?entry.run():refreshPackages(entry.action,entry.body);
          };
          container.appendChild(button);
        }
      }
    }
    async function refreshPackages(action, body){
      if(closed||packageBusy||receiverBusy)return;
      packageBusy=true;rescan.disabled=true;packageStatus.textContent='Scanning for widget packages…';
      review.hidden=true;
      try{
        if(action){
          const result=await request('/api/widgets/packages/'+action,'POST',body);
          if(!result?.ok)throw Error('Widget action did not complete.');
          if(closed)return;
        }
        const result=await request('/api/widgets/packages/discover','GET');
        if(closed)return;
        if(result?.ok!==true||!Array.isArray(result.packages))throw Error('Widget packages are unavailable.');
        imports.data.length=0;if(library)library.data.length=0;
        const declarative=Array.isArray(result.declarative)?result.declarative:[];
        const monitors=Array.isArray(result.monitors)?result.monitors:[];
        const viewPackages=result.packages.filter(item=>item?.source==='library'&&item.kind==='monitor'&&
          Object.hasOwn(receiverNames,item.id));
        desktopViews={tracker:result.tracker,declarative,monitors,viewPackages};
        onLoadedWidgets?.(desktopViews);
        packageStatus.textContent=action==='import'?'Package is in the Widgets library.':
          action==='load'?'Desktop view opened.':
          action==='unload'?'Desktop view closed.':
          (result.packages.length||result.tracker?.loaded||declarative.length||monitors.length)?'':'No supported widget ZIPs found.';
        const packages=new Map();
        for(const item of result.packages){
          if(!item||typeof item.name!=='string'||typeof item.id!=='string'||!Object.hasOwn(sources,item.source))continue;
          const digest=/^[a-f0-9]{64}$/.test(item.sha256)?item.sha256:null;
          const key=JSON.stringify(digest?[item.kind,item.id,digest]:[item.name,item.kind,item.id]);
          const existing=packages.get(key);
          if(!existing||(existing.source!=='library'&&item.source==='library'))packages.set(key,item);
        }
        const activeTracker=result.tracker?.loaded===true?result.tracker:null;
        const trackerActions=activeTracker?[{label:'Close desktop view',action:'unload',body:{}}]:[];
        if(typeof activeTracker?.url==='string'&&/^http:\/\/127\.0\.0\.1:\d{1,5}\/$/.test(activeTracker.url))
          trackerActions.unshift({label:'Open Tracker',url:activeTracker.url});
        let trackerListed=false;
        const listedPreviews=new Set();
        const listedMonitors=new Set();
        function monitorActions(view){
          const actions=[{label:'Close desktop view',action:'unload',body:{name:view.name}}];
          if(typeof view.url==='string'&&/^http:\/\/127\.0\.0\.1:\d{1,5}\/$/.test(view.url))
            actions.unshift({label:'Open desktop view',url:view.url});
          return actions;
        }
        const bundled=new Set();
        for(const item of packages.values()){
          if(item.kind!=='receiver'||item.source!=='library')continue;
          for(const profile of Array.isArray(item.profiles)?item.profiles:[]){
            if(typeof profile.manager_release==='string')bundled.add(profile.manager_release+'.zip');
          }
        }
        for(const item of packages.values()){
          if(!advanced&&item.kind==='receiver'&&item.source==='library'&&bundled.has(item.name))continue;
          const inLibrary=item.source==='library';
          const actions=[];
          const preview=declarative.find(view=>view?.id===item.id&&view.name===item.name&&view.sha256===item.sha256);
          const tracker=inLibrary&&item.kind==='host'&&activeTracker?.name===item.name;
          const monitor=inLibrary&&item.kind==='monitor'&&monitors.find(view=>view?.name===item.name);
          let state=inLibrary?'Imported':'Available in '+sources[item.source];
          if(!inLibrary)actions.push({label:'Import to Widgets',action:'import',body:{source:item.source,name:item.name}});
          else if(tracker){
            state='Imported · View open';trackerListed=true;actions.push(...trackerActions);
          }else if(item.kind==='host'){
            actions.push({label:'Open desktop view',action:'load',body:{name:item.name}});
          }else if(monitor){
            state='Imported · View open';listedMonitors.add(monitor);actions.push(...monitorActions(monitor));
          }else if(item.kind==='monitor'){
            actions.push({label:'Open desktop view',action:'load',body:{name:item.name}});
          }else if(item.kind==='receiver'){
            state='Imported';
            if(item.id==='netrunner'&&receiverActions&&compatibility(item)[0]==='Compatible'){
              actions.push({label:'Receiver actions'});
            }
          }else if(preview){
            state='Imported · View open';listedPreviews.add(preview);
            actions.push({label:'Close desktop view',action:'unload',body:{id:preview.id,sha256:preview.sha256}});
          }else if(item.kind==='preview'&&/^[a-f0-9]{64}$/.test(item.sha256)
            &&!declarative.some(view=>view?.id===item.id)){
            actions.push({label:'Open desktop view',action:'load',body:{name:item.name,sha256:item.sha256}});
          }
          packageRow(preview?.display_name||(Object.hasOwn(titles,item.id)?titles[item.id]:item.id),item.version,state,item,actions,item.name);
        }
        if(activeTracker&&!trackerListed)packageRow('Tracker','','Imported · View open',{kind:'host'},trackerActions,activeTracker.name);
        for(const view of monitors){
          if(view&&Object.hasOwn(titles,view.id)&&!listedMonitors.has(view))
            packageRow(titles[view.id],view.build,'Imported · View open',{kind:'monitor'},monitorActions(view),view.name);
        }
        for(const view of declarative){
          if(!view||typeof view.id!=='string'||typeof view.text!=='string'||typeof view.display_name!=='string'
            ||!/^[a-f0-9]{64}$/.test(view.sha256))continue;
          if(!listedPreviews.has(view))
            packageRow(view.display_name,view.version,'Imported · View open',{kind:'preview',sha256:view.sha256},[
              {label:'Close desktop view',action:'unload',body:{id:view.id,sha256:view.sha256}}],view.name);
        }
        drawPackages();
        if(receiverActions&&library){
          const info=await request('/api/widgets/manager','GET').catch(()=>null);
          if(!closed)publishReceiverStatus(info);
        }
      }catch(problem){
        if(!closed)packageStatus.textContent=problem.message||'Widget package action was not confirmed.';
      }finally{packageBusy=false;if(!closed){drawPackages();draw();}}
    }
    const receiverErrors={
      RECEIVER_SELECTION_REQUIRED:'Connect and select a receiver.',
      RECEIVER_ENROLLMENT_REQUIRED:'Verify the selected receiver in Service Mode first.',
      ENROLLMENT_CREDENTIAL_CHANGED:'Verify the selected receiver with the current Service Mode key.',
      RECEIVER_BINDING_CHANGED:'The selected receiver changed. Check it again.',
      NETRUNNER_PROFILE_UNSUPPORTED:'NetRunner installation is unavailable for this receiver.',
      WIDGET_DOWNLOAD_REQUIRED:'Import the NetRunner bundle to prepare its receiver files.',
      WIDGET_ARCHIVE_INVALID:'The receiver package could not be verified.',
      WIDGET_LIFECYCLE_INCOMPLETE:'This receiver release is missing a required widget operation.',
      WIDGET_LIFECYCLE_UNREGISTERED:'This receiver release references an unapproved widget operation.',
      DEVICE_BUSY:'Another receiver operation is running.',
      NETRUNNER_LEGACY_DHCP_ACTIVE:'Stop NetRunner Wi-Fi before unloading this installation. Its DHCP client does not report an owner.',
      NETRUNNER_NETWORK_STATE_UNVERIFIED:'AC+ could not verify whether NetRunner Wi-Fi is running.',
      NETRUNNER_RECEIVER_LOCK_HELD:'NetRunner’s receiver operation lock is still present. AC+ kept the installed files.',
      NETRUNNER_OWNERSHIP_UNVERIFIED:'AC+ could not verify ownership of a startup file or other receiver files. Nothing was removed.',
      NETRUNNER_REMOVAL_TIMEOUT:'The receiver timed out during removal. Refresh its status before retrying.',
      NETRUNNER_REMOVAL_UNCONFIRMED:'The receiver did not verify removal.'
    };
    function receiverReleaseIds(item){
      const profiles=Array.isArray(item.profiles)?item.profiles:[];
      const ids=new Set(profiles.map(profile=>profile?.manager_release).filter(Boolean));
      if(!ids.size&&item.name?.startsWith('netrunner-'))ids.add(item.name.slice(0,-4));
      return ids;
    }
    const matchesReceiver=info=>matchesSelectedReceiver(info,selectedTarget);
    function publishReceiverStatus(info){
      const verified=matchesReceiver(info);
      const archives=verified&&Array.isArray(info.release_archives)?info.release_archives:[];
      const rows=library?.data||[];
      for(let i=rows.length-1;i>=0;i--){
        if(rows[i].item.source==='receiver')rows.splice(i,1);
      }
      const observedVersion=verified&&(info.installed_version||(info.files_present===false?info.unloaded_version||unloadedVersion:null));
      const observedRelease=archives.find(archive=>archive.version===observedVersion);
      if(library&&observedRelease&&!rows.some(row=>row.item.id==='netrunner'&&
        receiverReleaseIds(row.item).has(observedRelease.id))){
        packageRow('NetRunner',observedRelease.version,info.installed_version?'Loaded':'Unloaded',
          {id:'netrunner',kind:'receiver',source:'receiver',version:observedRelease.version,
            profiles:[{manager_release:observedRelease.id}]},[]);
      }
      const importedIds=new Set(rows.filter(row=>row.item.id==='netrunner'&&row.item.source==='library')
        .flatMap(row=>[...receiverReleaseIds(row.item)]));
      const releases=verified&&Array.isArray(info.available_releases)?info.available_releases:[];
      for(const row of rows){
        if(row.item.id!=='netrunner')continue;
        if(!verified&&compatibility(row.item)[0]==='Compatible'){
          row.setState('Status unavailable');
          row.setActions([]);
          continue;
        }
        const ids=receiverReleaseIds(row.item);
        const loaded=archives.some(archive=>ids.has(archive.id)&&archive.version===info.installed_version);
        row.setState(loaded?'Loaded':verified&&info.files_present===false&&row.item.version===(info.unloaded_version||unloadedVersion)?'Unloaded':'Imported');
        row.setActions(releases.filter(release=>Object.hasOwn(receiverActionLabels,release.action)&&
          (loaded ? (release.action==='update'&&importedIds.has(release.id))||
            (release.action==='unload'&&ids.has(release.id)) : release.action!=='unload'&&ids.has(release.id)))
          .map(release=>({label:['install','unload'].includes(release.action)?receiverActionLabels[release.action]:
            receiverActionLabels[release.action]+' to '+release.version,
          run:()=>inspectReceiver(row.item,null,release)})));
      }
      publishProviderStatus(info?.widget_providers,rows);
      library?.drawRows();
      if(desktopViews)onLoadedWidgets?.({...desktopViews,receiverWidgets:receiverNavigation(info,selectedTarget)});
    }
    const providerErrors={
      WIDGET_PROVIDER_ARCHIVE_UNVERIFIED:'This widget package does not match the reviewed build.',
      WIDGET_PROVIDER_FILES_MISSING:'The widget package is missing files required for this action.',
      WIDGET_PROGRAM_COMMAND_UNAPPROVED:'The widget requested a receiver action outside its reviewed operations.',
      WIDGET_PROGRAM_UNCONFIRMED:'The widget did not verify the receiver action.',
      PICKER_PAYLOAD_ABSENT:'Import the reviewed Picker receiver bundle to load Picker.',
      PICKER_PAYLOAD_REQUIRED:'Import the reviewed Picker receiver bundle to load Picker.',
      PICKER_PAYLOAD_UNVERIFIED:'AC+ could not verify the reviewed Picker files.',
      PICKER_TRANSFER_UNCONFIRMED:'The receiver could not verify the uploaded Picker file.',
      PICKER_LOAD_UNCONFIRMED:'The receiver did not report Picker running after loading.',
      PICKER_INSTALL_STATE_UNVERIFIED:'The receiver still has Picker files or an active Picker runtime.',
      PICKER_PROVIDER_REQUIRED:'Import the reviewed Picker desktop package to check this VRX.',
      PICKER_SHARED_RUNTIME:'Picker shares its receiver runtime with other widgets.',
      PICKER_LIBRARIES_IN_USE:'The receiver is still using Picker’s display libraries.',
      PICKER_OWNER_BUSY:'Picker is switching. Wait for it to finish before unloading.',
      PICKER_OWNER_FAULTED:'Picker reported a fault. Check its runtime before unloading.',
      PICKER_OWNER_UNVERIFIED:'The Picker runtime could not be verified.',
      PICKER_OWNERSHIP_UNVERIFIED:'AC+ could not verify ownership of the installed Picker files.',
      PICKER_RECEIVER_LOCK_HELD:'Picker’s receiver operation lock is still present.',
      RECEIVER_BINDING_CHANGED:receiverErrors.RECEIVER_BINDING_CHANGED,
    };
    function providerCanAct(provider,action,version){
      return matchesReceiver(provider)&&typeof provider.release_id==='string'&&provider.release_id.length>0&&
        (action==='install'?provider.can_load===true&&provider.load_version===version:
          provider.can_unload===true&&provider.installed_version===version);
    }
    function publishProviderStatus(providers,rows){
      if(!library)return;
      if(!Array.isArray(providers))providers=[];
      const picker=providers.some(provider=>provider?.id==='picker');
      if(!picker){
        for(const row of rows){
          if(row.item.id==='picker')
            row.setActions([],'Import the reviewed Picker desktop package to manage this VRX.');
        }
      }
      for(const provider of providers){
        if(!provider||!Object.hasOwn(titles,provider.id)||provider.id==='netrunner')continue;
        const verified=matchesReceiver(provider);
        const version=verified?provider.installed_version:null;
        const name=titles[provider.id];
        const unloadedVersion=verified&&provider.files_present===false?provider.unloaded_version:null;
        const recorded=version||unloadedVersion;
        if(recorded&&!rows.some(row=>row.item.id===provider.id&&row.item.version===recorded)){
          const state=version?(provider.runtime_active===false?'Runtime unavailable':'Loaded'):'Unloaded';
          packageRow(name,recorded,state,{id:provider.id,kind:'receiver',source:'receiver',version:recorded},[]);
        }
        for(const row of rows){
          if(row.item.id!==provider.id)continue;
          if(version&&version===row.item.version){
            const active=provider.runtime_active!==false;
            row.setState(active?'Loaded':'Runtime unavailable');
            row.setActions(providerCanAct(provider,'unload',version)?
              [{label:'Unload',run:()=>performProviderAction(provider.id,name,version,'unload')}]:[],
              providerErrors[provider.reason]||name+' removal is unavailable.');
          }else{
            const rowVersion=row.item.version;
            const unloaded=verified&&provider.files_present===false&&provider.unloaded_version===rowVersion;
            row.setState(unloaded?'Unloaded':verified?'Imported':'Status unavailable');
            const canLoad=row.item.source==='library'&&providerCanAct(provider,'install',rowVersion);
            row.setActions(canLoad?
              [{label:'Load',run:()=>performProviderAction(provider.id,name,rowVersion,'install')}]:[],
              providerErrors[provider.reason]||'No verified '+name+' action is available.');
          }
        }
      }
    }
    async function performProviderAction(id,name,version,action){
      if(closed||receiverBusy||packageBusy)return;
      receiverBusy=true;
      let dispatched=false;
      review.hidden=false;
      const loading=action==='install';
      const verb=loading?'load':'unload';
      const status=node('p','Checking selected receiver…');status.setAttribute('role','status');
      review.replaceChildren(node('strong',name+' '+version),status);
      try{
        const info=await request('/api/widgets/manager','GET');
        if(closed)return;
        const provider=info?.widget_providers?.find(item=>item.id===id);
        if(!providerCanAct(provider,action,version)){
          status.textContent=providerErrors[provider?.reason]||'The option to '+verb+' '+name+' is no longer available.';
          return;
        }
        const serial=provider.receiver.serial_number;
        status.textContent=receiverActionProgress[action]+' '+name+' '+(loading?'on':'from')+' receiver '+serial+'…';
        dispatched=true;
        const result=await request('/api/widgets/manager/action','POST',{widget_id:id,action,
          release_id:provider.release_id,confirm:true,expected_target:provider.receiver});
        if(closed)return;
        if(result?.ok!==true){
          status.textContent=providerErrors[result?.error]||'The receiver could not verify the request to '+verb+' '+name+'.';
          return;
        }
        const after=await request('/api/widgets/manager','GET');
        if(closed)return;
        publishReceiverStatus(after);
        const observed=after?.widget_providers?.find(item=>item.id===id);
        const verified=matchesReceiver(observed)&&(loading?observed.installed_version===version&&observed.runtime_active!==false:observed.files_present===false);
        status.textContent=verified?name+' '+(loading?'loaded on':'unloaded from')+' receiver '+serial+'.':
          'AC+ could not verify the request to '+verb+' '+name+' on the receiver.';
      }catch{
        if(!closed)status.textContent='AC+ could not verify the request to '+verb+' '+name+'. Check receiver status before retrying.';
      }finally{
        receiverBusy=false;
        if(closed&&dispatched)onReceiverActionSettled?.();
      }
    }
    const receiverActionLabels={install:'Load',update:'Update',rollback:'Roll Back',unload:'Unload'};
    const receiverActionProgress={install:'Loading',update:'Updating',rollback:'Rolling back',unload:'Unloading'};
    async function inspectReceiver(item,verification,requestedRelease){
      if(closed||receiverBusy||packageBusy)return;
      receiverBusy=true;
      let dispatched=false;
      review.hidden=false;review.replaceChildren();
      const title=node('strong','NetRunner '+item.version);review.appendChild(title);
      const status=node('p','Checking selected receiver…');status.setAttribute('role','status');review.appendChild(status);
      try{
        const info=await request('/api/widgets/manager','GET');
        if(closed)return;
        if(info?.ok!==true||!info.receiver){
          status.textContent=receiverErrors[info?.error]||'NetRunner status is unavailable.';
          return;
        }
        const target=info.receiver;
        const serial=target.serial_number;
        if(!matchesReceiver(info)){
          status.textContent=receiverErrors.RECEIVER_BINDING_CHANGED;
          return;
        }
        status.textContent=(serial?'Receiver '+serial+'. ':'')+(info.installed_version?'Installed version '+info.installed_version+'.':
          info.files_present?'Installed version could not be verified.':'NetRunner is not installed.');
        if(verification?.action==='unload'&&info.files_present===false){
          unloadedVersion=verification.version;
          status.textContent='Unloaded from receiver '+serial+'.';
        }
        publishReceiverStatus(info);
        if(verification){
          if(verification.action==='unload'&&info.files_present!==false)
            status.textContent+=' Removal was not verified.';
          else if(verification.action!=='unload'&&info.installed_version!==verification.version)
            status.textContent+=' Requested version was not verified.';
          return;
        }
        const releases=(info.available_releases||[]).filter(release=>requestedRelease&&
          release.id===requestedRelease.id&&release.action===requestedRelease.action&&
          release.version===requestedRelease.version&&Object.hasOwn(receiverActionLabels,release.action));
        if(releases.length!==1){
          status.textContent+=' That action is no longer available. Open the gear menu again.';
          return;
        }
        const release=releases[0];
        if(!serial){
          status.textContent+=' The receiver did not report a serial. No files were changed.';
          return;
        }
        const verb=receiverActionLabels[release.action];
        const progress=receiverActionProgress[release.action];
        const destination={
          install:release.version+' onto receiver '+serial,
          unload:release.version+' from receiver '+serial,
          update:'receiver '+serial+' to '+release.version,
          rollback:'receiver '+serial+' to '+release.version
        }[release.action];
        title.textContent='NetRunner '+release.version;
        status.textContent=progress+' '+destination+'…';
        dispatched=true;
        const result=await request('/api/widgets/manager/action','POST',{widget_id:'netrunner',action:release.action,
          release_id:release.id,confirm:true,expected_target:target});
        if(closed)return;
        if(result?.ok===true){
          receiverBusy=false;
          await inspectReceiver({...item,version:release.version},release);
        }else status.textContent=receiverErrors[result?.error]||verb+' was not confirmed. Check the receiver before retrying.';
      }catch{
        if(!closed)status.textContent='The receiver did not confirm the request. Check its status before retrying.';
      }finally{
        receiverBusy=false;
        if(closed&&dispatched)onReceiverActionSettled?.();
      }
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
    rescan.onclick=()=>{if(advanced)read('rescan');return refreshPackages();};
    draw();
    if(advanced)read();
    refreshPackages();
    return {close(){closed=true;epoch++;clearTimer();}};
  }
  global.AscentWidgetCatalog=Object.freeze({mount,receiverNavigation,receiverStatusTimeoutMs,receiverActionTimeoutMs});
})(globalThis);
