const assert=require('assert');
const vm=require('vm');
const {boot}=require('./public_ui_render_check.cjs');

async function main(){
  let resolveDiscovery;
  const requests=[];
  const ctx=boot({window:{confirm:()=>true},fetch:(url)=>{
    requests.push(url);
    return new Promise(resolve=>{resolveDiscovery=resolve;});
  }});
  vm.runInContext(`
    render=()=>{};
    state.view='widgetlayout';
    state.layout={doc:{display_profile:'custom-1920x1080',custom_profiles:[],widgets:[],
      profiles:[{id:'custom-1920x1080',usable:true,width:1920,height:1080,source:'custom'}]},
      draft:{display_profile:'custom-1920x1080',customs:[],widgets:[
        {id:'map-main',type:'map',geometry_px:{x:33,y:44,w:640,h:360},display:{opacity:.5},map:{}},
        {id:'picker',type:'picker',geometry_px:{x:5,y:6,w:400,h:100},display:{opacity:1},map:{}}
      ]},sel:'picker',grid:8,snapEdges:true,snapCenter:true,aspect:false};
    state.layout.discoveryContext=pickerResultContext();
    state.layout.discovery={widgets:[{id:'picker',target:'picker',receiver_state:'running',actions:{move:{state:'available'}}}]};
  `,ctx);
  vm.runInContext('bindLayoutEditor()',ctx);
  ctx.document.querySelector('#layoutRevert').onclick();
  assert.strictEqual(vm.runInContext('state.layout.sel',ctx),'picker');
  assert.strictEqual(vm.runInContext('state.layout.draft.widgets[0].geometry_px.x',ctx),33,'reset preserves the other widget');
  assert.strictEqual(vm.runInContext('state.layout.draft.widgets[1].geometry_px.w',ctx),600,'reset applies to Picker only');
  const panel=vm.runInContext('layoutDiscoveryPanel()',ctx);
  assert(panel.includes('move: REPORTED') && panel.includes('rechecks the selected widget'));

  requests.length=0;
  const pending=vm.runInContext('reloadLayoutDiscovery()',ctx);
  await vm.runInContext('reloadLayoutMap()',ctx);
  assert.deepStrictEqual(requests,['/api/widgets/layout/discovery'],'map read cannot race discovery');
  assert(vm.runInContext('layoutApplyPanel()',ctx).includes('id="layoutApply" disabled'));
  resolveDiscovery({ok:true,json:async()=>({ok:true,widgets:[]})});
  await pending;

  vm.runInContext('state.layout.busy=true; bindLayoutEditor()',ctx);
  assert(vm.runInContext('renderLayoutEditor()',ctx).includes('inert aria-busy="true"'));
  const before=requests.length;
  await vm.runInContext('reloadLayoutMap()',ctx);
  assert.strictEqual(requests.length,before,'receiver reads cannot start during apply');
  let touched=false;
  ctx.eventFixture={preventDefault:()=>{touched=true;},stopPropagation:()=>{}};
  vm.runInContext("layoutBeginDrag(eventFixture,'picker','move')",ctx);
  assert(!touched,'drag cannot begin during apply');
  console.log('widget layout race and reset checks passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
