// Use the production sidebar controls and catalog binding with a synthetic report.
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
    return {ok:true,action:'selector',widget_id:'outline',vision:{...row.vision,selector:{channel:11,revision:1}}};
  };
  ctx.document.createElement=tag=>({
    tag,children:[],isConnected:true,setAttribute(){},appendChild(node){this.children.push(node);}
  });
  const render=()=>vm.runInContext('widgetReceiverReport=fixture;visualReceiverSwitch(tab,fixture)',ctx);
  const operation=row.runtime_capabilities.operations['vision.selector'];
  operation.available=false;
  assert.equal(render(),null);
  operation.available=true;
  const stale=render();
  const select=panel=>panel.children[2].children[1];
  assert.deepEqual(select(stale).children.map(option=>option.value),['0','8','11','16']);
  select(stale).value='8';select(stale).onchange();
  vm.runInContext('widgetReceiverReport=null',ctx);
  await stale.children[3].onclick();
  assert.equal(requests.length,0);
  const panel=render(),input=select(panel),button=panel.children[3];
  assert.equal(button.disabled,true);
  input.value='11';input.onchange();
  assert.equal(button.disabled,false);
  await Promise.all([button.onclick(),button.onclick()]);
  assert.equal(requests.length,1);
  assert.equal(refresh,1);
  assert.match(panel.children[4].textContent,/CH11 confirmed/);
  process.stdout.write(JSON.stringify(requests[0]));
}
run().catch(error=>{console.error(error);process.exitCode=1;});
