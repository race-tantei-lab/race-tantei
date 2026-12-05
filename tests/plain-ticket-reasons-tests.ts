import { strict as assert } from "node:assert";
import { loadCompletedModelRuntime } from "../src/v1/completed-model-runtime.js";
import { renderPlainTicketReason,type TicketHorseReasonFact } from "../src/v1/plain-ticket-reasons.js";
import { buildTicketReasonFacts,type CompletedFeatureState } from "../src/v1/completed-feature-runtime.js";
const horse:TicketHorseReasonFact={horseNo:2,horseName:"<テスト馬>",jockey:"試験騎手",modelRank:2,fieldSize:12,recentStarts:3,recentTop3:2,lastTop3:true,lastDate:"2026-11-14",lastDistance:1400,lastSurface:"芝",surface:"芝",distance:1600,venue:"中山",total:[7,1,3],sameSurface:[7,1,3],sameDistance:[2,0,1],sameVenue:[3,1,2],pair:[3,1,2]};
const ticket={betType:"馬単",combination:"2-4",horses:[2,4],predictedProbability:.12,officialOdds:12};
const runners=[{horseNo:2,horseName:"<テスト馬>"},{horseNo:4,horseName:"相手"}];
const html=renderPlainTicketReason(ticket,runners,{version:1,horses:[horse,{...horse,horseNo:4,horseName:"相手",modelRank:4,recentStarts:0,lastTop3:null}]});
assert.ok(html.includes("12頭中2番手"));assert.ok(html.includes("直近3走では2回3着以内"));assert.ok(html.includes("同じ距離帯は2戦1回3着以内"));assert.ok(html.includes("中山競馬場は3戦2回3着以内"));assert.ok(html.includes("試験騎手騎手とのコンビ")||html.includes("試験騎手とのコンビ"));assert.ok(html.includes("延長"));assert.ok(html.includes("1着")&&html.includes("2着"));assert.ok(!html.includes("の順で入ると的中します"));assert.ok(html.includes("勝率0.0%"));assert.ok(html.includes("3着内率50.0%"));assert.ok(html.includes("&lt;テスト馬&gt;")&&!html.includes("<テスト馬>"));
assert.ok(!html.includes("買い目の評価点"));assert.ok(renderPlainTicketReason(ticket,runners).includes("未保存"));assert.ok(!renderPlainTicketReason(ticket,runners).includes("直近3走"));
assert.ok(renderPlainTicketReason(ticket,runners,null,false).includes("後から再計算"));
const st:CompletedFeatureState={generation:"test",throughDate:"2026-11-27",horseHist:new Map([["テスト馬",[{date:"2026-11-14",finishPct:.9,final3fPct:.8,speedMps:15,top3:1,distance:1400,surface:"芝"}]]]),horseTotal:new Map([["テスト馬",[2,0,1]]]),horseSurface:new Map([["テスト馬\u0001芝",[2,0,1]]]),horseDist:new Map([["テスト馬\u00012",[2,0,1]]]),horseVenue:new Map([["テスト馬\u0001中山",[2,0,1]]]),jockey:new Map(),trainer:new Map(),pair:new Map([["テスト馬\u0001試験",[2,0,1]]])};
const facts=buildTicketReasonFacts(st,{raceId:"r",venue:"中山",distanceM:1600,surface:"芝"} as any,[{horseNo:2,horseName:"テスト馬",jockey:"試験"},{horseNo:4,horseName:"相手"}] as any,[.6,.4],[2]);
assert.equal(facts.horses.length,1);assert.equal(facts.horses[0].modelRank,1);assert.deepEqual(facts.horses[0].sameDistance,[2,0,1]);assert.equal(facts.horses[0].recentTop3,1);
assert.equal(facts.horses[0].recentFive?.starts,1);assert.equal(facts.horses[0].recentFive?.wins,0);assert.equal(facts.horses[0].fieldComparison?.experienced,0);assert.equal(facts.horses[0].distanceBand,"1600〜1999m");
const wide=renderPlainTicketReason({...ticket,betType:"ワイド"},runners,{version:1,horses:[{...horse,trackCondition:"重",recentFive:{starts:5,top3:4,wins:2,top3LastThree:2,avgFinishPct:.8,avgFinal3fPct:.7,avgSpeedMps:16},fieldComparison:{experienced:10,avgTop3Rate:.25,avgFinishPct:.5,avgFinal3fPct:.5}},{...horse,horseNo:4}]});
assert.ok(wide.includes("直近5走で2勝"));assert.ok(wide.includes("25.0%"));assert.ok(wide.includes("今回の馬場状態は重"));assert.ok(!wide.includes("全て3着以内に入ると的中します"));assert.ok(wide.includes("モデル入力にありません"));
const explained={...horse,modelExplanation:{referenceName:"比較馬",referenceNo:7,referenceRank:6,actualProbability:.4,referenceProbability:.2,factors:[{label:"同距離帯の勝率",actual:"40%",reference:"10%",effect:.7},{label:"斤量",actual:"58kg",reference:"54kg",effect:-.1}]}};
const reason=renderPlainTicketReason(ticket,runners,{version:1,horses:[explained,{...horse,horseNo:4}],selectionComparisons:[{betType:"馬単",combination:"2-4",sameType:{betType:"馬単",combination:"4-2",probability:.09,odds:15}}]});
assert.ok(reason.includes("同じ券種の次点候補"));assert.ok(reason.includes("4-2"));
assert.ok(reason.includes("同距離帯の勝率は40%"));assert.ok(reason.includes("評価を下げた主な判断分岐"));assert.ok(reason.includes("斤量は58kg"));assert.ok(reason.includes("比較馬"));assert.ok(reason.includes("個別項目単独の因果効果ではありません"));
// Two-tree fixture: tree 1 splits feature 0; tree 2 splits feature 1.
// Exact path differences must sum to the unchanged model log-odds difference.
const buf=new ArrayBuffer(40+8+6*24), dv=new DataView(buf);
for(let i=0;i<8;i++)dv.setUint8(i,"RTLMOD01".charCodeAt(i));
dv.setUint32(8,1,true);dv.setUint32(12,2,true);dv.setUint32(16,2,true);dv.setUint32(20,6,true);dv.setFloat64(24,1,true);dv.setUint32(40,0,true);dv.setUint32(44,3,true);
function fixtureNode(i:number,type:number,f:number,l:number,r:number,v:number){const o=48+i*24;dv.setUint8(o,type);dv.setUint8(o+1,f);dv.setInt32(o+4,l,true);dv.setInt32(o+8,r,true);dv.setFloat64(o+12,v,true);}
fixtureNode(0,0,0,1,2,.5);fixtureNode(1,1,0,0,0,-.4);fixtureNode(2,1,0,0,0,.7);
fixtureNode(3,0,1,4,5,.5);fixtureNode(4,1,0,0,0,.3);fixtureNode(5,1,0,0,0,-.2);
const model=loadCompletedModelRuntime(buf), actual=[1,1], reference=[0,0];
const before=model.predict(actual), baseline=model.predict(reference), explanation=model.explainAgainst!(actual,reference);
assert.ok(Math.abs(explanation.contributions[0]-1.1)<1e-12);assert.ok(Math.abs(explanation.contributions[1]+.5)<1e-12);
const logit=(v:number)=>Math.log(v/(1-v));
assert.ok(Math.abs(explanation.difference-(logit(before)-logit(baseline)))<1e-12);
const ta=model.predictWithLeaves!(actual), tr=model.predictWithLeaves!(reference);
assert.equal(ta.probability,before);assert.equal(tr.probability,baseline);
assert.deepEqual(model.explainAgainst!(actual,reference,ta.leaves,tr.leaves),explanation);
assert.equal(model.predict(actual),before);assert.equal(model.explainAgainst!(actual,actual).difference,0);
console.log("PLAIN_TICKET_REASONS_OK");
