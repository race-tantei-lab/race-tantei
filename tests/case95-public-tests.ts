import {case95Route,addCase95Comparison,CASE95_ID} from "../src/v1/frozen-case95-public.js";
import type {Env} from "../src/v1/types.js";
const check=(x:unknown,m:string)=>{if(!x)throw new Error(m);};
async function run(){
 const raceId="2026-12-06-tokyo-01";
 const summary={modelId:CASE95_ID,roiPct:1450.42,exMaxRoiPct:1301.7,start:"2016-08-13",end:"2026-12-06",raceCount:35603,stakeYen:71206000,returnYen:1032786280,annual:{"2026":{roi_pct:1199.24}},monthly:{"2026-12":{roi_pct:979.44}}};
 const month={modelId:CASE95_ID,races:[{raceId,rankModel:"ability_prior",ticketRule:"単勝1",tickets:[{betType:"単勝",combination:"7",stakeYen:2000}],stakeYen:2000,returnYen:4000,basis:"retrospective"}]};
 const env={ASSETS:{async fetch(req:Request){return Response.json(req.url.endsWith("summary.json")?summary:month);}}} as unknown as Env;
 const base=()=>new Response('<html><head></head><body><main><nav class="race-detail-tabs" data-race-tabs>original tabs</nav><details class="roi-collapse" id="roi-fold">existing ROI</details><section class="original-bets" data-race-panel="bets"><section>existing tickets</section></section><section data-race-panel="reason" hidden>original reasons</section><section data-race-panel="horses" hidden>original runners</section></main></body></html>',{headers:{"content-type":"text/html","x-race-ui-version":"old"}});
 const home=await addCase95Comparison(base(),new Request("https://x/"),env,true);
 const h=await home.text();check(h.includes("existing ROI")&&h.includes("existing tickets")&&h.includes("1,450.42%")&&h.includes("運用開始後の回収率：未集計")&&h.includes("新モデルの月別回収率"),"home separation");check(home.headers.get("x-race-ui-version")==="old","preserve header");check(!h.includes('href="/case95'),"no standalone navigation");
 const detail=await addCase95Comparison(base(),new Request("https://x/races/"+raceId),env,false);
 const d=await detail.text();const start=d.indexOf('data-race-panel="bets"'),end=d.indexOf('data-race-panel="reason"');
 check(start>=0&&start<d.indexOf('id="current-model-bets"')&&d.indexOf('existing tickets')<d.indexOf('id="case95-bets"')&&d.indexOf('id="case95-bets"')<end,"both inside original tab");
 check(d.slice(start,end).includes("<td>単勝</td><td>7</td>")&&d.includes("過去検証の買い目")&&d.includes("original reasons")&&d.includes("original runners"),"historical bet and existing UI preserved");
 check(!d.includes('href="/case95')&&d.includes("original tabs"),"no standalone navigation");
 const redirect=await case95Route(new Request("https://x/case95/races/2026-12-13-hanshin-01"),env);
 check(redirect?.status===302&&redirect.headers.get("location")==="/races/2026-12-13-hanshin-01#case95-bets","old detail redirects to normal detail");
 const legacy=await case95Route(new Request("https://x/case95?date=2026-12-06"),env);
 check(legacy?.status===302&&legacy.headers.get("location")==="/races/?date=2026-12-06#dual-model-roi","old list redirects");
 const future=await addCase95Comparison(base(),new Request("https://x/races/2026-12-13-hanshin-01"),env,false);
 const f=await future.text();check(f.includes("existing tickets")&&f.includes("新モデルの買い目は未確定です")&&!f.includes("<td>単勝</td><td>7</td>"),"future fail closed");
 const plain=await addCase95Comparison(new Response('<html><head></head><body><main>legacy tickets</main></body></html>',{headers:{"content-type":"text/html"}}),new Request("https://x/races/"+raceId),env,false);
 check((await plain.text()).includes('legacy tickets<section class="model95-box" id="case95-bets"'),"older page fallback");
 const untouched=await case95Route(new Request("https://x/api/public/day"),env);check(untouched===null,"old API unchanged");
 console.log("CASE95_INLINE_PUBLIC_UI_TESTS_OK");
}
void run().catch(e=>{console.error(e);throw e;});
