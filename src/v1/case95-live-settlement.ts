import type {Env} from "./types.js";
import {shouldRunOnJraRaceDay} from "./race-day-gate.js";

export const CASE95_LIVE_MODEL = "RT-20261208-CASE95-W12";
const MARKETS = ["単勝","ワイド","馬連","馬単","3連複","3連単"] as const;
type Ticket={betType:string;combination:string;stakeYen:number};
type Locked={modelId:string;raceId:string;basis:string;lockedAt:string;startAt:string;stakeYen:number;tickets:Ticket[]};
type Pay={betType:string;combination:string;payoutYen:number};
type Settlement={modelId:string;raceId:string;lockedAt:string;stakeYen:number;returnYen:number;settledAt:string;hit:boolean;ticketReturns:number[]};
export type Breakdown={returnYen:number;hit:boolean;ticketReturns:number[]};
type JoinRow={key:string;value:string;status:string;refunds:string|null;positions:string;betType:string|null;combination:string|null;payoutYen:number|null};
function canonical(bt:string,c:string):string{
  const nums=c.split("-").map(Number);
  if(nums.some(n=>!Number.isInteger(n)||n<1||n>18)||new Set(nums).size!==nums.length)return "";
  const size=bt==="単勝"?1:bt==="3連複"||bt==="3連単"?3:2;
  if(nums.length!==size)return "";
  return (["ワイド","馬連","3連複"].includes(bt)?nums.sort((a,b)=>a-b):nums).join("-");
}
export function case95Breakdown(locked:Locked,status:string,refunds:number[],pays:Pay[],positions:[number,number][]):Breakdown|null{
  if(locked.modelId!==CASE95_LIVE_MODEL||locked.basis!=="live_locked"||locked.stakeYen!==2000||
    !Number.isFinite(Date.parse(locked.lockedAt))||!Number.isFinite(Date.parse(locked.startAt))||
    Date.parse(locked.lockedAt)>Date.parse(locked.startAt)-900000||!Array.isArray(locked.tickets)||!locked.tickets.length||
    locked.tickets.some(t=>!MARKETS.includes(t.betType as typeof MARKETS[number])||!canonical(t.betType,t.combination)||
      !Number.isInteger(t.stakeYen)||t.stakeYen<100||t.stakeYen%100!==0)||
    locked.tickets.reduce((s,t)=>s+t.stakeYen,0)!==2000)return null;
  if(["cancelled","canceled"].includes(status))return {returnYen:2000,hit:false,ticketReturns:locked.tickets.map(t=>t.stakeYen)};
  if(status!=="finished"||!Array.isArray(refunds)||refunds.some(h=>!Number.isInteger(h)||h<1||h>18))return null;
  const byMarket=new Set<string>(),m=new Map<string,number>();
  for(const p of pays){
    if(!MARKETS.includes(p.betType as typeof MARKETS[number]))continue;
    const c=canonical(p.betType,p.combination);
    if(!c||!Number.isInteger(p.payoutYen)||p.payoutYen<=0)return null;
    const k=p.betType+":"+c;
    if(m.has(k)&&m.get(k)!==p.payoutYen)return null;
    m.set(k,p.payoutYen);byMarket.add(p.betType);
  }
  // Match every official winning combination, including dead heats, to the
  // completed result. An incomplete payout table must never count as a loss.
  const sorted=positions.map(x=>x[1]).sort((a,b)=>a-b).slice(0,3);
  if(sorted.length!==3||sorted[0]!==1||new Set(positions.map(x=>x[0])).size!==positions.length)return null;
  const expected=new Map<string,Set<string>>(MARKETS.map(bt=>[bt,new Set<string>()]));
  const add=(bt:string,hs:number[])=>expected.get(bt)!.add(canonical(bt,hs.join("-")));
  const eligible=positions.filter(x=>x[1]<=sorted[2]);
  for(const [a,pa] of eligible)for(const [b,pb] of eligible)for(const [d,pd] of eligible){
    if(new Set([a,b,d]).size!==3||pa!==sorted[0]||pb!==sorted[1]||pd!==sorted[2])continue;
    add("単勝",[a]);add("馬連",[a,b]);add("馬単",[a,b]);add("3連複",[a,b,d]);add("3連単",[a,b,d]);
    add("ワイド",[a,b]);add("ワイド",[a,d]);add("ワイド",[b,d]);
  }
  for(const bt of MARKETS){
    const want=expected.get(bt)!;
    const have=[...m.keys()].filter(k=>k.startsWith(bt+":")).map(k=>k.slice(bt.length+1));
    if(!want.size||have.length!==want.size||have.some(k=>!want.has(k)))return null;
  }
  let total=0,hit=false;const ticketReturns:number[]=[];
  for(const t of locked.tickets){
    if(t.combination.split("-").map(Number).some(n=>refunds.includes(n))){total+=t.stakeYen;ticketReturns.push(t.stakeYen);continue;}
    if(!byMarket.has(t.betType))return null;
    const paid=(m.get(t.betType+":"+canonical(t.betType,t.combination))??0)*(t.stakeYen/100);
    total+=paid;ticketReturns.push(paid);if(paid>0)hit=true;
  }
  return Number.isSafeInteger(total)&&total>=0?{returnYen:total,hit,ticketReturns}:null;
}
export function case95Return(locked:Locked,status:string,refunds:number[],pays:Pay[],positions:[number,number][]):number|null{
  return case95Breakdown(locked,status,refunds,pays,positions)?.returnYen??null;
}
export type Case95Day=[string,string,number,number,number,number];
/** Read only the immutable actual settlement records, joined to their pre-race lock.
 * The bounded indexed key range is also used to migrate old summary versions.
 * Reject corrupt records rather than presenting a partial result as complete. */
