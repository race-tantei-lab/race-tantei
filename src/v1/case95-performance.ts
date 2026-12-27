import type {Env} from "./types.js";
import {readCase95SettledDays} from "./case95-live-settlement.js";
export const MODEL="RT-20261208-CASE95-W12";
const VENUES:Record<string,string>={sapporo:"札幌",hakodate:"函館",fukushima:"福島",niigata:"新潟",tokyo:"東京",nakayama:"中山",chukyo:"中京",kyoto:"京都",hanshin:"阪神",kokura:"小倉"};
export type Day=[string,string,number,number,number,number]; // date, venue, races, stake, payout, races with any return
export type Summary={modelId:string;n:number;stake:number;payout:number;asOf?:string;version?:number;days?:Day[]};
export type Selection={date:string;available:boolean;raceIds:string[];returns?:Record<string,number>;hits?:Record<string,boolean>};
export type Metric={races:number;stakeYen:number;returnYen:number;profitYen:number;roiPct:number|null;hitRaces:number};
const metric=(races:number,stakeYen:number,returnYen:number,hitRaces=0):Metric=>({races,stakeYen,returnYen,profitYen:returnYen-stakeYen,roiPct:stakeYen?returnYen/stakeYen*100:null,hitRaces});
const sumDays=(days:Day[])=>{const a=days.reduce<[number,number,number,number]>((a,r)=>[a[0]+r[2],a[1]+r[3],a[2]+r[4],a[3]+r[5]],[0,0,0,0]);return metric(a[0],a[1],a[2],a[3]);};
let cache:{until:number;db:D1Database;value:Summary|null}|null=null;
export async function readCase95Summary(env:Env):Promise<Summary|null>{
 if(!env.DB)return null;
 if(cache&&cache.db===env.DB&&cache.until>Date.now())return cache.value;
 let value:Summary|null=null;
 try{
  const row=await env.DB.prepare("SELECT state_value AS value FROM rt_system_state WHERE state_key=?").bind("case95:summary").first<{value:string}>();
  let s=row?JSON.parse(row.value):null;
  // Legacy or missing aggregate must never suppress actual past settlements.
  // A successful scheduled migration will persist v2, avoiding full reads.
  if(!s||s.version!==2){
   const now=new Date(),today=new Date(now.getTime()+9*3600000).toISOString().slice(0,10);
   const days=await readCase95SettledDays(env.DB,"2026-12-12",today);
   const total=sumDays(days);
   s={modelId:MODEL,n:total.races,stake:total.stakeYen,payout:total.returnYen,version:2,days,asOf:now.toISOString()};
  }
  if(s.modelId!==MODEL||!Number.isSafeInteger(s.n)||s.n<0||s.stake!==2000*s.n||!Number.isSafeInteger(s.payout)||s.payout<0)throw Error("CASE95_BAD_SUMMARY");
  if(s.version===2){
   if(!Array.isArray(s.days)||s.days.length>12000||s.days.some((r:Day)=>!Array.isArray(r)||r.length!==6||!/^20\d{2}-\d{2}-\d{2}$/.test(r[0])||!VENUES[r[1]]||r.slice(2).some(n=>!Number.isSafeInteger(n)||Number(n)<0)||r[3]!==2000*r[2]||r[5]>r[2]))throw Error("CASE95_BAD_DAYS");
   const total=sumDays(s.days);if(total.races!==s.n||total.stakeYen!==s.stake||total.returnYen!==s.payout)throw Error("CASE95_BAD_TOTAL");
  }
  value=s;
 }catch{value=null;}
 cache={until:Date.now()+(value?60000:120000),db:env.DB,value};return value;
}
export function dailyCase95(selection:Selection,saved:Summary|null){
 const today=selection.date;
 const values=Object.entries(selection.returns??{}).filter(([id,n])=>selection.raceIds.includes(id)&&Number.isSafeInteger(n)&&n>=0);
 const total=metric(values.length,values.length*2000,values.reduce((s,[,n])=>s+n,0),values.filter(([id])=>selection.hits?.[id]===true).length);
 const venues=Object.keys(VENUES).map(v=>{
  const selected=selection.raceIds.filter(id=>id.slice(11,-3)===v);
  const returns=values.filter(([id])=>id.slice(11,-3)===v);
  return {...metric(returns.length,returns.length*2000,returns.reduce((s,[,n])=>s+n,0),returns.filter(([id])=>selection.hits?.[id]===true).length),venue:VENUES[v],targetRaces:selected.length};
 }).filter(x=>x.targetRaces>0);
 const grouped=new Map<string,Day[]>();
 for(const r of saved?.days??[]){if(r[0]===today&&selection.available)continue;const list=grouped.get(r[0])??[];list.push(r);grouped.set(r[0],list);}
 const history=[...grouped].sort((a,b)=>b[0].localeCompare(a[0])).slice(0,30).map(([date,rows])=>({date,...sumDays(rows)}));
 if(selection.available&&selection.raceIds.length)history.unshift({date:today,...total});
 return {ok:selection.available,today,summary:{...total,targetRaces:selection.raceIds.length,pendingStakeYen:(selection.raceIds.length-total.races)*2000,hitCountAvailable:values.every(([id])=>typeof selection.hits?.[id]==="boolean"),venues},history:history.slice(0,30),historyAvailable:saved?.version===2};
}
type Compact=[string,string,number,number,number];
export function case95Periods(historical:Compact[],live:Day[],basis:"live"|"retrospective"){
 const grouped=new Map<string,{venue:string;period:string;races:number;stakeYen:number;returnYen:number}>();
 const source:Compact[]=basis==="live"?live.map(r=>[r[1],r[0].slice(0,7),r[2],r[3],r[4]]):historical;
 for(const [venue,month,n,stake,paid] of source){
  if(!VENUES[venue]||!/^20\d{2}-\d{2}$/.test(month)||![n,stake,paid].every(x=>Number.isSafeInteger(x)&&x>=0)||stake!==2000*n)throw Error("CASE95_INVALID_PERIOD");
  for(const period of [month,month.slice(0,4)])for(const name of ["全会場",VENUES[venue]]){
   const key=name+":"+period;const x=grouped.get(key)??{venue:name,period,races:0,stakeYen:0,returnYen:0};
   x.races+=n;x.stakeYen+=stake;x.returnYen+=paid;grouped.set(key,x);
  }
 }
 const all=[...grouped.values()].sort((a,b)=>b.period.localeCompare(a.period)).map(x=>({...x,roiPct:x.stakeYen?100*x.returnYen/x.stakeYen:null}));
 return {ok:true,basis,venues:["全会場",...Object.values(VENUES)],months:all.filter(x=>x.period.length===7),years:all.filter(x=>x.period.length===4)};
}
export const CASE95_DAILY_HTML='<h3 class="case95-model-title">新モデル</h3><div id="case95-daily-current" class="daily-summary"><div class="daily-summary-loading">本日の成績を取得中…</div></div><details class="daily-history" id="case95-daily-history"><summary><b>日別回収率（新モデル）</b><span>直近30開催日・本番</span></summary><div id="case95-daily-history-rows" class="daily-history-list"></div></details>';
export const CASE95_PERIOD_HTML='<section class="venue-period-card" id="case95-venue-period-roi" aria-label="新モデルの月別回収率・新モデルの年別回収率"><h2>新モデルの会場別・年別／月別回収率</h2><p class="venue-period-sub">発走前に公開された確定買い目の精算済み成績のみです。</p><div class="venue-period-venue-rail" id="case95-period-venues"></div><div class="venue-period-tabs" id="case95-period-modes"><button type="button" data-mode="month" aria-pressed="true">月別</button><button type="button" data-mode="year" aria-pressed="false">年別</button></div><div class="venue-period-status" id="case95-period-status">成績を取得中…</div><div class="venue-period-table-wrap"><table class="venue-period-table"><thead><tr><th>期間</th><th>レース数</th><th>購入</th><th>払戻</th><th>回収率</th></tr></thead><tbody id="case95-period-rows"></tbody></table></div><button type="button" class="venue-period-more" id="case95-period-more" hidden>さらに表示</button><p class="venue-period-footnote">未精算レースは回収率に含めません。</p></section>';

