// Exercise the real settings controls against a synthetic bound receiver.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {boot}=require('./public_ui_render_check.cjs');
const report=JSON.parse(fs.readFileSync(0,'utf8'));
const row=report.lifecycle.widgets.outline;
const view={id:'outline',version:row.receiver_payload_version,receiver:row};
async function run(){
  const ctx=boot();
  await new Promise(resolve=>setImmediate(resolve));
  if(!ctx.AscentWidgetCatalog)vm.runInContext(fs.readFileSync('runtime/www/domains/widget_catalog.js','utf8'),ctx);
  ctx.fixture=report;
  ctx.tab=view;
  ctx.selectedWidgetTarget=()=>report.receiver;
  const requests=[];
  let refresh=0;
  ctx.refreshWidgetReceiverReport=async()=>{refresh++;};
  ctx.fetchJson=async(path,_,timeout,message,options)=>{
    assert.equal(path,'/api/widgets/manager/action');
    assert.equal(options.method,'POST');
    const body=JSON.parse(options.body);
    requests.push(body);
    const input={...body.selection,nonce:requests.length===1?String((1n<<63n)+1n):body.selection.nonce};
    return {ok:true,action:'input',widget_id:'outline',vision:{...row.vision,input}};
  };
  ctx.document.createElement=tag=>({
    tag,children:[],isConnected:true,setAttribute(){},appendChild(node){this.children.push(node);}
  });
  const render=()=>vm.runInContext('widgetReceiverReport=fixture;visualReceiverSwitch(tab,fixture)',ctx);
  const controls=panel=>panel.children[6].children;
  const operation=row.runtime_capabilities.operations['vision.input'];
  operation.available=false;
  assert.equal(render().children.length,5);
  operation.available=true;
  const nonce=row.vision.input.nonce;
  for(const value of ['0','1.5','01',String(1n<<64n),1]){
    row.vision.input.nonce=value;
    assert.equal(render().children.length,5);
  }
  row.vision.input.nonce=nonce;
  const stale=render(),old=controls(stale);
  old[0].children[1].checked=true;
  old[0].children[1].onchange();
  vm.runInContext('widgetReceiverReport=null',ctx);
  await old[3].onclick();
  assert.equal(requests.length,0);
  const panel=render();
  const [a,b,c,apply]=controls(panel);
  const roll=a.children[1],yaw=b.children[1],weight=c.children[1],channel=panel.children[2].children[1];
  assert.equal(apply.disabled,true);
  assert.equal(roll.checked,false);assert.equal(yaw.checked,false);
  assert.equal(weight.value,'0');
  roll.checked=true;roll.onchange();yaw.checked=true;yaw.onchange();
  for(const invalid of ['', '-1','101','0.1','3e1']){
    weight.value=invalid;weight.oninput();
    assert.equal(apply.disabled,true);
  }
  weight.value='53';weight.oninput();assert.equal(apply.disabled,false);
  channel.value='16';channel.onchange();assert.equal(apply.disabled,true);
  assert.equal(roll.disabled,true);assert.equal(yaw.disabled,true);assert.equal(weight.disabled,true);
  channel.value='11';channel.onchange();
  assert.equal(apply.disabled,false);
  await Promise.all([apply.onclick(),apply.onclick(),panel.children[3].onclick()]);
  assert.equal(requests.length,1);
  assert.equal(refresh,1);
  assert.match(panel.children[4].textContent,/confirmed for this launch/);
  const again=render(),fields=controls(again);
  fields[0].children[1].checked=true;fields[0].children[1].onchange();
  await fields[3].onclick();await fields[3].onclick();
  assert.equal(requests.length,2);
  assert.equal(refresh,1);
  assert.match(again.children[4].textContent,/unconfirmed/);
  process.stdout.write(JSON.stringify(requests[0]));
}
run().catch(error=>{console.error(error);process.exitCode=1;});
