const assert = require('node:assert/strict');
const {boot} = require('./public_ui_render_check.cjs');
const calls = [], downloads = [];
const report = {schema:'ascent.donor.v1', target:'z40', donor_sha256:'a'.repeat(64),
  preflight:'BLOCKED', failed_checks:['DONOR_HASH_MISMATCH']};
const plan = {ok:true, target:'z40', donor:'PRIVATE_FIXTURE', donor_product:'normal',
  donor_version:'18.21.7', buildable:false, blockers:[{what:'Unsupported donor'}],
  stage1:{mode:'bundled_support',complete:true}, compatibility_report:report};
const ctx = boot({fetch:async (url, options) => {
  calls.push([url,options]);
  return {ok:true, json:async()=>plan};
}});
const el = id => ctx.document.querySelector('#'+id);
const {state, renderFirmware} = ctx.__ui;
ctx.Blob = class { constructor(parts){this.text=parts.join('');} };
ctx.URL.createObjectURL = blob => blob.text;
ctx.document.createElement = () => ({click(){downloads.push([this.download,this.href]);}});
(async () => {
  await new Promise(resolve=>setImmediate(resolve));
  state.view='firmware';
  state.fw={};
  el('advanced').checked=true;
  const v = state.fwVariant={target:'z40', donor:'PRIVATE_FIXTURE',
    features:[{feature:'firmware_variant_build',state:'AVAILABLE',acknowledged:true}]};
  renderFirmware();
  calls.length=0;
  await el('fwVarPlan').onclick();
  assert.equal(calls.filter(([url])=>url==='/api/firmware/variant/plan').length,1);
  assert.match(el('content').innerHTML,/SAVE COMPATIBILITY REPORT/);
  assert.match(el('content').innerHTML,/id="fwVarBuild" disabled/);
  const count=calls.length;
  v.job={target:'z40',donor_sha256:'b'.repeat(64),result:{ok:false,failed_stage:'stage1',message:'PRIVATE_FIXTURE'}};
  el('fwVarExport').onclick();
  assert.equal(downloads[0][0],'ascent-donor-report.json');
  assert.deepEqual(JSON.parse(downloads[0][1]),report);
  v.job.donor_sha256=report.donor_sha256;
  renderFirmware();
  el('fwVarExport').onclick();
  assert.deepEqual(JSON.parse(downloads[1][1]),{...report,last_failed_stage:'stage1'});
  ctx.URL.createObjectURL=()=>{throw Error('denied');};
  el('fwVarExport').onclick();
  assert.match(el('fwVarExportStatus').textContent,/Copy the text/);
  el('fwVarPath').oninput({target:{value:'another.img'}});
  assert.equal(el('fwVarReport').hidden,true);
  el('fwVarExport').onclick();
  assert.equal(downloads.length,2);
  assert.equal(calls.length,count);
})().catch(e=>{console.error(e); process.exitCode=1;});
