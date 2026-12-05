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
  recentFive?: {starts:number; top3:number; wins:number; top3LastThree:number; avgFinishPct:number; avgFinal3fPct:number; avgSpeedMps:number};
  fieldComparison?: {experienced:number; avgTop3Rate:number; avgFinishPct:number; avgFinal3fPct:number};
  trackCondition?: string|null; distanceBand?: string; jockeyTotal?:RaceReasonStat|null;
  modelExplanation?: {referenceName:string;referenceNo:number;referenceRank:number;actualProbability:number;referenceProbability:number;factors:{label:string;actual:string;reference:string;effect:number}[]};
};
type ComparisonTicket={betType:string;combination:string;probability:number;odds:number};
export type TicketReasonFacts = { version:1; horses:TicketHorseReasonFact[]; selectionComparisons?:{betType:string;combination:string;sameType?:ComparisonTicket;otherType?:ComparisonTicket}[] };
type Ticket = { betType?:unknown; combination?:unknown; horses?:unknown; predictedProbability?:unknown; officialOdds?:unknown };
type NameRow = { horseNo:number; horseName?:string|null; jockey?:string|null };
function esc(v:unknown):string {
  return String(v??"").replace(/[&<>"']/g,ch=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]??ch));
}
function stats(label:string, value:RaceReasonStat|null):string|null {
  if(!Array.isArray(value)||value.length!==3||!value.every(Number.isFinite)||value[0]<=0) return null;
  return label+"は"+value[0]+"戦"+value[2]+"回3着以内（"+value[1]+"勝、勝率"+(100*value[1]/value[0]).toFixed(1)+"%、3着内率"+(100*value[2]/value[0]).toFixed(1)+"%）";
}
function role(type:string,index:number):string {
  if(type==="単勝")return "1着";
  if(type==="馬単"||type==="3連単")return (index+1)+"着";
  if(type==="馬連")return "1・2着の一角";
  return "3着以内の一角";
}
type Factor=NonNullable<TicketHorseReasonFact["modelExplanation"]>["factors"][number];
function cleanValue(v:string):string {
  return v.replace("（モデルの少数実績補正込み）","（補正後）")
    .replace("（相対順位、上位ほど100%に近い。欠測時の既定値を含む）","（上位ほど100%に近い指標）").trim();
}
function factorEvidence(f:TicketHorseReasonFact,x:Factor):string {
  const name=x.label, actual=cleanValue(x.actual), comparison=cleanValue(x.reference);
  const r=f.recentFive;
  let fact:string|null=null;
  if(name.startsWith("同距離帯"))fact=stats("今回と同じ距離帯"+(f.distanceBand?"（"+f.distanceBand+"）":""),f.sameDistance);
  else if(name.startsWith("同競馬場"))fact=stats(f.venue+"競馬場",f.sameVenue);
  else if(name.startsWith("同じ走路"))fact=stats("今回と同じ"+f.surface,f.sameSurface);
  else if(name.startsWith("馬と騎手のコンビ"))fact=stats((f.jockey||"同じ")+"騎手とのコンビ",f.pair);
  else if(name.startsWith("騎手の"))fact=stats((f.jockey||"今回の")+"騎手の実績",f.jockeyTotal??null);
  else if(name.startsWith("通算"))fact=stats("通算",f.total);
  else if(name==="直近3走の3着以内回数"&&f.recentStarts>0)fact="直近"+f.recentStarts+"走では"+f.recentTop3+"回3着以内";
  else if(name==="前走3着以内か"&&f.lastTop3!==null)fact=f.lastTop3?"前走は3着以内":"前走は3着外";
  else if(name.includes("着順")&&r&&r.starts>0)fact="直近"+r.starts+"走で"+r.wins+"勝、3着以内"+r.top3+"回";
  else if(name==="前走からの距離差"&&f.lastDistance&&f.distance!==f.lastDistance)fact="前走"+f.lastDistance+"mから今回は"+f.distance+"mに"+(f.distance>f.lastDistance?"延長":"短縮");
  else if(name==="走路変更の有無"&&f.lastSurface)fact="前走は"+f.lastSurface+"、今回は"+f.surface;
  const observed=fact?fact+"。":"";
  const values=name+"は"+actual+"、比較馬（"+f.modelExplanation!.referenceNo+"番 "+f.modelExplanation!.referenceName+"）は"+comparison+"。";
  return observed+values+(x.effect>0?"この違いがモデルの評価を押し上げた。":"この違いがモデルの評価を下げた。");
}
function distinctFactors(factors:Factor[],positive:boolean,limit:number):Factor[]{
  const used=new Set<string>(),out:Factor[]=[];
  const group=(s:string)=>s.replace(/(?:勝率|3着内率|出走数|騎乗数)$/,"").replace(/^前走の上がり3ハロン$|^直近[35]走の上がり3ハロン$/,"末脚").replace(/^前走の着順$|^直近[35]走の着順$|^前走3着以内か$|^直近3走の3着以内回数$/,"近走着順");
  for(const x of factors.filter(x=>positive?x.effect>0:x.effect<0).sort((a,b)=>Math.abs(b.effect)-Math.abs(a.effect))){
    const k=group(x.label);if(used.has(k))continue;used.add(k);out.push(x);if(out.length>=limit)break;
  }return out;
}
function horseParagraph(f:TicketHorseReasonFact):string {
  const e=f.modelExplanation;
  if(e){
    const good=distinctFactors(e.factors,true,3);
    return good.length?good.map(x=>factorEvidence(f,x)).join(""):"比較馬より評価を押し上げた項目は確認できませんでした。";
  }
  // Old snapshots contain form but not the actual model comparison. Do not invent reasons.
  const lines=["当時のモデルの判断要因は未保存です。以下は予想時の参考成績です。"];
  if(f.recentFive?.starts)lines.push("直近"+f.recentFive.starts+"走で"+f.recentFive.wins+"勝、3着以内"+f.recentFive.top3+"回。");
  if(f.recentStarts>0)lines.push("直近"+f.recentStarts+"走では"+f.recentTop3+"回3着以内。");
  if(f.lastDistance&&f.distance!==f.lastDistance)lines.push("前走"+f.lastDistance+"mから今回は"+f.distance+"mに"+(f.distance>f.lastDistance?"延長":"短縮")+"。");
  for(const s of [stats("同じ距離帯",f.sameDistance),stats(f.venue+"競馬場",f.sameVenue),stats(f.jockey+"騎手とのコンビ",f.pair)])if(s)lines.push(s+"。");
  if(f.fieldComparison?.experienced)lines.push("他の出走馬の平均3着内率は"+(100*f.fieldComparison.avgTop3Rate).toFixed(1)+"%。");
  if(f.trackCondition)lines.push("今回の馬場状態は"+f.trackCondition+"。脚質別の統計はモデル入力にありません。");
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
    const label=(bt==="馬単"||bt==="3連単"||bt==="単勝")?names[i]+"を"+role(bt,i)+"とした理由":names[i]+"を選んだ理由";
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
  const selection=facts?.selectionComparisons?.find(x=>x.betType===bt&&x.combination===combo);
  const comparisonText=(other:ComparisonTicket|undefined,label:string)=>{
    if(!other||!Number.isFinite(p)||!Number.isFinite(o))return '';
    const pHigher=p>other.probability?"高い":p<other.probability?"低い":"同じ";
    const oHigher=o>other.odds?'高い':o<other.odds?'低い':'同じ';
    const lead=label+"（"+other.betType+" "+other.combination+"）の的中見積もりは"+(100*other.probability).toFixed(1)+"%、オッズは"+other.odds.toFixed(1)+"倍。今回の組合せは"+(100*p).toFixed(1)+"%、"+o.toFixed(1)+"倍で、";
    const reason=p>other.probability&&o>=other.odds?"的中見積もりが高く、オッズも劣らない。":p>=other.probability&&o>other.odds?"的中見積もりが同等以上で、オッズも高い。":p>other.probability&&o<other.odds?"配当は低いものの、的中見積もりの差が選定で有利に働いた。":p<other.probability&&o>other.odds?"的中見積もりは低いものの、オッズの差が選定で有利に働いた。":p===other.probability&&o===other.odds?"両方とも同じで、既定の同点処理で選ばれた。":"的中見積もりは"+pHigher+"、オッズは"+oHigher+"。保存された選考結果では今回の組合せが上位だった。";
    return lead+reason;
  };
  const risks=horses.flatMap(n=>{const f=saved.get(n);if(!f?.modelExplanation)return [];return distinctFactors(f.modelExplanation.factors,false,2).map(x=>n+"番 "+f.horseName+"： "+factorEvidence(f,x));});
  const hasExplanations=horses.every(n=>Boolean(saved.get(n)?.modelExplanation));
  const selectionText=selection?[comparisonText(selection.sameType,'同じ券種の次点候補'),comparisonText(selection.otherType,'採用されなかった券種の最上位候補')].filter(Boolean).join(''):'';
  return head+'<p style="font-size:13px;line-height:1.75"><b>選ばれた理由：</b>'+esc(allSaved?"馬ごとの評価理由と、他の候補との比較を示します。":"当時の馬ごとの詳細な判断材料は残っていません。")+'</p>'+parts+(selectionText?'<p style="font-size:13px;line-height:1.75"><b>この組合せを選んだ理由：</b>'+esc(selectionText)+'</p>':'')+(risks.length?'<div style="font-size:13px;line-height:1.75"><b>不安材料</b>'+risks.map(x=>'<p>'+esc(x)+'</p>').join('')+'</div>':hasExplanations?'<p><b>不安材料：</b>比較馬に対する主なマイナス評価は確認されませんでした。</p>':'')+
    '<p style="font-size:13px;line-height:1.75"><b>配当と的中の見込み：</b>'+esc(balance)+'</p><details style="margin-top:8px"><summary>確定時の数値を確認</summary><p>この組合せが当たる推定確率：'+esc(probability)+'　JRA公式オッズ：'+esc(odds)+'</p></details>'+
    '<p style="font-size:11px;opacity:.8">戦績は予想時の記録です。比較結果は比較馬に依存し、各項目単独の因果効果ではありません。予測値は実際の的中率や利益を保証しません。</p><details><summary>比較の方法</summary><p>同じレースの比較馬に対するモデルの各決定木の出力差を、最初に判断が分かれた項目に割り当てています。上がり3ハロンの欠測には既定値を含みます。</p></details></article>';
}
