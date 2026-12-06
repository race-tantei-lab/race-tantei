#!/usr/bin/env python3
"""Baseline-first audit and causal cash-adaptive policy research.
Archived production benchmark is kept separate from prospective-style replay.
Never substitutes ranks or fabricated odds for the actual production policy.
"""
import collections,gzip,json,sys,importlib.util,hashlib
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('stable',ROOT/'scripts/research-monthly-stable-cash.py')
m=importlib.util.module_from_spec(spec);sys.modules['stable']=m;spec.loader.exec_module(m)
d=m.d;OUT=d.OUT;STAKE=2000
def stats(rows):
    n=len(rows);stake=n*STAKE;cash=sum(v for _,v in rows)
    return {'races':n,'stake_yen':stake,'payout_yen':cash,'roi_pct':100*cash/stake if n else None,
            'roi_ex_max_keep_stake_pct':100*(cash-max((v for _,v in rows),default=0))/stake if n else None}
def periods(rows,k):
    groups=collections.defaultdict(list)
    for r,v in rows:groups[r[:k]].append((r,v))
    return {p:stats(x) for p,x in sorted(groups.items())}
def audit_baseline(ids,pays):
    cfg=json.loads((ROOT/'config/ten-year-completed-model.json').read_text())
    original=json.loads((ROOT/'analysis-results/ten-year-model-completion-20260812.json').read_text())
    assert cfg['runnerProbabilityModel']['modelWeightsSha256']==hashlib.sha256(d.core.MODEL_PATH.read_bytes()).hexdigest()
    archive=d.prior.calendar();eligible=set(ids);rows=[];comp=[];mismatches=[];missing=[]
    for rid,r in sorted(archive.items()):
        ts=r['originalTickets']
        if not ts:continue
        assert len(ts)==2 and len({t[0] for t in ts})==2
        old=sum(int(t[3]) for t in ts);rows.append((rid,old))
        if rid not in eligible:missing.append(rid);continue
        current=10*sum(pays.get((rid,t[0],d.prior.canonical(t[0],t[1])),0) for t in ts)
        comp.append((rid,current))
        if old!=current:mismatches.append({'race_id':rid,'archived_return_yen':old,'reconstructed_return_yen_before_refunds':current,'tickets':ts})
    base=stats(rows);a=periods(rows,4);b=periods(rows,7)
    assert base['races']==14410 and base['stake_yen']==28820000 and base['payout_yen']==124401700
    assert abs(base['roi_pct']-original['full']['roiPct'])<1e-5
    days=collections.Counter(r[:-3] for r,v in rows)
    assert set(days.values())=={5}
    rec={'model':'ten-year-completed-model','source':'frozen archived official-ticket records',
         'main_commit_verified':'c2878847b662599bdf6540cf5d30be7cf1245892',
         'training_mode':cfg['runnerProbabilityModel']['trainingMode'],
         'full':base,'annual':a,'monthly':b,'months':len(b),'profitable_months':sum(x['roi_pct']>100 for x in b.values()),
         'minimum_month_roi_pct':min(x['roi_pct'] for x in b.values()),'venue_days':len(days),'min_races_per_venue_day':min(days.values()),
         'comparison_same_archived_tickets':stats(comp),'excluded_archived_race_count':len(missing),
         'mismatch_count_before_refund_reconciliation':len(mismatches),
         'not_full_125_months':True,'not_out_of_sample':True,
         'no_exact_full_production_replay_without_six_market_pre_race_quotes':True}
    (OUT/'production-baseline-audit.json').write_text(json.dumps(rec,ensure_ascii=False,indent=2))
    (OUT/'production-baseline-cash-differences.json').write_text(json.dumps({'missing':missing,'mismatches':mismatches},ensure_ascii=False))
    print('PRODUCTION_BASELINE_AUDIT',json.dumps({k:v for k,v in rec.items() if k not in ('annual','monthly')},ensure_ascii=False),flush=True)
    print('PRODUCTION_BASELINE_MONTHS',json.dumps({k:v['roi_pct'] for k,v in b.items()},ensure_ascii=False),flush=True)
    return rec
