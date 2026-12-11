#!/usr/bin/env python3
"""Read-only Case95 feature bridge. Restore original research history first.
Never writes production D1, never uses current-date results, never changes weights.
"""
import argparse, ast, collections, copy, datetime as dt, hashlib, importlib.util
import json, os, re, sys, urllib.request
from pathlib import Path
import numpy as np

def require(ok, msg):
    if not ok: raise ValueError(msg)

def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m

def patched_builder(fn, target, mechanism):
    # Only remove the historical outcome-required guard for today's upcoming
    # runners, and relax the retrospective count assertion. Every feature
    # formula and history-update expression is compiled from the archived code.
    import inspect, textwrap
    src=textwrap.dedent(inspect.getsource(fn))
    tree=ast.parse(src)
    guard=0;count=0
    for node in ast.walk(tree):
        if isinstance(node,ast.BoolOp) and isinstance(node.op,ast.Or):
            for i,v in enumerate(node.values):
                if ast.dump(v)==ast.dump(ast.parse("not any(prior.num(x.get('finishPosition'))==1 for x in results.values())",mode="eval").body):
                    node.values[i]=ast.BoolOp(op=ast.And(),values=[
                        ast.Compare(left=ast.Name(id="date",ctx=ast.Load()),ops=[ast.NotEq()],
                                    comparators=[ast.Constant(target)]),v])
                    guard+=1
        if mechanism and isinstance(node,ast.Assert) and ast.unparse(node.test)=="len(ids) == len(universe) == 35682":
            node.test=ast.parse("len(ids) == len(universe)",mode="eval").body;count+=1
    require(guard==1 and count==int(mechanism),"ARCHIVED_BUILDER_STRUCTURE_CHANGED")
    env=dict(fn.__globals__)
    exec(compile(ast.fix_missing_locations(tree),inspect.getsourcefile(fn),"exec"),env)
    return env[fn.__name__]

def read_d1(lo,hi):
    account=os.environ["CLOUDFLARE_ACCOUNT_ID"];db=os.environ["CLOUDFLARE_D1_DATABASE_ID"]
    token=os.environ["CLOUDFLARE_API_TOKEN"];total=0
    url=f"https://api.cloudflare.com/client/v4/accounts/{account}/d1/database/{db}/query"
    def select(sql,params,cap):
        nonlocal total
        require(sql.lstrip().upper().startswith("SELECT "),"READ_ONLY")
        q=urllib.request.Request(url,data=json.dumps({"sql":sql,"params":params}).encode(),
                headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},method="POST")
        with urllib.request.urlopen(q,timeout=45) as f: r=json.load(f)
        require(r.get("success"),"D1_READ_FAILED")
        p=r["result"][0];rows=p.get("results",[])
        total+=p.get("meta",{}).get("rows_read",0)
        require(len(rows)<cap and total<=30000,"READ_BOUND")
        return rows
    today=hi
    rr=[];prior=[]
    start=dt.date.fromisoformat(lo);end=dt.date.fromisoformat(hi)
    while start<end:
        stop=min(start+dt.timedelta(days=7),end)
        a,b=start.isoformat(),stop.isoformat()
        rr+=select("""SELECT race_id AS raceId,race_date AS raceDate,venue,meeting_no AS meetingNo,
        meeting_day AS meetingDay,race_no AS raceNo,status,race_name AS raceName,conditions,surface,
        distance_m AS distanceM,weather,track_condition AS trackCondition,direction,
        start_time_jst AS startTimeJst,refund_horse_nos_json AS refunds
        FROM rt_races WHERE race_id>=? AND race_id<? ORDER BY race_id LIMIT 400""",
        [a+"-",b+"-"],400)
        prior+=select("""SELECT u.race_id AS rid,u.horse_no AS horseNo,u.frame_no AS frameNo,
        u.horse_name AS horseName,u.sex_age AS sexAge,u.assigned_weight AS assignedWeight,u.jockey,u.trainer,
        u.horse_weight AS horseWeight,u.weight_change AS weightChange,u.popularity,u.win_odds AS winOdds,
        u.runner_status AS runnerStatus,z.finish_position AS finishPosition,z.time_text AS timeText,z.final3f
        FROM rt_runners u LEFT JOIN rt_results z ON z.race_id=u.race_id AND z.horse_no=u.horse_no
        WHERE u.race_id>=? AND u.race_id<? ORDER BY u.race_id,u.horse_no LIMIT 6000""",
        [a+"-",b+"-"],6000)
        start=stop
    # Fetch today's entries separately, without joining the outcome table.
    next_date=(dt.date.fromisoformat(today)+dt.timedelta(days=1)).isoformat()
    live=select("""SELECT u.race_id AS rid,u.horse_no AS horseNo,u.frame_no AS frameNo,
        u.horse_name AS horseName,u.sex_age AS sexAge,u.assigned_weight AS assignedWeight,u.jockey,u.trainer,
        u.horse_weight AS horseWeight,u.weight_change AS weightChange,u.popularity,u.win_odds AS winOdds,
        u.runner_status AS runnerStatus
        FROM rt_runners u WHERE u.race_id>=? AND u.race_id<? ORDER BY u.race_id,u.horse_no LIMIT 1000""",
        [today+"-",next_date+"-"],1000)
    live_races=select("""SELECT race_id AS raceId,race_date AS raceDate,venue,meeting_no AS meetingNo,
        meeting_day AS meetingDay,race_no AS raceNo,status,race_name AS raceName,conditions,surface,
        distance_m AS distanceM,weather,track_condition AS trackCondition,direction,
        start_time_jst AS startTimeJst,refund_horse_nos_json AS refunds
        FROM rt_races WHERE race_id>=? AND race_id<? ORDER BY race_id LIMIT 100""",
        [today+"-",next_date+"-"],100)
    entries=collections.defaultdict(list)
    for x in prior+live:entries[x["rid"]].append(x)
    days=collections.defaultdict(list)
    for r in rr+live_races:
        rid=r["raceId"];date=r["raceDate"]
        if r["status"]=="cancelled":continue
        runners=entries[rid];require(runners,"MISSING_ENTRIES:"+rid)
        results=[{k:x[k] for k in ("horseNo","finishPosition","timeText","final3f")}
                 for x in runners if date<today and x.get("finishPosition") is not None]
        if date<today:require(any(x["finishPosition"]==1 for x in results),"MISSING_PREVIOUS_DAY_RESULT:"+rid)
        days[date].append({"race":r,"runners":runners,"results":results})
    require(today in days,"NO_RACE_INVENTORY")
    return days

