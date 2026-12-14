const assert = require('assert');
const vm = require('vm');
const {boot} = require('./public_ui_render_check.cjs');

const ctx=boot({fetch:()=>new Promise(()=>{})});
vm.runInContext(`
  state.view='widgetlayout';
  state.layout={doc:{display_profile:'custom-1920x1080',custom_profiles:[],widgets:[],
    profiles:[{id:'custom-1920x1080',usable:true,width:1920,height:1080}]},
    draft:null,grid:8,snapEdges:true,snapCenter:true,aspect:false};
  layoutResetDraft();
  state.layout.discoveryContext=pickerResultContext();
  state.layout.discovery={widgets:[
    {id:'mapster',target:'map-main',receiver_state:'running',actions:{move:{state:'available'}}},
    {id:'picker',target:'picker',receiver_state:'absent',actions:{move:{state:'widget_not_running'}}}
  ]};
`,ctx);
assert.strictEqual(vm.runInContext('state.layout.draft.widgets.length',ctx),0,'discovery does not insert draft geometry');
let panel=vm.runInContext('layoutDiscoveryPanel()',ctx);
assert(panel.includes('id="layoutAddMapster"'));
assert(!panel.includes('id="layoutAddPicker"'));
vm.runInContext('bindLayoutEditor()',ctx);
ctx.document.querySelector('#layoutAddMapster').onclick();
assert.strictEqual(vm.runInContext('state.layout.draft.widgets[0].id',ctx),'map-main');
vm.runInContext("state.layout.discovery.widgets[0].receiver_state='unknown'",ctx);
panel=vm.runInContext('layoutDiscoveryPanel()',ctx);
assert(!panel.includes('id="layoutAddMapster"'));
assert.strictEqual(vm.runInContext('state.layout.draft.widgets[0].id',ctx),'map-main','unknown status does not discard a saved or edited draft');
vm.runInContext("state.layout.discovery.widgets[1].receiver_state='running'",ctx);
panel=vm.runInContext('layoutDiscoveryPanel()',ctx);
assert(panel.includes('id="layoutAddPicker"'));
console.log('widget layout discovery render checks passed');
