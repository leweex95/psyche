"""Private, same-origin browser assets; never deploy these with live data."""
HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Psyche · local workspace</title><link rel="stylesheet" href="/style.css"><script defer src="/app.js"></script></head>
<body><aside><h2>Psyche<span>.</span></h2><p>Local workspace</p><button id="refresh">Refresh sessions</button>
<div id="sessions"></div><button id="lock">Lock workspace</button></aside>
<main><header><span>Private · this device</span><strong id="status">Locked</strong></header>
<section id="unlock"><h1>Unlock your workspace</h1><p>Enter the temporary token shown in the local Psyche terminal. Never paste it into the public preview.</p>
<label for="token">Local access token</label><input id="token" type="password" autocomplete="off"><button id="connect">Unlock</button></section>
<section id="workspace" hidden><h1>Conversation</h1><p>Psychological support, not diagnosis or emergency care.</p>
<div class="controls"><label for="method">Approach</label><select id="method"><option value="auto">Auto</option><option value="supportive">Supportive</option><option value="cbt">CBT</option><option value="schema">Schema</option></select>
<button id="start">New conversation</button><button id="end">End session</button></div>
<div id="transcript" aria-live="polite"></div><label class="consent"><input type="checkbox" id="consent">
I confirm the configured provider may process my message and bounded context, including approved memories. I have checked its processing and retention terms.</label>
<label for="message">Your message</label><textarea id="message" rows="4" maxlength="20000" autocomplete="off" placeholder="Write a message…"></textarea>
<button id="send">Send message</button><p class="muted">Messages are stored in the encrypted local database. The text provider may retain copies. This release has no voice or automatic extraction.</p></section>
<p id="error" role="alert"></p></main></body></html>"""

CSS = """*{box-sizing:border-box}body{margin:0;background:#101318;color:#e9edf1;font:16px/1.5 system-ui,sans-serif;display:grid;grid-template-columns:235px minmax(0,1fr);min-height:100vh}
aside{background:#171c23;padding:24px;border-right:1px solid #303b48}h2{font-size:28px;letter-spacing:-1px;margin:0}h2 span{color:#8ce2d2}
main{width:100%;max-width:920px;margin:0 auto;padding:30px 35px}header{display:flex;justify-content:space-between;gap:12px;color:#a7e4d8;font-size:13px}
h1{font-size:32px;letter-spacing:-1px}p,label{color:#b4c1ce}button,input,textarea,select{font:inherit;color:inherit;background:#192029;border:1px solid #3e4c59;border-radius:10px;padding:10px}
button{cursor:pointer}button:disabled{opacity:.5;cursor:default}button:hover:not(:disabled){border-color:#a7e4d8}button:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible{outline:2px solid #8ce2d2}
#connect,#send,#start{background:#a7e4d8;color:#14251f;font-weight:650}textarea,#token{width:100%;display:block;margin:8px 0 12px}
#sessions{display:grid;gap:8px;margin:18px 0}#sessions button{text-align:left;overflow-wrap:anywhere}
#transcript{min-height:230px;max-height:52vh;overflow:auto;background:#181f27;border:1px solid #303b48;padding:18px;border-radius:18px;margin:18px 0}
.message{padding:10px 14px;background:#232c37;border-radius:12px;margin:10px 0;white-space:pre-wrap;overflow-wrap:anywhere}.user{margin-left:12%;background:#293c3d}.speaker{font-size:12px;color:#a7e4d8}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center}.consent{display:flex;align-items:flex-start;gap:9px;font-size:13px;margin:18px 0}.consent input{margin-top:5px}.muted{font-size:13px}#error{color:#ffb6ad}
@media(max-width:650px){body{display:block}aside{padding:14px}main{padding:18px}#sessions{max-height:160px;overflow:auto}#transcript{max-height:42vh}.user{margin-left:0}}
[hidden]{display:none!important}"""

JS = """'use strict';
const $=id=>document.getElementById(id);
let token='',sid=null,sessionStatus='',busy=false,epoch=0;
function error(message=''){$('error').textContent=message}
function controls(){
  $('send').disabled=busy||!sid||sessionStatus!=='active'||!$('consent').checked;
  $('end').disabled=busy||!sid||sessionStatus!=='active';
  $('start').disabled=busy||!token;
  $('refresh').disabled=busy||!token;
  $('sessions').querySelectorAll('button').forEach(b=>b.disabled=busy);
}
async function request(path,body={}){
 const generation=epoch;
 const response=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Psyche-Token':token},body:JSON.stringify(body),cache:'no-store',credentials:'omit'});
 const data=await response.json();
 if(generation!==epoch)throw new Error('Workspace locked.');
 if(!response.ok)throw new Error(data.error||'Request failed.');
 return data;
}
function transcript(messages){
 const box=$('transcript');box.replaceChildren();
 for(const m of messages){const row=document.createElement('div');row.className='message '+(m.role==='user'?'user':'assistant');
 const label=document.createElement('div');label.className='speaker';label.textContent=m.role==='user'?'You':'Psyche';
 const text=document.createElement('div');text.textContent=m.content;
 row.append(label,text);box.append(row);}
 box.scrollTop=box.scrollHeight;
}
async function refresh(){
 const data=await request('sessions');const box=$('sessions');box.replaceChildren();
 for(const s of data.sessions){const b=document.createElement('button');b.textContent=s.method+' · '+s.started.slice(0,10)+' · '+s.status;
 b.addEventListener('click',()=>run(async()=>{const h=await request('history',{id:s.id});sid=s.id;sessionStatus=s.mode==='text'?h.status:'readonly';transcript(h.messages);}));
 box.append(b);}
}
async function run(fn){
 if(busy)return;busy=true;const generation=epoch;error();controls();
 try{await fn()}catch(e){if(epoch===generation)error(e.message)}
 finally{if(epoch===generation){busy=false;controls()}}
}
function lock(){epoch++;token='';sid=null;sessionStatus='';busy=false;$('token').value='';$('message').value='';$('consent').checked=false;$('transcript').replaceChildren();$('sessions').replaceChildren();$('workspace').hidden=true;$('unlock').hidden=false;$('status').textContent='Locked';error();controls()}
$('connect').addEventListener('click',()=>run(async()=>{token=$('token').value.trim();$('token').value='';try{await refresh()}catch(e){token='';throw e}$('unlock').hidden=true;$('workspace').hidden=false;$('status').textContent='Local connection';}));
$('lock').addEventListener('click',lock);
$('refresh').addEventListener('click',()=>run(refresh));
$('start').addEventListener('click',()=>run(async()=>{const d=await request('start',{method:$('method').value});sid=d.id;sessionStatus='active';transcript([]);await refresh()}));
$('end').addEventListener('click',()=>run(async()=>{await request('end',{id:sid});sessionStatus='completed';await refresh()}));
$('consent').addEventListener('change',controls);
$('send').addEventListener('click',()=>run(async()=>{const message=$('message').value.trim();if(!message)return;if(!$('consent').checked)return;
 const d=await request('turn',{id:sid,message,consent:true});$('message').value='';transcript(d.messages)}));
$('message').addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)&&!$('send').disabled){e.preventDefault();$('send').click()}});
window.addEventListener('pagehide',lock);
lock();
"""

ASSETS = {
    "/": ("text/html; charset=utf-8", HTML),
    "/style.css": ("text/css; charset=utf-8", CSS),
    "/app.js": ("text/javascript; charset=utf-8", JS),
}