def search(X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds,pays,conflicts):
    base=audit_baseline(ids,pays)
    codes,vals,complete=d.cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    assert len(ids)==35603 and complete.all() and not conflicts
    # Full observed coverage does not guarantee every yen amount is correct.
    # Preserve a separate audit of the highest stored unit payouts and never
    # silently discard or cap them.
    eligible=set(ids)
    extremes=sorted(((int(v),r,b,c) for (r,b,c),v in pays.items() if r in eligible),reverse=True)[:30]
    (OUT/'largest-stored-payouts.json').write_text(json.dumps(extremes,ensure_ascii=False))
    print('LARGEST_STORED_PAYOUTS',json.dumps(extremes[:5],ensure_ascii=False),flush=True)
    n=len(ids);keys,grid,counts=m.meeting_grid(ids);months=np.array([r[:7] for r in ids]);mk=sorted(set(months))
    assert len(mk)==125 and list(months)==sorted(months)
    # Quotas use only predetermined race numbers, no later-race score lookahead.
    ps=[('all',np.ones(n,bool))]
    for k in (3,4,5,6,8,10):
        ps.append((f'first_{k}',m.selection(grid,counts,n,np.zeros(n),-1,k)))
    info=[];stakes=[]
    for name,sel in ps:
        ix=np.flatnonzero(sel);mstarts=np.r_[0,np.flatnonzero(months[ix][1:]!=months[ix][:-1])+1]
        assert len(mstarts)==125 and np.all((sel[np.maximum(grid,0)]&(grid>=0)).sum(axis=1)>=np.minimum(counts,3))
        info.append((ix,mstarts));stakes.append(STAKE*np.diff(np.r_[mstarts,len(ix)]))
    stakes=np.asarray(stakes,dtype=np.int64)
    X,_=d.rank_scores(X,mask);flat=X.reshape(-1,72)
    ws,names=d.weights()
    # Pool of predeclared fixed, 72-feature rules. Monthly selection is learned
    # using only settled cash from prior months, never current-month outcomes.
    tvn=len(m.expanded_tickets(np.tile(np.arange(1,5),(1,1))))
    P=len(ps);T=tvn;W=len(ws);K=W*P*T;M=len(mk)
    cash=np.zeros((K,M),np.int64);mx=np.zeros_like(cash)
    for start in range(0,W,24):
        scores=(flat@ws[start:start+24].T).reshape(n,d.W,-1)
        for q in range(scores.shape[-1]):
            wi=start+q;h,v=d.rank_four(scores[:,:,q],mask,horse)
            tv=m.expanded_tickets(h);assert len(tv)==T
            ret=np.stack([m.settlement(tt,codes,vals) for _,tt in tv],axis=1)
            for pi,(ix,starts) in enumerate(info):
                offset=(wi*P+pi)*T
                cash[offset:offset+T]=np.add.reduceat(ret[ix],starts,axis=0).T
                mx[offset:offset+T]=np.maximum.reduceat(ret[ix],starts,axis=0).T
        if start%192==0:print('ADAPTIVE_POOL_PROGRESS',min(start+24,W),W,flush=True)
    pidx=(np.arange(K)//T)%P
    stake=stakes[pidx]
    assert np.all(stake>0)
    # Fixed rule search is not the final candidate criterion. The model learns
    # which rule to use next month from prior cash, with rolling windows and
    # several cash-based objective functions.
    winners=[];evaluated=0;rule_labels=[a for a,_ in tv]
    # Predeclared fallback rankers for first month, where no prior record exists.
    fallback_names=['horseWinRate:+1','jockeyWinRate:+1','horseTop3Rate:+1','avg3FinishPct:+1','avg3SpeedMps:+1']
    fallbacks=[]
    for name in fallback_names:
        if name in names:
            wi=names.index(name)
            for pi in (0,1,3):
                for ti in (0,8,14):fallbacks.append((wi*P+pi)*T+ti)
    if not fallbacks: fallbacks=[0,14,15,29]
    # Baseline full-history model is not used as a causal warmup: its weights
    # were fitted on the period under test.
    for window in (1,2,3,6,9,12,18,24,36,60,120):
        for objective in ('roi','trimmed_roi','profit','minimum_month_roi','positive_month_fraction'):
            choices=np.zeros(M,np.int64)
            for j in range(1,M):
                lo=max(0,j-window)
                past=cash[:,lo:j];st=stake[:,lo:j]
                tot=past.sum(axis=1);den=st.sum(axis=1)
                if objective=='roi':score=tot/den
                elif objective=='trimmed_roi':score=(tot-mx[:,lo:j].max(axis=1))/den
                elif objective=='profit':score=tot-den
                elif objective=='minimum_month_roi':score=(past/st).min(axis=1)
                else:score=(past>st).mean(axis=1)+np.minimum(tot/den,10)*1e-3
                choices[j]=np.argmax(score)
            for fb in fallbacks:
                choices[0]=fb
                r=cash[choices,np.arange(M)];s=stake[choices,np.arange(M)]
                maxpay=int(mx[choices,np.arange(M)].max());evaluated+=1
                if not np.all(r>s) or r.sum()-maxpay<=s.sum():continue
                ys=collections.defaultdict(lambda:[0,0])
                for i,k in enumerate(mk):ys[k[:4]][0]+=int(s[i]);ys[k[:4]][1]+=int(r[i])
                assert all(a[1]>a[0] for a in ys.values())
                model={'window_months':window,'objective':objective,'fallback_rule_index':int(fb),
                       'monthly':{k:{'stake_yen':int(s[i]),'payout_yen':int(r[i]),'roi_pct':100*float(r[i])/s[i],
                       'rule':{'weight':names[int(choices[i])//(P*T)],'selection':ps[int(pidx[choices[i]])][0],
                       'ticket':rule_labels[int(choices[i])%T]}} for i,k in enumerate(mk)},
                       'annual':{k:{'stake_yen':a[0],'payout_yen':a[1],'roi_pct':100*a[1]/a[0]} for k,a in ys.items()},
                       'full':{'stake_yen':int(s.sum()),'payout_yen':int(r.sum()),'roi_pct':100*float(r.sum())/s.sum(),
                       'roi_ex_max_keep_stake_pct':100*float(r.sum()-maxpay)/s.sum()},
                       'minimum_purchased_races_per_venue_day':3,'minimum_stake_per_race_yen':2000,
                       'all_venue_days':len(keys),'interrupted_meeting_purchases':{'2020-03-29-nakayama':2}}
                winners.append(model)
    # Only strictly qualifying new adaptive rules are saved as models.
    report={'baseline':base,'feature_races':n,'complete_market_races':{bt:int(complete[j].sum()) for j,bt in enumerate(d.BET_ORDER)},
            'months':M,'venue_days':len(keys),'base_rule_count':K,'adaptive_model_count_tested':evaluated,
            'all_qualifying_count':len(winners),'shortlist':[], 'adaptive_qualifying_models':winners,
            'all_months_strictly_profitable_required':True,'prior_cash_only_for_rule_selection':True,
            'production_replay_full_period_not_available_without_quotes':True,'production_modified':False,'actual_bets_placed':False}
    # d.main expects full.roi_exact_pct for shortlist; keep exact candidates only.
    for w in winners:
        w['full']['roi_exact_pct']=w['full']['roi_pct']
    report['shortlist']=winners
    print('ADAPTIVE_SEARCH_DONE',json.dumps({k:v for k,v in report.items() if k not in ('baseline','shortlist','adaptive_qualifying_models')},ensure_ascii=False),flush=True)
    return report
if __name__=='__main__':
    d.search=search;d.main()
