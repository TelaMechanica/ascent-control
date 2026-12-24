// Actual UI code, host events and polling; no receiver or native playback I/O.
const assert=require('node:assert/strict');
const {boot}=require('./public_ui_render_check.cjs');
(async()=>{
 let poll,hostMessage;const sent=[];
 const bridge={postMessage:d=>sent.push(d),addEventListener:(name,fn)=>{hostMessage=fn;}};
 let hid={stream:{axes:[1234],channels:[992],map_complete:false},rc_source:{epoch:'reader-one'}};
 const ctx=boot({window:{chrome:{webview:bridge}},setInterval:fn=>{poll=fn;return 1;},fetch:async()=>({ok:true,json:async()=>hid})});
 // Let boot's initial async reads settle before entering the Live fixture.
 await new Promise(resolve=>setImmediate(resolve));
 const ui=ctx.__ui,l=ui.liveState();
 ui.state.mode='live';l.doc={eligibility:{eligible:true,profiles:{usbc:{rtsp_url:'rtsp://192.0.2.1/live.ch01'},rj45:{rtsp_url:'rtsp://192.0.2.2/live.ch01'}}}};
 l.hidStream=hid;ui.renderLive();
 const content=ctx.document.querySelector('#content');
 const legacy=['REMOTE KEYS','liveChanApply','livePowerApply','liveModeApply','hidVendorMap'];
 for(const enabled of [false,true,false]){
   ctx.document.querySelector(enabled?'#liveAdvOn':'#liveAdvOff').onclick();
   for(const id of legacy)assert.equal(content.innerHTML.includes(id),enabled,id);
   for(const id of ['EDGETX ADVANCED','videoStart','crsfStreamStop',enabled?'LIVE CONTROL PLANE':'RECEIVER CONNECTION'])
     assert.ok(content.innerHTML.includes(id),id);
 }
 assert.equal(sent.length,0);
 let contentWrites=0,html=content.innerHTML;
 Object.defineProperty(content,'innerHTML',{get:()=>html,set:v=>{contentWrites++;html=v;}});
 const button=ctx.document.querySelector('#videoStart');const listener=button.onclick;
 ui.startLivePoll('live');
 // A poll between mouse-down and click must leave the pressed button attached.
 for(let i=0;i<5;i++)await poll();
 assert.equal(contentWrites,0,'HID polling must not replace the Live page');
 assert.equal(button.onclick,listener,'polling must not rebind the video button');
 button.onclick();assert.equal(sent.length,1);assert.equal(sent[0].action,'start');
 assert.equal(sent[0].url,'rtsp://192.0.2.1/live.ch01');
 assert.equal(contentWrites,0,'starting playback must not replace its button');
 hostMessage({data:{type:'video',ok:true,message:'Playing',playback:{State:'decoded-input'}}});
 hostMessage({data:{type:'video',ok:false,message:'Source timeout',playback:{State:'source-timeout'}}});
 assert.equal(l.video.playback.State,'source-timeout');assert.equal(contentWrites,0,'host status must not replace Live controls');
 // Unsaved manual text and map selection are not touched by telemetry.
 const manual=ctx.document.querySelector('#videoManualUrl'),map=ctx.document.querySelector('[data-mapch="1"]');
 manual.value='rtsp://192.0.2.3/custom';map.value='button:3';await poll();
 assert.equal(manual.value,'rtsp://192.0.2.3/custom');assert.equal(map.value,'button:3');
 l.videoOptions={endpoint:'manual',manualUrl:manual.value,transport:'tcp',latencyMs:200};
 button.onclick();assert.equal(sent.length,2);assert.equal(sent[1].url,manual.value);assert.equal(sent[1].transport,'tcp');assert.equal(sent[1].latencyMs,200);
 ctx.document.querySelector('#videoStop').onclick();assert.equal(sent[2].action,'stop');
 bridge.postMessage=()=>{throw Error('bridge unavailable');};button.onclick();
 assert.equal(l.video.ok,false);assert.match(l.video.message,/bridge unavailable/);assert.equal(contentWrites,0);
 // A HID source/descriptor change only rebuilds its own controls, never video.
 hid={stream:{axes:[42],map_complete:false},rc_source:{epoch:'reader-two'}};await poll();assert.equal(contentWrites,0);
 // EdgeTX is usable locally before a receiver is selected. Applying never starts output.
 const requests=[];
 hid={rc_source:{epoch:'slider',descriptor_id:'layout',receiver_token:null,device_present:true,
     model:'radiomaster_gx12',display_name:'RadioMaster GX12',axis_count:17,button_count:2,
     generated_at_ms:Date.now(),stale_after_ms:5000,input_age_ms:0,input_fresh:true,profile_kind:'edgetx_advanced_17'},
   stream:{axes:Array.from({length:17},(_,i)=>1700-i*100),edgetx_order:Array.from({length:17},(_,i)=>16-i),
     channel_map:[],running:false,map_complete:false}};
 l.hidStream=hid;l.hid={running:true};l.doc={eligibility:{eligible:false}};
 ctx.fetch=async(url,options)=>{
   if(options?.method==='POST'){
     requests.push([url,JSON.parse(options.body)]);
     hid.stream.map_profile='edgetx_advanced_17';hid.stream.map_complete=true;
   }
   return {ok:true,json:async()=>url.endsWith('/live')?l.doc:hid};
 };
 ui.renderLive();
 assert.match(html,/EDGETX ADVANCED/);
 assert.ok(html.includes('assets/rc/svg/radiomaster_gx12.svg')&&html.includes('RadioMaster GX12'));
 assert.ok(html.includes('CH1</strong><span>100</span>'));
 assert.ok(html.includes('CH17</strong><span>1700</span>')&&html.includes('CH17 monitor only'));
 const original=hid;
 for(const count of [1,4,8,10,14,16,22,26]){
   l.hidStream={rc_source:{...original.rc_source,profile_kind:'edgetx_variant',model:null,axis_count:count},
     stream:{axes:Array.from({length:count},(_,i)=>[0,1024,2048][i%3]),channel_map:[]}};
   ui.renderLive();
   assert.equal((html.match(/class="rc-cell"/g)||[]).length,count);
   assert.ok(!html.includes('gx12.svg')&&!html.includes('id="etxApply"'));
   assert.ok(html.includes('height:0%')&&html.includes('IN1</strong><span>0</span>'));
   if(count>=3)assert.ok(html.includes('height:50%')&&html.includes('height:100%'));
 }
 l.hidStream=original;ui.renderLive();
 const verify=ctx.document.querySelector('#etxVerified'), apply=ctx.document.querySelector('#etxApply');
 apply.onclick();assert.equal(requests.length,0);
 verify.checked=true;verify.onchange();assert.equal(apply.disabled,false);
 hid.rc_source.input_fresh=false;await poll();assert.equal(apply.disabled,true);
 ui.renderLive();assert.equal((html.match(/CH[0-9]+<\/strong><span>—<\/span>/g)||[]).length,17);
 hid.rc_source.input_fresh=true;await poll();assert.equal(apply.disabled,false);
 apply.onclick();await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(requests,[['/api/cgc/hid/map',{profile:'edgetx_advanced_17',verified:true,apply:true,
    epoch:'slider',descriptor_id:'layout',receiver_token:null}]]);
 assert.match(html,/EdgeTX map applied/);
 assert.match(html,/id="crsfStreamStart" disabled/);
 console.log('Live polling, click dispatch, endpoint choices, host status, drafts, stop and bridge failures PASS');
})().catch(e=>{console.error(e);process.exitCode=1;});
