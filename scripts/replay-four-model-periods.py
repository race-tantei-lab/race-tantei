#!/usr/bin/env python3
"""Replay exactly the four previously reported candidate indices, no optimization.
Verify against saved original totals before emitting annual and monthly results."""
import collections,csv,gzip,importlib.util,json,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('constrained',ROOT/'scripts/research-constrained-exact-cash.py')
m=importlib.util.module_from_spec(spec);sys.modules['constrained']=m;spec.loader.exec_module(m)
d=m.d
OUT=d.OUT
TARGETS=[('trifecta',900,31,12),('trio',284,17,11),('exacta',380,44,10),('quinella',302,49,5)]
def replay(X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds,pays,conflicts):
    original={}
    with gzip.open(ROOT/'original-search/all-qualifying-models.jsonl.gz','rt',encoding='utf8') as fp:
        for line in fp:
            r=json.loads(line);original[(r['weight_index'],r['policy_index'],r['ticket_index'])]=r
    codes,vals,complete=d.cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    assert len(ids)==35603 and complete.all() and not conflicts
    n=len(ids);keys,grid,counts=m.meeting_grid(ids)
    dates=np.array([r[:10] for r in ids]);dev=dates<'2024-01-01';hold=~dev
    X,mu=d.rank_scores(X,mask);flat=X.reshape(-1,72);ws,names=d.weights()
    annual=[];monthly=[];shortlist=[]
    for label,wi,pi,ti in TARGETS:
        ref=original[(wi,pi,ti)]
        start=(wi//24)*24
        # Identical BLAS batch width to the original search.
        scores=(flat@ws[start:start+24].T).reshape(n,d.W,-1)[:,:,wi-start]
        h,v=d.rank_four(scores,mask,horse)
        policy,sel=m.policies(grid,counts,n,v,dev)[pi]
        ticket,tt=d.ticket_variants(h)[ti]
        rr=m.settlement(tt,codes,vals)
        assert names[wi]==ref['weight_name'] and policy==ref['policy'] and ticket==ref['ticket_rule']
        full=m.summary(sel,rr);development=m.summary(sel&dev,rr);holdout=m.summary(sel&hold,rr)
        for actual,stake,ret,cnt in [(full,ref['full_stake_yen'],ref['full_payout_yen'],ref['full_races']),
            (development,ref['development_races']*2000,ref['development_payout_yen'],ref['development_races']),
            (holdout,ref['holdout_races']*2000,ref['holdout_payout_yen'],ref['holdout_races'])]:
            assert (actual['stake_yen'],actual['payout_yen'],actual['races'])==(stake,ret,cnt),(label,actual,ref)
        per=(sel[np.maximum(grid,0)]&(grid>=0)).sum(axis=1)
        assert np.all(per>=np.minimum(counts,3))
        rec={'id':label,'weight_index':wi,'policy_index':pi,'ticket_index':ti,'weight_name':names[wi],'policy':policy,'ticket_rule':ticket,
             'full':full,'development':development,'holdout_2024_2026':holdout,
             'minimum_purchased_races_per_venue_day':int(per[counts>=3].min()),
             'minimum_stake_per_race_yen':2000,'official_interrupted_meetings':{'2020-03-29-nakayama':2}}
        shortlist.append(rec)
        print('REPLAY_TOTAL',json.dumps(rec,ensure_ascii=False),flush=True)
        for k,output,tag in [(4,annual,'YEAR'),(7,monthly,'MONTH')]:
            periods=np.array([s[:k] for s in dates])
            rows=[]
            for period in sorted(set(periods)):
                r={'model':label,'period':period,**m.summary(sel&(periods==period),rr)}
                output.append(r);rows.append(r)
            assert sum(r['stake_yen'] for r in rows)==full['stake_yen']
            assert sum(r['payout_yen'] for r in rows)==full['payout_yen']
            print('REPLAY_'+tag,label,json.dumps([[r['period'],r['races'],r['stake_yen'],r['payout_yen'],r['roi_exact_pct']] for r in rows],separators=(',',':')),flush=True)
        with gzip.open(OUT/(label+'-purchases.json.gz'),'wt',encoding='utf8') as fp:
            json.dump([[str(ids[i]),2000,int(rr[i])] for i in np.flatnonzero(sel)],fp,separators=(',',':'))
    for filename,rows in [('annual-roi.csv',annual),('monthly-roi.csv',monthly)]:
        with (OUT/filename).open('w',encoding='utf-8-sig',newline='') as fp:
            writer=csv.DictWriter(fp,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    (OUT/'period-roi.json').write_text(json.dumps({'models':shortlist,'annual':annual,'monthly':monthly},ensure_ascii=False,indent=2))
    print('FOUR_MODEL_PERIOD_REPLAY_VERIFIED',len(annual),len(monthly),flush=True)
    return {'shortlist':shortlist,'feature_races':n,'complete_market_races':{bt:int(complete[j].sum()) for j,bt in enumerate(d.BET_ORDER)},'replay_only':True,'production_modified':False,'actual_bets_placed':False}
if __name__=='__main__':
    d.search=replay
    d.main()
