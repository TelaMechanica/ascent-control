const assert=require('assert');
const vm=require('vm');
const {boot}=require('./public_ui_render_check.cjs');

async function main(){
  const ctx=boot({window:{confirm:()=>true}});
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
  assert.strictEqual(vm.runInContext('calls.length',ctx),2);
  assert.strictEqual(vm.runInContext('calls[1].body.widget_id',ctx),'picker');
  assert.strictEqual(vm.runInContext('calls[1].body.expected_target.device_id',ctx),'fixture');
  assert.strictEqual(vm.runInContext('calls[1].body.confirm',ctx),true);
  assert(vm.runInContext('state.layout.applied',ctx).includes('move, resize'));
  console.log('independent Picker apply render checks passed');
}
main().catch(e=>{console.error(e);process.exitCode=1;});
