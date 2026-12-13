#!/usr/bin/env python3
"""Publish only verified, immutable, pre-deadline Case95 records in isolated keys."""
import argparse, datetime as dt, json, os, re, urllib.request
from pathlib import Path
MODEL="RT-20261208-CASE95-W12"
ZONE=dt.timezone(dt.timedelta(hours=9))
def require(x,m):
    if not x: raise ValueError(m)
def query(sql,params):
    url="https://api.cloudflare.com/client/v4/accounts/"+os.environ["CLOUDFLARE_ACCOUNT_ID"]+"/d1/database/"+os.environ["CLOUDFLARE_D1_DATABASE_ID"]+"/query"
    req=urllib.request.Request(url,data=json.dumps({"sql":sql,"params":params}).encode(),headers={"Authorization":"Bearer "+os.environ["CLOUDFLARE_API_TOKEN"],"Content-Type":"application/json"},method="POST")
    with urllib.request.urlopen(req,timeout=30) as f:r=json.load(f)
    require(r.get("success"),"D1_OPERATION_FAILED")
    return r["result"][0]
def start_time(date,value):
    if re.fullmatch(r"\d{2}:\d{2}(?::\d{2})?",str(value)):
        return dt.datetime.fromisoformat(date+"T"+value).replace(tzinfo=ZONE)
    t=dt.datetime.fromisoformat(str(value))
    return t.replace(tzinfo=ZONE) if t.tzinfo is None else t
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--inventory",type=Path,required=True)
    p.add_argument("--candidates",type=Path,required=True)
    a=p.parse_args()
    i=json.loads(a.inventory.read_text());c=json.loads(a.candidates.read_text())
    require(i["modelId"]==c["modelId"]==MODEL and i["basis"]=="pre_race_feature_snapshot" and c["basis"]=="unpublished_candidate","MODEL_OR_BASIS")
    now=dt.datetime.now(dt.timezone.utc);date=now.astimezone(ZONE).date().isoformat()
    require(i["date"]==c["date"]==date,"STALE_DATE")
    require(i["featureSha256"]==c["featureSha256"] and re.fullmatch("[0-9a-f]{64}",c["featureSha256"]),"FEATURE_HASH")
    require(i["allRaceSelection"] is True and i["historicalParityRaces"]>0,"PARITY_NOT_VERIFIED")
    obs=dt.datetime.fromisoformat(i["observedAt"]);generated=dt.datetime.fromisoformat(c["generatedAt"])
    require(obs<=generated<=now,"TIME_ORDER")
    byid={r["raceId"]:r for r in i["races"]}
    require(len(byid)==len(i["races"])==len(c["races"]) and set(byid)=={r["raceId"] for r in c["races"]},"INVENTORY_MISMATCH")
    records=[]
    for r in c["races"]:
        rid=r["raceId"];inv=byid[rid]
        require(re.fullmatch(date+r"-[a-z0-9-]+-\d{2}",rid),"RACE_ID")
        start=dt.datetime.fromisoformat(inv["startAt"])
        # Each candidate is checked separately at actual publication below.
        require(r["stakeYen"]==2000 and sum(t["stakeYen"] for t in r["tickets"])==2000,"STAKE")
        for t in r["tickets"]:
            bt=t["betType"];hs=[int(x) for x in t["combination"].split("-")]
            require(bt in ("単勝","ワイド","馬連","馬単","3連複","3連単") and len(hs)==(1 if bt=="単勝" else 3 if bt in ("3連複","3連単") else 2) and len(set(hs))==len(hs) and set(hs)<=set(inv["activeHorseNos"]) and t["stakeYen"]>=100 and t["stakeYen"]%100==0,"INVALID_TICKET")
        records.append((rid,r,start,inv))
    published=0;skipped=0
    for rid,r,start,inv in sorted(records,key=lambda item:item[2]):
        now=dt.datetime.now(dt.timezone.utc)
        if generated>=start-dt.timedelta(minutes=15) or now>=start-dt.timedelta(minutes=15):skipped+=1;continue
        row=query("SELECT start_time_jst AS start,status FROM rt_races WHERE race_id=?",[rid])["results"]
        if len(row)!=1 or row[0]["status"] in ("finished","cancelled","canceled","postponed") or start_time(date,row[0]["start"])!=start:
            skipped+=1;continue
        active=query("SELECT horse_no AS n FROM rt_runners WHERE race_id=? AND runner_status='active' ORDER BY horse_no",[rid])["results"]
        if sorted(x["n"] for x in active)!=sorted(inv["activeHorseNos"]):skipped+=1;continue
        # The D1 clock is the publication cutoff, not the research timestamp.
        value={**r,"modelId":MODEL,"basis":"live_locked","returnYen":None,"startAt":start.isoformat(),"generatedAt":c["generatedAt"],"featureSha256":c["featureSha256"]}
        sql="""INSERT INTO rt_system_state(state_key,state_value,updated_at)
        SELECT ?,json_set(?, '$.lockedAt',strftime('%Y-%m-%dT%H:%M:%fZ','now')),CURRENT_TIMESTAMP
        FROM rt_races WHERE race_id=? AND start_time_jst=?
        AND status NOT IN ('finished','cancelled','canceled','postponed')
        AND julianday('now')<julianday(?,'-15 minutes')
        ON CONFLICT(state_key) DO NOTHING"""
        result=query(sql,["case95:locked:"+rid,json.dumps(value,ensure_ascii=False),rid,row[0]["start"],start.isoformat()])
        changed=int(result.get("meta",{}).get("changes",0))
        published+=changed;skipped+=int(not changed)
    print("CASE95_PUBLICATION",json.dumps({"new":published,"skipped_or_already_locked":skipped,"candidateCount":len(records)},ensure_ascii=False))
    require(published>0,"NO_NEW_PRE_DEADLINE_PUBLICATIONS")
if __name__=="__main__":main()
