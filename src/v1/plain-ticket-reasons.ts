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
function modelParagraph(f:TicketHorseReasonFact):string {
  const e=f.modelExplanation;if(!e)return '当時のモデルの判断要因は未保存です。';
  const good=e.factors.filter(x=>x.effect>0).slice(0,3),bad=e.factors.filter(x=>x.effect<0).slice(0,2);
  const describe=(x:typeof e.factors[number])=>x.label+'は'+x.actual+'（比較馬：'+x.reference+'）';
  const lines=['同じレースの比較馬（'+e.referenceNo+'番 '+e.referenceName+'、モデル'+e.referenceRank+'位）と比べ、'];
  lines.push(good.length?'モデルの評価を押し上げた主な判断分岐は、'+good.map(describe).join('、')+'。':'評価を押し上げた判断分岐は確認できませんでした。');
  if(bad.length)lines.push('一方、評価を下げた主な判断分岐は、'+bad.map(describe).join('、')+'。');
  lines.push('実際のモデルの各決定木を比較し、最初に判断が分かれた項目にその木の出力差を割り当てています。複数条件の組合せを含むため、個別項目単独の因果効果ではありません。');
  return lines.join('');
}
function horseParagraph(f:TicketHorseReasonFact):string {
  const lines:string[]=[modelParagraph(f)];
  const r=f.recentFive, c=f.fieldComparison;
  if(r&&r.starts>0){
    const pct=(n:number)=>(n*100).toFixed(1)+"%";
    lines.push("直近"+r.starts+"走で"+r.wins+"勝、3着以内"+r.top3+"回（"+pct(r.top3/r.starts)+"）。");
    if(c&&c.experienced>0){
      const diff=(v:number,base:number)=>v===base?"と同じ":v>base?"を上回る":"を下回る";
      lines.push("今回の他の出走馬のうち近走記録がある"+c.experienced+"頭の平均3着内率"+pct(c.avgTop3Rate)+diff(r.top3/r.starts,c.avgTop3Rate)+"。");
      lines.push("近走の着順の相対的位置は"+pct(r.avgFinishPct)+"（他馬平均"+pct(c.avgFinishPct)+"）、上がり3ハロンの相対順位指標は"+pct(r.avgFinal3fPct)+"（他馬平均"+pct(c.avgFinal3fPct)+"）。いずれも高いほど上位。上がりの欠測にはモデルの既定値を含みます。");
    }
  }
  if(f.recentStarts>0){
    lines.push("直近"+f.recentStarts+"走では"+f.recentTop3+"回3着以内"+(f.lastTop3===true?"で、前走も3着以内":f.lastTop3===false?"。前走は3着外":"")+"。");
    if(f.lastSurface&&f.lastDistance&&f.lastSurface!==f.surface)lines.push("前走は"+f.lastSurface+f.lastDistance+"mで、今回は"+f.surface+"に替わります。");
    else if(f.lastDistance&&f.distance&&f.lastDistance!==f.distance)lines.push("前走の"+f.lastDistance+"mから今回は"+f.distance+"mに"+(f.distance>f.lastDistance?"延長":"短縮")+"。");
  }else lines.push("予想時に保存されていた近走成績がなく、戦績面の判断材料は限られています。");
  const conditions=[stats("同じ走路（"+f.surface+"）",f.sameSurface),stats("同じ距離帯"+(f.distanceBand?"（"+f.distanceBand+"）":""),f.sameDistance),stats(f.venue+"競馬場",f.sameVenue),stats(f.jockey?f.jockey+"騎手とのコンビ":"同じ騎手とのコンビ",f.pair)].filter((x):x is string=>Boolean(x));
  if(conditions.length)lines.push(conditions.join("、")+"。");
  else if(f.recentStarts>0)lines.push("今回の条件・騎手との過去実績は保存データから確認できません。");
  if(f.jockeyTotal){const j=stats(f.jockey+"騎手の全体実績",f.jockeyTotal);if(j)lines.push(j+"。");}
  if(f.trackCondition)lines.push("今回の馬場状態は"+f.trackCondition+"。脚質別の統計はモデル入力にありません。");
  if(Number.isInteger(f.modelRank)&&Number.isInteger(f.fieldSize)&&f.modelRank>0&&f.modelRank<=f.fieldSize)lines.push("参考：モデル内の評価順位は"+f.fieldSize+"頭中"+f.modelRank+"番手。");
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
  const selection=facts?.selectionComparisons?.find(x=>x.betType===bt&&x.combination===combo);
  const comparisonText=(other:ComparisonTicket|undefined,label:string)=>{
    if(!other||!Number.isFinite(p)||!Number.isFinite(o))return '';
    const pHigher=p>other.probability?'高く':p<other.probability?'低く':'同じで';
    const oHigher=o>other.odds?'高い':o<other.odds?'低い':'同じ';
    return label+'（'+other.betType+' '+other.combination+'、モデルの的中見積もり'+(100*other.probability).toFixed(1)+'%、'+other.odds.toFixed(1)+'倍）に比べ、この組合せは的中見積もりが'+pHigher+'、オッズは'+oHigher+'。現行の選定規則は配当の高さだけでなく的中見積もりをより重視しており、この候補が上位になりました。';
  };
  const selectionText=selection?[comparisonText(selection.sameType,'同じ券種の次点候補'),comparisonText(selection.otherType,'採用されなかった券種の最上位候補')].filter(Boolean).join(''):'';
  return head+'<p style="font-size:13px;line-height:1.75"><b>選ばれた理由：</b>'+esc(allSaved?"各馬のモデル内の判断分岐と、予想時の実績を示します。買い目自体は馬の評価と確定時の公式オッズから選定されています。":"当時の馬ごとの詳細な判断材料は残っていません。")+'</p>'+parts+(selectionText?'<p style="font-size:13px;line-height:1.75"><b>他の買い目と比較した理由：</b>'+esc(selectionText)+'</p>':'')+
    '<p style="font-size:13px;line-height:1.75"><b>配当と的中の見込み：</b>'+esc(balance)+'</p><details style="margin-top:8px"><summary>確定時の数値を確認</summary><p>この組合せが当たる推定確率：'+esc(probability)+'　JRA公式オッズ：'+esc(odds)+'</p></details>'+
    '<p style="font-size:11px;opacity:.8">戦績は保存データ内の記録です。モデルの判断分岐の比較は特定の比較馬に依存します。予測値は実際の的中率や利益を保証しません。</p></article>';
}
