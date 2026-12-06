#!/usr/bin/env python3
"""Build full missing-settlement manifest from saved source evidence; no payout estimation."""
import importlib.util,sys,json,gzip,collections,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('discovery',ROOT/'scripts/research-all-races-72-discovery.py')
m=importlib.util.module_from_spec(spec);sys.modules['discovery']=m;spec.loader.exec_module(m)
out=ROOT/'recovery-base';out.mkdir(exist_ok=True)
os.environ['SAVE_LATE_DATA']='1'
universe,days,races,pays,conflicts,meta,urls,inventory=m.make_universe()
by_id=collections.defaultdict(lambda:collections.defaultdict(set))
for (rid,bt,c),v in pays.items():by_id[rid][bt].add(c)
bad={r for r,b,c in conflicts}
targets=collections.defaultdict(list);complete=collections.Counter();missing=collections.Counter()
seen=set()
for day in days.values():
    for b in day:
        rid=b['race']['raceId'];seen.add(rid)
        pos={int(x['horseNo']):int(m.prior.num(x.get('finishPosition'))) for x in b['results'] if m.prior.num(x.get('finishPosition'))>0}
        exp=m.expected_market_combinations(pos)
        active={int(r['horseNo']) for r in b['runners'] if (r.get('runnerStatus') or 'active')=='active'}
        need_runner=exp is None or len(active)<3 or len(active)>18 or not set(pos)<=active
        need=need_runner or rid in bad or any(by_id[rid][bt]!=exp[bt] for bt in m.BET_ORDER)
        if not need:complete[rid[:4]]+=1;continue
        expected={bt:sorted(v) for bt,v in exp.items()} if exp else None
        targets[rid[:4]].append({'raceId':rid,'resultUrl':urls.get(rid),'expected':expected,'repairRunnerData':need_runner})
        missing[rid[:4]]+=1
for rid in sorted(universe-seen):
    targets[rid[:4]].append({'raceId':rid,'resultUrl':urls.get(rid),'expected':None,'repairRunnerData':True});missing[rid[:4]]+=1
for year in range(2016,2027):
    (out/f'targets-{year}.json').write_text(json.dumps(sorted(targets[str(year)],key=lambda x:x['raceId']),ensure_ascii=False))
report={'universe':len(universe),'complete_cash_before':sum(complete.values()),'targets':sum(missing.values()),'by_year_complete':dict(complete),'by_year_missing':dict(missing),'no_old_selection_filter':True,'production_modified':False}
assert report['complete_cash_before']+report['targets']==len(universe)
(out/'recovery-manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print('FULL_CASH_RECOVERY_MANIFEST',json.dumps(report,ensure_ascii=False),flush=True)
