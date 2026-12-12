import type {Env} from "./types.js";
export const MODEL="RT-20261208-CASE95-W12";
const VENUES:Record<string,string>={sapporo:"札幌",hakodate:"函館",fukushima:"福島",niigata:"新潟",tokyo:"東京",nakayama:"中山",chukyo:"中京",kyoto:"京都",hanshin:"阪神",kokura:"小倉"};
export type Day=[string,string,number,number,number,number]; // date, venue, races, stake, payout, hit races
export type Summary={modelId:string;n:number;stake:number;payout:number;asOf?:string;version?:number;days?:Day[]};
export type Selection={date:string;available:boolean;raceIds:string[];returns?:Record<string,number>};
export type Metric={races:number;stakeYen:number;returnYen:number;profitYen:number;roiPct:number|null;hitRaces:number};
const metric=(races:number,stakeYen:number,returnYen:number,hitRaces=0):Metric=>({races,stakeYen,returnYen,profitYen:returnYen-stakeYen,roiPct:stakeYen?returnYen/stakeYen*100:null,hitRaces});
const sumDays=(days:Day[])=>metric(...days.reduce((a,r)=>[a[0]+r[2],a[1]+r[3],a[2]+r[4],a[3]+r[5]],[0,0,0,0] as [number,number,number,number]));
let cache:{until:number;db:D1Database;value:Summary|null}|null=null;
export async function readCase95Summary(env:Env):Promise<Summary|null>{
 if(!env.DB)return null;
 if(cache&&cache.db===env.DB&&cache.until>Date.now())return cache.value;
 let value:Summary|null=null;
 try{
  const row=await env.DB.prepare("SELECT state_value AS value FROM rt_system_state WHERE state_key=?").bind("case95:summary").first<{value:string}>();
  const s=row?JSON.parse(row.value):{modelId:MODEL,n:0,stake:0,payout:0,version:2,days:[]};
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
 const total=metric(values.length,values.length*2000,values.reduce((s,[,n])=>s+n,0),values.filter(([,n])=>n>0).length);
 const venues=Object.keys(VENUES).map(v=>{
  const selected=selection.raceIds.filter(id=>id.slice(11,-3)===v);
  const returns=values.filter(([id])=>id.slice(11,-3)===v);
  return {...metric(returns.length,returns.length*2000,returns.reduce((s,[,n])=>s+n,0),returns.filter(([,n])=>n>0).length),venue:VENUES[v],targetRaces:selected.length};
 }).filter(x=>x.targetRaces>0);
 const grouped=new Map<string,Day[]>();
 for(const r of saved?.days??[]){if(r[0]===today)continue;const list=grouped.get(r[0])??[];list.push(r);grouped.set(r[0],list);}
 const history=[...grouped].sort((a,b)=>b[0].localeCompare(a[0])).slice(0,30).map(([date,rows])=>({date,...sumDays(rows)}));
 if(selection.available&&selection.raceIds.length)history.unshift({date:today,...total});
 return {ok:selection.available,today,summary:{...total,targetRaces:selection.raceIds.length,pendingStakeYen:(selection.raceIds.length-total.races)*2000,venues},history:history.slice(0,30),historyAvailable:saved?.version===2};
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
export const CASE95_PERIOD_HTML='<section class="venue-period-card" id="case95-venue-period-roi"><h2>新モデルの会場別・年別／月別回収率</h2><p class="venue-period-sub">本番と過去検証を分けて表示します。</p><div class="venue-period-tabs" id="case95-basis"><button type="button" data-basis="live" aria-pressed="true">本番</button><button type="button" data-basis="retrospective" aria-pressed="false">過去検証</button></div><div class="venue-period-venue-rail" id="case95-period-venues"></div><div class="venue-period-tabs" id="case95-period-modes"><button type="button" data-mode="month" aria-pressed="true">月別</button><button type="button" data-mode="year" aria-pressed="false">年別</button></div><div class="venue-period-status" id="case95-period-status">成績を取得中…</div><div class="venue-period-table-wrap"><table class="venue-period-table"><thead><tr><th>期間</th><th>レース数</th><th>購入</th><th>払戻</th><th>回収率</th></tr></thead><tbody id="case95-period-rows"></tbody></table></div><button type="button" class="venue-period-more" id="case95-period-more" hidden>さらに表示</button><p class="venue-period-footnote">精算済みのみ。本番と全期間適合の事後検証は合算しません。</p></section>';
