const assert=require('assert');
const vm=require('vm');
const {boot}=require('./public_ui_render_check.cjs');

async function main(){
  const prompts=[];
  const ctx=boot({window:{confirm:message=>{prompts.push(message);return true;}}});
  vm.runInContext(`
    render=()=>{}; globalThis.calls=[];
    state.layout={doc:{display_profile:'custom-1920x1080',custom_profiles:[],widgets:[],
      profiles:[{id:'custom-1920x1080',name:'Fixture',source:'custom',usable:true,width:1920,height:1080}]},
      grid:8,snapEdges:true,snapCenter:true,aspect:false};
    layoutResetDraft();
    const picker=layoutDefaultWidget('custom-1920x1080');
    picker.id='picker';picker.type='picker';picker.geometry_px={x:10,y:20,w:600,h:90};
    state.layout.draft.widgets=[picker];state.layout.sel='picker';
    state.layout.discoveryContext=pickerResultContext();
    state.layout.discovery={receiver:{device_id:'fixture',device_name:'fixture',serial_number:'fixture'},
      boot_id:'01234567-0123-0123-0123-0123456789ab',widgets:[{id:'picker',receiver_state:'running'}]};
    layoutPost=async(action,body)=>{
      calls.push({action,body});
      if(!action)return {store:{...state.layout.doc,widgets:body.widgets}};
      return {ok:true,applied:true,results:[{widget:'picker',applied:['move','resize'],refused:[]}]};
    };
    bindLayoutEditor();
  `,ctx);
  await ctx.document.querySelector('#layoutApply').onclick();
  assert.match(prompts[0], /Picker placement at 10, 20 .*600×90.*1920×1080/);
  assert.match(vm.runInContext('layoutApplyPanel()',ctx), /show or hide the bar/);
  assert.strictEqual(vm.runInContext('calls.length',ctx),2);
  assert.strictEqual(vm.runInContext('calls[1].body.widget_id',ctx),'picker');
  assert.strictEqual(vm.runInContext('calls[1].body.expected_target.device_id',ctx),'fixture');
  assert.strictEqual(vm.runInContext('calls[1].body.confirm',ctx),true);
  assert(vm.runInContext('state.layout.applied',ctx).includes('move, resize'));
  const apply=()=>ctx.document.querySelector('#layoutApply').onclick();
  vm.runInContext("calls.length=0; layoutSelected().geometry_px={x:376,y:600,w:456,h:48}",ctx);
  const confirm=ctx.window.confirm;
  ctx.window.confirm=()=>false;
  await apply();
  assert.strictEqual(vm.runInContext("layoutSelected().geometry_px.h",ctx),48);
  assert.strictEqual(vm.runInContext("calls.length",ctx),0);
  ctx.window.confirm=confirm;
  await apply();
  assert.match(prompts.at(-1),/456×48.*\n.*376, 600 .*456×90/);
  assert.strictEqual(vm.runInContext("calls[0].body.widgets[0].geometry_px.h",ctx),90);
  assert.strictEqual(vm.runInContext("calls[1].body.widget_id",ctx),'picker');
  vm.runInContext(`
    calls.length=0;
    state.layout.sel='map-main';
    state.layout.draft.widgets=[layoutDefaultWidget('custom-1920x1080')];
    state.layout.discovery.widgets=[{id:'mapster',receiver_state:'running'}];
    state.layout.mapDoc=null;
    state.layout.mapReceiver=null;
  `,ctx);
  await apply();
  assert.strictEqual(vm.runInContext('calls[1].body.widget_id',ctx),'map-main');
  assert(vm.runInContext('calls[1].body.expected_boot_id===state.layout.discovery.boot_id',ctx));
  vm.runInContext("calls.length=0; state.layout.sel='map-main'; state.layout.discovery.widgets[0].receiver_state='absent'",ctx);
  await apply();
  assert.strictEqual(vm.runInContext('calls.length',ctx),0);
  vm.runInContext("state.layout.discovery.widgets[0].receiver_state='running';state.layout.adapt={}",ctx);
  await apply();
  assert.strictEqual(vm.runInContext('calls.length',ctx),0);
  vm.runInContext(`
    state.layout.adapt=null;
    const originalPost=layoutPost;
    layoutPost=async(...args)=>{state.layout.discovery=null;return originalPost(...args)};
  `,ctx);
  await apply();
  assert.strictEqual(vm.runInContext('calls.length',ctx),1,'stale receiver after save must prevent apply');
  console.log('Picker and Mapster discovery-bound apply checks passed');
}
main().catch(e=>{console.error(e);process.exitCode=1;});
