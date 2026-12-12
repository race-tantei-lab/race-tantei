import type { Env } from "./types.js";
import {case95Breakdown} from "./case95-live-settlement.js";
import {NEXT_RACE_HTML,NEXT_RACE_SCRIPT} from "./next-race-preview.js";
import {ROI_COLLAPSE_CSS,VENUE_PERIOD_UI_CSS} from "./venue-period-ui.js";
import {readCase95Summary,dailyCase95,case95Periods,CASE95_DAILY_HTML,CASE95_PERIOD_HTML,CASE95_PERFORMANCE_SCRIPT,CASE95_PERFORMANCE_CSS,type Day} from "./case95-performance.js";

export const CASE95_ID = "RT-20261208-CASE95-W12";
const LABEL = "新モデル";
const RANK_LABEL: Record<string,string> = {
  ability_prior:"基礎能力重視",distance_ability:"距離適性重視",early_capacity:"先行能力重視",
  late_capacity:"末脚・持久力重視",learned_ability:"AI能力評価",direct_cash20:"過去の収支重視A",
  direct_cash100:"過去の収支重視B",ability_cash20:"能力と収支の複合評価A",ability_cash100:"能力と収支の複合評価B",
  slow_pace:"スロー展開想定",fast_pace:"ハイペース想定",class_ability_cash:"相手関係・能力・収支重視"
};
type Ticket = {betType:string;combination:string;stakeYen:number};
type Race = {raceId:string;rankModel:string;ticketRule:string;tickets:Ticket[];stakeYen:number;returnYen:number|null;basis:string;lockedAt?:string;startAt?:string;ticketReturns?:number[]};
type Month = {modelId:string;month:string;races:Race[]};
type Summary = {modelId:string;basis:string;start:string;end:string;raceCount:number;roiPct:number;exMaxRoiPct:number;stakeYen:number;returnYen:number;annual:Record<string,{roi_pct:number;stake_yen:number;payout_yen:number}>;monthly:Record<string,{roi_pct:number;stake_yen:number;payout_yen:number}>;liveStatus:string};
type AssetEnv = Env & {ASSETS?:{fetch(request:Request):Promise<Response>}};
const CSS = '<style>.model95-box{margin:14px 0;padding:0;line-height:1.55;min-width:0}#current-model-bets{margin-bottom:14px}#case95-bets{scroll-margin-top:12px;padding-top:12px;border-top:1px solid var(--line,#2b3d52)}.model95-note{font-size:11px;color:var(--muted,#9baec4);line-height:1.6;margin:6px 0}.model95-row{padding:4px 0}.model95-table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}.model95-table td,.model95-table th{text-align:right;padding:8px 4px;border-bottom:1px solid var(--line,#2b3d52)}.model95-table td:first-child,.model95-table th:first-child{text-align:left}.model95-box h2{margin:0 0 6px;font-size:16px}.model95-compact-row{display:flex;justify-content:space-between;align-items:baseline;gap:8px;padding:8px 0;border-bottom:1px solid var(--line,#2b3d52)}.model95-compact-row>span{min-width:0;font-size:13px}.model95-compact-row strong{font-size:17px;font-variant-numeric:tabular-nums;white-space:nowrap}.model95-compact-row small{display:block;color:var(--muted,#9baec4);font-size:11px}.model95-periods{margin:10px 0 14px}.model95-periods details{margin:8px 0}.model95-periods summary{cursor:pointer;font-size:13px;padding:5px 0}.model95-box .bet-table{max-width:100%;overflow-x:auto}.model95-box .bet-table table{min-width:0;width:100%}.model95-box .bet-table th,.model95-box .bet-table td{white-space:nowrap}.model95-box .section-title{margin:0 0 8px}</style>';
function esc(v:unknown){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]??c));}
const yen=(n:number)=>n.toLocaleString("ja-JP")+"円";
const pct=(n:number)=>n.toLocaleString("ja-JP",{minimumFractionDigits:2,maximumFractionDigits:2})+"%";
const raceRe=/^20\d{2}-\d{2}-\d{2}-[a-z0-9-]+-\d{2}$/i;
async function asset<T>(env:AssetEnv,request:Request,name:string):Promise<T|null>{
  if(!env.ASSETS)return null;
  try {
    const u=new URL("/_internal/case95/"+name,request.url);
    const res=await env.ASSETS.fetch(new Request(u));
    if(!res.ok)return null;
    const value=await res.json() as T & {modelId?:string};
    return value.modelId===CASE95_ID?value:null;
  }catch{return null;}
}
function caveat(){return '<p class="model95-note">過去検証の買い目・回収率は全期間の結果を用いて選んだ固定ルールの事後検証です。発走前に公開した買い目や実際の購入実績ではありません。払戻金額の全件独立照合は未完了であり、将来の収益性は保証されません。</p>';}
function pending(){return '<p class="model95-note">新モデルの発走前確定買い目はまだありません。</p>';}
async function liveRace(env:Env,id:string):Promise<Race|null>{
  if(id.slice(0,10)<="2026-12-06"||!env.DB)return null;
  try{
    const row=await env.DB.prepare("SELECT l.state_value AS value,s.state_value AS settlement FROM rt_system_state l LEFT JOIN rt_system_state s ON s.state_key=\'case95:settled:\'||substr(l.state_key,15) WHERE l.state_key=?").bind("case95:locked:"+id).first<{value:string;settlement?:string|null}>();
    if(!row)return null;
    const r=JSON.parse(row.value) as Race & {modelId:string};
    if(r.modelId!==CASE95_ID||r.raceId!==id||r.basis!=="live_locked"||r.stakeYen!==2000||
       !r.lockedAt||!r.startAt||!Number.isFinite(Date.parse(r.lockedAt))||
       !Number.isFinite(Date.parse(r.startAt))||Date.parse(r.lockedAt)>Date.parse(r.startAt)-900000||
       !Array.isArray(r.tickets)||!r.tickets.length||r.tickets.some(t=>!Number.isInteger(t.stakeYen)||t.stakeYen<100||t.stakeYen%100!==0)||
       r.tickets.reduce((s,t)=>s+t.stakeYen,0)!==2000)return null;
    r.returnYen=null;
    if(row.settlement){
      const s=JSON.parse(row.settlement);
      if(s.modelId===CASE95_ID&&s.raceId===id&&s.lockedAt===r.lockedAt&&s.stakeYen===2000&&
        Number.isSafeInteger(s.returnYen)&&s.returnYen>=0){
        r.returnYen=s.returnYen;
        if(Array.isArray(s.ticketReturns)&&s.ticketReturns.length===r.tickets.length&&s.ticketReturns.every((n:number)=>Number.isSafeInteger(n)&&n>=0)&&s.ticketReturns.reduce((a:number,b:number)=>a+b,0)===r.returnYen)r.ticketReturns=s.ticketReturns;
        // Legacy settled records preserve their immutable total. Derive a
        // display-only breakdown from official evidence only when totals agree.
        if(!r.ticketReturns)try{
          const evidence=await env.DB.prepare(`SELECT r.status,r.refund_horse_nos_json AS refunds,
            (SELECT json_group_array(json_array(z.horse_no,z.finish_position)) FROM rt_results z WHERE z.race_id=r.race_id AND z.finish_position BETWEEN 1 AND 3) AS positions,
            p.bet_type AS betType,p.combination,p.payout_yen AS payoutYen FROM rt_races r LEFT JOIN rt_payouts p ON p.race_id=r.race_id WHERE r.race_id=? LIMIT 200`).bind(id).all<{status:string;refunds:string|null;positions:string;betType:string|null;combination:string|null;payoutYen:number|null}>();
          const first=evidence.results[0];
          if(first&&evidence.results.length<200){
            const detail=case95Breakdown({...r,modelId:CASE95_ID,lockedAt:r.lockedAt!,startAt:r.startAt!},first.status,JSON.parse(first.refunds??"[]"),evidence.results.filter(p=>p.betType!==null&&p.combination!==null&&p.payoutYen!==null).map(p=>({betType:p.betType!,combination:p.combination!,payoutYen:p.payoutYen!})),JSON.parse(first.positions??"[]"));
            if(detail?.returnYen===r.returnYen)r.ticketReturns=detail.ticketReturns;
          }
        }catch{/* never invent missing per-ticket evidence */}
      }
    }
    return r;
  }catch{return null;}
}
function bets(r:Race){
  return '<div class="model95-row"><p class="model95-note">評価方法：'+esc(RANK_LABEL[r.rankModel]??r.rankModel)+'</p>'+
    '<div class="bet-table"><table><thead><tr><th>券種</th><th>組合せ</th><th>購入</th><th>払戻</th></tr></thead><tbody>'+
    r.tickets.map((t,i)=>'<tr><td>'+esc(t.betType)+'</td><td>'+esc(t.combination)+'</td><td>'+yen(t.stakeYen)+'</td><td>'+(r.ticketReturns?yen(r.ticketReturns[i]):'—')+'</td></tr>').join("")+'</tbody></table></div>'+
    '<p>購入額 '+yen(r.stakeYen)+(r.returnYen===null?' ／ 払戻未確定':' ／ 払戻 '+yen(r.returnYen)+' ／ 収支 '+(r.returnYen-r.stakeYen>=0?'+':'')+yen(r.returnYen-r.stakeYen))+'</p></div>';
}
function periodTable(label:string,values:Summary["annual"]){
 return '<details><summary>'+esc(label)+'</summary><div style="overflow-x:auto"><table class="model95-table"><thead><tr><th>期間</th><th>回収率</th></tr></thead><tbody>'+Object.entries(values).map(([k,x])=>'<tr><td>'+esc(k)+'</td><td>'+pct(x.roi_pct)+'</td></tr>').join("")+'</tbody></table></div></details>';
}
type Selection={modelId:string;date:string;basis:"live"|"retrospective";raceIds:string[];available:boolean;returns?:Record<string,number>;hits?:Record<string,boolean>};
const selectionCache=new Map<string,{until:number;value:Selection;db:D1Database|undefined}>();
async function modelSelection(env:Env,request:Request,date:string):Promise<Selection>{
 const empty:Selection={modelId:CASE95_ID,date,basis:date<="2026-12-06"?"retrospective":"live",raceIds:[],available:false};
 if(!/^20\d{2}-\d{2}-\d{2}$/.test(date))return empty;
 const cached=selectionCache.get(date);if(cached&&cached.db===env.DB&&cached.until>Date.now())return cached.value;
 let value=empty;
 try{
  if(empty.basis==="retrospective"){
   const month=await asset<Month>(env,request,date.slice(0,7)+".json");
   if(month){const races=month.races.filter(r=>r.raceId.startsWith(date+"-"));value={...empty,available:true,raceIds:races.map(r=>r.raceId),returns:Object.fromEntries(races.filter(r=>Number.isSafeInteger(r.returnYen)&&r.returnYen!>=0).map(r=>[r.raceId,r.returnYen!]))};}
  }else if(env.DB){
   const prefix="case95:locked:"+date+"-";
   const rows=await env.DB.prepare("SELECT l.state_key AS key,l.state_value AS value,s.state_value AS settlement,r.status,r.refund_horse_nos_json AS refunds FROM rt_system_state l LEFT JOIN rt_system_state s ON s.state_key=\'case95:settled:\'||substr(l.state_key,15) LEFT JOIN rt_races r ON r.race_id=substr(l.state_key,15) WHERE l.state_key>=? AND l.state_key<? ORDER BY l.state_key LIMIT 48").bind(prefix,prefix+"~").all<{key:string,value:string,settlement?:string|null;status?:string;refunds?:string|null}>();
   const ids:string[]=[];const returns:Record<string,number>={};const hits:Record<string,boolean>={};
   for(const x of rows.results){
    const id=x.key.slice("case95:locked:".length);if(!raceRe.test(id))continue;
    const r=JSON.parse(x.value) as Race & {modelId:string};
    if(r.modelId===CASE95_ID&&r.raceId===id&&r.basis==="live_locked"&&r.stakeYen===2000&&r.lockedAt&&r.startAt&&Date.parse(r.lockedAt)<=Date.parse(r.startAt)-900000){ids.push(id);if(x.settlement){const s=JSON.parse(x.settlement);if(s.modelId===CASE95_ID&&s.raceId===id&&s.lockedAt===r.lockedAt&&s.stakeYen===2000&&Number.isSafeInteger(s.returnYen)&&s.returnYen>=0){returns[id]=s.returnYen;if(typeof s.hit==="boolean")hits[id]=s.hit;else if(s.returnYen===0||["cancelled","canceled"].includes(x.status??""))hits[id]=false;else if(x.status==="finished"&&x.refunds!=null&&Array.isArray(r.tickets)){const refunds=JSON.parse(x.refunds);if(Array.isArray(refunds)){const refund=r.tickets.filter(t=>t.combination.split("-").map(Number).some(n=>refunds.includes(n))).reduce((a,t)=>a+t.stakeYen,0);if(s.returnYen>=refund)hits[id]=s.returnYen>refund;}}}}}
   }
   value={...empty,available:true,raceIds:ids,returns,hits};
  }
 }catch{return empty;}
 if(value.available){if(selectionCache.size>=24)selectionCache.delete(selectionCache.keys().next().value!);selectionCache.set(date,{until:Date.now()+60000,value,db:env.DB});}
 return value;
}
const CARD_CSS='<style>#races.race-rail{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;overflow:visible;min-height:0;padding:2px 0 4px}#races .race-card{width:auto;min-width:0;max-width:none;padding:10px 12px;box-sizing:border-box;min-height:0}#races .race-name{margin:4px 0 2px;min-height:0;font-size:13px;overflow-wrap:anywhere}#races .race-meta{margin:0 0 5px;font-size:11px}#races .race-no{font-size:21px}#races .race-time{font-size:13px}#races .case95-card-models{display:grid;gap:4px;margin-top:6px;border-top:1px solid var(--line,#2b3d52);padding-top:6px}#races .case95-card-line{display:flex;align-items:center;justify-content:space-between;gap:4px;font-size:11px;line-height:1.4}#races .case95-card-line>span:first-child{color:var(--muted,#9baec4);white-space:nowrap}#races .case95-card-state{font-weight:700;text-align:right;color:var(--muted,#9baec4)}#races .case95-card-state[data-state=confirmed]{color:var(--green,#53c9a7)}#races .case95-card-state[data-state=pending]{color:#eacb83}#races .case95-card-line .status{font-size:10px;padding:2px 5px;max-width:100%;white-space:normal}#races .deadline{font-size:10px;margin:3px 0 0}#races .empty,#races .race-filter-empty{grid-column:1/-1}.case95-model-filter{margin:4px 0}.case95-new-filter-empty{grid-column:1/-1}#races[data-case95-model-filter=new] .race-card:not(.case95-filter-hidden){display:block!important}#races[data-case95-model-filter=new] .case95-filter-hidden,#races[data-case95-model-filter=new] .race-filter-empty{display:none!important}.case95-filter-caption,.case95-day-count{font-size:11px;color:var(--muted,#9baec4);margin:3px 0 5px}main .nav-step{margin:8px 0}main .nav-label{margin-bottom:4px}@media(max-width:350px){#races.race-rail{grid-template-columns:1fr}}@media(min-width:700px){#races.race-rail{grid-template-columns:repeat(3,minmax(0,1fr))}}</style>';
function cardScript(initial:Selection){const payload=JSON.stringify(initial).replace(/</g,"\\u003c");return '<script>(function(){const initial='+payload+';'+ "(function(){const rail=document.getElementById(\"races\");if(!rail)return;\n const cache=new Map();if(initial.available)cache.set(initial.date,{value:initial,until:Date.now()+15000});\n const pending=new Map();let scheduled=false;\n let filterModel=\"current\";\n const filterNote=document.createElement(\"div\");filterNote.className=\"race-filter case95-model-filter\";filterNote.setAttribute(\"aria-label\",\"絞り込むモデル\");\n for(const [key,label] of [[\"current\",\"現行モデル\"],[\"new\",\"新モデル\"]]){const b=document.createElement(\"button\");b.type=\"button\";b.dataset.model=key;b.className=key===\"current\"?\"active\":\"\";b.textContent=label;b.onclick=()=>{filterModel=key;filterNote.querySelectorAll(\"button\").forEach(x=>x.classList.toggle(\"active\",x===b));queue();};filterNote.append(b);}\n const count=document.createElement(\"p\");count.className=\"case95-day-count\";count.id=\"case95-day-count\";rail.before(filterNote,count);\n function load(date){const c=cache.get(date);if(c&&c.until>Date.now())return Promise.resolve(c.value);if(pending.has(date))return pending.get(date);\n const job=fetch(\"/api/public/case95-selection?date=\"+encodeURIComponent(date),{cache:\"no-store\"}).then(r=>r.ok?r.json():null).then(v=>{if(v&&v.available&&v.date===date){cache.set(date,{value:v,until:Date.now()+15000});return v;}return null;}).catch(()=>null).finally(()=>pending.delete(date));pending.set(date,job);return job;}\n let latestDay=null;\n function publishNext(value){\n if(!latestDay||!value||!value.available||value.date!==latestDay.date||value.basis!==\"live\")return;\n const ids=new Set(value.raceIds);\n const day={...latestDay,races:latestDay.races.filter(r=>ids.has(r.raceId)).map(r=>({...r,publicState:{code:\"buy\",label:\"買い目確定\"}}))};\n document.dispatchEvent(new CustomEvent(\"rt:case95-day-loaded\",{detail:day}));\n }\n document.addEventListener(\"rt:day-loaded\",e=>{const day=e.detail,today=new Date(Date.now()+9*3600000).toISOString().slice(0,10);if(!day||day.date!==today||!Array.isArray(day.races))return;latestDay=day;load(today).then(publishNext);});\n function cards(){return Array.from(rail.querySelectorAll(\"a.race-card\")).map(a=>{let m=new URL(a.href,location.href).pathname.match(/^\\/races\\/(20\\d{2}-\\d{2}-\\d{2}-[a-z0-9-]+-\\d{2})\\/?$/i);return m?{a,id:m[1]}:null;}).filter(Boolean);}\n function annotate(a,id,value){let models=a.querySelector(\".case95-card-models\");\n if(!models){models=document.createElement(\"div\");models.className=\"case95-card-models\";\n const old=document.createElement(\"div\");old.className=\"case95-card-line\";const oldLabel=document.createElement(\"span\");oldLabel.textContent=\"現行\";old.append(oldLabel);\n const status=a.querySelector(\".status\");if(status)old.append(status);else{const missing=document.createElement(\"span\");missing.textContent=\"未確認\";old.append(missing);}\n const next=document.createElement(\"div\");next.className=\"case95-card-line\";const label=document.createElement(\"span\");label.textContent=\"新モデル\";const result=document.createElement(\"span\");result.className=\"case95-card-state\";next.append(label,result);models.append(old,next);a.append(models);}\n const result=models.querySelector(\".case95-card-state\");const confirmed=value&&value.raceIds.includes(id);\n const paid=confirmed&&value.returns&&Number.isSafeInteger(value.returns[id])?value.returns[id]:null;\n const label=confirmed&&value.basis===\"retrospective\"?(paid===null?\"過去検証\":\"検証 \"+paid.toLocaleString(\"ja-JP\")+\"円\"):paid!==null?(paid>0?paid.toLocaleString(\"ja-JP\")+\"円\":\"不的中\"):confirmed?\"確定\":value&&value.available?(value.basis===\"retrospective\"?\"対象外\":\"未確定\"):\"確認中\";\n const state=paid===0?\"skip\":confirmed?\"confirmed\":label===\"対象外\"?\"skip\":\"pending\";result.textContent=label;result.dataset.state=state;\n }\n function draw(list,value){publishNext(value);list.forEach(x=>annotate(x.a,x.id,value));rail.dataset.case95ModelFilter=filterModel;\n const active=rail.parentElement?.querySelector(\"[data-race-filter].active\")?.getAttribute(\"data-race-filter\")||\"all\";\n let shown=0;list.forEach(x=>{const state=x.a.querySelector(\".case95-card-state\")?.dataset.state;\n const hasBet=!!value?.raceIds.includes(x.id),skip=state===\"skip\"&&!hasBet;\n const show=active===\"all\"||(active===\"buy\"&&hasBet)||(active===\"skip\"&&skip);\n x.a.classList.toggle(\"case95-filter-hidden\",filterModel===\"new\"&&!show);if(show)shown++;});\n let empty=rail.querySelector(\".case95-new-filter-empty\");\n if(filterModel===\"new\"&&list.length&&!shown){if(!empty){empty=document.createElement(\"div\");empty.className=\"case95-new-filter-empty empty\";empty.textContent=\"この条件のレースはありません。\";rail.append(empty);}}else if(empty)empty.remove();\n count.textContent=value&&value.available?\"新モデル：\"+(value.basis===\"live\"?\"確定 \":\"過去検証 \")+value.raceIds.length+\"R（全会場）\"+(value.basis===\"live\"?\"・精算 \"+Object.keys(value.returns||{}).length+\"R\":\"\"):\"新モデル：確認中\";}\n function render(){scheduled=false;const list=cards();if(!list.length){count.textContent=\"\";return;}const date=list[0].id.slice(0,10);const cached=cache.get(date);draw(list,cached&&cached.value);if(!cached||cached.until<=Date.now())load(date).then(v=>{if(v){const next=cards();if(next.length&&next[0].id.slice(0,10)===date)draw(next,v);}});}\n function queue(){if(!scheduled){scheduled=true;requestAnimationFrame(render);}}\n rail.parentElement?.addEventListener(\"click\",e=>{if(e.target instanceof Element&&e.target.closest(\"[data-race-filter]\"))queue();});\n new MutationObserver(records=>{if(records.some(r=>r.type===\"childList\"&&r.target===rail))queue();}).observe(rail,{childList:true});queue();\n})();"+'})();</script>';}
async function liveRoi(env:Env):Promise<string>{
  const v=await readCase95Summary(env);
  return '<div class="model95-compact-row"><span>新モデル・本番<small id="case95-cumulative-count">'+(v?'精算済み '+v.n+'R':'集計取得不可')+'</small></span><strong id="case95-cumulative-roi">'+(v?.stake?pct(100*v.payout/v.stake):v?'未集計':'取得できません')+'</strong></div>';
}
function compactRoi(s:Summary|null,live:string=""){
 return '<div id="dual-model-roi" class="model95-box">'+
 '<div class="model95-compact-row"><span>現行モデル<small id="model95-current-basis">10年の過去検証</small></span><strong id="model95-current-roi">431.65%</strong></div>'+
 '<div class="model95-compact-row"><span>新モデル<small>過去検証（本番成績とは別）</small></span><strong>'+(s?pct(s.roiPct):"取得できません")+'</strong></div>'+
 live+'<p class="model95-note">新モデルは全期間適合の事後検証（払戻未照合あり）。将来の利益を保証しません。</p>'+
 '<div id="case95-periods">'+CASE95_PERIOD_HTML+'</div></div>';
}
const ROI_SCRIPT='<script>(()=>{const fold=document.getElementById("roi-fold");if(!fold)return;let loaded=false,loading=false;function refresh(){if(!fold.open||loaded||loading)return;loading=true;fetch("/api/public/cumulative-performance").then(r=>r.ok?r.json():null).then(x=>{let v=x?.total?.roiPct;if(x?.ok===true&&typeof v==="number"&&Number.isFinite(v)){const value=document.getElementById("model95-current-roi"),basis=document.getElementById("model95-current-basis");if(value&&basis){value.textContent=v.toLocaleString("ja-JP",{minimumFractionDigits:2,maximumFractionDigits:2})+"%";basis.textContent="過去検証＋本番（ライト）";loaded=true}}}).catch(()=>{}).finally(()=>{loading=false})}fold.addEventListener("toggle",refresh);if(["#dual-model-roi","#roi-fold","#case95-periods"].includes(location.hash))fold.open=true;refresh()})()</script>';
function insertCompactRoi(html:string,panel:string):string{
 // The default screen must contain only the original collapsed control.
 // Never place new cumulative cards before it, even on a fallback renderer.
 const marker=/<details\b[^>]*\bid=(?:"roi-fold"|'roi-fold')[^>]*>/i.exec(html);
 if(marker){
   const after=marker.index+marker[0].length;
   const summaryEnd=html.indexOf("</summary>",after);
   const closing=html.indexOf("</details>",after);
   if(summaryEnd>=0&&(closing<0||summaryEnd<closing)){
     let updated=html.slice(0,after)+html.slice(after,summaryEnd).replace("競馬場ごとの月別・年別","現行・新モデルの成績")+html.slice(summaryEnd);
     const body=/<div\b[^>]*\bclass=(?:"roi-collapse-body"|'roi-collapse-body')[^>]*>/i.exec(updated.slice(after));
     if(body){
       const at=after+body.index+body[0].length;
       updated=updated.slice(0,at)+panel+updated.slice(at);
     }else{
       const at=updated.indexOf("</summary>",after)+"</summary>".length;
       updated=updated.slice(0,at)+'<div class="roi-collapse-body">'+panel+'</div>'+updated.slice(at);
     }
     return updated.replace('<h2>会場別・年別／月別回収率</h2>','<h2>現行モデルの会場別成績</h2>');
   }
 }
 const disclosure='<details class="roi-collapse" id="roi-fold"><summary><span>回収率を見る<small class="roi-collapse-sub">現行・新モデルの成績</small></span></summary><div class="roi-collapse-body">'+panel+'</div></details>';
 return html.replace("</main>",disclosure+"</main>").replace("</head>",ROI_COLLAPSE_CSS+"</head>");
}
// Old public URLs are only compatibility redirects. Do not serve a second
// detail renderer or navigate away from the standard race page.
export async function case95Route(request:Request,env:Env):Promise<Response|null>{
  if(request.method!=="GET")return null;
  const u=new URL(request.url);
  if(u.pathname==="/api/public/case95-daily-performance"){
    const today=new Date(Date.now()+9*3600000).toISOString().slice(0,10);
    const [selection,saved]=await Promise.all([modelSelection(env,request,today),readCase95Summary(env)]);
    const data=dailyCase95(selection,saved);
    const earlier=saved?.version===2?(saved.days??[]).filter(r=>r[0]!==today).reduce((a,r)=>({races:a.races+r[2],stakeYen:a.stakeYen+r[3],returnYen:a.returnYen+r[4]}),{races:0,stakeYen:0,returnYen:0}):today==="2026-12-12"?{races:0,stakeYen:0,returnYen:0}:null;
    const total=earlier&&selection.available?{races:earlier.races+data.summary.races,stakeYen:earlier.stakeYen+data.summary.stakeYen,returnYen:earlier.returnYen+data.summary.returnYen}:null;
    return Response.json({...data,cumulative:total?{...total,roiPct:total.stakeYen?100*total.returnYen/total.stakeYen:null}:saved?{races:saved.n,stakeYen:saved.stake,returnYen:saved.payout,roiPct:saved.stake?100*saved.payout/saved.stake:null}:null},{headers:{"cache-control":"no-store"}});
  }
  if(u.pathname==="/api/public/case95-venue-period-performance"){
    const basis=u.searchParams.get("basis")==="retrospective"?"retrospective":"live";
    try{
      if(basis==="retrospective"){
        const a=await asset<{months:[string,string,number,number,number][]}>(env,request,"venue-months.json");
        if(!a||!Array.isArray(a.months)||a.months.reduce((n,r)=>n+r[2],0)!==35603||a.months.reduce((n,r)=>n+r[3],0)!==71206000||a.months.reduce((n,r)=>n+r[4],0)!==1032786280)throw Error("CASE95_ARCHIVE_UNAVAILABLE");
        return Response.json(case95Periods(a.months,[],basis),{headers:{"cache-control":"public,max-age=3600"}});
      }
      const saved=await readCase95Summary(env);
      const today=new Date(Date.now()+9*3600000).toISOString().slice(0,10);
      const current=await modelSelection(env,request,today);
      if(!saved||!current.available||(saved.version!==2&&today!=="2026-12-12"))throw Error("CASE95_LIVE_SUMMARY_UNAVAILABLE");
      const d=dailyCase95(current,saved);
      const venues:Record<string,string>={"札幌":"sapporo","函館":"hakodate","福島":"fukushima","新潟":"niigata","東京":"tokyo","中山":"nakayama","中京":"chukyo","京都":"kyoto","阪神":"hanshin","小倉":"kokura"};
      const days:Day[]=[...(saved.days??[]).filter(r=>r[0]!==today),...d.summary.venues.filter(r=>r.races>0).map(r=>[today,venues[r.venue],r.races,r.stakeYen,r.returnYen,r.hitRaces] as Day)];
      return Response.json(case95Periods([],days,basis),{headers:{"cache-control":"no-store"}});
    }catch{return Response.json({ok:false,basis},{status:503});}
  }
  if(u.pathname==="/api/public/case95-selection"){
    const date=u.searchParams.get("date")??"";
    if(!/^20\d{2}-\d{2}-\d{2}$/.test(date))return Response.json({ok:false},{status:400});
    return Response.json(await modelSelection(env,request,date),{headers:{"cache-control":"no-store"}});
  }
  const match=u.pathname.match(/^\/case95\/races\/([^/]+)\/?$/);
  if(match){
    if(!raceRe.test(match[1]))return new Response("NOT_FOUND",{status:404});
    return new Response(null,{status:302,headers:{location:"/races/"+match[1]+"#case95-bets","cache-control":"no-store"}});
  }
  if(u.pathname==="/case95"||u.pathname==="/case95/"){
    return new Response(null,{status:302,headers:{location:"/races/"+u.search+"#dual-model-roi","cache-control":"no-store"}});
  }
  return null;
}
// Append both model sections INSIDE the existing bets tab, so the existing
// tab controller, navigation, race header, entry table and styling stay intact.
function inlineBets(html:string,panel:string):string{
  const open=/<section\b[^>]*\bdata-race-panel=(?:"bets"|'bets')[^>]*>/i.exec(html);
  if(open){
    const from=open.index+open[0].length;
    const tokens=/<\/?section\b[^>]*>/gi;
    tokens.lastIndex=from;
    let depth=1,m:RegExpExecArray|null;
    while((m=tokens.exec(html))!==null){
      depth+=m[0].startsWith("</")?-1:1;
      if(depth===0){
        let current=html.slice(from,m.index);
        const title=/<h2>\s*(?:確定)?買い目\s*<\/h2>/;
        current=title.test(current)?current.replace(title,'<h2>現行モデルの買い目</h2>'):'<div class="section-title"><h2>現行モデルの買い目</h2></div>'+current;
        return html.slice(0,from)+'<div id="current-model-bets">'+current+'</div>'+panel+html.slice(m.index);
      }
    }
  }
  // Non-tabbed future and historical pages use the original section-title
  // renderer. Insert at the boundary between the current bets and runners.
  // Never append to the bottom of the page.
  const main=/<main\b[^>]*>/i.exec(html);
  if(!main)return html;
  const from=main.index+main[0].length;
  const end=html.indexOf("</main>",from);
  if(end<0)return html;
  const body=html.slice(from,end);
  const title=/<h2(?:\s[^>]*)?>\s*(?:確定買い目|買い目|予想（確定前）)\s*<\/h2>/i;
  const current=title.exec(body);
  if(!current)return html;
  const after=current.index+current[0].length;
  const tail=body.slice(after);
  // Match the exact public-site-entry.ts renderer, v17 historical card,
  // and alternate runner section wrappers without moving the runner heading.
  const runnerBoundary=/<(?:div|section)\b[^>]*\bclass=["'][^"']*(?:section-title|card|panel|runner-panel)[^"']*["'][^>]*>\s*<h2(?:\s[^>]*)?>\s*出走馬(?:・結果)?\s*<\/h2>|<section\b[^>]*\b(?:id=["']official-runners["']|data-race-panel=["']horses["'])[^>]*>|<section\b[^>]*\bclass=["']runner-table[^"']*["'][^>]*>|<h2(?:\s[^>]*)?>\s*出走馬(?:・結果)?\s*<\/h2>|<div\b[^>]*\bclass=["']runner-table[^"']*["'][^>]*>/i.exec(tail);
  if(!runnerBoundary){
    // No runner section: only insert directly after the known bets heading's
    // notice/panel, never guess a placement at the end of the document.
    return html;
  }
  const boundary=after+runnerBoundary.index;
  const renamed=body.slice(0,current.index)+'<h2>現行モデルの買い目</h2>'+body.slice(after,boundary);
  return html.slice(0,from)+renamed+panel+body.slice(boundary)+html.slice(end);
}
export async function addCase95Comparison(response:Response,request:Request,env:Env,home:boolean):Promise<Response>{
  if(response.status!==200||!response.headers.get("content-type")?.includes("text/html"))return response;
  const path=new URL(request.url).pathname;
  const race=path.match(/^\/races\/(20\d{2}-\d{2}-\d{2}-[a-z0-9-]+-\d{2})\/?$/i);
  if(!home&&!race)return response;
  let html=await response.text();
  if(!html.includes("</head>")||!html.includes("</main>"))return new Response(html,response);
  if(home){
    const s=await asset<Summary>(env,request,"summary.json");
    html=insertCompactRoi(html,compactRoi(s,await liveRoi(env))).replace("</body>",ROI_SCRIPT+CASE95_PERFORMANCE_SCRIPT+"</body>").replace("</head>",VENUE_PERIOD_UI_CSS+CASE95_PERFORMANCE_CSS+"</head>");
    const dayHistory=html.indexOf('id="daily-performance-history"');
    const dailyEnd=dayHistory<0?-1:html.indexOf("</section>",dayHistory);
    if(dailyEnd>=0){
      html=html.slice(0,dailyEnd)+CASE95_DAILY_HTML+html.slice(dailyEnd);
      html=html.replace('<div id="daily-performance-current"','<h3 class="case95-model-title">現行モデル</h3><div id="daily-performance-current"').replace('<b>日別回収率</b>','<b>日別回収率（現行モデル）</b>');
    }else if(html.includes('id="races"'))html=html.replace('<section class="card navigator">','<section class="daily-performance-wrap">'+CASE95_DAILY_HTML+'</section><section class="card navigator">');
    const date=new URL(request.url).searchParams.get("date")??new Date(Date.now()+9*3600000).toISOString().slice(0,10);
    if(html.includes('id="races"')){
      const selection=await modelSelection(env,request,date);
      html=html.replace("</head>",CARD_CSS+"</head>").replace("</body>",cardScript(selection)+"</body>");
      if(html.includes('id="next-target-race"')){
        html=html.replace('class="next-target-label">次の対象レース','class="next-target-label">現行モデル・次の対象レース');
        const next=NEXT_RACE_HTML.replaceAll('id="next-target-race','id="case95-next-target-race').replace('次の対象レース','新モデルの次の対象レース').replace('class="next-target-label">次の対象レース','class="next-target-label">新モデル・次の対象レース');
        html=html.replace("</header>","</header>"+next);
        const script=NEXT_RACE_SCRIPT.replaceAll('getElementById("next-target-race','getElementById("case95-next-target-race').replace('rt:day-loaded','rt:case95-day-loaded');
        html=html.replace("</body>",script+"</body>");
      }
    }
  }else if(race){
    const id=race[1];const m=await asset<Month>(env,request,id.slice(0,7)+".json");
    const historical=m?.races.find(x=>x.raceId===id);const live=historical?null:await liveRace(env,id);const r=historical??live;
    const panel='<section class="model95-box" id="case95-bets"><div class="section-title"><h2>'+LABEL+'の買い目</h2></div>'+(r?(live?'<p><b>発走前確定の買い目</b></p><p class="model95-note">確定 '+esc(live.lockedAt)+'</p>'+bets(r):'<p><b>過去検証の買い目</b></p>'+bets(r)+caveat()):pending())+'</section>';
    html=inlineBets(html,panel);
  }
  html=html.replace("</head>",CSS+"</head>");
  const headers=new Headers(response.headers);headers.delete("content-length");headers.set("x-race-case95-model",CASE95_ID);headers.set("x-race-case95-ui","compact-inline-v4");headers.set("x-race-case95-live-read","v1");if(home){headers.set("x-race-case95-card-ui","v1");headers.set("x-race-case95-performance-ui","v2");}
  return new Response(html,{status:response.status,statusText:response.statusText,headers});
}