export const CASE95_PERFORMANCE_SCRIPT="<script>(function(){\n const $=id=>document.getElementById(id);\n const current=$(\"case95-daily-current\"),history=$(\"case95-daily-history-rows\"),root=$(\"case95-venue-period-roi\");\n const fmt=n=>Number(n).toLocaleString(\"ja-JP\"),yen=n=>fmt(n)+\"円\",pct=n=>n==null?\"—\":Number(n).toFixed(1)+\"%\";\n const signed=n=>(n>0?\"+\":\"\")+yen(n),tone=n=>n>0?\"plus\":n<0?\"minus\":\"\";\n const el=(tag,txt,cls)=>{const a=document.createElement(tag);if(txt!=null)a.textContent=txt;if(cls)a.className=cls;return a;};\n function metrics(x){const panel=el(\"div\",null,\"daily-summary-top\");[\n [\"精算済購入\",yen(x.stakeYen)],[\"払戻\",yen(x.returnYen)],[\"収支\",x.races?signed(x.profitYen):\"—\",tone(x.profitYen)],[\"回収率\",pct(x.roiPct)],[\"的中レース数\",x.hitCountAvailable?fmt(x.hitRaces)+\"R\":\"—\"],[\"対象レース数\",fmt(x.targetRaces)+\"R\"]\n ].forEach(([name,value,cls])=>{const box=el(\"div\",null,\"daily-summary-metric\");box.append(el(\"span\",name),el(\"b\",value,cls));panel.append(box);});return panel;}\n function dailyRow(x,label){const row=el(\"div\",null,\"daily-course-row\");row.append(el(\"b\",label),el(\"span\",\"購入 \"+yen(x.stakeYen)),el(\"span\",\"払戻 \"+yen(x.returnYen)),el(\"strong\",x.races?signed(x.profitYen):\"—\",tone(x.profitYen)),el(\"em\",pct(x.roiPct)));return row;}\n let dailyLoading=false;\n async function daily(){if(!current||document.hidden||dailyLoading)return;dailyLoading=true;\n try{const res=await fetch(\"/api/public/case95-daily-performance\",{cache:\"no-store\"});if(!res.ok)throw Error(\"HTTP\");const d=await res.json();if(!d.ok&&!d.historyAvailable)throw Error(\"DATA\");const x=d.summary;const total=d.cumulative,roi=$(\"case95-cumulative-roi\"),count=$(\"case95-cumulative-count\");if(total&&roi&&count){roi.textContent=total.roiPct==null?\"未集計\":Number(total.roiPct).toFixed(2)+\"%\";count.textContent=\"精算済み \"+fmt(total.races)+\"R\";}\n if(d.ok)current.replaceChildren(metrics(x),el(\"div\",x.races+\"R精算 / \"+x.targetRaces+\"R確定　確定済み総購入 \"+yen(x.targetRaces*2000)+\"　\"+(x.pendingStakeYen?\"未精算 \"+yen(x.pendingStakeYen)+\"（回収率には含めません）\":\"全て精算済み\"),\"daily-summary-note\"));\n if(d.ok&&x.venues.length){const v=el(\"div\",null,\"daily-course-list\");x.venues.forEach(r=>v.append(dailyRow(r,r.venue)));current.append(v);}\n if(!d.ok)current.replaceChildren(el(\"div\",\"本日の集計を取得できません。過去の精算済み履歴を表示します。\",\"daily-summary-empty\"));\n if(history){history.replaceChildren();if(!d.historyAvailable)history.append(el(\"div\",\"過去の精算記録を取得できません。\",\"daily-summary-empty\"));else if(!d.history.length)history.append(el(\"div\",\"本番の日別成績はまだありません。\",\"daily-summary-empty\"));d.history.forEach(r=>{const item=el(\"details\",null,\"daily-history-day\"),summary=el(\"summary\"),box=el(\"div\",null,\"daily-history-courses\");summary.append(el(\"b\",r.date.replaceAll(\"-\",\"/\")),el(\"span\",\"回収率 \"+pct(r.roiPct)));box.append(dailyRow(r,\"新モデル\"));item.append(summary,box);history.append(item);});}\n }catch{if(!current.querySelector(\".daily-summary-top\"))current.replaceChildren(el(\"div\",\"新モデルの本日成績を取得できませんでした。\",\"daily-summary-empty\"));}\n finally{dailyLoading=false;}}\n let venue=\"全会場\",mode=\"month\",limit=12,seq=0,periodData=null;\n function render(){if(!root||!periodData)return;const rail=$(\"case95-period-venues\"),body=$(\"case95-period-rows\"),more=$(\"case95-period-more\");\n rail.replaceChildren();periodData.venues.forEach(v=>{const b=el(\"button\",v);b.type=\"button\";b.setAttribute(\"aria-pressed\",String(v===venue));b.onclick=()=>{venue=v;limit=12;render();};rail.append(b);});\n root.querySelectorAll(\"[data-mode]\").forEach(b=>b.setAttribute(\"aria-pressed\",String(b.dataset.mode===mode)));\n const rows=(mode===\"month\"?periodData.months:periodData.years).filter(x=>x.venue===venue);body.replaceChildren();\n if(!rows.length){const tr=el(\"tr\"),td=el(\"td\",\"該当する精算済みレースはありません\");td.colSpan=5;tr.append(td);body.append(tr);}\n rows.slice(0,limit).forEach(x=>{const tr=el(\"tr\");[x.period,fmt(x.races)+\"R\",yen(x.stakeYen),yen(x.returnYen),pct(x.roiPct)].forEach((v,i)=>tr.append(el(\"td\",v,i===4?\"roi\":\"\")));body.append(tr);});more.hidden=rows.length<=limit;more.onclick=()=>{limit+=12;render();};\n $(\"case95-period-status\").textContent=periodData.currentAvailable===false?\"保存済みの精算成績（本日の取得不可）\":\"本番の精算済み成績\";\n }\n let lastFetch=0,loading=false;\n async function periods(force=false){if(!root||document.hidden||!($(\"roi-fold\")||{open:true}).open||(!force&&(loading||Date.now()-lastFetch<60000)))return;const mine=++seq;loading=true;\n try{const res=await fetch(\"/api/public/case95-venue-period-performance?basis=live\",{cache:\"no-store\"});if(!res.ok)throw Error(\"HTTP\");const d=await res.json();if(mine!==seq)return;if(!d.ok||d.basis!==\"live\")throw Error(\"DATA\");periodData=d;lastFetch=Date.now();render();}\n catch{if(mine===seq)$(\"case95-period-status\").textContent=\"集計を取得できません。再確認します。\";}finally{if(mine===seq)loading=false;}}\n if(root){root.querySelectorAll(\"[data-mode]\").forEach(b=>b.onclick=()=>{mode=b.dataset.mode;limit=12;render();});$(\"roi-fold\")?.addEventListener(\"toggle\",()=>periods(true));periods();}\n daily();setInterval(()=>{daily();periods();},60000);document.addEventListener(\"visibilitychange\",()=>{if(!document.hidden){daily();periods();}});\n})();</script>";

export const CASE95_PERFORMANCE_CSS='<style>.case95-model-title{font-size:13px;margin:12px 0 6px;color:var(--text,#f2f5f8)}#case95-venue-period-roi{border-top:1px solid var(--line,#2b3d52);padding-top:12px;margin-top:12px}#case95-daily-current .daily-summary-top{grid-template-columns:repeat(3,minmax(0,1fr))}#case95-daily-current .daily-summary-metric b{font-size:14px;white-space:normal}</style>';
