// Copied into an ephemeral exact frontend checkout by backend CI.
// All API responses are synthetic presentation fixtures, never operational evidence.
import {test, expect} from "@playwright/test";
import {readFileSync} from "node:fs";
const fixtures=JSON.parse(readFileSync(process.env.P1_DASHBOARD_FIXTURES!,"utf8"));
for(const suite of Object.keys(fixtures)){
 for(const viewport of [{width:1440,height:1000},{width:390,height:844}]){
  test(suite+" complete, incomplete, checkpoint and missing @ "+viewport.width,async({page},info)=>{
   test.setTimeout(90000);
   await page.setViewportSize(viewport);
   const report=fixtures[suite],start=Date.now()-10000,wid="synthetic-"+suite;
   const id=(r:any)=>r.run_id.split("-").at(-2);
   const rows=["completed","incomplete","running"].map(s=>({id:id(report[s]),workflow_id:wid,
      status:s==="running"?"running":"success",trigger:"manual",started_ms:start,
      stopped_ms:s==="running"?null:start+1000,data_kind:s==="running"?null:"live",
      decision:s==="running"?null:report[s].decision,output_available:s!=="running"}));
   rows.push({...rows[0],id:String(Number(rows[0].id)+3),data_kind:null,decision:null,output_available:false});
   let connected=false,unexpectedPosts=0;
   const snapshot=()=>({connected,endpoint:"http://127.0.0.1:5678",last_sync_ms:Date.now(),error:connected?null:"Connect using an n8n API key",
     limited:false,live_enabled:false,workflows:connected?[{id:wid,name:"Synthetic "+suite,kind:"eval-"+suite,active:true,managed:true,schedule:true,latest:rows[0]}]:[],
     launches:[],alerts:[]});
   await page.route("**/*",async route=>{
     const req=route.request(),url=new URL(req.url());
     if(url.origin!=="http://127.0.0.1:8765"){await route.abort();return}
     if(!url.pathname.startsWith("/api/")){
       await route.fulfill({response:await route.fetch({url:"http://127.0.0.1:4173"+url.pathname})});return;
     }
     if(url.pathname==="/api/session"){await route.fulfill({json:{token:"synthetic-session-token-12345678901234567890"}});return}
     expect(req.headers().authorization).toBe("Bearer synthetic-session-token-12345678901234567890");
     const path=url.pathname.replace("/api/direct/","");
     if(path==="connect"){connected=true;await route.fulfill({json:snapshot()});return}
     if(req.method()!=="GET"){unexpectedPosts++;await route.fulfill({status:403});return}
     if(path==="state"){await route.fulfill({json:snapshot()});return}
     if(path==="operations"){await route.fulfill({json:{schema_version:1,connected,last_sync_ms:Date.now(),discovery_limited:false,history_limit:1000,history_at_capacity:false,executions:rows}});return}
     if(path==="history/"+wid){await route.fulfill({json:rows});return}
     if(path.startsWith("execution/")){
       const row=rows.find(r=>r.id===path.split("/")[1]);if(!row){await route.fulfill({status:404});return}
       const matched=Object.values(report).find((r:any)=>id(r)===row.id) as any;
       const checkpoint=matched?.execution_status==="running";
       await route.fulfill({json:{...row,alert:null,detail:{source:"n8n_saved_execution",observed_ms:Date.now(),
         output_state:matched&&!checkpoint?"validated":"not_available",nodes:[],edges:[],probes:[],
         output:matched&&!checkpoint?matched:null,model_evaluation_progress:checkpoint?matched:null}}});return;
     }
     await route.fulfill({status:404,json:{error:"synthetic endpoint unavailable"}});
   });
   await page.goto("http://127.0.0.1:8765/psyche-monitoring/");
   await page.getByLabel("n8n API key").fill("synthetic-test-api-key");
   await page.getByRole("button",{name:"Connect to n8n",exact:true}).click();
   await page.locator(".direct-workflow").filter({hasText:"Synthetic "+suite}).click();
   for(const [index,state] of ["completed","incomplete","running","missing"].entries()){
     await page.getByRole("button",{name:"Inspect execution "+rows[index].id,exact:true}).click();
     if(state==="missing"){
       await expect(page.getByText("No validated output for this exact execution.")).toBeVisible();
       await expect(page.getByRole("heading",{name:"Validated model evaluation output"})).toHaveCount(0);
     }else{
       await expect(page.getByRole("heading",{name:state==="running"?"Observed model evaluation checkpoint":"Validated model evaluation output"})).toBeVisible();
       await expect(page.getByText(suite+" · actual TextGenHub browser responses · "+state,{exact:true})).toBeVisible();
       await expect(page.getByText("Actual billed USD",{exact:true})).toBeVisible();
       await expect(page.getByText("Unknown billing is not zero spend.",{exact:false})).toBeVisible();
       if(state==="incomplete")await expect(page.getByText("Failure: generation · timeout",{exact:true})).toBeVisible();
       if(state==="completed")await expect(page.getByRole("table",{name:"Model evaluation aggregate metrics"})).toBeVisible();
     }
     expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1)).toBeTruthy();
     if(state==="completed"||state==="missing")await page.screenshot({path:info.outputPath(state+".png"),fullPage:true});
   }
   expect(unexpectedPosts).toBe(0);
  });
 }
}
