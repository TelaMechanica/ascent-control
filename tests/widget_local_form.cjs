// Exercise the real sidebar, discovery and load round trip against a local HTTP fixture.
const assert=require('node:assert/strict');
const {boot}=require('./public_ui_render_check.cjs');
const {port,token,profile,vision}=JSON.parse(require('fs').readFileSync(0,'utf8'));
const paths='/api/widgets/packages/';
const calls=[];
async function local(path,options={}){
  const allowed=vision?['discover','simulation']:['discover','load','unload','import','profile'];
  assert(allowed.some(action=>path===paths+action));
  calls.push({path,body:options.body});
  const reply=await fetch('http://127.0.0.1:'+port+path,{
    ...options,headers:{'X-Ascent-Host-Token':token,'Content-Type':'application/json'},
    redirect:'error'
  });
  assert.equal(reply.status,200,path);
  return reply;
}
async function action(name,body){
  return (await local(paths+name,body?{method:'POST',body:JSON.stringify(body)}:{})).json();
}
const walk=node=>[node,...(node.children||[]).flatMap(walk)];
const wait=async ready=>{
  for(let i=0;i<200;i++){
    if(ready())return;
    await new Promise(resolve=>setTimeout(resolve,10));
  }
  throw Error('Sidebar load did not complete');
};
async function run(){
  const ctx=boot(),ui=ctx.__ui;
  await new Promise(resolve=>setImmediate(resolve));
  const menu=ctx.document.querySelector('#widgetsMenu'),items=[];
  menu.querySelectorAll=()=>items.slice();
  menu.appendChild=item=>{items.push(item);item.remove=()=>items.splice(items.indexOf(item),1);};
  const content=ctx.document.querySelector('#content');
  content.querySelector=selector=>selector==='[data-local-widget]'?
    content.children?.find(node=>node.dataset.localWidget):selector==='[data-visual-prefs]'?
    content.children?.find(node=>node.dataset.visualPrefs):null;
  content.replaceChildren=(...nodes)=>{content.children=nodes;};
  const create=ctx.document.createElement;
  ctx.document.createElement=tag=>{
    const node=create(tag);
    node.tagName=tag;
    node.isConnected=true;
    node.children=[];
    node.appendChild=child=>node.children.push(child);
    node.replaceWith=other=>{
      const i=content.children.indexOf(node);
      assert(i>=0);content.children[i]=other;node.isConnected=false;
    };
    return node;
  };
  ctx.fetch=local;
  if(profile)ui.state.app={service_mode_available:true,service_mode_enabled:true};
  const controls=tag=>walk(content).filter(node=>node.tagName===tag);
  const refresh=async()=>ui.syncLoadedWidgetMenu(await action('discover'));
  const open=async()=>{
    assert.equal(items.length,1);
    items[0].onclick();
    await wait(()=>controls('input').length===3);
    assert.equal(ui.state.view,'loaded-widget:desk-checklist');
    assert.equal(items[0].textContent,'DESK CHECKLIST');
  };
  await refresh();
  if(vision){
    assert.equal(items.length,1);
    assert.equal(items[0].textContent,'OUTLINE');
    let failures=0;
    ctx.fetch=async(path,options)=>{
      if(path===paths+'simulation'&&!failures++){
        throw Error('test read interrupted');
      }
      return local(path,options);
    };
    items[0].onclick();
    await wait(()=>controls('button').some(n=>n.textContent==='Retry settings'));
    controls('button').find(n=>n.textContent==='Retry settings').onclick();
    await wait(()=>controls('input').length===2);
    assert.equal(ui.state.view,'loaded-widget:outline');
    assert.equal(controls('h3')[0].textContent,'SIMULATION ONLY');
    const [slider,toggle]=controls('input'),[choice]=controls('select');
    assert.equal(slider.type,'range');
    assert.equal(slider.value,'0');
    assert.equal(toggle.type,'checkbox');
    assert.equal(toggle.checked,false);
    assert.equal(choice.value,'Unset');
    slider.value='37';slider.oninput();
    toggle.checked=true;toggle.onchange();
    choice.value='B';choice.onchange();
    ui.render();
    assert.equal(controls('input')[0],slider);
    assert.equal(controls('output')[0].textContent,'37%');
    const save=controls('button').find(el=>el.textContent==='Save simulation settings');
    await save.onclick();
    assert(!save.disabled);
    controls('button').find(el=>el.textContent==='Restore defaults').onclick();
    assert.equal(controls('output')[0].textContent,'0%');
    assert.equal(toggle.checked,false);
    assert.equal(choice.value,'Unset');
    // Commit a second set of values but lose the HTTP reply. A failed
    // request must never be replayed with the old revision.
    ctx.fetch=async(path,options)=>{
      await local(path,options);
      throw Error('lost acknowledgement');
    };
    await save.onclick();
    assert(save.disabled);
    assert(controls('p').some(el=>el.textContent.includes('discards unsaved changes')));
    ctx.fetch=local;
    ui.render();
    controls('button').find(el=>el.textContent==='Reload saved settings').onclick();
    await wait(()=>controls('input').length===2&&controls('input')[0]!==slider);
    const [updated,enabled]=controls('input'),[selected]=controls('select');
    assert.equal(updated.value,'0');
    assert.equal(enabled.checked,false);
    assert.equal(selected.value,'Unset');
    updated.value='37';updated.oninput();
    enabled.checked=true;enabled.onchange();
    selected.value='B';selected.onchange();
    await controls('button').find(el=>el.textContent==='Save simulation settings').onclick();
    assert(controls('p').some(el=>el.textContent.startsWith('Saved on this computer')));
    assert.deepEqual(calls.filter(c=>c.path===paths+'simulation')
      .map(c=>JSON.parse(c.body).action),['read','save','save','read','save']);
    return;
  }
  await open();
  if(profile){
    const find=label=>controls('button').find(node=>node.textContent===label);
    const visible=text=>controls('p').some(node=>node.textContent.includes(text));
    assert(!calls.some(c=>c.path===paths+'profile'));
    assert(!find('Allow and read profile').disabled);
    assert(find('Revoke access').hidden);
    await find('Allow and read profile').onclick();
    assert(visible('Ascent VRX Max WF')&&visible('RK3568'));
    assert(!find('Revoke access').hidden);
    await find('Read profile again').onclick();
    assert(visible('Ascent VRX Max WF'));
    // Hold a completed HTTP result until revocation has also completed.
    let release;
    ctx.fetch=async(path,options)=>{
      const response=await local(path,options);
      if(JSON.parse(options.body).action==='read')await new Promise(resolve=>{release=resolve;});
      return response;
    };
    const delayed=find('Read profile again').onclick();
    await wait(()=>release);
    await find('Revoke access').onclick();
    release();
    await delayed;
    assert(!visible('RK3568')&&visible('Access revoked.'));
    assert(find('Revoke access').hidden);
    return;
  }
  assert(calls.some(c=>c.path===paths+'load'));
  const reads=calls.length;
  const [task,notes,saved]=controls('input');
  assert.deepEqual([task.type,notes.type,saved.type],['text','checkbox','checkbox']);
  const [save,reset]=controls('button');
  assert.equal(save.textContent,'Keep checklist');
  const status=()=>controls('p').at(-1).textContent;
  task.value='<img src=x onerror=synthetic()>';
  task.oninput();
  notes.checked=true;notes.oninput();
  assert.equal(status(),'Unsaved changes · 2 of 3 complete');
  ui.render();
  assert.equal(controls('input')[0],task);
  save.onclick();
  assert.equal(status(),'Saved in this window · 2 of 3 complete');
  assert.equal(calls.length,reads);
  const [loaded]=(await action('discover')).declarative;
  assert(!JSON.stringify(loaded).includes(task.value));
  await action('unload',{id:loaded.id,sha256:loaded.sha256});
  content.replaceChildren();
  await refresh();
  await open();
  assert.equal(controls('input')[0].value,task.value);
  assert.equal(controls('input')[1].checked,true);
  assert.equal(controls('img').length,0);
  const changed=(await action('discover')).packages.find(i=>i.source==='downloads'&&i.version==='1.1.0');
  const {name,source,sha256}=changed;
  await action('import',{name,source,sha256});
  content.replaceChildren();
  await refresh();
  await open();
  assert.equal(controls('input')[0].value,'');
  assert.equal(controls('input')[1].checked,false);
  assert.equal(JSON.parse(calls.filter(c=>c.path===paths+'load').at(-1).body).previous_sha256,loaded.sha256);
  controls('input')[1].checked=true;
  controls('button')[0].onclick();
  controls('button')[1].onclick();
  assert.equal(status(),'Cleared · 0 of 3 complete');
  assert(!JSON.stringify(calls).includes('onerror'));
}
run().catch(error=>{console.error(error);process.exitCode=1;});
