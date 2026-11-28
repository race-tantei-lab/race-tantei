#!/usr/bin/env python3
from __future__ import annotations
import collections, copy, datetime as dt, gzip, importlib.util, itertools, json, math, os, pathlib, sys, urllib.request
import lightgbm as lgb
import numpy as np

ROOT=pathlib.Path(__file__).resolve().parents[1]
ODDS_PATH=ROOT/"artifacts"/"selected-historical-official-odds.jsonl.gz"
OUT=ROOT/"artifacts"/"original-4317-full-replay.json"
START="2026-08-10"; END="2026-11-28"; HISTORY_START="2026-08-10"
ACCOUNT=os.environ["CLOUDFLARE_ACCOUNT_ID"]; DB=os.environ["CLOUDFLARE_D1_DATABASE_ID"]; TOKEN=os.environ["CLOUDFLARE_API_TOKEN"]
URL=f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/d1/database/{DB}/query"

rows_read=0
def q(sql,params=None):
    global rows_read
    if rows_read>=150000: raise RuntimeError("READ_BUDGET_LIMIT")
    body=json.dumps({"sql":sql,"params":params or []},ensure_ascii=False).encode()
    req=urllib.request.Request(URL,data=body,method="POST",headers={"Authorization":f"Bearer {TOKEN}","Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=120) as r: out=json.loads(r.read().decode())
    if not out.get("success"): raise RuntimeError(out)
    z=out.get("result") or []
    rows_read+=sum(int((x.get("meta") or {}).get("rows_read",0)) for x in z)
    if rows_read>150000: raise RuntimeError(f"READ_BUDGET_LIMIT:{rows_read}")
    return (z[0].get("results") or []) if z else []

class Collector:
    @staticmethod
    def d1_query(sql,params=None): return q(sql,params)

def load(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    if spec is None or spec.loader is None: raise RuntimeError(path)
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m


core=load(ROOT/"scripts"/"ten-year-production-core.py","cmp_core")
cfg=core.load_config(); features=list(cfg["runnerProbabilityModel"]["features"])
booster=lgb.Booster(model_file=str(core.MODEL_PATH))
import hashlib
assert hashlib.sha256(core.MODEL_PATH.read_bytes()).hexdigest()=="63e35910123b6b187b6f29a6036e2362a6a6f1fd15e331525dd5e323ada453a5"
assert booster.num_feature()==56
exact_state=core.load_feature_state()
assert exact_state["throughDate"]=="2026-08-09"
selection=json.loads((ROOT/"analysis-results"/"fixed-oos-five-races-per-venue-day.json").read_text())
selected_all=set(selection["races"])
odds_art={}
with gzip.open(ODDS_PATH,"rt",encoding="utf-8") as fh:
    for line in fh:
        if line.strip():
            x=json.loads(line); odds_art[str(x["raceId"])]=x
bundles=core.bundles_from_d1(Collector,"race_date>=? AND race_date<=?",[START,END])
by_date=collections.defaultdict(list)
for b in bundles: by_date[str(b["race"]["raceDate"])].append(b)
refund_rows=q("SELECT race_id AS raceId,refund_horse_nos_json AS refunds FROM rt_races WHERE race_date>=? AND race_date<=?",[START,END])
refunds={}
for x in refund_rows:
    refunds[str(x["raceId"])]=set(int(v) for v in json.loads(x.get("refunds") or "[]"))
actual={}
for off in range(0,len(selected_all),40):
    ids=sorted(selected_all)[off:off+40]; ph=",".join("?" for _ in ids)
    for row in q(f"""SELECT race_id AS raceId,COUNT(*) AS n,SUM(CASE WHEN settlement_status='settled' THEN 1 ELSE 0 END) AS settled,SUM(stake_yen) AS stake,SUM(return_yen) AS paid FROM rt_public_bets WHERE race_id IN ({ph}) AND source_prediction_id=-2 AND course='ライト' GROUP BY race_id""",ids):
        if int(row["n"])==2 and int(row["settled"])==2 and int(row["stake"])==2000:
            actual[str(row["raceId"])]=int(row["paid"] or 0)
BET_ORDER=("単勝","ワイド","馬連","馬単","3連複","3連単")

def odd_value(v):
    if isinstance(v,list):
        z=[float(x) for x in v if x is not None]; return sum(z)/len(z) if z else None
    try:return float(v)
    except:return None

def odds_map(x):
    horses=[int(v) for v in x["horses"]]; rid=str(x["raceId"]); out={}
    for h,v in zip(horses,x["win"]):
        o=odd_value(v)
        if o and o>0: out[(rid,"単勝",str(h))]=o
    pairs=list(itertools.combinations(horses,2))
    for key,bt in (("wide","ワイド"),("umaren","馬連")):
        for p,v in zip(pairs,x[key]):
            o=odd_value(v)
            if o and o>0: out[(rid,bt,"-".join(map(str,sorted(p))))]=o
    exactas=list(itertools.permutations(horses,2))
    for p,v in zip(exactas,x["umatan"]):
        o=odd_value(v)
        if o and o>0: out[(rid,"馬単","-".join(map(str,p)))]=o
    trios=list(itertools.combinations(horses,3))
    for p,v in zip(trios,x["trio"]):
        o=odd_value(v)
        if o and o>0: out[(rid,"3連複","-".join(map(str,sorted(p))))]=o
    tris=list(itertools.permutations(horses,3))
    for p,v in zip(tris,x["trifecta"]):
        o=odd_value(v)
        if o and o>0: out[(rid,"3連単","-".join(map(str,p)))]=o
    return out

def combo_positions(kind,n):
    if kind=='単勝': return ((i,) for i in range(n))
    if kind in ('ワイド','馬連'): return itertools.combinations(range(n),2)
    if kind=='馬単': return itertools.permutations(range(n),2)
    if kind=='3連複': return itertools.combinations(range(n),3)
    if kind=='3連単': return itertools.permutations(range(n),3)
    raise RuntimeError(f'UNKNOWN_BET_TYPE:{kind}')


def combo_text(kind,pos,horse_nos):
    vals=[horse_nos[i] for i in pos]
    if kind in ('ワイド','馬連','3連複'): vals=sorted(vals)
    return '-'.join(str(x) for x in vals)


def choose_two(core,rid,runners,w,odds):
    horse_nos=[int(r['horseNo']) for r in runners];n=len(runners);by_type=[]
    for bt in BET_ORDER:
        candidates=[]
        for pos in combo_positions(bt,n):
            combo=combo_text(bt,pos,horse_nos);odd=odds.get((rid,bt,combo))
            if odd is None: continue
            p=float(core.combination_probability(bt,pos,w))
            if not math.isfinite(p) or p<=0: continue
            candidates.append({'betType':bt,'combination':combo,'horses':[horse_nos[i] for i in pos],'predictedProbability':p,'officialOdds':odd,'valueProduct':p*odd})
        if not candidates: raise RuntimeError(f'OFFICIAL_ODDS_MISSING_BET_TYPE:{rid}:{bt}')
        candidates.sort(key=lambda x:(-x['valueProduct'],x['officialOdds'],x['combination']))
        retained=candidates[:5]
        for x in retained:x['score']=math.log(x['predictedProbability'])+0.4*math.log(x['officialOdds'])
        retained.sort(key=lambda x:(-x['score'],-x['predictedProbability'],x['combination']))
        by_type.append(retained[0])
    by_type.sort(key=lambda x:(-x['score'],BET_ORDER.index(x['betType']),x['combination']))
    chosen=[]
    for x in by_type:
        if all(y['betType']!=x['betType'] for y in chosen): chosen.append(x)
        if len(chosen)==2: break
    if len(chosen)!=2 or len({x['betType'] for x in chosen})!=2: raise RuntimeError(f'CANONICAL_TWO_DISTINCT_TYPES_FAILED:{rid}')
    return chosen


def canon(bt,c):
    nums=[int(x) for x in str(c).replace("→","-").split("-") if x.strip().isdigit()]
    if bt in ("ワイド","馬連","3連複"): nums.sort()
    return "-".join(map(str,nums))

def settle(bundle,tickets):
    pays={(str(x["betType"]),canon(str(x["betType"]),x["combination"])):int(x["payoutYen"]) for x in bundle.get("payouts",[]) if x.get("payoutYen") is not None}
    ref=refunds.get(str(bundle["race"]["raceId"]),set()); total=0
    for t in tickets:
        hs={int(x) for x in str(t["combination"]).split("-")}
        total += 1000 if hs & ref else pays.get((str(t["betType"]),canon(str(t["betType"]),t["combination"])),0)*10
    return total

def model_weights(state,b):
    runners=[r for r in b.get("runners",[]) if (r.get("runnerStatus") or "active")=="active"];runners.sort(key=lambda r:int(r["horseNo"]))
    if len(runners)<3: raise RuntimeError("TOO_FEW_RUNNERS")
    rows=[core.ml_feature_row(state,b["race"],r,len(runners)) for r in runners]
    x=np.asarray([[float(row[f]) for f in features] for row in rows],dtype=np.float64)
    raw=np.asarray(booster.predict(x),dtype=np.float64)
    if raw.shape!=(len(runners),) or not np.all(np.isfinite(raw)) or np.any(raw<=0): raise RuntimeError("MODEL_INVALID")
    return runners,raw/raw.sum()


rows=[]; excluded=[]
for date in sorted(by_date):
    day=by_date[date]
    for b in day:
        rid=str(b["race"]["raceId"])
        if rid not in selected_all: continue
        try:
            if rid not in odds_art: raise ValueError("official_odds_missing")
            if not b.get("results") or not b.get("payouts"): raise ValueError("results_missing")
            art=odds_art[rid]
            if any(art["present"][k]!=art["expected"][k] for k in art["expected"]): raise ValueError("incomplete_official_odds")
            er,ew=model_weights(exact_state,b)
            if set(int(x["horseNo"]) for x in er)!=set(art["horses"]): raise ValueError("runner_identity_mismatch")
            tickets=choose_two(core,rid,er,ew,odds_map(art))
            ret=settle(b,tickets)
            rows.append({"date":date,"raceId":rid,"returnYen":ret,"actualYen":actual.get(rid),"tickets":[[t["betType"],t["combination"]] for t in tickets]})
        except Exception as e:
            excluded.append({"raceId":rid,"reason":str(e)})
    core.update_feature_state_for_date(exact_state,day)
    exact_state["throughDate"]=date
def totals(rr,key):
    paid=[x[key] for x in rr if x.get(key) is not None]
    n=len(paid);stake=n*2000;ret=sum(paid)
    return {"races":n,"stakeYen":stake,"returnYen":ret,"roiPct":100*ret/stake if stake else None,"profitYen":ret-stake}
overlap=[x for x in rows if x["actualYen"] is not None]
month={}
for m in sorted({x["date"][:7] for x in rows}):
    rr=[x for x in rows if x["date"].startswith(m)]
    month[m]={"original":totals(rr,"returnYen"),"actual":totals(rr,"actualYen")}
meta=json.loads((ROOT/"artifacts"/"forward-selection-meta.json").read_text())
report={"window":[START,END],"selection":meta,"eligible":len(selected_all),"compared":len(rows),"missing":sorted(selected_all-{x["raceId"] for x in rows}),"excluded":excluded,"original":totals(rows,"returnYen"),"originalSameActualRaces":totals(overlap,"returnYen"),"actualSameRaces":totals(overlap,"actualYen"),"byMonth":month,"rowsRead":rows_read,"oddsBasis":"JRA final official historical odds, not T15","rows":rows}
OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
print("ORIGINAL_4317_REPLAY "+json.dumps({k:v for k,v in report.items() if k not in ("rows","missing","excluded")},ensure_ascii=False))
print("EXCLUDED "+json.dumps(excluded,ensure_ascii=False))