def start_time(date,value):
    zone=dt.timezone(dt.timedelta(hours=9))
    if re.fullmatch(r"\d{2}:\d{2}(?::\d{2})?",str(value)):
        return dt.datetime.fromisoformat(date+"T"+value).replace(tzinfo=zone)
    t=dt.datetime.fromisoformat(str(value))
    return t.replace(tzinfo=zone) if t.tzinfo is None else t

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source",type=Path,required=True,help="restored original training checkout root")
    p.add_argument("--archive",type=Path,required=True)
    p.add_argument("--features",type=Path,required=True)
    p.add_argument("--inventory",type=Path,required=True)
    a=p.parse_args()
    require(not a.features.exists() and not a.inventory.exists(),"REFUSE_OVERWRITE")
    os.environ["FULL_WINDOW"]="12"
    os.environ["APPROVED_EXCLUSION_79"]="1"
    base=module("case95_base",a.source/"scripts/research-full-history-context-cash.py")
    inference=module("case95_inference",Path(__file__).with_name("case95-independent-inference.py"))
    for name in ("recovery-base/late.json.gz","previous-discovery/cash-sources.json.gz",
                 "previous-discovery/cash-conflicts.json","previous-discovery/official-urls.json"):
        require((a.source/name).is_file(),"MISSING_RESTORED_DATA:"+name)
    universe,days,_,_,_,meta,_,_=base.d.make_universe()
    require(len(universe)==35682,"HISTORICAL_INVENTORY")
    now=dt.datetime.now(dt.timezone.utc)
    date=now.astimezone(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    require(date>"2026-12-06","DATE_BEFORE_ARCHIVE")
    require(max(days)=="2026-12-06","HISTORICAL_DATE_BOUND")
    observed=dt.datetime.now(dt.timezone.utc)
    recent=read_d1("2026-12-07",date)
    today=recent[date]
    # Do not silently drop a missing race or filter by the old model selection.
    meetings=collections.defaultdict(set)
    for b in today: meetings[b["race"]["venue"]].add(b["race"]["raceNo"])
    require(all(v==set(range(1,13)) for v in meetings.values()),"INCOMPLETE_MEETING_INVENTORY")
    for day,rows in recent.items():
        require(day not in days,"DUPLICATE_DAY")
        days[day]=rows
        universe.update(b["race"]["raceId"] for b in rows)
    # No current-date result appears in either builder.
    require(all(not b["results"] for b in today),"CURRENT_DATE_RESULT_PRESENT")
    # Replay original chronology including the 79 historical payout exclusions;
    # their history remains relevant, even though no ticket cash was measured.
    mech=patched_builder(base.mech.build,date,True)
    orig=patched_builder(base.ORIGINAL_FEATURE_BUILD,date,False)
    b=mech(universe,copy.deepcopy(days),meta)
    o=orig(universe,copy.deepcopy(days),meta)
    for k in (1,2,3,4): require(np.array_equal(b[k],o[k]),"FEATURE_ALIGNMENT")
    X=np.concatenate([b[0],o[0]],axis=2)
    mask,horse,finish,ids,classes,surface,dist,venue=b[1:9]
    require(X.shape[2]==127 and len(ids)==len(universe),"FEATURE_COUNT")
    # Parity gate: use the same frozen November weights and verify actual
    # reconstructed historical scores against the saved original score tensor.
    import io
    rec=json.loads((a.archive/"frozen-models"/(inference.MODEL+".json")).read_text())
    z=np.load(io.BytesIO(inference.archived_file(a.archive,rec,"full-history-cash/base-cash-and-confidence.npz")),allow_pickle=False)
    archived_ids=z["race_ids"].astype(str)
    archived_index={r:i for i,r in enumerate(archived_ids)}
    sample=np.array([i for i,r in enumerate(ids) if r.startswith("2026-12-06") and r in archived_index])
    require(len(sample)>0,"NO_ARCHIVED_PARITY_SAMPLE")
    ai=np.array([archived_index[ids[i]] for i in sample])
    require(np.array_equal(mask[sample],z["mask"][ai]) and np.array_equal(horse[sample],z["horse"][ai]),"HISTORICAL_FIELD_PARITY")
    predicted=np.stack(inference.scores_from_features(X[sample],mask[sample],a.archive,rec,a.source/"scripts","2026-12"))
    expected=z["scores"][:,ai,:]
    active=np.broadcast_to(mask[sample],predicted.shape)
    require(np.allclose(predicted[active],expected[active],rtol=2e-5,atol=2e-5),"HISTORICAL_SCORE_PARITY")
    now=dt.datetime.now(dt.timezone.utc)
    # Independent candidate for only races still at least 15 min from post.
    byid={b["race"]["raceId"]:b["race"] for b in today}
    future=np.array([i for i,r in enumerate(ids) if r in byid and
                     now<=start_time(date,byid[r]["startTimeJst"])-dt.timedelta(minutes=15)],dtype=int)
    require(len(future)>0,"NO_FUTURE_RACES_BEFORE_CUTOFF")
    require(np.all(finish[future]==0),"TODAY_FINISH_DATA_LEAK")
    rows=[]
    for i in future:
        rid=str(ids[i]);r=byid[rid]
        rows.append({"raceId":rid,"venue":str(venue[i]),"surface":str(surface[i]),
                     "distanceM":int(dist[i]),"raceClass":int(classes[i]),
                     "activeHorseNos":[int(h) for h in horse[i,mask[i]]],
                     "startAt":start_time(date,r["startTimeJst"]).isoformat()})
    with a.features.open("xb") as f:np.savez_compressed(f,X=X[future],mask=mask[future],horse=horse[future],race_ids=ids[future])
    a.inventory.write_text(json.dumps({"modelId":inference.MODEL,"basis":"pre_race_feature_snapshot","date":date,
        "observedAt":observed.isoformat(),"featureSha256":hashlib.sha256(a.features.read_bytes()).hexdigest(),
        "races":rows,"allScheduledRaceIds":sorted(byid),"missedRaceIds":sorted(set(byid)-{r["raceId"] for r in rows}),
        "historicalParityRaces":len(sample),"allRaceSelection":True},ensure_ascii=False),encoding="utf8")
    print("CASE95_FEATURE_PARITY",len(sample),"future",len(rows),"scheduled",len(byid),flush=True)

if __name__=="__main__":main()