export async function readCase95SettledDays(db:D1Database,lower:string,today:string):Promise<Case95Day[]>{
  const rows=await db.prepare(`SELECT s.state_key AS key,s.state_value AS value,l.state_value AS locked
    FROM rt_system_state s LEFT JOIN rt_system_state l ON l.state_key='case95:locked:'||substr(s.state_key,16)
    WHERE s.state_key>=? AND s.state_key<? ORDER BY s.state_key LIMIT 10001`)
    .bind("case95:settled:"+lower+"-","case95:settled:"+today+"-~").all<{key:string;value:string;locked:string|null}>();
  if(rows.results.length>10000)throw Error("CASE95_ROI_SUMMARY_LIMIT");
  const groups=new Map<string,Case95Day>();
  for(const row of rows.results){
    const p=JSON.parse(row.value),l=JSON.parse(row.locked??"null");
    const dateMatch=/^(20\d{2}-\d{2}-\d{2})-(sapporo|hakodate|fukushima|niigata|tokyo|nakayama|chukyo|kyoto|hanshin|kokura)-\d{2}$/.exec(p.raceId??"");
    if(!dateMatch||row.key!=="case95:settled:"+p.raceId||!l||l.raceId!==p.raceId||l.modelId!==CASE95_LIVE_MODEL||l.basis!=="live_locked"||
      !Number.isFinite(Date.parse(l.startAt))||!Number.isFinite(Date.parse(l.lockedAt))||Date.parse(l.lockedAt)>Date.parse(l.startAt)-900000||
      p.modelId!==CASE95_LIVE_MODEL||p.lockedAt!==l.lockedAt||p.stakeYen!==2000||l.stakeYen!==2000||
      !Number.isSafeInteger(p.returnYen)||p.returnYen<0)throw Error("CASE95_INVALID_SETTLEMENT");
    const [,date,venue]=dateMatch,key=date+":"+venue;
    const day:Case95Day=groups.get(key)??[date,venue,0,0,0,0];
    day[2]++;day[3]+=p.stakeYen;day[4]+=p.returnYen;day[5]+=p.hit===true?1:0;groups.set(key,day);
  }
  return [...groups.values()];
}
export async function settleCase95IfDue(env:Env,now=new Date(),raceDayCheck=shouldRunOnJraRaceDay):Promise<number>{
  // Reuse the existing 5-minute public Worker, with a bounded current-day pass.
  // The evening pass also recovers the preceding seven days.
  const jst=new Date(now.getTime()+9*3600000);
  const minute=jst.getUTCHours()*60+jst.getUTCMinutes();
  const evening=minute===19*60+5;
  if(!evening&&(minute<9*60+30||minute>18*60+30||minute%5!==0))return 0;
  const today=jst.toISOString().slice(0,10);
  if(today<"2026-12-12")return 0;
  if(!evening&&!(await raceDayCheck(now)).shouldRun)return 0;
  const lower=evening?new Date(jst.getTime()-7*86400000).toISOString().slice(0,10):today;
  const a="case95:locked:"+lower+"-",b="case95:locked:"+today+"-~";
  // Single bounded indexed range, joined by primary keys. No old-model writes.
  const q=await env.DB.prepare(`WITH pending AS (
    SELECT l.state_key AS key,l.state_value AS value
    FROM rt_system_state l
    LEFT JOIN rt_system_state s ON s.state_key='case95:settled:'||substr(l.state_key,15)
    WHERE l.state_key>=? AND l.state_key<? AND s.state_key IS NULL
    ORDER BY l.state_key LIMIT 300)
    SELECT l.key,l.value,r.status,r.refund_horse_nos_json AS refunds,
      (SELECT json_group_array(json_array(z.horse_no,z.finish_position)) FROM rt_results z WHERE z.race_id=r.race_id AND z.finish_position BETWEEN 1 AND 3) AS positions,
      p.bet_type AS betType,p.combination,p.payout_yen AS payoutYen
    FROM pending l JOIN rt_races r ON r.race_id=substr(l.key,15)
    LEFT JOIN rt_payouts p ON p.race_id=r.race_id
    WHERE r.status IN ('finished','cancelled','canceled')
    ORDER BY l.key LIMIT 10000`).bind(a,b).all<JoinRow>();
  if(q.results.length>=10000)throw new Error("CASE95_SETTLEMENT_READ_CAP");
  const groups=new Map<string,JoinRow[]>();
  for(const r of q.results){const rows=groups.get(r.key)??[];rows.push(r);groups.set(r.key,rows);}
  const stmts:D1PreparedStatement[]=[];
  for(const [key,rows] of groups){
    try{
      const locked=JSON.parse(rows[0].value) as Locked;
      if(key!=="case95:locked:"+locked.raceId)continue;
      const refunds=JSON.parse(rows[0].refunds??"[]") as number[];
      const pays=rows.filter(r=>r.betType!==null&&r.combination!==null&&r.payoutYen!==null)
        .map(r=>({betType:r.betType!,combination:r.combination!,payoutYen:r.payoutYen!}));
      const ret=case95Breakdown(locked,rows[0].status,refunds,pays,JSON.parse(rows[0].positions??"[]"));
      if(ret===null)continue;
      const record:Settlement={modelId:CASE95_LIVE_MODEL,raceId:locked.raceId,lockedAt:locked.lockedAt,
        stakeYen:locked.stakeYen,...ret,settledAt:now.toISOString()};
      stmts.push(env.DB.prepare("INSERT INTO rt_system_state(state_key,state_value,updated_at) VALUES(?,?,CURRENT_TIMESTAMP) ON CONFLICT(state_key) DO NOTHING")
        .bind("case95:settled:"+locked.raceId,JSON.stringify(record)));
    }catch{continue;}
  }
  for(let i=0;i<stmts.length;i+=40)await env.DB.batch(stmts.slice(i,i+40));
  // Persist one compact per-date/venue ledger; only read today's settled
  // records during live hours and the recent seven-day range at reconciliation.
  // Legacy summary migration scans the independent settlement keys once only.
  if(!stmts.length&&!evening)return 0;
  const prior=await env.DB.prepare("SELECT state_value AS value FROM rt_system_state WHERE state_key=?").bind("case95:summary").first<{value:string}>();
  const saved=prior?JSON.parse(prior.value):null;
  const valid=saved?.modelId===CASE95_LIVE_MODEL&&saved.version===2&&Array.isArray(saved.days);
  const days:Case95Day[]=valid?saved.days.filter((d:Case95Day)=>d[0]<lower):[];
  days.push(...await readCase95SettledDays(env.DB,valid?lower:"2026-12-12",today));
  if(days.length>12000)throw new Error("CASE95_DAY_SUMMARY_LIMIT");
  const totals=days.reduce((a,r)=>({n:a.n+r[2],stake:a.stake+r[3],payout:a.payout+r[4]}),{n:0,stake:0,payout:0});
  await env.DB.prepare("INSERT INTO rt_system_state(state_key,state_value,updated_at) VALUES(?,?,CURRENT_TIMESTAMP) ON CONFLICT(state_key) DO UPDATE SET state_value=excluded.state_value,updated_at=CURRENT_TIMESTAMP").bind("case95:summary",JSON.stringify({...totals,version:2,days,modelId:CASE95_LIVE_MODEL,asOf:now.toISOString()})).run();
  return stmts.length;
}
