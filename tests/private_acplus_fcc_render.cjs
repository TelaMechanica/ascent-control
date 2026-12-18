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
  await verifyRfReadOrdering();
  await verifyTableRead();
  console.log('Private AC+ FCC review, acknowledgement and base AC exclusion are correct');
})().catch(error => {
  console.error(error.stack);
  process.exitCode=1;
});

async function verifyRfReadOrdering(){
  for(const move of ['stay','change-back','leave','busy']){
    let finish;
    const pending=new Promise(resolve=>{finish=resolve;});
    const calls=[];
    const ctx=boot({fetch:async(path,options={})=>{
      if(path==='/api/app')return new Promise(()=>{});
      calls.push([path,options.method||'GET']);
      if(path.startsWith('/api/widgets/manager'))await pending;
      if(path.endsWith('/fcc/status')&&move==='busy')return {ok:false,json:async()=>({error:'DEVICE_BUSY'})};
      return {ok:true,json:async()=>({ok:true})};
    }});
    const ui=ctx.__ui;
    ui.state.app={service_mode_available:true};
    ui.state.capabilities={role:'receiver',connection_state:'connected_recognized',pages:{rf:{visible:true}}};
    const receiver={connected:true,candidate_id:'a',serial_identity:{device_name:'Ascent_VRX_max_WF',serial_number:'fixture'}};
    ctx.setActiveConnection(receiver);
    ui.setNav('rf');
    const manager=move==='busy'?ctx.widgetStatusRead('/api/widgets/manager/status',true):ctx.refreshWidgetReceiverReport();
    const read=ctx.document.querySelector('#fccRead').onclick();
    assert.match(ctx.document.querySelector('#content').innerHTML,/Waiting for the widget status check/);
    assert.equal(calls.filter(([p])=>p.includes('/fcc/')).length,0);
    if(move==='change-back'){ctx.setActiveConnection(null);ctx.setActiveConnection(receiver);}
    if(move==='leave')ui.setNav('device');
    finish();
    await Promise.all([manager,read]);
    assert.deepEqual(calls.filter(([p])=>p.includes('/fcc/')),['stay','busy'].includes(move)?
      [['/api/acplus/fcc/status','GET']]:[]);
    if(move==='busy')assert.match(ctx.document.querySelector('#content').innerHTML,/Another receiver operation/);
  }
}

async function verifyTableRead(){
  for(const stale of [false,true]){
    let finish;
    const wait=new Promise(resolve=>{finish=resolve;});
    const calls=[];
    const receiver={connected:true,candidate_id:'a',serial_identity:{device_name:'Ascent_VRX_max_WF',serial_number:'fixture'}};
    const ctx=boot({fetch:async(path,options={})=>{
      if(path==='/api/app')return new Promise(()=>{});
      calls.push([path,options.method||'GET']);
      if(path==='/api/rf-bands'){
        await wait;
        return {ok:true,json:async()=>({available:true,state:'ok',integrity:{verified:true},data:{bandA:[1]}})};
      }
      return {ok:true,json:async()=>({active:receiver})};
    }});
    const ui=ctx.__ui;
    ui.state.app={};
    ui.state.capabilities={connection_state:'connected_recognized',pages:{rf:{visible:true}}};
    ctx.setActiveConnection(receiver);
    ui.state.rfBands={state:'serial_busy'};
    ui.setNav('rf');
    assert.match(ctx.document.querySelector('#content').innerHTML,/serial port is busy/);
    const click=ctx.document.querySelector('#rfReadTable').onclick;
    const read=click();
    await click();
    if(stale){ctx.setActiveConnection(null);ctx.setActiveConnection(receiver);}
    finish();
    await read;
    assert.deepEqual(calls.filter(([p])=>p==='/api/rf-bands'),[['/api/rf-bands','GET']]);
    if(stale)assert.equal(ui.state.rfBands,null);
    else assert.equal(ui.state.rfStale,false);
  }
}
