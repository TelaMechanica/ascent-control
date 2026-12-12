const assert = require('node:assert/strict');
const {boot} = require('./public_ui_render_check.cjs');

(async () => {
  const requests = [];
  const context = boot({fetch: async (path, options={}) => {
    if (path==='/api/app') return new Promise(()=>{});
    if (path.includes('/acplus/fcc/')) {
      requests.push([path, options]);
      if (path.endsWith('status')) {
        return {ok:true,json:async ()=>({ok:true,observed_mode:'stock',expanded_table_present:false,
          receiver:{device_name:'MAX fixture',firmware:'fixture-firmware',serial_number:'fixture'},
          review_id:'x'.repeat(32)})};
      }
      return {ok:true,json:async ()=>({ok:true,request_outcome:'reboot_requested'})};
    }
    return {ok:true,json:async ()=>({})};
  }});
  const {state} = context.__ui;
  const content = context.document.querySelector('#content');
  state.app = {service_mode_available:false};
  state.capabilities = {connection_state:"connected_recognized",pages:{rf:{visible:true}}};
  context.__ui.setNav('rf');
  assert.ok(!content.innerHTML.includes('EXPANDED RF (FCC) MODE'));
  state.app.service_mode_available=true;
  context.__ui.render();
  assert.match(content.innerHTML,/READ FCC MODE/);
  await context.document.querySelector('#fccRead').onclick();
  assert.match(content.innerHTML,/MAX fixture/);
  state.fccControl.doc.read_only=true;
  context.__ui.render();
  assert.match(content.innerHTML,/Read only/);
  assert.doesNotMatch(content.innerHTML,/id="fccReview"|id="fccApply"/);
  delete state.fccControl.doc.read_only;
  context.__ui.render();
  assert.match(content.innerHTML,/REVIEW ENABLE FCC MODE/);
  assert.ok(!content.innerHTML.includes('id="fccApply"'));
  context.document.querySelector('#fccReview').onclick();
  assert.match(content.innerHTML,/receiver will reboot/);
  await context.document.querySelector('#fccApply').onclick();
  assert.deepEqual(requests.map(([path])=>path),
    ['/api/acplus/fcc/status','/api/acplus/fcc/apply']);
  assert.deepEqual(JSON.parse(requests[1][1].body),
    {review_id:'x'.repeat(32),enable:true,confirmed:true});
  assert.match(content.innerHTML,/Reconnect the same receiver and read FCC Mode to verify/);
  assert.ok(!content.innerHTML.includes('id="fccApply"'));
  console.log('Private AC+ FCC review, acknowledgement and base AC exclusion are correct');
})().catch(error => {
  console.error(error.stack);
  process.exitCode=1;
});
