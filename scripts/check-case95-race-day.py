#!/usr/bin/env python3
"""Check exact daily program and immutable Case95 publication coverage.
A successful job requires coverage, not merely a successful shell command.
No production writes or result-dependent inference.
"""
import argparse, collections, datetime as dt, json, re
from pathlib import Path
ZONE=dt.timezone(dt.timedelta(hours=9))
MODEL="RT-20261208-CASE95-W12"
def require(ok,msg):
    if not ok: raise ValueError(msg)
def check(date,day,selection,now,phase,non_race=False):
    require(day.get("date")==date,"CASE95_DAY_DATE_MISMATCH")
    require(selection.get("date")==date and selection.get("modelId")==MODEL and selection.get("basis")=="live" and selection.get("available") is True,"CASE95_SELECTION_UNAVAILABLE_OR_WRONG_DATE")
    races=day.get("races")
    require(isinstance(races,list),"CASE95_PROGRAM_UNAVAILABLE")
    require(isinstance(selection.get("raceIds"),list),"CASE95_SELECTION_INVALID")
    ids=selection["raceIds"]
    require(len(ids)==len(set(ids)),"CASE95_DUPLICATE_SELECTION")
    if not races and non_race:
        require(not ids,"CASE95_UNEXPECTED_NON_RACE_SELECTION")
        return {"race_day":"false","needed":"false","expected":0,"locked":0,"missed":0,"eligible":0}
    require(races,"CASE95_EMPTY_RACE_PROGRAM")
    by=collections.defaultdict(set); inventory={}; cancelled=set()
    for r in races:
        rid=r.get("raceId"); venue=r.get("venue"); no=r.get("raceNo")
        require(isinstance(rid,str) and re.fullmatch(date+r"-[a-z0-9-]+-\d{2}",rid) and r.get("raceDate")==date and rid not in inventory,"CASE95_INVALID_PROGRAM_ID")
        require(isinstance(venue,str) and venue and isinstance(no,int) and 1<=no<=12 and no not in by[venue],"CASE95_INVALID_MEETING")
        by[venue].add(no)
        raw=r.get("startTimeUtc")
        if raw:
            start=dt.datetime.fromisoformat(raw.replace("Z","+00:00"))
        else:
            start=dt.datetime.fromisoformat(date+"T"+r["startTimeJst"].zfill(5)+":00+09:00")
        require(start.tzinfo is not None and start.astimezone(ZONE).date().isoformat()==date,"CASE95_INVALID_START")
        status=str(r.get("status","")).lower()
        inventory[rid]=(start,status)
        if status in ("cancelled","canceled","postponed"):cancelled.add(rid)
    require(all(v==set(range(1,13)) for v in by.values()),"CASE95_INCOMPLETE_PROGRAM")
    require(set(ids)<=set(inventory),"CASE95_WRONG_RACE_SELECTION")
    expected=set(inventory)-cancelled
    missing=expected-set(ids)
    eligible=sorted(r for r in missing if inventory[r][1]!="finished" and now<inventory[r][0]-dt.timedelta(minutes=15))
    missed=sorted(missing-set(eligible))
    report={"race_day":"true","needed":"true" if eligible else "false","expected":len(expected),"locked":len(expected&set(ids)),"missed":len(missed),"eligible":len(eligible),"missedIds":missed,"eligibleIds":eligible}
    print("CASE95_COVERAGE",json.dumps({"date":date,**report},ensure_ascii=False),flush=True)
    if phase=="after" or not eligible:
        require(not missing,"CASE95_PUBLICATION_INCOMPLETE:"+json.dumps(sorted(missing)))
    return report
def self_test():
    date="2026-12-13"
    now=dt.datetime.fromisoformat(date+"T10:00:00+09:00")
    races=[{"raceId":f"{date}-hanshin-{n:02d}","raceDate":date,"venue":"阪神","raceNo":n,
            "startTimeUtc":(now+dt.timedelta(minutes=30*(n-2))).isoformat(),"status":"scheduled"} for n in range(1,13)]
    day={"date":date,"races":races}
    selection={"date":date,"modelId":MODEL,"basis":"live","available":True,"raceIds":[r["raceId"] for r in races]}
    assert check(date,day,selection,now,"after")["locked"]==12
    empty={**selection,"raceIds":[]}
    x=check(date,day,empty,now,"before")
    assert x["eligible"]==10 and x["missed"]==2
    for bad in (empty,{**selection,"date":"2026-12-12"},{**selection,"raceIds":selection["raceIds"][:-1]+[date+"-tokyo-12"]}):
        try: check(date,day,bad,now,"after")
        except ValueError: pass
        else: raise AssertionError("CASE95_FALSE_SUCCESS")
    assert check(date,{"date":date,"races":[]},empty,now,"before",True)["race_day"]=="false"
    print("CASE95_COVERAGE_SELF_TEST_OK")
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--date",required=True);p.add_argument("--day",type=Path,required=True);p.add_argument("--selection",type=Path,required=True)
    p.add_argument("--phase",choices=["before","after"],required=True);p.add_argument("--output",type=Path);p.add_argument("--non-race-day",action="store_true")
    a=p.parse_args()
    now=dt.datetime.now(dt.timezone.utc)
    require(a.date==now.astimezone(ZONE).date().isoformat(),"CASE95_RUNTIME_DATE_MISMATCH")
    report=check(a.date,json.loads(a.day.read_text()),json.loads(a.selection.read_text()),now,a.phase,a.non_race_day)
    if a.output:
        with a.output.open("a") as out:
            for k in ("race_day","needed"):out.write(k+"="+report[k]+"\n")
    print("CASE95_"+a.phase.upper()+"_OK",report["expected"],report["locked"],flush=True)
if __name__=="__main__":
    import sys
    if sys.argv[1:]==["--self-test"]: self_test()
    else: main()
