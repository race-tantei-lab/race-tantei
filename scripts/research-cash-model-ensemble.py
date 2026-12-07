#!/usr/bin/env python3
"""Cash-ensemble development, independent from previous single-regressor portfolios.
Reuse 432 trained models. Each month's six predictors were trained before that month.
Build cross-window consensus, ticket diversity and causal cash-adaptive allocation.
No writes to production, no actual purchases, no current-month outcome in choices.
"""
import collections,gzip,importlib.util,itertools,json,sys
from pathlib import Path
import numpy as np
import lightgbm as lgb
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('cash',ROOT/'scripts/research-learned-cash-regression.py')
a=importlib.util.module_from_spec(spec);sys.modules['cash']=a;spec.loader.exec_module(a)
d=a.d;m=a.m;OUT=d.OUT;STAKE=2000;MARKETS=a.MARKETS
BASE=[f'learned-cash-{w}m-cap{c}' for w in (6,12,24) for c in (200,1000)]
QUOTAS=(3,5,8,12)
# Each family uses a genuinely different ticket set/selection rule. A rule is
# evaluated on all prescribed dates. No retrospective per-month best switching.
FAMILIES=('mean_rank','median_rank','worst_rank','cash_average','cash_median','cash_lower_quartile','cash_mean_minus_sd','short_window','long_window')
COUNTS=(2,4,8,12,20)
MARKET_SETS=((0,1,2),(0,1,2,3),(0,1,2,3,4,5),(1,2,4),(0,1))
RULES=list(itertools.product(FAMILIES,COUNTS,MARKET_SETS))
def rank01(x):
    order=np.argsort(x,kind='stable')
    rank=np.empty(len(x),np.float64);rank[order]=np.arange(len(x),dtype=np.float64)
    return rank/max(1,len(x)-1)
def model_paths(month):
    paths=[[ROOT/'learned-models'/name/'cash-models'/month/f'market-{j}.txt' for name in BASE] for j in range(6)]
    for p in itertools.chain.from_iterable(paths):assert p.is_file(),str(p)
    return paths
def race_tickets(models,X,Z,horse,mask,i):
    n=int(mask[i].sum());records=[];scores=[]
    single_rank=None
    for j,bt in enumerate(MARKETS):
        k=1 if j==0 else 2 if j<4 else 3;ordered=j in (3,5)
        pool=np.arange(n,dtype=np.int16) if k<3 else np.sort(single_rank[:min(n,10)])
        positions=pool[a.combs(len(pool),k,ordered)]
        F=a.feat(X,Z,i,positions,ordered)
        pred=np.stack([np.maximum(model.predict(F,num_threads=1),0) for model in models[j]])
        assert np.isfinite(pred).all()
        ranks=np.stack([rank01(x) for x in pred])
        # Normalize within market by the training-model's prediction scale.
        # Rank scores measure agreement, cash scores retain relative cash value.
        # Training caps are not used in settlement.
        scale=np.maximum(1.,np.quantile(pred,.90,axis=1))
        normalized=pred/scale[:,None]
        s=np.stack([ranks.mean(axis=0),np.median(ranks,axis=0),ranks.min(axis=0),
            normalized.mean(axis=0),np.median(normalized,axis=0),np.quantile(normalized,.25,axis=0),
            normalized.mean(axis=0)-normalized.std(axis=0),ranks[:2].mean(axis=0),ranks[-2:].mean(axis=0)])
        if j==0:single_rank=np.argsort(-s[0],kind='stable')
        hh=horse[i,positions]
        for ix,h in enumerate(hh):
            records.append((j,tuple(map(int,h))))
        scores.append(s)
    return records,np.concatenate(scores,axis=1)
def make_portfolio(records,scores,f,n,markets):
    family=FAMILIES.index(f)
    score=scores[family]
    # Select the best tickets across allowed markets in rounds; prohibit
    # a single market from monopolizing an ensemble portfolio.
    by_market={j:sorted((i for i,t in enumerate(records) if t[0]==j),key=lambda i:(-score[i],i)) for j in markets}
    selected=[];used=set()
    # First allocate one ticket per strongest market, then allocate further
    # units by cross-model score with diminishing concentration penalties.
    for _ in range(n):
        best=None;bv=-float('inf')
        for j,ls in by_market.items():
            ptr=sum(records[i][0]==j for i in selected)
            if ptr>=len(ls):continue
            i=ls[ptr];v=float(score[i])-.08*ptr
            if v>bv:best=i;bv=v
        if best is None:break
        assert best not in used
        selected.append(best);used.add(best)
    if not selected:raise RuntimeError('EMPTY_PORTFOLIO')
    amounts=m.allocations(len(selected))
    assert sum(amounts)==STAKE and all(x>=100 and x%100==0 for x in amounts)
    return [(records[i],amt) for i,amt in zip(selected,amounts)]
