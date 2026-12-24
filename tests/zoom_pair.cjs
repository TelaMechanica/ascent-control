const assert=require('node:assert/strict');
const {boot}=require('./public_ui_render_check.cjs');
const requests=[];
const ctx=boot({fetch:async(url,options)=>{
  const body=JSON.parse(options?.body || '{}');
  if(url.startsWith('/api/firmware/variant/'))requests.push([url,body]);
  const json=async()=>{
    if(url.endsWith('/browse'))return {path:body.role+'.img'};
    if(url.endsWith('/plan'))return {ok:true,target:'z40',outcome:'EXPERIMENTAL',
      buildable:true,blockers:[],
      stage1:{mode:'zoom_pair',complete:true},
      compatibility_report:{target:'z40',donor_sha256:'b'.repeat(64),
        zoom:{product:'z40',firmware_version:'19.2.13',donor_sha256:'a'.repeat(64)}}};
    if(url.endsWith('/build'))return {ok:true,state:{running:true,target:'z40'}};
    return {};
  };
  return {ok:true,json};
}});
const el=id=>ctx.document.querySelector('#'+id);
const {state,renderFirmware}=ctx.__ui;
(async()=>{
  await new Promise(resolve=>setImmediate(resolve));
  state.view='firmware';state.fw={};state.app={edition:'acplus'};
  el('advanced').checked=true;
  const v=state.fwVariant={target:'z40',features:[{feature:'firmware_variant_build',state:'AVAILABLE',acknowledged:true}]};
  renderFirmware();
  el('fwVarPair').onchange({target:{checked:true}});
  assert.match(el('content').innerHTML,/1. Zoom donor/);
  assert.match(el('content').innerHTML,/2. Target Ascent_G_Sky/);
  await el('fwZoomBrowse').onclick();
  await el('fwVarBrowse').onclick();
  assert.deepEqual(requests.map(r=>r[1].role),['zoom','base']);
  await el('fwVarPlan').onclick();
  assert.equal(requests[2][1].zoom,'zoom.img');
  assert.equal(requests[2][1].path,'base.img');
  assert.match(el('content').innerHTML,/TRY EXPERIMENTAL BUILD/);
  await el('fwVarBuild').onclick();
  assert.equal(requests.length,4);
  assert.equal(requests[3][1].path,'base.img');
  assert.deepEqual(requests[3][1].sources,{zoom:'zoom.img',zoom_sha256:'a'.repeat(64),base_sha256:'b'.repeat(64)});
  v.job={running:false,target:'z40',zoom_sha256:'a'.repeat(64),donor_sha256:'b'.repeat(64),
    result:{ok:false,failed_stage:'stage1',compatibility_failure:'ZOOM_LAYOUT'}};
  renderFirmware();
  assert.match(el('content').innerHTML,/ZOOM_LAYOUT/);
  v.job.zoom_sha256='d'.repeat(64);
  renderFirmware();
  assert.doesNotMatch(el('content').innerHTML,/ZOOM_LAYOUT/);
  el('fwZoomPath').oninput({target:{value:'other.img'}});
  assert.equal(v.plan,null);
  assert.equal(el('fwVarBuild').disabled,true);
  v.target='hub';
  renderFirmware();
  assert.match(el('content').innerHTML,/1. Hub donor/);
  assert.match(el('content').innerHTML,/2. Target Ascent_G_Sky/);
  v.target='z40';
  await el('fwVarPlan').onclick();
  assert.match(el('content').innerHTML,/TRY EXPERIMENTAL BUILD/);
  el('fwVarPair').onchange({target:{checked:false}});
  assert.equal(v.plan,null);
  assert.doesNotMatch(el('content').innerHTML,/1. Zoom donor/);
})().catch(e=>{console.error(e);process.exitCode=1;});
