const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('runtime/www/app.js','utf8');
const start = source.indexOf('async function handleTrackerHomeRequest(');
const end = source.indexOf('window.addEventListener?',start);
assert(start >= 0 && end > start);
const origin='http://127.0.0.1:45678', url=origin+'/';
const calls=[], replies=[];
const child={postMessage:(result,to)=>replies.push([result,to])};
const frame={contentWindow:child,getAttribute:()=>url,isConnected:true};
const context={
  state:{view:'loaded-widget:tracker'},loadedWidgetPages:new Map([['loaded-widget:tracker',{url}]]),
  document:{querySelector:()=>frame},URL,
  fetchJson:async(endpoint,_allow,_timeout,_text,options)=>{
    calls.push([endpoint,JSON.parse(options.body)]);
    return {ok:true,readback_verified:true};
  }
};
vm.createContext(context);
vm.runInContext(source.slice(start,end),context);
(async()=>{
  const request={type:'ascent:tracker:home',requestId:'12345678-0000-4000-8000-000000000000',action:'read'};
  const send=(source,from,data)=>context.handleTrackerHomeRequest({source,origin:from,data});
  await send(child,'https://other.invalid',request);
  await send({},origin,request);
  await send(child,origin,{...request,requestId:'bad'});
  assert.equal(calls.length,0);
  await send(child,origin,request);
  assert.deepEqual(calls[0],['/api/widgets/tracker/home',{action:'read'}]);
  const revision='a'.repeat(64);
  await send(child,origin,{...request,action:'set',home_msl_m:15.5,revision});
  assert.deepEqual(calls[1][1],{action:'set',home_msl_m:15.5,revision});
  assert.equal(replies[1][0].requestId,request.requestId);
  assert.equal(replies[1][1],origin);
  await send(child,origin,{...request,action:'set',home_msl_m:Infinity,revision});
  assert.equal(calls.length,2);
  await send(child,origin,{...request,action:'status',path:'ignored'});
  assert.deepEqual(calls[2],['/api/widgets/tracker/home',{action:'status'}]);
})().catch(e=>{console.error(e);process.exitCode=1;});
