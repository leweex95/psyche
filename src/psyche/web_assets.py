"""Private browser assets. User content is rendered only as text nodes."""
HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Psyche · private workspace</title><link rel="stylesheet" href="/style.css"><script defer src="/app.js"></script></head>
<body><aside><h2>Psyche<span>.</span></h2><p class="eyebrow">PRIVATE WORKSPACE</p>
<nav id="nav" hidden><button data-view="conversation">Conversation</button><button data-view="voice">Voice</button>
<button data-view="essay">Initial memory</button><button data-view="memory">Memory review <span id="pending"></span></button>
<button data-view="knowledge">Knowledge map</button><button data-view="history">Session history</button>
<button data-view="settings">Settings &amp; privacy</button></nav>
<div class="sidefoot"><button id="lock">Lock workspace</button><p class="muted">Local connection only. No public-site access.</p></div></aside>
<main><header><span>PSYCHE / PERSONAL WORKSPACE</span><strong id="status">Locked</strong></header><div id="task-banner" class="panel" role="status" hidden></div>
<section id="unlock"><h1>Unlock your workspace</h1><p>Enter the temporary token from your local Psyche terminal. Never paste it into the public preview.</p>
<label for="token">Local access token</label><input id="token" type="password" autocomplete="off"><button id="connect" class="primary">Unlock</button></section>
<div id="workspace" hidden>
<section id="conversation" data-panel><h1>Conversation</h1><p>Talk through what is on your mind. Psychological support, not diagnosis or emergency care.</p>
<div class="controls"><label for="method">Approach</label><select id="method"><option value="auto">Auto</option><option value="supportive">Supportive</option><option value="cbt">CBT</option><option value="schema">Schema</option></select>
<button id="start" class="primary">New conversation</button><button id="end">End session</button></div>
<div id="transcript" class="panel transcript" aria-live="polite"></div><label class="consent"><input type="checkbox" id="consent">
I confirm the configured provider may process my message and bounded context, including approved memories. I have checked its processing and retention terms.</label>
<label class="consent"><input type="checkbox" id="auto-extract">Automatically extract reviewable memories from delivered turns. This may also resume previously queued extraction jobs through the configured provider.</label><label for="message">Your message</label><textarea id="message" rows="4" maxlength="20000" autocomplete="off" placeholder="Write a message…"></textarea>
<button id="send" class="primary">Send message</button><span class="muted"> Ctrl + Enter</span></section>
<section id="voice" data-panel hidden><h1>Voice conversation</h1><p>Speak naturally. Speech recognition and playback use the computer running Psyche, not cloud speech services.</p>
<div class="panel voicepanel"><div id="orb" data-state="idle" role="img" aria-label="Voice activity"></div><h2 id="voice-state" aria-live="polite">Ready</h2>
<p id="voice-info">Your microphone stays off until you start.</p><p id="voice-test-result" role="status" class="muted"></p><div class="controls centered"><label for="voice-method">Approach</label><select id="voice-method"><option value="auto">Auto</option><option value="supportive">Supportive</option><option value="cbt">CBT</option><option value="schema">Schema</option></select>
<button id="voice-start" class="primary">Start voice</button><button id="voice-test">Test local voice</button><button id="voice-stop">Stop voice</button></div></div>
<label class="consent"><input type="checkbox" id="voice-consent">I authorize local microphone capture and configured provider text processing, and have checked provider retention terms. Headphones are recommended. First use may download local model weights.</label>
<label class="consent"><input type="checkbox" id="voice-extract">Automatically extract reviewable memories from delivered voice turns and resume queued extraction jobs through the configured provider.</label><p class="muted">The orb responds to live input and output levels. Closing or locking the workspace stops capture; the connection lease also expires if the browser disconnects.</p><button id="voice-history">View saved voice transcript</button><div id="voice-live" class="panel transcript" aria-live="polite"></div></section>
<section id="essay" data-panel hidden><h1>Initial memory</h1><p>Describe your life, circumstances and recurring experiences in your own words. Nothing is diagnosed automatically.</p>
<div class="panel"><label for="essay-text">Your essay</label><textarea id="essay-text" rows="10" maxlength="100000" autocomplete="off" placeholder="Write or paste an essay…"></textarea>
<div class="controls"><label for="essay-file">Or choose a UTF-8 text file</label><input type="file" id="essay-file" accept=".txt,.md,.markdown,text/plain,text/markdown"><button id="import" class="primary">Save locally</button></div><p class="muted">Saving creates verbatim review candidates without a provider request.</p></div>
<div class="panel"><h2>Semantic extraction</h2><label for="document-select">Saved source</label><select id="document-select"></select><div class="controls"><button id="document-view">Inspect source</button><button id="document-delete">Delete source</button></div>
<pre id="document-content" hidden></pre><label class="consent"><input type="checkbox" id="extract-consent">I authorize sending this selected essay to the configured text provider. The provider may retain it. All extracted memories require review.</label><label class="consent"><input type="checkbox" id="infer-after">After extraction, also send each selected source candidate and up to five comparison memories (which may come from other sources) to the configured provider to propose relationships. Nothing is automatically approved.</label>
<div class="controls"><label for="connection-budget">Candidates per batch</label><select id="connection-budget"><option value="20">20</option><option value="50">50</option><option value="100">100</option></select><button id="extract" class="primary">Extract memory candidates</button><button id="document-connections">Infer source connections</button></div><p id="extract-result" aria-live="polite"></p></div></section>
<section id="memory" data-panel hidden><h1>Memory review</h1><p>Review evidence, approve useful memories, reject inaccurate candidates or correct existing entries. Only approved memories are eligible for recall.</p>
<div class="controls"><input id="memory-search" placeholder="Search memories" aria-label="Search memories"><select id="memory-filter" aria-label="Memory status"><option value="pending">Pending</option><option value="approved">Approved</option><option value="quarantined">Quarantined</option><option value="all">All active</option></select><button id="memory-refresh">Refresh</button></div><p id="extraction-progress" class="muted"></p><div id="memory-list"></div></section>
<section id="knowledge" data-panel hidden><h1>Knowledge map</h1><p>Explore stored memories and their actual recorded relationships. A pending relationship is a proposal, not a fact.</p>
<div class="controls"><input id="graph-search" placeholder="Filter map" aria-label="Filter map"><button id="graph-refresh">Refresh</button><span id="graph-count" class="muted"></span><button id="graph-prev">Previous</button><button id="graph-next">Next</button></div>
<div class="panel"><svg id="graph" viewBox="0 0 760 460" role="group" aria-label="Memory relationships"></svg><p class="muted">Select a node or use the accessible list below. Dashed edges are pending; solid edges are accepted.</p><div id="graph-nodes" class="controls"></div></div><div id="graph-detail"></div><h2>Recorded relationships</h2><div id="relations"></div><h2>Proposed connections</h2><div id="proposals"></div></section>
<section id="history" data-panel hidden><h1>Session history</h1><p>Inspect saved conversations or resume active text sessions.</p><div class="controls"><button id="refresh">Refresh sessions</button><input id="history-search" placeholder="Filter sessions" aria-label="Filter sessions"></div><div id="sessions"></div><div id="history-transcript" class="panel transcript"></div></section>
<section id="settings" data-panel hidden><h1>Settings &amp; privacy</h1><div class="panel"><h2>Local readiness</h2><div id="readiness"></div><button id="settings-refresh">Refresh readiness</button><p class="muted">Readiness checks local configuration, not network connectivity or model identity.</p></div>
<div class="panel"><h2>Provider setup</h2><div class="controls"><label for="provider-choice">Provider</label><select id="provider-choice"></select><label for="model-choice">Model</label><input id="model-choice" maxlength="160" autocomplete="off"><button id="settings-save">Save provider and model</button></div><div class="controls"><button id="provider-probe">Test provider with synthetic data</button><span id="probe-result" role="status" class="muted"></span></div><p>Credentials remain in your existing environment or local ignored .env file. This UI never requests or returns them. Provider operation overrides remain intact.</p></div>
<div class="panel"><h2>Audio devices</h2><p>Choose the microphone and speaker on the computer running Psyche. Listing devices does not record audio.</p><button id="audio-list">List audio devices</button><div id="audio-options" hidden><div class="controls"><label for="audio-input">Microphone</label><select id="audio-input"></select></div><div class="controls"><label for="audio-output">Speaker</label><select id="audio-output"></select></div><button id="audio-save">Save device selection</button><p class="muted">Environment overrides, if present, still take precedence. Re-list to inspect effective choices.</p></div></div><div class="panel"><h2>Local speech models</h2><p>Download and prepare configured Whisper and Piper weights without activating the microphone.</p><button id="prepare-voice">Prepare voice models</button><p id="prepare-result" role="status"></p></div>
<div class="panel"><h2>Data boundaries</h2><p>Database and key protection remain managed by Psyche. No browser storage, third-party scripts or analytics. Text provider retention is outside the application. No emergency or clinical validation.</p>
<p>Removing a memory leaves its source unless the source is separately deleted. The original source may still appear in a saved conversation. Lock clears the visible workspace; it does not erase the database or cancel an already consented background operation.</p>
<p>For missing voice dependencies run <code>pip install -e ".[voice]"</code> in your Psyche environment. Provider selection is saved locally; credentials remain configured outside this UI.</p></div></section>
</div><p id="error" role="alert"></p></main></body></html>"""

CSS = """*{box-sizing:border-box}body{margin:0;background:#101318;color:#e9edf1;font:15px/1.55 system-ui,sans-serif;display:grid;grid-template-columns:235px minmax(0,1fr);min-height:100vh}
aside{background:#171c23;padding:28px 18px;border-right:1px solid #303b48;display:flex;flex-direction:column;gap:12px}h2{font-size:19px;margin:12px 0}aside h2{font-size:29px;letter-spacing:-1px;margin:0 10px}h2 span{color:#8ce2d2}
.eyebrow{font-size:11px;letter-spacing:1.6px;margin:0 10px 24px;color:#8da0af}nav{display:grid;gap:6px}nav button{text-align:left;background:transparent;border-color:transparent}nav button[aria-current=page]{background:#293c3d;color:#b9f1e4;border-color:#44645f}.sidefoot{margin-top:auto;padding-top:30px}
main{width:100%;max-width:1050px;margin:0 auto;padding:30px 42px;min-width:0}header{display:flex;justify-content:space-between;gap:12px;color:#a7e4d8;font-size:12px;letter-spacing:.5px;margin-bottom:32px}
h1{font-size:34px;letter-spacing:-1px;margin-bottom:4px}p,label{color:#b4c1ce}button,input,textarea,select{font:inherit;color:inherit;background:#192029;border:1px solid #3e4c59;border-radius:10px;padding:10px;max-width:100%}
button{cursor:pointer}button:disabled{opacity:.5;cursor:default}button:hover:not(:disabled){border-color:#a7e4d8}button:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible,[tabindex]:focus-visible{outline:2px solid #8ce2d2;outline-offset:2px}
.primary{background:#a7e4d8;color:#14251f;font-weight:650}textarea,#token{width:100%;display:block;margin:8px 0 12px;resize:vertical}.panel,.memory-card{background:#191f27;border:1px solid #303b48;padding:20px;border-radius:18px;margin:18px 0;overflow-wrap:anywhere}
#sessions{display:grid;gap:8px;margin:18px 0}.transcript{min-height:170px;max-height:52vh;overflow:auto}.message{padding:10px 14px;background:#232c37;border-radius:12px;margin:10px 0;white-space:pre-wrap;overflow-wrap:anywhere}.user{margin-left:12%;background:#293c3d}.speaker{font-size:12px;color:#a7e4d8}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:10px 0}.consent{display:flex;align-items:flex-start;gap:9px;font-size:13px;margin:18px 0}.consent input{margin-top:5px}.muted{font-size:13px;color:#a5b3c0}#error{color:#ffb6ad;white-space:pre-wrap}
.voicepanel{text-align:center;padding:35px 20px}.centered{justify-content:center}#orb{width:min(190px,65vw);aspect-ratio:1;border-radius:50%;margin:24px auto 36px;background:radial-gradient(ellipse at 29% 24%,#e0fffa 0%,#8ce2d2 26%,#608aaf 55%,#263c68 82%);box-shadow:0 0 50px #76b9c84a,inset 0 0 25px #e3ffff50;transform:scale(var(--pulse,1));transition:transform .12s,filter .3s}#orb[data-state=speaking]{filter:hue-rotate(25deg)}#orb[data-state=thinking],#orb[data-state=preparing],#orb[data-state=transcribing]{animation:breathe 2s infinite ease-in-out}@keyframes breathe{50%{transform:scale(1.07)}}@media(prefers-reduced-motion:reduce){#orb{transition:none;animation:none!important;transform:none}}
#graph{width:100%;max-height:500px;background:#12171e;border-radius:14px}#graph text{fill:#cbd6df;font-size:12px;pointer-events:none}#graph circle{cursor:pointer;stroke:#9dd8ce;stroke-width:1.5;fill:#375d62}#graph circle.pending{fill:#6c5a35;stroke:#e3c180}#graph circle.quarantined{fill:#663e43;stroke:#e8a7ae}#graph line{stroke:#8ba8ab;stroke-width:1.5}#graph line.pending{stroke-dasharray:6 4}#graph circle:hover{stroke-width:4}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:360px;overflow:auto;color:#c5d3df;font:inherit}.tag{color:#9edbce;font-size:12px}.memory-card p{white-space:pre-wrap}.memory-card h3{margin:4px 0 8px;font-size:17px}
@media(max-width:680px){body{display:block}aside{padding:14px;gap:6px}nav{display:flex;overflow-x:auto;gap:4px}nav button{white-space:nowrap;flex-shrink:0}.eyebrow{margin-bottom:4px}.sidefoot{padding:4px 0}.sidefoot p{display:none}main{padding:18px}header{margin-bottom:12px}h1{font-size:28px}.transcript{max-height:42vh}.user{margin-left:0}}
[hidden]{display:none!important}"""

JS = """'use strict';
const $=id=>document.getElementById(id);
let voiceMode='conversation',taskActive=false,taskTimer=null,taskId=null,taskContext=null,graphPage=0,connectionOffset=0,voiceRefresh=0;
let token='',sid=null,sessionStatus='',busy=false,epoch=0,view='conversation',mem={memories:[],relations:[],proposals:[]},sessions=[],voiceActive=false,voiceId=null,voiceTimer=null,refreshTimer=null,selected=null;
function error(message=''){$('error').textContent=message}
function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(cls)node.className=cls;return node}
function button(text,fn){const b=el('button',text);b.addEventListener('click',fn);return b}
function controls(){
 const blocked=busy||voiceActive||taskActive;
 $('send').disabled=blocked||(!!sid&&sessionStatus!=='active')||!$('consent').checked;
 $('end').disabled=blocked||!sid||sessionStatus!=='active';
 $('start').disabled=blocked||!token;
 $('import').disabled=blocked;$('extract').disabled=blocked||!$('extract-consent').checked||!$('document-select').value;
 $('document-delete').disabled=blocked||!$('document-select').value;
 $('voice-start').disabled=blocked||!$('voice-consent').checked;
 $('voice-stop').disabled=!voiceActive;$('voice-test').disabled=blocked;$('audio-save').disabled=blocked;$('audio-list').disabled=blocked;$('voice-history').disabled=voiceMode==='test'||!voiceId;
 $('document-connections').disabled=blocked||!$('extract-consent').checked||!$('document-select').value||!$('infer-after').checked;
 $('settings-save').disabled=blocked;$('prepare-voice').disabled=blocked;$('provider-probe').disabled=blocked;
 $('graph-prev').disabled=graphPage===0;
 $('send').textContent=sid?'Send message':'Start and send';
}
async function request(path,body={}){
 const generation=epoch;
 const response=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Psyche-Token':token},body:JSON.stringify(body),cache:'no-store',credentials:'omit'});
 const data=await response.json();
 if(generation!==epoch)throw new Error('Workspace locked.');
 if(!response.ok)throw new Error(data.error||'Request failed.');
 return data;
}
function transcript(id,messages){
 const box=$(id);box.replaceChildren();
 if(!messages.length)box.append(el('p','No messages yet.','muted'));
 for(const m of messages){const row=el('div',undefined,'message '+(m.role==='user'?'user':'assistant'));
 row.append(el('div',m.role==='user'?'You':'Psyche','speaker'),el('div',m.content));box.append(row);}
 box.scrollTop=box.scrollHeight;
}
async function run(fn){
 if(busy||!token)return;busy=true;const generation=epoch;error();controls();
 try{await fn()}catch(e){if(epoch===generation)error(e.message)}
 finally{if(epoch===generation){busy=false;controls()}}
}
function show(next){
 view=next;document.querySelectorAll('[data-panel]').forEach(p=>p.hidden=p.id!==next);
 document.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-current',b.dataset.view===next?'page':'false'));
 if(next==='memory'||next==='knowledge')run(async()=>{await loadMemory();if(next==='memory')await loadExtractionStatus()});
 if(next==='essay')run(loadDocuments);
 if(next==='history')run(loadSessions);
 if(next==='settings')run(loadSettings);
}
async function loadSessions(){sessions=(await request('sessions')).sessions;renderSessions()}
function renderSessions(){
 const box=$('sessions');box.replaceChildren();const q=$('history-search').value.toLowerCase();
 for(const s of sessions.filter(s=>(s.method+' '+s.mode+' '+s.started+' '+s.status).toLowerCase().includes(q))){
 const card=el('div',undefined,'memory-card');card.append(el('h3',s.method+' · '+s.mode),el('p',s.started.slice(0,19).replace('T',' ')+' · '+s.status,'muted'));
 const row=el('div',undefined,'controls');
 row.append(button('Inspect',()=>run(async()=>{const h=await request('history',{id:s.id});transcript('history-transcript',h.messages)})));
 if(s.mode==='text'&&s.status==='active')row.append(button('Resume',()=>run(async()=>{const h=await request('history',{id:s.id});sid=s.id;sessionStatus=h.status;transcript('transcript',h.messages);show('conversation')})));
 card.append(row);box.append(card);}
 if(!box.children.length)box.append(el('p','No matching sessions.','muted'));
}
async function loadDocuments(){
 const data=await request('documents');const select=$('document-select'),prior=select.value;select.replaceChildren();
 select.append(new Option('Choose a saved essay',''));
 for(const d of data.documents)select.append(new Option(d.name+' · '+d.id.slice(0,8),d.id));
 if(data.documents.some(d=>d.id===prior))select.value=prior;controls();
}
async function loadMemory(force=true){
 const next=await request('memory'),changed=JSON.stringify(next)!==JSON.stringify(mem);
 mem=next;$('pending').textContent=String(mem.memories.filter(m=>m.status==='pending').length);
 if(force||changed){renderMemory();renderGraph()}
}
async function loadExtractionStatus(){
 const d=await request('extraction-status');const active=d.jobs.filter(j=>['pending','running','failed'].includes(j.status));
 $('extraction-progress').textContent=active.length?active.map(j=>j.source_type+' · '+j.status+' · '+j.completed_chunks+'/'+j.total_chunks+' chunks').join(' | '):'No unfinished extraction jobs.';
}
async function refreshLive(){
 if(!token||busy||document.querySelector('#memory-list :focus,#graph-detail :focus'))return;
 try{await loadMemory(false);if(view==='memory')await loadExtractionStatus()}catch(e){}
}
function taskBanner(t){
 taskActive=t.state==='running';$('task-banner').hidden=!taskActive;
 const progress=t.progress?' · '+t.progress.completed+'/'+t.progress.total:'';
 $('task-banner').textContent=taskActive?'Working locally: '+t.kind.replaceAll('-',' ')+progress+' · You can browse saved memory and history.':'';
 controls();
}
async function beginTask(kind,body,context={}){
 const t=await request(kind,{...body,background:true});taskId=t.id;taskContext={...context,kind};taskBanner(t);pollTask();
}
function pollTask(){
 clearTimeout(taskTimer);if(!token||!taskId)return;const generation=epoch;
 taskTimer=setTimeout(async()=>{
  if(generation!==epoch)return;
  try{
   const t=await request('task-status');if(t.id!==taskId){taskId=null;taskContext=null;taskActive=false;taskBanner({state:'idle'});return}
   taskBanner(t);
   if(taskContext?.kind==='turn'&&taskContext.sid===sid){try{const h=await request('history',{id:sid});transcript('transcript',h.messages)}catch(e){}}
   if(t.state==='running'){pollTask();return}
   const context=taskContext;taskId=null;taskContext=null;
   if(t.state==='failed'){error('Operation did not finish. Check settings and review saved data before retrying.');await refreshLive();return}
   const d=t.result||{};
   if(context?.kind==='extract'){
    $('extract-result').textContent='Added '+(d.added||0)+' candidates; '+(d.chunks_failed||0)+' failed chunks.';
    if(context.infer&&!(d.chunks_failed||0)){await beginTask('document-connections',{id:context.document,consent:true,offset:0,limit:context.limit},{document:context.document});return}
   }
   if(context?.kind==='document-connections'){
    connectionOffset=d.next_offset??0;
    $('extract-result').textContent='Processed '+d.processed+' of '+d.total+' source memories; '+d.count+' proposals returned.'+(d.next_offset!=null?' Select Infer source connections again for the next batch.':' Review proposals in Knowledge map.');
   }
   if(context?.kind==='prepare-voice')$('prepare-result').textContent=d.ready?'Local model preparation completed. Hardware is not tested.':'Model preparation not confirmed.';
   if(context?.kind==='provider-probe')$('probe-result').textContent=(d.ready?'Synthetic checks passed.':'One or more checks failed or model identity was unreported.')+' '+['generation','streaming','structured','safety','model_match'].map(k=>k.replaceAll('_',' ')+': '+(d[k]?'pass':'not passed')).join(' · ');
   await loadMemory(false);if(view==='memory')await loadExtractionStatus();if(view==='settings'&&context?.kind!=='provider-probe'&&context?.kind!=='prepare-voice')await loadSettings();
  }catch(e){if(generation===epoch){error('Local operation status unavailable. Refresh before retrying.');pollTask()}}
 },500);
}
function filtered(q,status='all'){return mem.memories.filter(m=>(status==='all'||m.status===status)&&[m.statement,m.category,m.epistemic_status].join(' ').toLowerCase().includes(q.toLowerCase()))}
function memoryCard(m){
 const card=el('article',undefined,'memory-card');card.append(el('div',m.status+' · '+m.category+' · '+m.epistemic_status,'tag'),el('h3',m.statement));
 const source=el('div',undefined,'muted');source.append(el('p','Source evidence'));
 for(const s of m.sources||[]){const line=el('div',s.type+' · '+(s.span||'no span')+' · '+s.id);
 if(s.type==='imported_document')line.append(button('Inspect source',()=>run(async()=>{const d=await request('document',{id:s.id});const pre=el('pre',d.content);line.append(pre)})));
 source.append(line);}
 card.append(source);
 for(const a of m.audits||[]){const audit=el('div',undefined,'muted');audit.append(el('p','Verification: '+a.verdict+(a.partial_reviewed?' · reviewed':'')));for(const reason of a.reasons||[])audit.append(el('p',reason));card.append(audit);}
 const row=el('div',undefined,'controls');
 if(m.status==='pending'){const note=el('input');note.placeholder='Review note if partially supported';note.setAttribute('aria-label','Review note');row.append(note,button('Approve',()=>run(async()=>{await request('memory-review',{id:m.id,action:'approved',note:note.value});await loadMemory()})),button('Reject',()=>run(async()=>{await request('memory-review',{id:m.id,action:'rejected'});await loadMemory()})));}
 if(m.status==='approved'){const correction=el('textarea');correction.rows=2;correction.placeholder='Enter corrected statement';correction.setAttribute('aria-label','Corrected statement');row.append(correction,button('Confirm correction',()=>{if(correction.value.trim()&&confirm('Replace this memory with your confirmed correction?'))run(async()=>{await request('memory-correct',{id:m.id,statement:correction.value,confirm:true});await loadMemory()})}));}
 if(m.status==='pending'||m.status==='approved')row.append(button('Suggest connections',()=>{if(confirm('Send this memory and up to five related candidates, including source IDs, to your configured text provider to propose relationships? No proposal is automatically accepted.'))run(async()=>{const d=await request('suggest-connections',{id:m.id,consent:true});await loadMemory();show('knowledge');error(d.count?'Review the proposed connections below.':'No proposals returned. The provider may be unavailable.')})}));
 row.append(button('Remove memory',()=>{if(confirm('Remove this memory? Its original source will remain.'))run(async()=>{await request('memory-forget',{id:m.id,confirm:true});await loadMemory()})}));card.append(row);return card;
}
function renderMemory(){
 const box=$('memory-list');box.replaceChildren();for(const m of filtered($('memory-search').value,$('memory-filter').value))box.append(memoryCard(m));
 if(!box.children.length)box.append(el('p','No matching memories. Import an essay or start a conversation.','muted'));
}
function svg(tag,attrs){const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));return n}
function inspectNode(m){selected=m.id;$('graph-detail').replaceChildren(memoryCard(m))}
function renderGraph(){
 const graph=$('graph'),nodes=$('graph-nodes'),rels=$('relations');graph.replaceChildren();nodes.replaceChildren();rels.replaceChildren();$('proposals').replaceChildren();$('graph-detail').replaceChildren();
 const all=filtered($('graph-search').value);graphPage=Math.min(graphPage,Math.max(0,Math.ceil(all.length/40)-1));const visible=all.slice(graphPage*40,graphPage*40+40),pos=new Map();$('graph-prev').disabled=graphPage===0;$('graph-next').disabled=(graphPage+1)*40>=all.length;$('graph-count').textContent=(all.length?graphPage*40+1:0)+'–'+(graphPage*40+visible.length)+' / '+all.length+' matching memories';
 visible.forEach((m,i)=>{const a=2*Math.PI*i/Math.max(1,visible.length)-Math.PI/2;const r=visible.length<2?0:Math.min(185,65+visible.length*8);pos.set(m.id,[380+Math.cos(a)*r*1.55,230+Math.sin(a)*r])});
 for(const r of mem.relations){if(!pos.has(r.from)||!pos.has(r.to))continue;const a=pos.get(r.from),b=pos.get(r.to);graph.append(svg('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],class:r.status}));}
 visible.forEach((m,i)=>{const p=pos.get(m.id);const c=svg('circle',{cx:p[0],cy:p[1],r:visible.length>22?12:19,class:m.status,tabindex:0,role:'button','aria-label':m.statement});c.addEventListener('click',()=>inspectNode(m));c.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();inspectNode(m)}});const t=svg('text',{x:p[0],y:p[1]+4,'text-anchor':'middle'});t.textContent=String(i+1);graph.append(c,t);nodes.append(button((i+1)+'. '+m.statement.slice(0,42),()=>inspectNode(m)));if(m.id===selected)inspectNode(m);});
 const byId=new Map(mem.memories.map(m=>[m.id,m]));
 for(const r of mem.relations){if(!pos.has(r.from)||!pos.has(r.to))continue;const card=el('div',undefined,'memory-card');card.append(el('div',r.status+' · '+r.type+' · '+r.epistemic_status,'tag'),el('p',byId.get(r.from).statement+' ↔ '+byId.get(r.to).statement),el('p',r.rationale||'No recorded rationale.','muted'));if(r.status==='pending'){const row=el('div',undefined,'controls');for(const accept of [true,false])row.append(button(accept?'Accept relationship':'Dismiss relationship',()=>run(async()=>{await request('relation-review',{id:r.id,accept});await loadMemory()})));card.append(row)}rels.append(card);}
 for(const p of mem.proposals||[]){if(!byId.has(p.candidate_memory_id)||!byId.has(p.existing_memory_id))continue;const card=el('div',undefined,'memory-card');card.append(el('div',p.classification+' · pending','tag'),el('p',byId.get(p.candidate_memory_id).statement+' ↔ '+byId.get(p.existing_memory_id).statement),el('p',p.rationale,'muted'));const row=el('div',undefined,'controls');if(['RELATED','CONTRADICTION','EVOLUTION'].includes(p.classification))row.append(button('Accept connection',()=>{if(confirm('Accept this proposed relationship?'))run(async()=>{await request('proposal-review',{id:p.id,accept:true});await loadMemory()})}));else row.append(el('p','Use CLI for merge or refinement proposals.','muted'));row.append(button('Dismiss',()=>run(async()=>{await request('proposal-review',{id:p.id,accept:false});await loadMemory()})));card.append(row);$('proposals').append(card);}
 if(!$('proposals').children.length)$('proposals').append(el('p','No pending proposals. Select a memory and choose Suggest connections.','muted'));
 if(!rels.children.length)rels.append(el('p','No recorded relationships among these nodes. No links have been invented.','muted'));
}
async function loadSettings(){
 const d=await request('settings');const box=$('readiness');box.replaceChildren();
 for(const [k,v] of Object.entries(d)){if(k==='providers'||k==='provider_ready')continue;box.append(el('p',k.replaceAll('_',' ')+': '+String(v)))}
 for(const [k,v] of Object.entries(d.provider_ready||{}))box.append(el('p',k+' credentials: '+(v?'configured':'missing or unsupported'),'muted'));
 const select=$('provider-choice');select.replaceChildren();for(const p of new Set([d.provider,...(d.providers||[])]))select.append(new Option(p,p));select.value=d.provider;$('model-choice').value=d.model;
}
function renderVoice(v){
 voiceActive=v.active;voiceMode=v.mode||'conversation';if(voiceMode==='test'){voiceId=null;$('voice-live').replaceChildren()}else{voiceId=v.id||voiceId}$('orb').dataset.state=v.state;$('orb').style.setProperty('--pulse',String(1+Math.min(1,v.state==='speaking'?v.output:v.input)*.18));
 $('voice-state').textContent=({idle:'Ready',preparing:'Preparing local speech models',listening:'Listening',capturing:'Listening',transcribing:'Transcribing locally',thinking:'Thinking',speaking:'Speaking',interrupting:'Interrupting',finishing:'Finishing queued memory work',error:'Voice stopped'})[v.state]||v.state;
 $('voice-info').textContent=v.error||(v.active?(voiceMode==='test'?'Local test: speak a short fictional phrase. No provider or saved transcript. Auto-stops after 90 seconds of testing.':'Local audio only · text processing by configured provider'):'Microphone is off.');
 const checks=v.checks||{};$('voice-test-result').textContent=voiceMode==='test'?'Recognized turns: '+(checks.transcribed||0)+' · Playback starts: '+(checks.playback_started||0)+' · Completed: '+(checks.completed||0)+' · Interrupted: '+(checks.interrupted||0)+(v.active?'':' · Confirm you actually heard the output.'):'';controls();
}
function scheduleVoice(){clearTimeout(voiceTimer);if(!token||!voiceActive)return;voiceTimer=setTimeout(async()=>{try{const generation=epoch;const v=await request('voice-status');if(generation!==epoch)return;renderVoice(v);if(voiceMode!=='test'&&voiceId&&Date.now()-voiceRefresh>2000){voiceRefresh=Date.now();try{const h=await request('history',{id:voiceId});transcript('voice-live',h.messages)}catch(e){}}scheduleVoice()}catch(e){if(!token)return;voiceActive=false;error('Voice status unavailable. The local lease will stop capture.');controls()}},300)}
function lock(){
 if(token&&voiceActive)fetch('/api/voice-stop',{method:'POST',headers:{'Content-Type':'application/json','X-Psyche-Token':token},body:'{}',keepalive:true,credentials:'omit'}).catch(()=>{});
 epoch++;clearTimeout(taskTimer);taskId=null;taskContext=null;taskActive=false;graphPage=0;connectionOffset=0;voiceRefresh=0;$('task-banner').hidden=true;$('task-banner').textContent='';token='';sid=null;sessionStatus='';busy=false;voiceActive=false;voiceMode='conversation';voiceId=null;selected=null;mem={memories:[],relations:[],proposals:[]};sessions=[];clearTimeout(voiceTimer);clearInterval(refreshTimer);
 for(const id of ['token','message','essay-text','essay-file','memory-search','graph-search','history-search','model-choice'])$(id).value='';
 for(const id of ['consent','voice-consent','extract-consent','auto-extract','voice-extract','infer-after'])$(id).checked=false;
 for(const id of ['transcript','voice-live','history-transcript','sessions','memory-list','graph','graph-nodes','graph-detail','relations','proposals','readiness','document-select','document-content','extract-result','extraction-progress','pending','graph-count','provider-choice','probe-result','prepare-result','audio-input','audio-output','voice-test-result'])$(id).replaceChildren();
 $('audio-options').hidden=true;$('document-content').hidden=true;$('workspace').hidden=true;$('nav').hidden=true;$('unlock').hidden=false;$('status').textContent='Locked';renderVoice({active:false,state:'idle',input:0,output:0});error();controls();
}
$('connect').addEventListener('click',async()=>{if(busy)return;token=$('token').value.trim();$('token').value='';if(!token)return;await run(async()=>{try{await loadSessions();await loadMemory()}catch(e){token='';throw e}$('unlock').hidden=true;$('workspace').hidden=false;$('nav').hidden=false;$('status').textContent='Local connection';show('conversation');transcript('transcript',[]);const t=await request('task-status');if(t.state==='running'){taskId=t.id;taskContext={kind:t.kind};taskBanner(t);pollTask()}refreshTimer=setInterval(refreshLive,5000)})});
$('lock').addEventListener('click',lock);document.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>show(b.dataset.view)));
$('refresh').addEventListener('click',()=>run(loadSessions));$('history-search').addEventListener('input',renderSessions);
$('start').addEventListener('click',()=>run(async()=>{const d=await request('start',{method:$('method').value});sid=d.id;sessionStatus='active';transcript('transcript',[])}));
$('end').addEventListener('click',()=>run(async()=>{await request('end',{id:sid});sessionStatus='completed'}));
for(const id of ['consent','voice-consent','extract-consent','document-select','infer-after'])$(id).addEventListener('change',controls);
$('send').addEventListener('click',()=>run(async()=>{const message=$('message').value.trim();if(!message||!$('consent').checked)return;if(!sid){const d=await request('start',{method:$('method').value});sid=d.id;sessionStatus='active'}await beginTask('turn',{id:sid,message,consent:true,auto_extract:$('auto-extract').checked},{sid});$('message').value=''}));
$('message').addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)&&!$('send').disabled){e.preventDefault();$('send').click()}});
$('essay-file').addEventListener('change',async()=>{const f=$('essay-file').files[0],generation=epoch;if(!f)return;if(f.size>400000){error('Essay file too large.');return}try{const text=new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer());if(epoch!==generation)return;if(text.length>100000)throw Error('Essay exceeds 100,000 characters.');$('essay-text').value=text}catch(e){if(epoch===generation)error('Use a valid UTF-8 essay within the size limit.')}finally{$('essay-file').value=''}});
$('import').addEventListener('click',()=>run(async()=>{const d=await request('import',{essay:$('essay-text').value});$('essay-text').value='';await loadDocuments();$('document-select').value=d.id;connectionOffset=0;$('extract-result').textContent=d.added+' new verbatim candidates pending review.';await loadMemory()}));
$('document-select').addEventListener('change',()=>{$('document-content').replaceChildren();$('document-content').hidden=true;$('extract-consent').checked=false;connectionOffset=0;controls()});
$('document-view').addEventListener('click',()=>run(async()=>{const d=await request('document',{id:$('document-select').value});$('document-content').textContent=d.content;$('document-content').hidden=false}));
$('document-delete').addEventListener('click',()=>{if(confirm('Delete this source and invalidate dependent memories?'))run(async()=>{await request('delete-document',{id:$('document-select').value,confirm:true});$('document-content').replaceChildren();$('document-content').hidden=true;await loadDocuments();await loadMemory()})});
$('extract').addEventListener('click',()=>run(async()=>{const sourceId=$('document-select').value,infer=$('infer-after').checked,limit=Number($('connection-budget').value);await beginTask('extract',{id:sourceId,consent:$('extract-consent').checked},{document:sourceId,infer,limit});$('extract-consent').checked=false}));
$('document-connections').addEventListener('click',()=>run(async()=>{const sourceId=$('document-select').value;await beginTask('document-connections',{id:sourceId,consent:$('extract-consent').checked,offset:connectionOffset,limit:Number($('connection-budget').value)},{document:sourceId});$('extract-consent').checked=false}));
$('graph-prev').addEventListener('click',()=>{graphPage=Math.max(0,graphPage-1);renderGraph()});
$('graph-next').addEventListener('click',()=>{graphPage++;renderGraph()});
$('memory-search').addEventListener('input',renderMemory);$('memory-filter').addEventListener('change',renderMemory);$('graph-search').addEventListener('input',()=>{graphPage=0;renderGraph()});
for(const id of ['memory-refresh','graph-refresh'])$(id).addEventListener('click',()=>run(loadMemory));
async function loadDevices(){
 const d=await request('audio-devices');
 for(const [id,direction,capability] of [['audio-input','input','inputs'],['audio-output','output','outputs']]){
  const select=$(id);select.replaceChildren();select.append(new Option('Keep current configuration','keep'),new Option('System default','default'));
  for(const item of d.devices.filter(x=>x[capability]>0))select.append(new Option(item.id+' · '+item.name+(item['default_'+direction]?' (system default)':''),String(item.id)));
  const current=d[direction];if(current===null||current===undefined)select.value='default';else if(Number.isInteger(current)&&d.devices.some(x=>x.id===current&&x[capability]>0))select.value=String(current);else select.value='keep';
 }
 $('audio-options').hidden=false;
}
$('audio-list').addEventListener('click',()=>run(loadDevices));
$('audio-save').addEventListener('click',()=>{if(!confirm('Save the selected local audio devices?'))return;run(async()=>{const body={confirm:true};for(const [id,key] of [['audio-input','input'],['audio-output','output']]){const value=$(id).value;if(value!=='keep')body[key]=value==='default'?null:Number(value)}await request('audio-devices-save',body);await loadDevices()})});
$('settings-refresh').addEventListener('click',()=>run(loadSettings));
$('settings-save').addEventListener('click',()=>{if(confirm('Change the local configured provider and model? Existing credentials and operation overrides will be preserved.'))run(async()=>{await request('settings-save',{provider:$('provider-choice').value,model:$('model-choice').value,confirm:true});$('probe-result').textContent='Provider changed; test again.';await loadSettings()})});
$('provider-probe').addEventListener('click',()=>{if(confirm('Send four small synthetic connectivity and capability probes to the configured provider? No memories, essays or transcripts are sent. Provider charges may apply.'))run(()=>beginTask('provider-probe',{consent:true}))});
$('prepare-voice').addEventListener('click',()=>{if(confirm('Download configured local speech model weights? No microphone capture or personal content is involved.'))run(()=>beginTask('prepare-voice',{confirm:true}))});
$('voice-test').addEventListener('click',()=>{if(confirm('Activate the local microphone and speakers for a voice test? Speak only a short fictional phrase. No provider requests, transcript storage or saved conversation. The test stops after 90 seconds of testing or on disconnect.'))run(async()=>{voiceId=null;renderVoice(await request('voice-test-start',{confirm:true}));scheduleVoice()})});
$('voice-start').addEventListener('click',()=>run(async()=>{const v=await request('voice-start',{method:$('voice-method').value,consent:$('voice-consent').checked,auto_extract:$('voice-extract').checked});renderVoice(v);scheduleVoice()}));
$('voice-stop').addEventListener('click',async()=>{try{renderVoice(await request('voice-stop'));scheduleVoice()}catch(e){error(e.message)}});
$('voice-history').addEventListener('click',()=>run(async()=>{if(!voiceId){error('No voice session yet.');return}const h=await request('history',{id:voiceId});show('history');await loadSessions();transcript('history-transcript',h.messages)}));
window.addEventListener('pagehide',lock);
lock();
"""

ASSETS = {
    "/": ("text/html; charset=utf-8", HTML),
    "/style.css": ("text/css; charset=utf-8", CSS),
    "/app.js": ("text/javascript; charset=utf-8", JS),
}
