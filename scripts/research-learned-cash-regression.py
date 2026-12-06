#!/usr/bin/env python3
"""NEW learned direct-ticket cash regression, rolling monthly, no finishing-position labels.
Actual historical payout per 100 yen is the target, with robust capped training
variants. Validation always uses unmodified settlement amounts. No fabricated odds.
Research only; no production writes, real wagering or historical ticket changes.
"""
import collections,gzip,json,os,sys,importlib.util,itertools,hashlib
from pathlib import Path
import numpy as np
import lightgbm as lgb
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('stable',ROOT/'scripts/research-monthly-stable-cash.py')
m=importlib.util.module_from_spec(spec);sys.modules['stable']=m;spec.loader.exec_module(m)
d=m.d;OUT=d.OUT
STAKE=2000
WINDOW=int(os.environ.get('CASH_WINDOW','12'))
CAP=float(os.environ.get('CASH_TRAIN_CAP','200'))
MARKETS=['単勝','ワイド','馬連','馬単','3連複','3連単']
START='2026-01'
HOLD='2026-08'
def encode(a):
    code=0
    for h in a:code=19*code+int(h)
    return code
def combs(n,k,ordered):
    return np.asarray(list(itertools.permutations(range(n),k) if ordered else itertools.combinations(range(n),k)),dtype=np.int16).reshape(-1,k)
def feat(X,Z,i,positions,ordered):
    # All 72 original pre-race variables; relative positions and raw scales.
    if positions.shape[1]==1:
        return np.concatenate([X[i,positions[:,0]],Z[i,positions[:,0]]],axis=1)
    raw=X[i,positions];rel=Z[i,positions]
    if ordered:
        return np.concatenate([raw.mean(axis=1),rel.reshape(len(positions),-1)],axis=1)
    return np.concatenate([raw.mean(axis=1),rel.mean(axis=1),rel.max(axis=1)-rel.min(axis=1)],axis=1)
def cash_for(code,paid):
    return np.fromiter((paid.get(int(c),0) for c in code),np.int64,count=len(code))
def sample_data(X,Z,horse,mask,ids,ix,j,codes,vals):
    bt=MARKETS[j];k=1 if j==0 else 2 if j<4 else 3;ordered=j in (3,5)
    bj=d.BIDX[bt]
    fs=[];ys=[];ww=[]
    rng=np.random.default_rng(20261206+j)
    cache={}
    for i in ix:
        n=int(mask[i].sum());key=(n,k,ordered)
        if key not in cache:cache[key]=combs(*key)
        pos=cache[key]
        if not len(pos):continue
        hh=horse[i,pos]
        cc=hh[:,0].astype(np.int32)
        for t in range(1,k):cc=19*cc+hh[:,t]
        paid={int(c):int(v) for c,v in zip(codes[bj,i],vals[bj,i]) if c}
        yy=cash_for(cc,paid);positive=np.flatnonzero(yy>0);negative=np.flatnonzero(yy==0)
        if k==1:sample=negative
        else:sample=rng.choice(negative,size=min(24 if k==2 else 32,len(negative)),replace=False)
        take=np.concatenate([positive,sample])
        if not len(take):continue
        weights=np.ones(len(take),np.float32)
        if len(sample):weights[len(positive):]=len(negative)/len(sample)
        fs.append(feat(X,Z,i,pos[take],ordered));ys.append(yy[take]/100.);ww.append(weights)
    assert fs
    return np.concatenate(fs),np.concatenate(ys).astype(np.float32),np.concatenate(ww)
def predict_race(model,X,Z,horse,mask,i,j,rank,codes,vals,refunds):
    bt=MARKETS[j];k=1 if j==0 else 2 if j<4 else 3;ordered=j in (3,5)
    n=int(mask[i].sum())
    # All single/pair tickets; triples from up to 8 horses ranked by learned
    # single-ticket cash, plus a second independently scored pool by wide cash
    # (the latter is not available before the single model; no results used).
    pool=np.arange(n,dtype=np.int16) if k<3 else np.sort(rank[:min(8,n)])
    pos=pool[combs(len(pool),k,ordered)]
    if not len(pos):return []
    hh=horse[i,pos]
    cc=hh[:,0].astype(np.int32)
    for t in range(1,k):cc=19*cc+hh[:,t]
    pred=np.maximum(model.predict(feat(X,Z,i,pos,ordered),num_threads=1),0)
    order=np.argsort(-pred,kind='stable')
    bj=d.BIDX[bt];paid={int(c):int(v) for c,v in zip(codes[bj,i],vals[bj,i]) if c}
    refund=set(refunds[i])
    return [(bt,int(cc[a]),float(pred[a]),100 if refund.intersection(map(int,hh[a])) else int(paid.get(int(cc[a]),0)),[int(h) for h in hh[a]]) for a in order[:3]]
