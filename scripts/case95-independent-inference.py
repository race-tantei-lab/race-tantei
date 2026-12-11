#!/usr/bin/env python3
"""Independent frozen Case95 inference; no training, publishing or DB writes.

Input is a verified pre-race 127-feature NPZ produced in the archived feature
order, plus JSON race inventory. The caller must attest actual observation
times and provenance; this module does not collect or verify JRA inputs.
The current production scheduler and existing model are deliberately untouched.
"""
import argparse, ast, datetime as dt, gzip, hashlib, json, os, re, sys, types
from pathlib import Path
import numpy as np
import lightgbm as lgb

MODEL="RT-20261208-CASE95-W12"
BET_NAMES=["単勝","ワイド","馬連","馬単","3連複","3連単"]
RANK_NAMES=["ability_prior","distance_ability","early_capacity","late_capacity","learned_ability",
            "direct_cash20","direct_cash100","ability_cash20","ability_cash100",
            "slow_pace","fast_pace","class_ability_cash"]

def require(ok, message):
    if not ok: raise ValueError(message)

def archived_file(archive, record, name):
    matches=[f for m in record["preservation"]["source_manifest_entries"]
             for f in m["files"] if f["path"]==name]
    require(len(matches)==1,"MISSING_OR_AMBIGUOUS_ARCHIVED_FILE: "+name)
    f=matches[0]
    b=b"".join(gzip.decompress((archive/p).read_bytes()) for p in f["objects"])
    require(len(b)==f["bytes"] and hashlib.sha256(b).hexdigest()==f["sha256"],"ARCHIVE_HASH_MISMATCH")
    return b

def ast_function(source, file, name, env):
    p=source/file
    a=next(x for x in ast.parse(p.read_text()).body if isinstance(x,ast.FunctionDef) and x.name==name)
    exec(compile(ast.Module(body=[a],type_ignores=[]),str(p),"exec"),env)
    return env[name]

def scores_from_features(X,mask,archive,record,source,month):
    # Raw and relative features: exact archived normalization, no current outcomes.
    require(X.shape==(len(mask),18,127),"FEATURE_SHAPE")
    require(mask.shape==X.shape[:2] and mask.dtype==np.bool_,"MASK_SHAPE")
    require(np.all((mask.sum(axis=1)>=3)&(mask.sum(axis=1)<=18)),"FIELD_SIZE")
    require(not np.isinf(X).any(),"INVALID_FEATURE_VALUE")
    path=source/"research-mechanism-informed-cash.py"
    tree=ast.parse(path.read_text())
    names=ast.literal_eval(next(x.value for x in tree.body if isinstance(x,ast.Assign)
                         and any(isinstance(t,ast.Name) and t.id=="NAMES" for t in x.targets)))
    require(len(names)==55,"MECHANISM_FEATURE_ORDER")
    norm=ast_function(source,"research-mechanism-informed-cash.py","normalize",{"np":np})
    zscale=ast_function(source,"research-full-history-context-cash.py","zscale",{"np":np})
    Z,_=norm(X,mask)
    F=np.concatenate([X[mask],Z[mask]],axis=1)
    # Archived quarterly model weights, not a retrain. Nov 2026 through Jan 2027.
    require("2026-11"<=month<="2027-01","NO_ARCHIVED_WEIGHTS_FOR_QUARTER")
    predictions={}
    for name in ("ability","cash20","cash100"):
        b=archived_file(archive,record,"full-history-cash/weights/2026-11/"+name+".txt")
        model=lgb.Booster(model_str=b.decode("utf8"))
        require(model.num_feature()==254,"WEIGHT_FEATURE_COUNT")
        p=np.zeros(mask.shape,np.float32);p[mask]=model.predict(F,num_threads=2)
        require(np.isfinite(p[mask]).all(),"NONFINITE_PREDICTION")
        predictions[name]=p
    # Reuse the exact score expressions from the pinned training implementation.
    p=source/"research-full-history-context-cash.py"
    fun=next(x for x in ast.parse(p.read_text()).body if isinstance(x,ast.FunctionDef) and x.name=="train_predict")
    def assigned(node,name):
        return isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in node.targets)
    start=next(i for i,x in enumerate(fun.body) if assigned(x,"early"))
    stop=next(i for i,x in enumerate(fun.body) if assigned(x,"rank"))
    tail=next(i for i,x in enumerate(fun.body) if assigned(x,"rank") and i>stop)
    end=next(i for i,x in enumerate(fun.body) if assigned(x,"scores"))
    env={"np":np,"X":X,"mask":mask,"NI":{n:i for i,n in enumerate(names)},"zscale":zscale}
    exec(compile(ast.Module(body=fun.body[start:stop],type_ignores=[]),str(p),"exec"),env)
    env.update(rank=predictions["ability"],c20=predictions["cash20"],c100=predictions["cash100"])
    exec(compile(ast.Module(body=fun.body[tail:end+1],type_ignores=[]),str(p),"exec"),env)
    result=env["scores"]
    require(len(result)==12 and all(np.isfinite(s[mask]).all() for s in result),"INVALID_RANK_SCORES")
    return result

