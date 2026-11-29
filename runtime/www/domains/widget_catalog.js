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
  function mount({root, document, request, advanced=false, onLoadedWidgets, schedule=global.setTimeout, cancel=global.clearTimeout}) {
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
    const packageHeader=node('thead'),packageHeadRow=node('tr');
    const sortHeaders=[];
    const catalogRows=[];
    const sortCollator=new Intl.Collator(undefined,{numeric:true,sensitivity:'base'});
    let sortColumn=0, sortDirection=1;
    for(const [index,label] of ['Name','Build','Status','Compatibility',''].entries()){
      const cell=node('th');cell.setAttribute('scope','col');
      if(label){
        const button=node('button',label,'widget-package-sort');button.type='button';
        button.onclick=()=>{
          sortDirection=sortColumn===index?-sortDirection:1;
          sortColumn=index;sortPackages();
        };
        sortHeaders.push(cell);cell.appendChild(button);
      }else cell.setAttribute('aria-label','Widget actions');
      packageHeadRow.appendChild(cell);
    }
    function sortPackages(){
      for(const [index,header] of sortHeaders.entries()){
        if(index===sortColumn)header.setAttribute('aria-sort',sortDirection===1?'ascending':'descending');
        else header.removeAttribute('aria-sort');
      }
      const sorted=[...catalogRows].sort((a,b)=>{
        const left=a.values[sortColumn], right=b.values[sortColumn];
        if(sortColumn===1&&(!left||!right))return Number(!left)-Number(!right);
        return sortDirection*sortCollator.compare(left,right);
      });
      packageRows.replaceChildren(...sorted.map(item=>item.row));
    }
    packageHeader.appendChild(packageHeadRow);packageTable.appendChild(packageHeader);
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
    const profileLabels={classic:'Classic',max:'MAX',pro:'Pro',industrial:'Industrial'};
    function compatibility(item){
      if(item.kind==='host'||item.kind==='monitor'||item.kind==='preview')return 'Desktop view';
      const profiles=Array.isArray(item.profiles)?item.profiles:[];
      const labels=[...new Set(profiles.map(profile=>profileLabels[profile?.profile]).filter(label=>typeof label==='string'))];
      return labels.length?labels.join(', ')+' (declared)':'Unknown';
    }
    function packageRow(name, build, state, compatible, entries, filename, loaded=false){
      const row=node('tr');
      const buildLabel=/^[a-f0-9]{7,40}$/i.test(build||'')?(advanced?'Commit '+build:'—'):(build||'—');
      for(const value of [name,buildLabel,state,compatible])row.appendChild(node('td',value));
      if(advanced&&filename)row.title=filename;
      const actions=node('td',undefined,'widget-package-actions');row.appendChild(actions);
      if(!loaded){
        for(const entry of entries){
          const button=node('button',entry.label,'secondary');button.type='button';
          button.onclick=()=>refreshPackages(entry.action,entry.body);actions.appendChild(button);
        }
      }else if(entries.length){
        const menu=node('div',undefined,'widget-package-menu-items');
        menu.id='widget-package-menu-'+catalogRows.length;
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
          if(entry.url){
            const link=node('a',entry.label,'secondary');link.href=entry.url;link.target='_blank';
            link.rel='noopener noreferrer';menu.appendChild(link);
          }else{
            const button=node('button',entry.label,'secondary');button.type='button';
            button.onclick=()=>refreshPackages(entry.action,entry.body);menu.appendChild(button);
          }
        }
        actions.appendChild(gear);actions.appendChild(menu);
      }
      catalogRows.push({row,values:[name,buildLabel==='—'?'':buildLabel,state,compatible]});
    }
    let packageBusy=false;
    async function refreshPackages(action, body){
      if(closed||packageBusy)return;
      packageBusy=true;rescan.disabled=true;packageStatus.textContent='Scanning for widget packages…';
      catalogRows.length=0;sortPackages();
      try{
        if(action){
          const result=await request('/api/widgets/packages/'+action,'POST',body);
          if(closed)return;
          if(!result?.ok)throw Error('Widget action did not complete.');
        }
        const result=await request('/api/widgets/packages/discover','GET');
        if(closed)return;
        if(result?.ok!==true||!Array.isArray(result.packages))throw Error('Widget packages are unavailable.');
        const declarative=Array.isArray(result.declarative)?result.declarative:[];
        const monitors=Array.isArray(result.monitors)?result.monitors:[];
        onLoadedWidgets?.({tracker:result.tracker,declarative,monitors});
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
        const trackerActions=activeTracker?[{label:'Unload',action:'unload',body:{}}]:[];
        if(typeof activeTracker?.url==='string'&&/^http:\/\/127\.0\.0\.1:\d{1,5}\/$/.test(activeTracker.url))
          trackerActions.unshift({label:'Open Tracker',url:activeTracker.url});
        let trackerListed=false;
        const listedPreviews=new Set();
        const listedMonitors=new Set();
        function monitorActions(view){
          const actions=[{label:'Unload',action:'unload',body:{name:view.name}}];
          if(typeof view.url==='string'&&/^http:\/\/127\.0\.0\.1:\d{1,5}\/$/.test(view.url))
            actions.unshift({label:'Open desktop view',url:view.url});
          return actions;
        }
        for(const item of packages.values()){
          const inLibrary=item.source==='library';
          const actions=[];
          const preview=declarative.find(view=>view?.id===item.id&&view.name===item.name&&view.sha256===item.sha256);
          const tracker=inLibrary&&item.kind==='host'&&activeTracker?.name===item.name;
          const monitor=inLibrary&&item.kind==='monitor'&&monitors.find(view=>view?.name===item.name);
          let state=inLibrary?'Not loaded':'Available in '+sources[item.source];
          if(!inLibrary)actions.push({label:'Import to Widgets',action:'import',body:{source:item.source,name:item.name}});
          else if(tracker){
            state='Loaded';trackerListed=true;actions.push(...trackerActions);
          }else if(item.kind==='host'){
            actions.push({label:'Load',action:'load',body:{name:item.name}});
          }else if(monitor){
            state='Desktop view loaded';listedMonitors.add(monitor);actions.push(...monitorActions(monitor));
          }else if(item.kind==='monitor'){
            actions.push({label:'Load desktop view',action:'load',body:{name:item.name}});
          }else if(item.kind==='receiver'){
            state='Receiver package';
          }else if(preview){
            state='Preview loaded';listedPreviews.add(preview);
            actions.push({label:'Unload preview',action:'unload',body:{id:preview.id,sha256:preview.sha256}});
          }else if(item.kind==='preview'&&/^[a-f0-9]{64}$/.test(item.sha256)
            &&!declarative.some(view=>view?.id===item.id)){
            actions.push({label:'Load preview',action:'load',body:{name:item.name,sha256:item.sha256}});
          }
          packageRow(preview?.display_name||(Object.hasOwn(titles,item.id)?titles[item.id]:item.id),item.version,state,compatibility(item),actions,item.name,!!(tracker||monitor||preview));
        }
        if(activeTracker&&!trackerListed)packageRow('Tracker','','Loaded','Desktop view',trackerActions,activeTracker.name,true);
        for(const view of monitors){
          if(view&&Object.hasOwn(titles,view.id)&&!listedMonitors.has(view))
            packageRow(titles[view.id],view.build,'Desktop view loaded','Desktop view',monitorActions(view),view.name,true);
        }
        for(const view of declarative){
          if(!view||typeof view.id!=='string'||typeof view.text!=='string'||typeof view.display_name!=='string'
            ||!/^[a-f0-9]{64}$/.test(view.sha256))continue;
          if(!listedPreviews.has(view))
            packageRow(view.display_name,view.version,'Preview loaded','Desktop view',[
              {label:'Unload preview',action:'unload',body:{id:view.id,sha256:view.sha256}}],view.name,true);
        }
        sortPackages();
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
    rescan.onclick=()=>{if(advanced)read('rescan');return refreshPackages();};
    draw();
    if(advanced)read();
    refreshPackages();
    return {close(){closed=true;epoch++;clearTimer();}};
  }
  global.AscentWidgetCatalog=Object.freeze({mount});
})(globalThis);