def settle(portfolio,paid,refund):
    entries=[];total=0
    for (j,h),stake in portfolio:
        bt=MARKETS[j];code=a.encode(h)
        payout=100 if refund.intersection(h) else int(paid[j].get(code,0))
        total+=payout*(stake//100)
        entries.append([bt,'-'.join(map(str,h)),stake,payout])
    return int(total),entries
def search(X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds,pays,conflicts):
    codes,vals,complete=d.cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    assert len(ids)==35603 and complete.all() and not conflicts
    keys,grid,counts=m.meeting_grid(ids);months=np.array([r[:7] for r in ids])
    Z,_=d.rank_scores(X.copy(),mask)
    evalmonths=sorted(set(months[months>='2026-01']))
    assert evalmonths==[f'2026-{i:02d}' for i in range(1,13)]
    # Use the same race universe and fixed minimum purchase constraints.
    idx=np.flatnonzero(months>='2026-01');n=len(idx);N=len(RULES)
    returns=np.zeros((N,n),np.int64)
    race_details=[]
    for month in evalmonths:
        models=[[lgb.Booster(model_file=str(p)) for p in ps] for ps in model_paths(month)]
        for col,i in enumerate(idx):
            if months[i]!=month:continue
            records,scores=race_tickets(models,X,Z,horse,mask,i)
            paid=[{int(c):int(v) for c,v in zip(codes[d.BIDX[bt],i],vals[d.BIDX[bt],i]) if c} for bt in MARKETS]
            refund=set(refunds[i])
            # All portfolios fixed before settlement. Cash does not enter scoring.
            for ri,(f,k,markets) in enumerate(RULES):
                portfolio=make_portfolio(records,scores,f,k,markets)
                total,_=settle(portfolio,paid,refund);returns[ri,col]=total
            race_details.append(str(ids[i]))
        print('ENSEMBLE_MONTH_COMPLETE',month,int((months[idx]==month).sum()),N,flush=True)
    assert race_details==[str(ids[i]) for i in idx]
    # Construct one chronological cash array per rule and quota. Monthly
    # adaptive selection uses earlier months only (January is fixed warmup).
    monthvec=months[idx];rns=rn[idx];rids=ids[idx]
    perrule=[]
    for q in QUOTAS:
        select=rns<=q
        days=collections.Counter(str(r)[:-3] for r in rids[select])
        assert set(days)=={str(r)[:-3] for r in rids} and min(days.values())>=3
        perrule.extend((ri,q,select) for ri in range(N))
    K=len(perrule);M=len(evalmonths)
    st=np.zeros((K,M),np.int64);cash=np.zeros_like(st);mx=np.zeros_like(st)
    for k,(ri,q,s) in enumerate(perrule):
        for j,mo in enumerate(evalmonths):
            pos=s&(monthvec==mo);st[k,j]=int(pos.sum())*STAKE
            cash[k,j]=returns[ri,pos].sum();mx[k,j]=returns[ri,pos].max()
    assert np.all(st>0)
    def rule_id(k):
        ri,q,_=perrule[int(k)];f,t,ms=RULES[ri]
        return {'ensemble':f,'ticket_count':t,'markets':[MARKETS[j] for j in ms],'first_races_per_venue_day':q}
    found=[];tested=0
    hold=np.array([k>='2026-08' for k in evalmonths])
    def qualify(name,ks):
        nonlocal tested
        tested+=1
        ks=np.asarray(ks);jj=np.arange(M)
        ss=st[ks,jj];rr=cash[ks,jj];mm=mx[ks,jj]
        # Actual purchase scale. All August–December periods must be profitable,
        # even after removing the single largest return in that focus period.
        if not np.all(rr[hold]>ss[hold]):return
        if rr[hold].sum()-mm[hold].max()<=ss[hold].sum():return
        rec={'id':name,'monthly':{mo:{'stake_yen':int(ss[j]),'payout_yen':int(rr[j]),
              'roi_pct':100*float(rr[j])/ss[j],'rule':rule_id(ks[j])} for j,mo in enumerate(evalmonths)},
              'august_onward':{'stake_yen':int(ss[hold].sum()),'payout_yen':int(rr[hold].sum()),
              'roi_pct':100*float(rr[hold].sum())/ss[hold].sum(),
              'roi_ex_max_keep_stake_pct':100*float(rr[hold].sum()-mm[hold].max())/ss[hold].sum()},
              'full_2026':{'stake_yen':int(ss.sum()),'payout_yen':int(rr.sum()),'roi_pct':100*float(rr.sum())/ss.sum()},
              'all_2026_months_profitable':bool(np.all(rr>ss)),
              'minimum_races_per_venue_day':3,'minimum_race_stake_yen':2000,
              'historical_125_month_gate_not_tested':True,'retrospective_focus_selection':True}
        found.append(rec)
        # Reproducible monthly rule IDs and per-race cash ledger.
        rows=[]
        for j,mo in enumerate(evalmonths):
            ri,q,sel=perrule[int(ks[j])]
            for col in np.flatnonzero(sel&(monthvec==mo)):
                rows.append([str(rids[col]),STAKE,int(returns[ri,col]),int(ks[j])])
        assert sum(x[1] for x in rows)==ss.sum() and sum(x[2] for x in rows)==rr.sum()
        with gzip.open(OUT/f'ensemble-qualifying-{len(found)}-ledger.json.gz','wt',encoding='utf8') as fp:json.dump(rows,fp,separators=(',',':'))
    for k in range(K):qualify('fixed-'+str(k),np.full(M,k,dtype=np.int64))
    # Meta model selects a whole portfolio using only prior cash outcomes,
    # including drawdown/robustness objectives. No current-month labels.
    for window in (1,2,3,6,9,12):
        for metric in ('roi','trimmed','worst_month','profit','positive_fraction','shrinkage','median_roi'):
            ks=np.zeros(M,np.int64)
            for j in range(1,M):
                lo=max(0,j-window);r=cash[:,lo:j];s=st[:,lo:j];rr=r.sum(axis=1);ss=s.sum(axis=1)
                if metric=='roi':score=rr/ss
                elif metric=='trimmed':score=(rr-mx[:,lo:j].max(axis=1))/ss
                elif metric=='worst_month':score=(r/s).min(axis=1)
                elif metric=='profit':score=rr-ss
                elif metric=='positive_fraction':score=(r>s).mean(axis=1)+.001*np.minimum(rr/ss,10)
                elif metric=='shrinkage':score=(rr+500000*.75)/(ss+500000)
                else:score=np.median(r/s,axis=1)
                ks[j]=int(np.argmax(score))
            qualify(f'prior_cash-{window}-{metric}',ks)
    np.savez_compressed(OUT/'ensemble-replay-cash.npz',returns=returns,race_ids=rids,monthvec=monthvec,race_nos=rns,st=st,cash=cash,max_return=mx)
    (OUT/'ensemble-rule-index.json').write_text(json.dumps([rule_id(k) for k in range(K)],ensure_ascii=False))
    report={'feature_races':len(ids),'complete_market_races':{bt:int(complete[j].sum()) for j,bt in enumerate(d.BET_ORDER)},
            'months_evaluated':evalmonths,'focus_months':[k for k in evalmonths if k>='2026-08'],
            'reused_model_weights':432,'ensemble_fixed_policies':K,'total_new_policies_tested':tested,
            'focus_qualifying_models':found,'focus_qualifying_count':len(found),
            'all_2026_months_qualifying_count':sum(x['all_2026_months_profitable'] for x in found),
            'full_125_month_validation_not_completed':True,'shortlist':[],
            'production_modified':False,'actual_bets_placed':False}
    print('ENSEMBLE_DEVELOPMENT_DONE',json.dumps({k:v for k,v in report.items() if k not in ('focus_qualifying_models','shortlist')},ensure_ascii=False),flush=True)
    for r in found:print('ENSEMBLE_FOCUS_CANDIDATE',json.dumps(r,ensure_ascii=False),flush=True)
    return report
if __name__=='__main__':
    d.search=search;d.main()
