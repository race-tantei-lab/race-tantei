import type { Env } from "./types.js";

export const CASE95_ID = "RT-20261208-CASE95-W12";
const LABEL = "新モデル（固定ルール型）";
const RANK_LABEL: Record<string,string> = {
  ability_prior:"基礎能力重視",distance_ability:"距離適性重視",early_capacity:"先行能力重視",
  late_capacity:"末脚・持久力重視",learned_ability:"AI能力評価",direct_cash20:"過去の収支重視A",
  direct_cash100:"過去の収支重視B",ability_cash20:"能力と収支の複合評価A",ability_cash100:"能力と収支の複合評価B",
  slow_pace:"スロー展開想定",fast_pace:"ハイペース想定",class_ability_cash:"相手関係・能力・収支重視"
};
type Ticket = {betType:string;combination:string;stakeYen:number};
type Race = {raceId:string;rankModel:string;ticketRule:string;tickets:Ticket[];stakeYen:number;returnYen:number;basis:string};
type Month = {modelId:string;month:string;races:Race[]};
type Summary = {modelId:string;basis:string;start:string;end:string;raceCount:number;roiPct:number;exMaxRoiPct:number;stakeYen:number;returnYen:number;annual:Record<string,{roi_pct:number;stake_yen:number;payout_yen:number}>;monthly:Record<string,{roi_pct:number;stake_yen:number;payout_yen:number}>;liveStatus:string};
type AssetEnv = Env & {ASSETS?:{fetch(request:Request):Promise<Response>}};
const CSS = '<style>.model95-box{margin:16px 0;padding:14px;border:1px solid var(--line,#87909b);border-radius:12px;background:var(--panel2,transparent);line-height:1.55}#current-model-bets{margin-bottom:16px}#case95-bets{scroll-margin-top:12px}#case95-periods details{margin:10px 0}.model95-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.model95-grid>div{border:1px solid var(--line,#87909b);border-radius:9px;padding:12px;min-width:0}.model95-roi{font-size:clamp(20px,4vw,32px);font-weight:700;display:block}.model95-nav{display:flex;flex-wrap:wrap;gap:8px;margin:12px auto}.model95-nav a{display:inline-block;border:1px solid #87909b;border-radius:8px;padding:8px 12px;color:inherit;text-decoration:none}.model95-note{font-size:12px;opacity:.85}.model95-row{padding:10px 0;border-bottom:1px solid #87909b}.model95-table{width:100%;border-collapse:collapse}.model95-table td,.model95-table th{text-align:right;padding:8px;border-bottom:1px solid #87909b}.model95-table td:first-child,.model95-table th:first-child{text-align:left}.model95-bet{font-weight:700;font-size:17px}.model95-box h2{margin:0 0 8px;font-size:18px}.model95-date{max-width:100%;font:inherit}</style>';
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
function pending(){return '<p>新モデルの買い目は未確定です。</p><p class="model95-note">事前予想・精算の独立運用はまだ開始されていません。</p>';}
function bets(r:Race){
  return '<div class="model95-row"><p class="model95-note">評価方法：'+esc(RANK_LABEL[r.rankModel]??r.rankModel)+'</p>'+
    '<div class="bet-table"><table><thead><tr><th>券種</th><th>組合せ</th><th>購入</th></tr></thead><tbody>'+
    r.tickets.map(t=>'<tr><td>'+esc(t.betType)+'</td><td>'+esc(t.combination)+'</td><td>'+yen(t.stakeYen)+'</td></tr>').join("")+'</tbody></table></div>'+
    '<p>購入額 '+yen(r.stakeYen)+' ／ 保存済み払戻 '+yen(r.returnYen)+'</p></div>';
}
function periodTable(label:string,values:Summary["annual"]){
 return '<details><summary>'+esc(label)+'</summary><div style="overflow-x:auto"><table class="model95-table"><thead><tr><th>期間</th><th>回収率</th></tr></thead><tbody>'+Object.entries(values).map(([k,x])=>'<tr><td>'+esc(k)+'</td><td>'+pct(x.roi_pct)+'</td></tr>').join("")+'</tbody></table></div></details>';
}
function summaryCards(s:Summary|null){
 return '<section class="model95-box" id="dual-model-roi"><h2>モデル別回収率</h2><div class="model95-grid"><div><b>現行モデル</b><span class="model95-roi" id="model95-current-roi">431.65%</span><p class="model95-note" id="model95-current-basis">10年の過去検証</p><a href="/#roi-fold">会場別・年月別成績</a></div><div><b>'+LABEL+'</b><span class="model95-roi">'+(s?pct(s.roiPct):"取得できません")+'</span><p class="model95-note">過去検証（2016年8月～2026年12月）<br>運用開始後の回収率：未集計</p><a href="#case95-periods">年月別成績</a></div></div>'+caveat()+(s?'<div id="case95-periods">'+periodTable('新モデルの年別回収率',s.annual)+periodTable('新モデルの月別回収率',s.monthly)+'</div>':'')+'</section>'+
 '<script>(()=>{fetch("/api/public/cumulative-performance").then(r=>r.ok?r.json():null).then(x=>{let v=x?.total?.roiPct;if(x?.ok===true&&typeof v==="number"&&Number.isFinite(v)){document.getElementById("model95-current-roi").textContent=v.toLocaleString("ja-JP",{minimumFractionDigits:2,maximumFractionDigits:2})+"%";document.getElementById("model95-current-basis").textContent="10年検証＋本番（ライト）"}}).catch(()=>{})})()</script>';
}
// Old public URLs are only compatibility redirects. Do not serve a second
// detail renderer or navigate away from the standard race page.
export async function case95Route(request:Request,_env:Env):Promise<Response|null>{
  if(request.method!=="GET")return null;
  const u=new URL(request.url);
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
        const current=html.slice(from,m.index);
        return html.slice(0,from)+'<div id="current-model-bets"><div class="section-title"><h2>現行モデル</h2></div>'+current+'</div>'+panel+html.slice(m.index);
      }
    }
  }
  // Older archived renderers may not have a tab wrapper. Keep all existing
  // content byte-for-byte, and place the second section on that same page.
  return html.replace("</main>",panel+"</main>");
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
    const panel=summaryCards(s);
    // Keep existing current-model ROI/venue explorer and existing next race display.
    const marker='<details class="roi-collapse" id="roi-fold">';
    html=html.includes(marker)?html.replace(marker,panel+marker):html.replace("</main>",panel+"</main>");
  }else if(race){
    const id=race[1];const m=await asset<Month>(env,request,id.slice(0,7)+".json");
    const r=m?.races.find(x=>x.raceId===id);
    const panel='<section class="model95-box" id="case95-bets"><div class="section-title"><h2>'+LABEL+'の買い目</h2></div>'+(r?'<p><b>過去検証の買い目</b></p>'+bets(r)+caveat():pending())+'</section>';
    html=inlineBets(html,panel);
  }
  html=html.replace("</head>",CSS+"</head>");
  const headers=new Headers(response.headers);headers.delete("content-length");headers.set("x-race-case95-model",CASE95_ID);headers.set("x-race-case95-ui","inline-dual-model-v2");
  return new Response(html,{status:response.status,statusText:response.statusText,headers});
}
