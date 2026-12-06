/** Fetch only identified missing official settlements. Retain every verified record.
 * No generated odds are ever used or saved, no D1 writes.
 */
import {readFile,mkdir,appendFile,writeFile} from "node:fs/promises";
import {getArchiveResultUrls,parseArchiveResultCnames} from "../src/v1/three-month-archive.js";
import {fetchJraPage,parseResultPage,pageLooksLikeResult} from "../src/v1/jra.js";
import {parseDesktopPayouts,parseDesktopResultRunners} from "../src/v1/three-month-desktop.js";
const year=String(process.env.RECOVERY_YEAR||"");
if(!/^20(1[6-9]|2[0-6])$/.test(year))throw Error("BAD_YEAR");
const targets=JSON.parse(await readFile("recovery-base/targets-"+year+".json","utf8"));
const seedUrls:Record<string,string>={
 "2024-02-24-nakayama-03":"https://www.jra.go.jp/JRADB/accessS.html?CNAME=pw01sde1006202402010320240224%2F71",
 "2024-02-24-nakayama-04":"https://www.jra.go.jp/JRADB/accessS.html?CNAME=pw01sde1006202402010420240224%2F26",
 "2024-02-24-nakayama-05":"https://www.jra.go.jp/JRADB/accessS.html?CNAME=pw01sde0106202402010520240224%2FFC",
 "2024-02-24-nakayama-06":"https://www.jra.go.jp/JRADB/accessS.html?CNAME=pw01sde1006202402010620240224%2F90",
 "2024-02-24-nakayama-08":"https://www.jra.go.jp/JRADB/accessS.html?CNAME=pw01sde1006202402010820240224%2FFA",
 "2024-02-24-nakayama-01":"https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1006202402010120240224%2F94"
};
for(const x of targets)if(seedUrls[x.raceId])x.resultUrl=seedUrls[x.raceId];
await mkdir("recovered-cash",{recursive:true});
const resultFile="recovered-cash/official-"+year+".jsonl";
const gapFile="recovered-cash/gaps-"+year+".json";
const venues=["","sapporo","hakodate","fukushima","niigata","tokyo","nakayama","chukyo","kyoto","hanshin","kokura"];
const types=["単勝","ワイド","馬連","馬単","3連複","3連単"];
function urlRaceId(url:string):string|null{
  try {
    const u=new URL(url);
    if(!["www.jra.go.jp","jra.jp","sp.jra.jp"].includes(u.hostname))return null;
    const c=u.searchParams.get("CNAME")||"";
    const m=c.match(/(?:pw|sw)01sde(?:10|01)(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(\d{8})/i);
    if(!m||!venues[Number(m[1])])return null;
    return m[6].slice(0,4)+"-"+m[6].slice(4,6)+"-"+m[6].slice(6,8)+"-"+venues[Number(m[1])]+"-"+m[5];
  }catch{return null;}
}
function canonical(bt:string,x:string){
 const hs=(String(x).match(/\d+/g)||[]).map(Number);
 const n=bt==="単勝"?1:bt.startsWith("3")?3:2;
 if(hs.length!==n||new Set(hs).size!==n||hs.some(h=>h<1||h>18))return null;
 if(["馬連","ワイド","3連複"].includes(bt))hs.sort((a,b)=>a-b);
 return hs.join("-");
}
function expected(results:any[]){
 const pos=new Map<number,number>();
 for(const x of results){const h=Number(x.horseNo),p=Number(x.finishPosition);if(h>=1&&h<=18&&p>=1&&p<=18)pos.set(h,p);}
 const first=[...pos.values()].sort((a,b)=>a-b).slice(0,3);
 if(first.length!==3||first[0]!==1)return null;
 const h=[...pos.keys()].filter(x=>pos.get(x)!<=first[2]);
 const out=Object.fromEntries(types.map(t=>[t,new Set<string>()]));
 for(const a of h)for(const b of h)for(const c of h){
   if(new Set([a,b,c]).size!==3||[a,b,c].some((x,i)=>pos.get(x)!==first[i]))continue;
   for(const [t,hs] of [["単勝",[a]],["馬連",[a,b]],["馬単",[a,b]],["3連複",[a,b,c]],["3連単",[a,b,c]],["ワイド",[a,b]],["ワイド",[a,c]],["ワイド",[b,c]]] as [string,number[]][]){
     out[t].add(canonical(t,hs.join("-"))!);
   }
 }
 if(!out["単勝"].size)return null;
 return Object.fromEntries(types.map(t=>[t,[...out[t]].sort()]));
}
function same(a:any,b:any){return types.every(t=>JSON.stringify([...(a?.[t]||[])].sort())===JSON.stringify([...(b?.[t]||[])].sort()));}
function delay(ms:number){return new Promise(r=>setTimeout(r,ms));}
let blocked=false,success=0,done=0;
const gaps:Record<string,string>={};
const monthGroups=new Map<string,any[]>();
for(const t of targets){const ym=t.raceId.slice(0,7).replace("-","");if(!monthGroups.has(ym))monthGroups.set(ym,[]);monthGroups.get(ym)!.push(t);}
async function one(t:any,url:string){
 if(urlRaceId(url)!==t.raceId)throw Error("URL_ID_MISMATCH");
 const page=await fetchJraPage(url);
 if(!pageLooksLikeResult(page.html))throw Error("NOT_OFFICIAL_RESULT");
 const p=parseResultPage(page.html,page.url);
 if(p.race.raceId!==t.raceId)throw Error("PAGE_RACE_ID_MISMATCH:"+p.race.raceId);
 const fromPage=expected(p.results);
 if(t.expected&&fromPage&&!same(t.expected,fromPage))throw Error("ARCHIVED_FINISH_ORDER_CONFLICT");
 const exp=t.expected||fromPage;
 if(!exp)throw Error("OFFICIAL_FINISH_ORDER_UNVERIFIED");
 // Two existing parsers, accepting only payout combinations proven to have won.
 // Conflicting yen values are a gap, never replaced with an estimate.
 const map=new Map<string,Set<number>>();
 for(const x of [...p.payouts,...parseDesktopPayouts(page.html)]){
   if(!types.includes(x.betType))continue;
   const c=canonical(x.betType,x.combination);const v=Number(x.payoutYen);
   if(!c||!exp[x.betType]?.includes(c)||!Number.isInteger(v)||v<=0)continue;
   const k=x.betType+":"+c;
   if(!map.has(k))map.set(k,new Set());
   map.get(k)!.add(v);
 }
 const payouts=[];
 for(const bt of types)for(const c of exp[bt]){
   const vals=map.get(bt+":"+c);
   if(!vals||vals.size!==1)throw Error("PAYOUT_MISSING_OR_CONFLICT:"+bt+":"+c);
   payouts.push({betType:bt,combination:c,payoutYen:[...vals][0]});
 }
 const runners=t.repairRunnerData?parseDesktopResultRunners(page.html).map(x=>({...x,winOdds:null,popularity:null})):undefined;
 if(t.repairRunnerData){
   if(!fromPage||!runners||runners.length<3||!p.results.every(x=>runners.some(r=>r.horseNo===x.horseNo)))throw Error("RUNNER_REPAIR_UNVERIFIED");
 }
 return {raceId:t.raceId,verified:true,race:p.race,payouts,results:t.repairRunnerData?p.results:undefined,runners,
   repairRunnerData:!!t.repairRunnerData,refundHorseNos:p.refundHorseNos,sourceUrl:url,source:"JRA_OFFICIAL_RESULT"};
}
for(const [ym,rows] of monthGroups){
 if(blocked){for(const t of rows)gaps[t.raceId]="SOURCE_ACCESS_LIMIT";continue;}
 let links=new Map<string,string>();
 // Reuse valid known URLs; only discover month links for missing URLs or after failure.
 if(rows.some(t=>!t.resultUrl||urlRaceId(t.resultUrl)!==t.raceId)){
   try{for(const u of await getArchiveResultUrls(ym)){const id=urlRaceId(u);if(id)links.set(id,u);}}
   catch(e){console.log("ARCHIVE_MONTH_GAP",ym,String(e));if(/BLOCKED_PAGE|ARCHIVE_BLOCKED|HTTP_429/i.test(String(e)))blocked=true;}
 }
 // Missing race links can also be found on a verified result page for the
 // same meeting, rather than inventing the signed checksum.
 const missing=rows.filter(t=>urlRaceId(t.resultUrl||"")!==t.raceId&&!links.has(t.raceId));
 for(const day of new Set(missing.map(x=>x.raceId.slice(0,-3)))){
   if(blocked)break;
   const candidate=rows.find(x=>x.raceId.slice(0,-3)===day&&urlRaceId(x.resultUrl||"")===x.raceId);
   const other=[...links].find(([id])=>id.slice(0,-3)===day);
   const url=candidate?.resultUrl||other?.[1];
   if(!url)continue;
   try{
     const page=await fetchJraPage(url);
     for(const c of parseArchiveResultCnames(page.html)){
       const u="https://www.jra.go.jp/JRADB/accessS.html?CNAME="+encodeURIComponent(c);
       const id=urlRaceId(u);if(id&&!links.has(id))links.set(id,u);
     }
   }catch(e){if(/BLOCKED_PAGE|HTTP_429/i.test(String(e)))blocked=true;}
 }
 const retryRows:any[]=[];
 async function pool(xs:any[],retry:boolean){
   let i=0;
   await Promise.all(Array.from({length:Math.min(3,xs.length)},async()=>{
     while(i<xs.length){
       const t=xs[i++];
       if(blocked){gaps[t.raceId]="SOURCE_ACCESS_LIMIT";continue;}
       const url=retry?(links.get(t.raceId)||t.resultUrl):(urlRaceId(t.resultUrl||"")===t.raceId?t.resultUrl:links.get(t.raceId));
       try{
         if(!url)throw Error("NO_VERIFIED_JRA_URL");
         const rec=await one(t,url);
         await appendFile(resultFile,JSON.stringify(rec)+"\n","utf8");success++;done++;
       }catch(e){
         const err=String(e);
         if(/BLOCKED_PAGE|HTTP_429|ACCESS_DENIED/i.test(err)){blocked=true;gaps[t.raceId]=err;done++;}
         else if(!retry)retryRows.push(t);
         else{gaps[t.raceId]=err;done++;}
       }
       if(done%100===0&&done>0)console.log("OFFICIAL_RECOVERY_PROGRESS",year,done,targets.length,success,Object.keys(gaps).length);
       await delay(350);
     }
   }));
 }
 await pool(rows,false);
 if(retryRows.length&&!blocked){
   if(!links.size){
     try{for(const u of await getArchiveResultUrls(ym)){const id=urlRaceId(u);if(id)links.set(id,u);}}
     catch(e){console.log("ARCHIVE_RETRY_GAP",ym,String(e));if(/BLOCKED_PAGE|ARCHIVE_BLOCKED|HTTP_429/i.test(String(e)))blocked=true;}
   }
   if(!blocked){await delay(1000);await pool(retryRows,true);}
   else for(const t of retryRows)gaps[t.raceId]="SOURCE_ACCESS_LIMIT";
 }else for(const t of retryRows)gaps[t.raceId]="SOURCE_ACCESS_LIMIT";
 await writeFile(gapFile,JSON.stringify(gaps,null,2));
 console.log("OFFICIAL_RECOVERY_MONTH",ym,rows.length,success,Object.keys(gaps).length);
}
await writeFile(gapFile,JSON.stringify(gaps,null,2));
await writeFile("recovered-cash/recovery-"+year+"-summary.json",JSON.stringify({year,requested:targets.length,recovered:success,missing:Object.keys(gaps).length,sourceAccessLimit:blocked,noSyntheticOdds:true},null,2));
console.log("OFFICIAL_RECOVERY_YEAR_DONE",year,targets.length,success,Object.keys(gaps).length);
