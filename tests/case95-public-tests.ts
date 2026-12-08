import {case95Route,addCase95Comparison,CASE95_ID} from "../src/v1/frozen-case95-public.js";
import type {Env} from "../src/v1/types.js";
const check=(x:unknown,m:string)=>{if(!x)throw new Error(m);};
async function run(){
 const raceId="2026-12-06-tokyo-01";
 const summary={modelId:CASE95_ID,roiPct:1450.42,exMaxRoiPct:1301.7,start:"2016-08-13",end:"2026-12-06",raceCount:35603,stakeYen:71206000,returnYen:1032786280,annual:{},monthly:{}};
 const month={modelId:CASE95_ID,races:[{raceId,rankModel:"ability_prior",ticketRule:"単勝1",tickets:[{betType:"単勝",combination:"7",stakeYen:2000}],stakeYen:2000,returnYen:4000,basis:"retrospective"}]};
 const env={ASSETS:{async fetch(req:Request){return Response.json(req.url.endsWith("summary.json")?summary:month);}}} as unknown as Env;
 const base=()=>new Response('<html><head></head><body><main><details class="roi-collapse" id="roi-fold">existing ROI</details><section data-race-panel="bets">existing tickets</section></main></body></html>',{headers:{"content-type":"text/html","x-race-ui-version":"old"}});
 const home=await addCase95Comparison(base(),new Request("https://x/"),env,true);
 const h=await home.text();check(h.includes("existing ROI")&&h.includes("existing tickets")&&h.includes("1,450.42%")&&h.includes("運用開始後の回収率：未集計"),"home separation");check(home.headers.get("x-race-ui-version")==="old","preserve header");
 const detail=await addCase95Comparison(base(),new Request("https://x/races/"+raceId),env,false);
 const d=await detail.text();check(d.includes("existing tickets")&&d.includes("単勝 7")&&d.includes("過去検証の買い目"),"historical bet separation");
 const future=await case95Route(new Request("https://x/case95/races/2026-12-12-tokyo-01"),env);
 check(future&& (await future.text()).includes("発走前確定買い目はまだありません"),"fail closed");
 const untouched=await case95Route(new Request("https://x/api/public/day"),env);check(untouched===null,"old API unchanged");
 console.log("CASE95_PUBLIC_UI_TESTS_OK");
}
void run().catch(e=>{console.error(e);throw e;});