def monthly_index(x):return int(x[:4])*12+int(x[5:7])-1
def portfolio(choices,name):
    top=[x[0] for x in choices if x]
    byscore=sorted(top,key=lambda x:-x[2])
    if name.startswith('single:'):
        return [(choices[MARKETS.index(name.split(':',1)[1])][0],2000)]
    if name.startswith('pair:'):
        a,b=name.split(':')[1:]
        return [(choices[MARKETS.index(a)][0],1000),(choices[MARKETS.index(b)][0],1000)]
    if name=='best2_equal':return [(byscore[0],1000),(byscore[1],1000)]
    if name=='best2_95_5':return [(byscore[0],1900),(byscore[1],100)]
    if name=='best3_equal':return list(zip(byscore[:3],[700,700,600]))
    if name=='best4_equal':return list(zip(byscore[:4],[500]*4))
    if name=='low_variance_mix':
        return [(choices[0][0],700),(choices[1][0],700),(choices[2][0],600)]
    if name.startswith('spread:'):
        ts=choices[MARKETS.index(name.split(':',1)[1])]
        am=m.allocations(len(ts))
        return list(zip(ts,am))
    raise ValueError(name)
def stats(rows):
    n=len(rows);stake=STAKE*n;cash=sum(r[2] for r in rows);mx=max((r[2] for r in rows),default=0)
    return {'races':n,'stake_yen':stake,'payout_yen':cash,'profit_yen':cash-stake,
            'roi_pct':100*cash/stake if n else None,'roi_ex_max_keep_stake_pct':100*(cash-mx)/stake if n else None,
            'hit_races':sum(r[2]>0 for r in rows)}
