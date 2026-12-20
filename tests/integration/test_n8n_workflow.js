/* Offline contract test. Simulates n8n Code node inputs and runs real Python fixture commands.
   Does not start n8n, use providers, read the user's database, or require Python dependencies. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'psyche n8n test-'));
const repo = path.resolve(__dirname, '../..');
const runner = path.join(root, 'integrations', 'n8n', 'connectors', 'provider_benchmark.py');
fs.mkdirSync(path.dirname(runner), {recursive:true});
fs.copyFileSync(path.join(repo,'integrations','n8n','connectors','provider_benchmark.py'),runner);
const workflow=JSON.parse(fs.readFileSync(path.join(repo,'integrations','n8n','workflows','provider_reliability.json'),'utf8'));
const python=process.env.PYTHON || (process.platform==='win32'?'python':'python3');
const code=name=>workflow.nodes.find(n=>n.name===name).parameters.jsCode;
const simulate=(name,input,outputs,id='test')=>{
 const getter = key=>({first:()=>outputs[key][0],all:()=>outputs[key]});
 return Function('$input','$','$execution',code(name))({first:()=>input[0],all:()=>input},getter,{id});
};
const prefixTail = '$env:PSYCHE_N8N_PYTHON $env:PSYCHE_N8N_CONNECTOR ';
const suffix = '; exit $LASTEXITCODE"';
const command=(cmd,withHost=true)=>{
 const start=cmd.lastIndexOf(prefixTail);
 assert(start>=0 && cmd.startsWith('powershell.exe -NoLogo -NoProfile -NonInteractive -Command "') && cmd.endsWith(suffix));
 const args=cmd.slice(start+prefixTail.length,-suffix.length).split(' ');
 assert(args.every(a=>/^[A-Za-z0-9_.=-]+$/.test(a)), 'unsafe shell argument');
 const env={...process.env,PSYCHE_N8N_LIVE:'0',PSYCHE_N8N_CI_FIXTURES:'1'};
 if(withHost) {
  env.PSYCHE_N8N_PYTHON=python;
  env.PSYCHE_N8N_CONNECTOR=runner;
 } else {
  delete env.PSYCHE_N8N_PYTHON;
  delete env.PSYCHE_N8N_CONNECTOR;
 }
 // On Windows exercise the actual exported command through the host shell.
 // Other platforms simulate transport only; never claim PowerShell acceptance there.
 // Keep the shell's working directory outside the temporary workspace so
 // Windows cannot retain its cwd handle after the transport returns.
 // Windows hosted runner cold PowerShell/Python startup can exceed 15s.
 // Keep actual shell coverage and a finite deadline; never retry the command.
 const timeout=process.platform==='win32'?60000:15000;
 const started=Date.now();
 const opts={cwd:repo,encoding:'utf8',env,timeout};
 const result=process.platform==='win32'
  ? spawnSync(cmd,{...opts,shell:true})
  : spawnSync(python,[runner,...args],opts);
 if(result.error)throw new Error(`Fixture transport ${args[0]} failed after ${Date.now()-started}ms (deadline ${timeout}ms, ${result.error.code||'unknown'}); no retry`,{cause:result.error});
 return {json:{stdout:result.stdout,stderr:result.stderr,exitCode:result.status}};
};
const raw=(args,env={})=>spawnSync(python,[runner,...args],{cwd:repo,encoding:'utf8',env:{...process.env,PSYCHE_N8N_LIVE:'0',PSYCHE_N8N_CI_FIXTURES:'1',...env},timeout:15000});
let tests=0;
try {
 const demo=simulate('Experiment Configuration',[],{})[0].json;
 assert.equal(demo.mode,'demo');
 const demoPlan=simulate('Validate Budget & Plan',[{json:demo}],{},'demo')[0].json;
 assert.equal(demoPlan.total,36);
 assert.throws(()=>simulate('Validate Budget & Plan',[{json:{...demo,max_logical_probes:1}}],{}));
 const config={...demo,mode:'fixture',profiles:[
  {id:'fixture-ok',provider:'fixture',model:'fixture-ok',thinking:false},
  {id:'fixture-mixed',provider:'fixture',model:'fixture-mixed',thinking:false}
 ]};
 delete config.suite;
 assert.equal(Object.hasOwn(config,'repo'),false);
 assert(!workflow.nodes.some(n=>n.parameters.jsCode?.includes('c.repo') || n.parameters.jsCode?.includes('const repo =')));
 if(process.argv.includes('--transport-smoke')) {
  const outputs={};
  outputs['Validate Budget & Plan']=simulate('Validate Budget & Plan',[{json:config}],{},'transport-smoke');
  const planned=outputs['Validate Budget & Plan'][0].json;
  assert.equal(planned.total,18);
  const started=Date.now();
  const prep=command(planned.command);
  assert.equal(prep.json.exitCode,0,'prepare shell exit code');
  assert.equal(JSON.parse(prep.json.stdout.trim()).status,'prepared');
  const matrix=simulate('Expand Probe Matrix',[prep],outputs);
  assert.equal(matrix.length,18);
  const probe=command(matrix[0].json.command);
  assert.equal(probe.json.exitCode,0,'probe shell exit code');
  const row=JSON.parse(probe.json.stdout.trim());
  assert.equal(row.status,'passed');
  assert.equal(row.logical_calls,0);
  if(process.platform==='win32'){
   const absent=command(planned.command,false);
   assert.notEqual(absent.json.exitCode,0);
   assert(absent.json.stderr.includes('Start n8n using integrations/n8n/start.ps1'));
  }
  console.log('Transport smoke passed: 18-probe plan, first synthetic probe, elapsed='+((Date.now()-started)/1000).toFixed(2)+'s');
 } else {
 config.repetitions=1; // keep the offline test fast; the imported workflow defaults to three
 for (const bad of [
  {...config,profiles:[{...config.profiles[0],id:'bad & whoami'}]},
  {...config,mode:'live',liveAuthorized:true,profiles:[{id:'bad',provider:'deepseek',model:'bad"; whoami',thinking:false}]},
  {...config,max_logical_probes:1}, {...config,mode:'live'} ]) {
  assert.throws(()=>simulate('Validate Budget & Plan',[{json:bad}],{}));tests++;
 }
 const run=(cfg,id,skipIndex=null)=>{
  const outputs={};
  outputs['Validate Budget & Plan']=simulate('Validate Budget & Plan',[{json:cfg}],{},id);
  const planned=outputs['Validate Budget & Plan'][0].json;
  const prep=command(planned.command);assert.equal(prep.json.exitCode,0,prep.json.stdout+' '+prep.json.stderr);
  outputs['Expand Probe Matrix']=simulate('Expand Probe Matrix',[prep],outputs,id);
  assert.equal(outputs['Expand Probe Matrix'].length,planned.total);
  const results=outputs['Expand Probe Matrix'].filter(j=>j.json.index!==skipIndex).map(j=>{const r=command(j.json.command);assert.equal(r.json.exitCode,0,r.json.stdout);return {json:JSON.parse(r.json.stdout.trim())};});
  outputs['Inspect Probe Outcomes']=simulate('Inspect Probe Outcomes',results,outputs,id);
  const report=command(outputs['Inspect Probe Outcomes'][0].json.command);
  assert.equal(report.json.exitCode,0,report.json.stdout);
  const final=simulate('Classify Benchmark',[report],outputs,id)[0].json;
  return {final,planned,outputs};
 };
 const {final,planned,outputs}=run(config,'first');
 assert.equal(final.planned_probes,6); assert.deepEqual(final.status_counts,{passed:4,unsupported:1,failed:1});
 assert.equal(final.logical_calls_observed,0); assert.equal(final.actual_cost_usd,null); assert.equal(final.fixture_only,true);
 assert.equal(final.execution_status,'completed'); assert.equal(final.decision,'regression'); assert.equal(final.attention_required,true);
 assert(final.groups.every(g=>g.latency_p95_ms===null&&g.input_tokens.reported_sum===null));tests++;
 if(process.platform==='win32') {
  const absent=command(planned.command,false);
  assert.notEqual(absent.json.exitCode,0);
  assert(absent.json.stderr.includes('Start n8n using integrations/n8n/start.ps1'),absent.json.stderr);
 }
 const duplicate=command(outputs['Expand Probe Matrix'][0].json.command);
 assert.equal(JSON.parse(duplicate.json.stdout).failure_class,'probe_already_claimed');tests++;
 const blocked=raw(['probe','--run-id='+planned.plan.run_id,'--index=999']);assert.equal(blocked.status,2);tests++;
 const compared=run({...config,baseline_run_id:final.run_id},'comparison').final;
 assert.equal(compared.comparison.baseline_run_id,final.run_id);assert.equal(compared.execution_status,'completed');tests++;
 const mismatched=simulate('Validate Budget & Plan',[{json:{...config,repetitions:2,baseline_run_id:final.run_id}}],{},'mismatch')[0].json;
 const mismatch=command(mismatched.command);assert.equal(mismatch.json.exitCode,2);assert.equal(JSON.parse(mismatch.json.stdout).failure_class,'baseline_contract_mismatch');tests++;
 const missing=run({...config,profiles:[config.profiles[0]],probes:['generation']},'missing',0).final;
 assert.equal(missing.execution_status,'incomplete');assert.equal(missing.status_counts.missing,1);assert.equal(missing.attention_required,true);tests++;
 const livePlan=simulate('Validate Budget & Plan',[{json:{...config,mode:'live',liveAuthorized:true,profiles:[{id:'deepseek',provider:'deepseek',model:'deepseek-flash',thinking:false}]}}],{},'live-block')[0].json;
 const liveBlocked=command(livePlan.command);assert.equal(liveBlocked.json.exitCode,2);assert.equal(JSON.parse(liveBlocked.json.stdout).failure_class,'live_environment_not_authorized');tests++;
 const simple=run({...config,profiles:[config.profiles[0]],probes:['generation'],repetitions:1},'pass').final;
 assert.equal(simple.decision,'pass');assert.equal(simple.attention_required,true);assert.equal(simple.fixture_only,true);tests++;
 // Check all connections point to defined nodes.
 const names=new Set(workflow.nodes.map(n=>n.name));
 for(const [from,conn] of Object.entries(workflow.connections)) {assert(names.has(from)); for(const output of conn.main)for(const edge of output)assert(names.has(edge.node));}
 assert.equal(workflow.active,false);tests++;
 console.log(`${tests} offline checks passed; 6-probe fixture matrix verified (4 passed, 1 failed, 1 unsupported). No network calls.`);
 }
}finally{
 // Windows may briefly retain a directory handle after the shell child exits.
 // Retry only transient recursive-removal errors; persistent cleanup failures still fail CI.
 fs.rmSync(root,{recursive:true,force:true,maxRetries:10,retryDelay:100});
}