def tickets_for_scores(scores,mask,horse,policies,idx,source):
    env={"np":np,"BIDX":{x:i for i,x in enumerate(BET_NAMES)}}
    rank=ast_function(source,"research-all-races-72-discovery.py","rank_four",env)
    ticket=ast_function(source,"research-all-races-72-discovery.py","ticket_variants",env)
    d=types.SimpleNamespace(rank_four=rank,ticket_variants=ticket,BIDX=env["BIDX"])
    env["d"]=d
    expanded=ast_function(source,"research-monthly-stable-cash.py","expanded_tickets",env)
    alloc=ast_function(source,"research-monthly-stable-cash.py","allocations",{"STAKE":2000})
    output=[None]*len(horse);calls=0
    def capture(tickets,codes,values,refund_matrix):
        nonlocal calls
        policy=calls;calls+=1
        require(len(tickets)==idx[policy]["ticket_count"],"TICKET_COUNT_MISMATCH")
        for i in np.flatnonzero(policies==policy):
            items=[]
            for (bt,c),amount in zip(tickets,alloc(len(tickets))):
                n=int(c[i]);h=[]
                while n: h.append(n%19);n//=19
                h=h[::-1]
                require(len(h)==(1 if bt==0 else 3 if bt>=4 else 2) and len(set(h))==len(h)
                        and all(x in horse[i,mask[i]] for x in h),"INVALID_TICKET")
                items.append({"betType":BET_NAMES[bt],"combination":"-".join(map(str,h)),"stakeYen":amount})
            require(sum(t["stakeYen"] for t in items)==2000 and output[i] is None,"STAKE_OR_DUPLICATE")
            output[i]=items
        return np.zeros(len(horse),np.int64)
    g={"np":np,"d":d,"m":types.SimpleNamespace(expanded_tickets=expanded),
       "RANK_NAMES":RANK_NAMES,"settlement":capture}
    make=ast_function(source,"research-full-history-context-cash.py","make_base",g)
    _,_,reconstructed=make(scores,mask,horse,None,None,[[] for _ in horse])
    require(calls==624 and reconstructed==idx and all(x is not None for x in output),"POLICY_PARITY")
    return output

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--archive",required=True,type=Path,help="verified data-archive directory")
    parser.add_argument("--source",required=True,type=Path,help="pinned research scripts directory")
    parser.add_argument("--features",required=True,type=Path,help="pre-race X/mask/horse/race_ids NPZ")
    parser.add_argument("--inventory",required=True,type=Path,help="all eligible races, no old-model selection")
    parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    require(not args.out.exists(),"REFUSE_OVERWRITE")
    record=json.loads((args.archive/"frozen-models"/(MODEL+".json")).read_text())
    require(record["model_id"]==MODEL and record["case"]==95 and record["context_rules"]==1071
            and record["stake_per_race_yen"]==2000 and record["quota_cap"]==12,"FROZEN_RECORD")
    rules=next(x for x in json.loads(archived_file(args.archive,record,"fitted-context-rules.json")) if x["case"]==95)
    idx=json.loads(archived_file(args.archive,record,"base-policy-index.json"))
    mapping={tuple(k):v for k,v in rules["mapping"]}
    require(len(mapping)==1071 and len(idx)==624,"RULE_COUNT")
    inventory=json.loads(args.inventory.read_text())
    require(inventory["modelId"]==MODEL and inventory["basis"]=="pre_race_feature_snapshot","INPUT_BASIS")
    now=dt.datetime.now(dt.timezone.utc)
    date=now.astimezone(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    require(inventory["date"]==date,"DATE_NOT_TODAY")
    observed=dt.datetime.fromisoformat(inventory["observedAt"])
    require(observed.tzinfo is not None and observed<=now,"OBSERVATION_TIME")
    require(hashlib.sha256(args.features.read_bytes()).hexdigest()==inventory["featureSha256"],"FEATURE_HASH")
    z=np.load(args.features,allow_pickle=False)
    require(set(z.files)=={"X","mask","horse","race_ids"},"UNEXPECTED_FEATURE_ARRAY")
    X=z["X"];mask=z["mask"];horse=z["horse"];ids=z["race_ids"].astype(str)
    require(X.dtype==np.float32 and horse.shape==mask.shape and len(ids)==len(mask),"INPUT_SHAPE")
    races=inventory["races"]
    require(len(races)==len(ids)==len(set(ids)) and set(ids)=={r["raceId"] for r in races},"ALL_RACE_INVENTORY_MISMATCH")
    byid={r["raceId"]:r for r in races}
    policies=[]
    for i,rid in enumerate(ids):
        r=byid[rid]
        require(re.fullmatch(date+r"-[a-z0-9-]+-\d{2}",rid) is not None,"INVALID_RACE_ID")
        start=dt.datetime.fromisoformat(r["startAt"])
        require(start.tzinfo is not None and now<=start-dt.timedelta(minutes=15),"RACE_PAST_LOCK_DEADLINE")
        n=int(mask[i].sum());active=horse[i,mask[i]].tolist()
        require(len(active)==len(set(active)) and all(1<=x<=18 for x in active)
                and sorted(active)==sorted(r["activeHorseNos"]),"RUNNER_MISMATCH")
        distance=r["distanceM"];require(isinstance(distance,int) and distance>0,"DISTANCE")
        b=0 if distance<=1400 else 1 if distance<=1800 else 2 if distance<=2400 else 3
        f=0 if n<=8 else 1 if n<=12 else 2
        # The archived case uses the recurring course_class_field key.
        key=(r["venue"],r["surface"],b,r["raceClass"],f)
        policies.append(mapping.get(key,rules["default"]))
    require(all(isinstance(x,int) and 0<=x<624 for x in policies),"RULE_INDEX")
    scores=scores_from_features(X,mask,args.archive,record,args.source,date[:7])
    items=tickets_for_scores(scores,mask,horse,np.asarray(policies),idx,args.source)
    # Recheck cutoff after computation; never produce a backdated fixed record.
    finished=dt.datetime.now(dt.timezone.utc)
    require(all(finished<=dt.datetime.fromisoformat(r["startAt"])-dt.timedelta(minutes=15) for r in races),"LOCK_DEADLINE_ELAPSED")
    rows=[{"raceId":str(rid),"policy":p,"rankModel":idx[p]["rank_model"],"ticketRule":idx[p]["ticket_rule"],
           "tickets":t,"stakeYen":2000} for rid,p,t in zip(ids,policies,items)]
    with args.out.open("x",encoding="utf8") as file:
        json.dump({"modelId":MODEL,"basis":"unpublished_candidate","date":date,"generatedAt":finished.isoformat(),
                   "featureSha256":inventory["featureSha256"],"races":rows},file,ensure_ascii=False)
        file.write("\n")

if __name__=="__main__":
    main()