def search(X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds,pays,conflicts):
    codes,vals,complete=d.cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    assert len(ids)==35603 and complete.all() and not conflicts
    n=len(ids);keys,grid,counts=m.meeting_grid(ids);months=np.array([r[:7] for r in ids]);midx=np.array([monthly_index(x) for x in months])
    # Compute relative pre-race features without changing raw values.
    Z,_=d.rank_scores(X.copy(),mask)
    evalmonths=sorted(set(months[months>=START]));assert evalmonths==[f'2026-{i:02d}' for i in range(1,13)]
    policies=['single:'+x for x in MARKETS]+['pair:'+a+':'+b for a,b in itertools.combinations(MARKETS,2)]+['best2_equal','best2_95_5','best3_equal','best4_equal','low_variance_mix']+['spread:'+x for x in MARKETS]
    quotas=[3,5,8,12]
    K=len(policies)*len(quotas)
    period_rows={f'{p}|{q}':{} for p in policies for q in quotas}
    # Fit new independent regression models every month, with prior settlement
    # data only. Train robust variants across workflow matrix. No current-month labels.
    for month in evalmonths:
        t=monthly_index(month);train=np.flatnonzero((midx<t)&(midx>=t-WINDOW));test=np.flatnonzero(midx==t)
        assert len(train)>0 and max(months[train])<month and len(test)>0
        models=[]
        for j,bt in enumerate(MARKETS):
            F,y,w=sample_data(X,Z,horse,mask,ids,train,j,codes,vals)
            assert np.any(y>0)
            target=np.minimum(y,CAP) if CAP>0 else y
            # Weighted regression directly estimates payout multiple, not win probability.
            # Sample weights restore the full ticket population after negative subsampling.
            mdl=lgb.LGBMRegressor(objective='regression',n_estimators=90,learning_rate=.06,
                    num_leaves=31,min_child_samples=80,reg_lambda=15,feature_fraction=.8,
                    random_state=20261206+j,n_jobs=4,verbosity=-1)
            mdl.fit(F,target,sample_weight=w)
            models.append(mdl.booster_)
            modeldir=OUT/'cash-models'/month;modeldir.mkdir(parents=True,exist_ok=True)
            mdl.booster_.save_model(str(modeldir/f'market-{j}.txt'))
            del F,y,w,target,mdl
        print('CASH_MODELS_FITTED',WINDOW,CAP,month,len(train),len(test),flush=True)
        for i in test:
            # Rank candidate triples using learned single-market return, not results.
            positions=np.arange(int(mask[i].sum()),dtype=np.int16)[:,None]
            scores=models[0].predict(feat(X,Z,i,positions,False),num_threads=1)
            rank=np.argsort(-scores,kind='stable')
            choices=[predict_race(model,X,Z,horse,mask,i,j,rank,codes,vals,refunds) for j,model in enumerate(models)]
            assert all(choices),(ids[i],choices)
            for p in policies:
                tickets=portfolio(choices,p)
                assert sum(a for _,a in tickets)==STAKE and all(a>=100 and a%100==0 for _,a in tickets)
                cash=sum(t[3]*(a//100) for t,a in tickets)
                record=[str(ids[i]),[[t[0],'-'.join(map(str,t[4])),a,t[3]] for t,a in tickets],int(cash)]
                for q in quotas:
                    # At least 3 conducted races per venue-day; no after-the-fact
                    # ranking of other races on that day. 2026 has no short meetings.
                    if int(rn[i])<=q:period_rows[f'{p}|{q}'].setdefault(month,[]).append(record)
        print('CASH_MONTH_COMPLETE',WINDOW,CAP,month,flush=True)
    # Verify quota at race-record level and aggregate exact original cash.
    summaries={};candidates=[]
    for rule,rs in period_rows.items():
        assert sorted(rs)==evalmonths
        for month,rr in rs.items():
            got=collections.Counter(r[0][:-3] for r in rr)
            want={str(ids[i])[:-3] for i in np.flatnonzero(months==month)}
            assert set(got)==want and min(got.values())>=3,(rule,month)
        summaries[rule]={k:stats(v) for k,v in rs.items()}
    def qualify(name,rs,selection_basis):
        a=[r for k in evalmonths for r in rs[k]]
        h=[r for k in evalmonths if k>=HOLD for r in rs[k]]
        sm={k:stats(v) for k,v in rs.items()}
        hs=stats(h);full=stats(a)
        # 2026 August onward is an explicit separate development milestone.
        # Full historic 125-month criterion is NOT waived or claimed verified.
        if not all(sm[k]['roi_pct']>100 for k in evalmonths if k>=HOLD):return
        if hs['roi_ex_max_keep_stake_pct']<=100:return
        c={'id':name,'window_months':WINDOW,'training_payout_cap_multiple':CAP,'selection_basis':selection_basis,
           'full':{**full,'roi_exact_pct':full['roi_pct']},'august_onward':hs,'monthly':sm,
           'all_2026_months_profitable':all(x['roi_pct']>100 for x in sm.values()),
           'minimum_purchased_races_per_venue_day':3,'minimum_stake_per_race_yen':2000,
           'historical_125_month_gate_not_tested':True,'holdout_searched_retrospectively':True}
        candidates.append(c)
        with gzip.open(OUT/(f'qualifying-{len(candidates)}-purchases.json.gz'),'wt',encoding='utf8') as fp:
            json.dump(rs,fp,ensure_ascii=False,separators=(',',':'))
    for rule,rs in period_rows.items():qualify(rule,rs,'fixed portfolio, monthly cash-trained regressors')
    # Prospective-style rule selection uses only already settled months.
    rules=list(period_rows)
    for win in (1,2,3,6,12):
        for metric in ('roi','trimmed','worst_month','profit'):
            rs={};selected={}
            for i,k in enumerate(evalmonths):
                if i==0:best='low_variance_mix|5'
                else:
                    hist=evalmonths[max(0,i-win):i]
                    def value(rule):
                        rows=[r for h in hist for r in period_rows[rule][h]]
                        st=stats(rows)
                        if metric=='roi':return st['roi_pct']
                        if metric=='trimmed':return st['roi_ex_max_keep_stake_pct']
                        if metric=='profit':return st['profit_yen']
                        return min(summaries[rule][h]['roi_pct'] for h in hist)
                    best=max(rules,key=value)
                rs[k]=period_rows[best][k];selected[k]=best
            qualify(f'rolling_{win}_{metric}',rs,selected)
    (OUT/'cash-regression-all-period-summaries.json').write_text(json.dumps(summaries,ensure_ascii=False,indent=2))
    report={'feature_races':n,'window_months':WINDOW,'training_cap_multiple':CAP,'months_evaluated':evalmonths,
       'august_onward_months':[k for k in evalmonths if k>=HOLD],
       'model_training_target':'actual paid yen per 100 yen ticket, optional capped training only',
       'fixed_portfolios_tested':K,'adaptive_portfolios_tested':20,'markets':MARKETS,
       'full_historical_125_month_validation_not_completed':True,
       'complete_market_races':{bt:int(complete[j].sum()) for j,bt in enumerate(d.BET_ORDER)},
       'august_onward_qualifying_models':candidates,'shortlist':[c for c in candidates if c['all_2026_months_profitable']],
       'production_modified':False,'actual_bets_placed':False}
    print('CASH_MODEL_DEVELOPMENT_DONE',json.dumps({k:v for k,v in report.items() if k not in ('shortlist','august_onward_qualifying_models')},ensure_ascii=False),len(candidates),flush=True)
    for c in candidates:print('AUGUST_ONWARD_MODEL',json.dumps(c,ensure_ascii=False),flush=True)
    return report
if __name__=='__main__':
    d.search=search;d.main()
