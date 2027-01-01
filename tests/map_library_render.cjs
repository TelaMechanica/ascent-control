const assert = require('node:assert/strict');
const {boot} = require('./public_ui_render_check.cjs');

async function main(){
  const writes=[];
  let available=2, row;
  const ctx=boot({fetch:async (url, options)=>{
    assert.equal(url,'/api/widgets/map-library');
    if(options.method==='POST')writes.push(JSON.parse(options.body));
    return {ok:true,json:async()=>({ok:true,available,copied:2,failed:0})};
  }});
  const create=ctx.document.createElement;
  ctx.document.createElement=()=>Object.assign(create(),{
    append(...children){this.children=children;},
    remove(){row=null;}
  });
  const content={insertBefore(node,child){assert.equal(child,frame);row=node;}};
  const frame={parentNode:content}, view={url:'http://127.0.0.1:12345/'};
  await ctx.offerMapImport(content,frame,view);
  const [notice,button]=row.children;
  assert.match(notice.textContent,/older Ascent Control folder.*2/);
  ctx.window.confirm=()=>false;
  await button.onclick();
  assert.deepEqual(writes,[]);
  ctx.window.confirm=()=>true;
  await button.onclick();
  assert.deepEqual(writes,[{confirmed:true}]);
  assert.equal(frame.src,undefined);
  await button.onclick();
  assert.equal(frame.src,view.url);
  assert.equal(row,null);
  available=0;
  await ctx.offerMapImport(content,frame,view);
  assert.equal(row,null);
  available=2;
  frame.parentNode=null;
  await ctx.offerMapImport(content,frame,view);
  assert.equal(row,null);
}
main().catch(error=>{console.error(error);process.exitCode=1;});
