// Presentation only: facts recorded from the very feature state and weights used at prediction time.
// Never infer race tactics, causation, or post-race performance from these facts.
export type RaceReasonStat = readonly [number, number, number];
export type TicketHorseReasonFact = {
  horseNo:number; horseName:string; jockey:string; modelRank:number; fieldSize:number;
  recentStarts:number; recentTop3:number; lastTop3:boolean|null;
  lastDate:string|null; lastDistance:number|null; lastSurface:string|null;
  distance:number; surface:string; venue:string;
  total:RaceReasonStat|null; sameSurface:RaceReasonStat|null; sameDistance:RaceReasonStat|null;
  sameVenue:RaceReasonStat|null; pair:RaceReasonStat|null;
};
export type TicketReasonFacts = { version:1; horses:TicketHorseReasonFact[] };
type Ticket = { betType?:unknown; combination?:unknown; horses?:unknown; predictedProbability?:unknown; officialOdds?:unknown };
type NameRow = { horseNo:number; horseName?:string|null; jockey?:string|null };
function esc(v:unknown):string {
  return String(v??"").replace(/[&<>"']/g,ch=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]??ch));
}
function stats(label:string, value:RaceReasonStat|null):string|null {
  if(!Array.isArray(value)||value.length!==3||!value.every(Number.isFinite)||value[0]<=0) return null;
  return label+"は"+value[0]+"戦"+value[2]+"回3着以内"+(value[1]>0?"（"+value[1]+"勝）":"");
}
function role(type:string,index:number):string {
  if(type==="単勝")return "1着";
  if(type==="馬単"||type==="3連単")return (index+1)+"着";
  if(type==="馬連")return "1・2着の一角";
  return "3着以内の一角";
}
function condition(type:string,names:string[]):string {
  if(type==="単勝")return names[0]+"が勝つと的中します。";
  if(type==="馬単"||type==="3連単")return names.map((x,i)=>x+"が"+(i+1)+"着").join("、")+"の順で入ると的中します。";
  if(type==="馬連")return names.join("と")+"が順不同で1・2着に入ると的中します。";
  if(type==="ワイド"||type==="3連複")return names.join("と")+"が全て3着以内に入ると的中します。";
  return names.join("、")+"の組合せです。";
}
function horseParagraph(f:TicketHorseReasonFact):string {
  const lines:string[]=[];
  if(Number.isInteger(f.modelRank)&&Number.isInteger(f.fieldSize)&&f.modelRank>0&&f.modelRank<=f.fieldSize)
    lines.push("モデルの勝ち切り評価は"+f.fieldSize+"頭中"+f.modelRank+"番手。");
  if(f.recentStarts>0){
    lines.push("直近"+f.recentStarts+"走では"+f.recentTop3+"回3着以内"+(f.lastTop3===true?"で、前走も3着以内":f.lastTop3===false?"。前走は3着外":"")+"。");
    if(f.lastSurface&&f.lastDistance&&f.lastSurface!==f.surface)lines.push("前走は"+f.lastSurface+f.lastDistance+"mで、今回は"+f.surface+"に替わります。");
    else if(f.lastDistance&&f.distance&&f.lastDistance!==f.distance)lines.push("前走の"+f.lastDistance+"mから今回は"+f.distance+"mに"+(f.distance>f.lastDistance?"延長":"短縮")+"。");
  }else lines.push("予想時に保存されていた近走成績がなく、戦績面の判断材料は限られています。");
  const conditions=[stats("同じ馬場（"+f.surface+"）",f.sameSurface),stats("同じ距離帯",f.sameDistance),stats(f.venue+"競馬場",f.sameVenue),stats(f.jockey?f.jockey+"騎手とのコンビ":"同じ騎手とのコンビ",f.pair)].filter((x):x is string=>Boolean(x));
  if(conditions.length)lines.push(conditions.join("、")+"。");
  else if(f.recentStarts>0)lines.push("今回の条件・騎手との過去実績は保存データから確認できません。");
  return lines.join("");
}
export function renderPlainTicketReason(ticket:Ticket,runners:readonly NameRow[],facts?:TicketReasonFacts|null,fixed=true):string {
  const bt=String(ticket.betType??""),combo=String(ticket.combination??"");
  const horses=Array.isArray(ticket.horses)?ticket.horses.map(Number).filter(n=>Number.isInteger(n)&&n>=1&&n<=18):[];
  const byNo=new Map(runners.map(r=>[Number(r.horseNo),r]));
  const saved=new Map(facts?.version===1&&Array.isArray(facts.horses)?facts.horses.map(f=>[Number(f.horseNo),f]):[]);
  const names=horses.map(n=>n+"番 "+(saved.get(n)?.horseName||byNo.get(n)?.horseName||""));
  const head='<article class="ticket-reason-card reason-card" data-ticket-reason="'+esc(bt+":"+combo)+'"><div class="reason-head"><strong>'+esc(bt+" "+combo)+'</strong><span style="display:block">'+esc(names.join(" / "))+'</span></div>';
  if(!fixed)return head+'<p><b>選ばれた理由：</b>当時の予想根拠が保存されていないため、後から再計算した数値を選定理由として表示しません。</p></article>';
  const allSaved=horses.length>0&&horses.every(n=>saved.has(n));
  const parts=horses.map((n,i)=>{
    const f=saved.get(n);
    const label=names[i]+"（"+role(bt,i)+"）";
    if(f)return '<div style="margin:10px 0;line-height:1.75"><b>'+esc(label)+'</b><p style="font-size:13px;margin:3px 0">'+esc(horseParagraph(f))+'</p></div>';
    const jockey=byNo.get(n)?.jockey;
    return '<div style="margin:10px 0;line-height:1.65"><b>'+esc(label)+'</b>'+(jockey?'<span>　'+esc(jockey)+'騎手</span>':'')+'<p style="font-size:13px;margin:3px 0">当時の馬ごとの評価材料は未保存です。</p></div>';
  }).join("");
  const p=typeof ticket.predictedProbability==="number"?ticket.predictedProbability:NaN;
  const o=typeof ticket.officialOdds==="number"?ticket.officialOdds:NaN;
  const odds=Number.isFinite(o)&&o>0?o.toFixed(1)+"倍":"記録なし";
  const probability=Number.isFinite(p)&&p>0&&p<=1?(p*100).toFixed(1)+"%":"記録なし";
  const balance=Number.isFinite(p)&&p>0&&p<=1&&Number.isFinite(o)&&o>0
    ?(p*o>1?"確定時のオッズに対して、モデルの的中見積もりは損益分岐点を上回っていました。":"確定時のオッズに対して、モデルの的中見積もりは損益分岐点以下でした。")
    :"当時のオッズと的中見積もりを十分に確認できません。";
  return head+'<p style="font-size:13px;line-height:1.75"><b>選ばれた理由：</b>'+esc(horses.length?condition(bt,names):"確定済みの組合せです。")+' '+esc(allSaved?"下記は選定時に実際に使った戦績とモデル内の評価です。":"当時の馬ごとの詳細な判断材料は残っていません。")+'</p>'+parts+
    '<p style="font-size:13px;line-height:1.75"><b>配当と的中の見込み：</b>'+esc(balance)+'</p><details style="margin-top:8px"><summary>確定時の数値を確認</summary><p>この組合せが当たる推定確率：'+esc(probability)+'　JRA公式オッズ：'+esc(odds)+'</p></details>'+
    '<p style="font-size:11px;opacity:.8">戦績は保存データ内の記録です。個別要因が予測をどの程度押し上げたかは特定していません。予測値は実際の的中率や利益を保証しません。</p></article>';
}
