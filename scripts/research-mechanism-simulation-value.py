#!/usr/bin/env python3
"""Mechanism-conditioned race simulation, value scoring and sequential race selection.
Research only. Reuses permanent archived bytes. Outcome model is an intermediate
mechanism; selection and gates use actual yen, not prediction accuracy.
Archived final odds are a retrospective sensitivity branch, NEVER T-15 odds.
No new JRA/D1 fetch; no production writes; no actual wagering.
"""
import collections,gzip,importlib.util,itertools,json,math,os,sys
from pathlib import Path
import numpy as np
import lightgbm as lgb
ROOT=Path(__file__).resolve().parents[1]
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    obj=importlib.util.module_from_spec(spec);sys.modules[name]=obj;spec.loader.exec_module(obj);return obj
mech=module('mechanism','scripts/research-mechanism-informed-cash.py')
a=mech.a;d=a.d;m=a.m;old=d.old
arc=module('permanent_archive','scripts/restore-race-data-archive.py')
OUT=d.OUT/'sim';OUT.mkdir(parents=True,exist_ok=True)
ARCHIVE=Path(os.environ['PERMANENT_DATA_ARCHIVE']).resolve()
WINDOW=int(os.environ['SIM_WINDOW'])
STAKE=2000
MARKETS=a.MARKETS
TEMPS=(.55,1.,1.65)
STRENGTH=(.35,.85)
RISKS=(0.,.35,.75,1.2)
SETS=((0,1,2),(0,1,2,3),(0,1,2,3,4,5),(1,2,4),(0,1),(3,4,5))
COUNTS=(2,4,8,12,20)
MODES=('historical_cash','archived_final_proxy')
QUOTAS=(3,5,8,12)
QUANTILES=(0.,.35,.65,.85,.95)
BASE=list(itertools.product(MODES,TEMPS,STRENGTH,RISKS,SETS,COUNTS))
BASE_INDEX={x:i for i,x in enumerate(BASE)}
NAME_INDEX={s:i for i,s in enumerate(mech.NAMES)}
def get_entry(aid,name):
    rec=json.loads((ARCHIVE/'manifests'/f'{aid}.json').read_text())
    matches=[f for f in rec['files'] if Path(f['path']).name==name]
    assert len(matches)==1,(aid,name,len(matches))
    return arc.verified_bytes(ARCHIVE,matches[0])
def load_quotes():
    # Earlier official odds already archived. Keep complete vectors and actual
    # source timestamps/type. Never download the JRA website again.
    rows={};conflicts=set();sources=collections.Counter()
    for mf in sorted((ARCHIVE/'manifests').glob('*.json')):
        rec=json.loads(mf.read_text())
        for f in rec['files']:
            base=Path(f['path']).name
            if not (base.startswith('independent-year-final-odds-') and base.endswith('.jsonl.gz')):continue
            for line in gzip.decompress(arc.verified_bytes(ARCHIVE,f)).splitlines():
                q=json.loads(line);rid=str(q.get('raceId',''))
                if rid in conflicts:continue
                q=old.rows_from_vector(q)
                if q is None:continue
                if rid in rows:
                    if q!=rows[rid]:conflicts.add(rid);rows.pop(rid,None)
                else:rows[rid]=q;sources[rec['artifact_name']]+=1
    print('ARCHIVED_FINAL_ODDS_SCOPE',json.dumps({'races':len(rows),'conflicts_excluded_from_quote_use':len(conflicts),'by_year':dict(collections.Counter(r[:4] for r in rows)),'sources':sources},ensure_ascii=False),flush=True)
    return rows,conflicts
def feature_rows(X,Z,ix,mask):
    return np.concatenate([X[ix][mask[ix]],Z[ix][mask[ix]]],axis=1)
def band(surface,distance):
    # Condition-specific learning. Turf/dirt and sprint/mile/middle/long.
    return (surface,0 if distance<=1400 else 1 if distance<=1800 else 2 if distance<=2400 else 3)
def fit_one(F,y,w,seed):
    mdl=lgb.LGBMRegressor(objective='huber',n_estimators=100,learning_rate=.045,
           num_leaves=31,min_child_samples=80,reg_lambda=15,feature_fraction=.85,
           random_state=seed,n_jobs=4,verbosity=-1)
    mdl.fit(F,y,sample_weight=w)
    return mdl.booster_
def fit_outcome(X,Z,mask,finish,train,surf,dist,month):
    # Outcome stage: relative ability after conditioning on the declared race.
    # Win/loss accuracy is not a criterion. Predict relative finishing strength
    # as a latent input to exact scenario/ticket probabilities and cash search.
    fields=mask[train].sum(axis=1)
    target=1-(finish[train]-1)/np.maximum(fields[:,None]-1,1)
    valid=mask[train]&(finish[train]>0)
    F=np.concatenate([X[train],Z[train]],axis=2)[valid]
    y=target[valid].clip(0,1)
    w=np.broadcast_to(1/np.maximum(fields,1)[:,None],valid.shape)[valid]*12
    pooled=fit_one(F,y,w,20261207)
    folder=OUT/'outcome-models'/month;folder.mkdir(parents=True,exist_ok=True)
    pooled.save_model(str(folder/'pooled.txt'))
    specialized={}
    # Fit only meaningful surface/distance classes with enough observations.
    groups=collections.defaultdict(list)
    for k,i in enumerate(train):groups[band(surf[i],dist[i])].append(k)
    for (s,b),positions in groups.items():
        if len(positions)<160:continue
        pos=np.asarray(positions);ix=train[pos];v=valid[pos];Y=target[pos][v].clip(0,1)
        if len(Y)<1800:continue
        A=np.concatenate([X[ix],Z[ix]],axis=2)[v]
        W=np.broadcast_to(1/np.maximum(fields[pos],1)[:,None],v.shape)[v]*12
        z=fit_one(A,Y,W,20261207+b)
        key=(s,b);specialized[key]=z
        z.save_model(str(folder/f'{s}-{b}.txt'))
    return pooled,specialized
def zfeature(Z,i,n,key):
    return np.nan_to_num(Z[i,:n,NAME_INDEX[key]],nan=0.,posinf=0.,neginf=0.).clip(-3,3).astype(np.float64)
def standardized(x):
    return (x-x.mean())/max(.10,x.std())
def softmax(z):
    v=np.exp(np.clip(z-z.max(),-25,0));return v/v.sum()
def scenario_weights(X,i,n):
    # Fraction of declared runners with above-field historical early capacity.
    # The raw proxy isn't a true running position or known future pace.
    early=X[i,:n,NAME_INDEX['early_speed_residual']]
    ok=np.isfinite(early)
    # A compressed model of possible pace states, not a claim of causality.
    if ok.sum()<3:return np.array([.25,.5,.25])
    fast=float(np.mean(early[ok]>np.median(early[ok])+.10))
    pfast=min(.6,max(.15,.15+fast*.9))
    pslow=min(.45,max(.15,.45-fast*.6))
    return np.array([pslow,1-pslow-pfast,pfast])
POS={}
def positions(n):
    if n not in POS:
        dic,idx,pairs=old.positions_for(n)
        POS[n]=(dic,idx,pairs)
    return POS[n]
def probabilities(w,dic,idx,pairs):
    a0,b0,c0=dic['3連単'].T
    p3=w[a0]*w[b0]/np.maximum(1e-14,1-w[a0])*w[c0]/np.maximum(1e-14,1-w[a0]-w[b0])
    pt=np.bincount(idx,weights=p3,minlength=len(dic['3連複']))
    pw=np.bincount(pairs.ravel(),weights=np.repeat(pt,3),minlength=len(dic['ワイド']))
    a0,b0=dic['馬単'].T
    p2=w[a0]*w[b0]/np.maximum(1e-14,1-w[a0])
    a0,b0=dic['馬連'].T
    pm=w[a0]*w[b0]/np.maximum(1e-14,1-w[a0])+w[b0]*w[a0]/np.maximum(1e-14,1-w[b0])
    return np.concatenate([w,pw,pm,p2,pt,p3])
def build_ticket_arrays(X,Z,horse,mask,i,prior_models,codes,vals,refunds,quote):
    n=int(mask[i].sum());hs=horse[i,:n];dic,idx,pairs=positions(n)
    records=[];prices=[];expected=[];cash=[];marketids=[]
    valid_quote=quote is not None and set(quote['horses'])==set(map(int,hs))
    refund=set(refunds[i])
    for j,bt in enumerate(MARKETS):
        pos=dic[bt];hh=hs[pos];cc=hh[:,0].astype(np.int32)
        for t in range(1,pos.shape[1]):cc=19*cc+hh[:,t]
        F=a.feat(X,Z,i,pos,j in (3,5))
        # Two already saved cash models; no repeated training. Their forecasts
        # are historical-return estimates, NOT fabricated current odds.
        pr=np.stack([np.maximum(mod.predict(F,num_threads=1),0) for mod in prior_models[j]])
        pred=np.maximum(0,(pr[0]+pr[1])/2-.20*np.abs(pr[0]-pr[1]))
        expected.extend(pred)
        actual={int(c):int(v) for c,v in zip(codes[d.BIDX[bt],i],vals[d.BIDX[bt],i]) if c}
        for c,h in zip(cc,hh):
            hs0=tuple(map(int,h));combo='-'.join(map(str,hs0))
            cash.append(100 if refund.intersection(hs0) else actual.get(int(c),0))
            records.append((bt,combo));marketids.append(j)
            market=quote['officialOdds'].get(old.MARKETS[bt],{}) if valid_quote else {}
            # Historical final quotes only, and only for exact combination.
            q=old.policy.odd(market.get(combo)) if market else None
            prices.append(float(q) if q is not None and q>0 else np.nan)
    return records,np.array(expected),np.array(prices),np.array(cash,np.int64),np.array(marketids),dic,idx,pairs
def settle_variants(prob,prior,prices,actual,mi):
    # Three-stage score: mechanism-based probability, price/value, downside
    # regularization. Final-odds proxy is intentionally isolated.
    p=np.maximum(prob,1e-10)
    outputs={}
    for mode in MODES:
        observed=np.isfinite(prices)
        ev=prior.copy()
        if mode=='archived_final_proxy':
            # Use observed odds where recorded. Other races use historical
            # expected cash only; never pretend the current price is known.
            ev[observed]=.8*(p[observed]*prices[observed])+.2*prior[observed]
        ev=np.maximum(ev,1e-7)
        for risk in RISKS:
            score=np.log(ev)+risk*np.log(p)
            for ms in SETS:
                allowed=np.flatnonzero(np.isin(mi,ms))
                k=min(20,len(allowed))
                cand=allowed[np.argpartition(-score[allowed],k-1)[:k]]
                order=cand[np.lexsort((cand,-score[cand]))]
                for n in COUNTS:
                    take=order[:n]
                    amt=np.asarray(m.allocations(len(take)),np.int64)
                    assert amt.sum()==STAKE and np.all(amt>=100)
                    total=int(np.dot(actual[take],amt//100))
                    # Confidence derived only from model/observed-quote values.
                    confidence=float(np.dot(ev[take],amt)/STAKE)
                    coverage=float(np.dot(p[take],amt)/STAKE)
                    outputs[(mode,risk,ms,n)]=(total,confidence,coverage)
    return outputs
def cash_model_files():
    return [int(x) for x in os.environ['SIM_CASH_ARTIFACTS'].split(',')]
def load_cash_models(month):
    paths=[ROOT/'prior-cash-models'/str(aid)/'cash-models'/month for aid in cash_model_files()]
    assert len(paths)==2
    return [[lgb.Booster(model_file=str(p/f'market-{j}.txt')) for p in paths] for j in range(6)]
def search(X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds,pays,conflicts):
    codes,vals,complete=d.cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    assert len(ids)==35603 and complete.all() and not conflicts
    # Guard against new-data acquisition: all quotes read from permanent archive.
    quotes,qconflicts=load_quotes()
    Z,_=mech.normalize(X,mask)
    months=np.array([r[:7] for r in ids])
    evalmonths=[f'2026-{i:02d}' for i in range(1,13)]
    ix=np.flatnonzero(months>='2026-01');n=len(ix);P=len(BASE)
    returns=np.zeros((P,n),np.int64);confidence=np.zeros((P,n),np.float32);coverage=np.zeros_like(confidence)
    quote_races=[];quote_cells=0
    monthnum=np.array([a.monthly_index(mo) for mo in months])
    for month in evalmonths:
        t=a.monthly_index(month);train=np.flatnonzero((monthnum<t)&(monthnum>=t-WINDOW))
        assert len(train)>0 and max(months[train])<month
        pooled,specific=fit_outcome(X,Z,mask,finish,train,surface,dist,month)
        cashmodels=load_cash_models(month)
        for col,i in enumerate(ix):
            if months[i]!=month:continue
            nr=int(mask[i].sum());F=np.concatenate([X[i,:nr],Z[i,:nr]],axis=1)
            sub=specific.get(band(surface[i],dist[i]))
            base=pooled.predict(F,num_threads=1)
            if sub is not None:base=.4*base+.6*sub.predict(F,num_threads=1)
            base=standardized(base.astype(np.float64))
            early=zfeature(Z,i,nr,'relative_early_capacity')
            final=zfeature(Z,i,nr,'relative_final_capacity')
            endurance=zfeature(Z,i,nr,'endurance_distance_interaction')
            weight=zfeature(Z,i,nr,'relative_carried_mass')
            sw=scenario_weights(X,i,nr)
            records,prior,prices,actual,mi,dic,idx,pairs=build_ticket_arrays(X,Z,horse,mask,i,cashmodels,codes,vals,refunds,quotes.get(str(ids[i])))
            if np.isfinite(prices).any():quote_races.append(str(ids[i]));quote_cells+=int(np.isfinite(prices).sum())
            for temp,s in itertools.product(TEMPS,STRENGTH):
                # Field interactions: slow pace rewards acceleration; fast pace
                # rewards endurance and less relative load. Balanced is central.
                scenarios=[base+s*(.55*early+.35*final-.10*weight),
                           base+s*(.25*early+.25*final+.20*endurance-.10*weight),
                           base+s*(-.25*early+.55*final+.45*endurance-.25*weight)]
                p=sum(w*probabilities(softmax(z/temp),dic,idx,pairs) for w,z in zip(sw,scenarios))
                out=settle_variants(p,prior,prices,actual,mi)
                for (mode,risk,ms,k),(ret,c,cover) in out.items():
                    ri=BASE_INDEX[(mode,temp,s,risk,ms,k)]
                    returns[ri,col]=ret;confidence[ri,col]=c;coverage[ri,col]=cover
        print('SIM_MONTH_COMPLETE',month,int((months[ix]==month).sum()),'base_rules',P,'condition_models',len(specific),flush=True)
    rids=ids[ix];monthvec=months[ix];R=[]
    assert np.isfinite(confidence).all() and np.isfinite(coverage).all()
    # Sequential selection with quota guarantee. Each threshold is computed
    # from PREVIOUS MONTH confidence scores only. No hindsight race selection.
    allgrid=[]
    for month in evalmonths:
        ii=np.flatnonzero(monthvec==month)
        groups=collections.defaultdict(list)
        for col in ii:groups[str(rids[col])[:-3]].append(col)
        grid=np.full((len(groups),max(map(len,groups.values()))),-1,np.int32)
        for j,k in enumerate(sorted(groups)):
            cols=sorted(groups[k],key=lambda col:int(str(rids[col])[-2:]))
            grid[j,:len(cols)]=cols
        count=(grid>=0).sum(axis=1);assert count.min()>=3
        allgrid.append((ii,grid,count))
    K=P*len(QUOTAS)*len(QUANTILES);M=len(evalmonths)
    st=np.zeros((K,M),np.int64);cash=np.zeros_like(st);mx=np.zeros_like(st);hits=np.zeros_like(st)
    # Vectorized across all base policies: 28,800 actual rule definitions per
    # window, not a count of individual model operations.
    keys=list(itertools.product(range(P),QUOTAS,QUANTILES))
    for j,(ii,grid,counts) in enumerate(allgrid):
        hist=np.flatnonzero(monthvec<evalmonths[j])
        for qi,q in enumerate(QUOTAS):
            for vi,v in enumerate(QUANTILES):
                if not len(hist) or v==0:threshold=np.full(P,-np.inf)
                else:threshold=np.quantile(confidence[:,hist],v,axis=1)
                taken=np.zeros((P,len(counts)),np.int16)
                pr=np.zeros(P,np.int64);pm=np.zeros(P,np.int64);ph=np.zeros(P,np.int64)
                for race in range(grid.shape[1]):
                    col=grid[:,race];valid=col>=0
                    safe=np.maximum(col,0)
                    remaining=counts-race
                    yes=valid[None,:]&(taken<q)&((confidence[:,safe]>=threshold[:,None])|(remaining[None,:]<=np.maximum(3-taken,0)))
                    taken+=yes
                    ret=np.where(yes,returns[:,safe],0)
                    pr+=ret.sum(axis=1);pm=np.maximum(pm,ret.max(axis=1));ph+=(ret>0).sum(axis=1)
                assert taken.min()>=3
                rows=np.arange(P)*len(QUOTAS)*len(QUANTILES)+qi*len(QUANTILES)+vi
                st[rows,j]=taken.sum(axis=1)*STAKE;cash[rows,j]=pr;mx[rows,j]=pm;hits[rows,j]=ph
    def describe(k):
        ri,q,v=keys[int(k)];mode,temp,s,risk,ms,kcount=BASE[ri]
        return {'market_mode':mode,'temperature':temp,'scenario_strength':s,'risk_penalty':risk,
                'markets':[MARKETS[t] for t in ms],'tickets':kcount,'max_races_per_venue_day':q,'prior_confidence_quantile':v}
    hold=np.array([mo>='2026-08' for mo in evalmonths])
    allstats={'fixed_rules':K,'full_2026_profit_count':int(np.sum(cash.sum(axis=1)>st.sum(axis=1))),
       'august_total_profit_count':int(np.sum(cash[:,hold].sum(axis=1)>st[:,hold].sum(axis=1))),
       'august_monthly_profit_counts':dict(zip(evalmonths[7:],np.sum(cash[:,hold]>st[:,hold],axis=0).tolist()))}
    candidates=[];tested=0
    def evaluate(name,ks):
        nonlocal tested
        tested+=1
        ks=np.asarray(ks);jj=np.arange(M)
        ss=st[ks,jj];rr=cash[ks,jj];mm=mx[ks,jj];hh=hits[ks,jj]
        if not np.all(rr[hold]>ss[hold]):return
        if rr[hold].sum()-mm[hold].max()<=ss[hold].sum():return
        modes=sorted(set(describe(k)['market_mode'] for k in ks))
        cand={'id':name,'window_months':WINDOW,'modes':modes,
             'monthly':{mo:{'stake_yen':int(ss[j]),'payout_yen':int(rr[j]),'roi_pct':float(100*rr[j]/ss[j]),
                            'hit_races':int(hh[j]),'races':int(ss[j]//STAKE),'rule':describe(ks[j])} for j,mo in enumerate(evalmonths)},
             'full_2026':{'stake_yen':int(ss.sum()),'payout_yen':int(rr.sum()),'roi_pct':float(100*rr.sum()/ss.sum())},
             'august_onward':{'stake_yen':int(ss[hold].sum()),'payout_yen':int(rr[hold].sum()),
             'roi_pct':float(100*rr[hold].sum()/ss[hold].sum()),'roi_ex_max_keep_stake_pct':float(100*(rr[hold].sum()-mm[hold].max())/ss[hold].sum()),
             'hit_races':int(hh[hold].sum()),'races':int(ss[hold].sum()//STAKE)},
             'all_2026_months_profitable':bool(np.all(rr>ss)),'full_125_month_gate_not_tested':True,
             'archived_final_odds_proxy_not_t15':'archived_final_proxy' in modes,
             'minimum_stake_per_race_yen':STAKE,'minimum_races_per_venue_day':3}
        candidates.append(cand)
        print('SIM_FOCUS_CANDIDATE',json.dumps(cand,ensure_ascii=False),flush=True)
    for k in range(K):evaluate('fixed-'+str(k),np.full(M,k,np.int32))
    # Develop additional adaptive policies; entire policy is learned from
    # previous settled months. Split proxy and no-current-odds modes.
    for mode in MODES:
        eligible=np.array([k for k in range(K) if describe(k)['market_mode']==mode],np.int32)
        for win in (1,2,3,6,9,12):
            for metric in ('roi','trimmed','worst','median','shrinkage','profit','positive_months'):
                ks=np.full(M,eligible[0],np.int32)
                for j in range(1,M):
                    lo=max(0,j-win);r=cash[eligible,lo:j];s=st[eligible,lo:j];tot=r.sum(axis=1);amt=s.sum(axis=1)
                    if metric=='roi':score=tot/amt
                    elif metric=='trimmed':score=(tot-mx[eligible,lo:j].max(axis=1))/amt
                    elif metric=='worst':score=(r/s).min(axis=1)
                    elif metric=='median':score=np.median(r/s,axis=1)
                    elif metric=='profit':score=tot-amt
                    elif metric=='shrinkage':score=(tot+500000*.75)/(amt+500000)
                    else:score=(r>s).mean(axis=1)+.001*np.minimum(tot/amt,10)
                    ks[j]=eligible[int(np.argmax(score))]
                evaluate(f'{mode}-{win}-{metric}',ks)
    np.savez_compressed(OUT/'rule-monthly-cash.npz',st=st,cash=cash,max_return=mx,hits=hits,months=evalmonths)
    np.savez_compressed(OUT/'race-policy-inputs.npz',returns=returns,confidence=confidence,coverage=coverage,race_ids=rids)
    (OUT/'rule-index.json').write_text(json.dumps([describe(k) for k in range(K)],ensure_ascii=False))
    report={'feature_races':len(ids),'window_months':WINDOW,'base_ticket_policies':P,'rules_actually_tested':tested,
      'months':evalmonths,'august_focus_qualifying_models':candidates,'focus_count':len(candidates),
      'no_final_odds_focus_count':sum('archived_final_proxy' not in x['modes'] for x in candidates),
      'all_2026_months_count':sum(x['all_2026_months_profitable'] for x in candidates),
      'archived_final_odds_races_used':len(set(quote_races)),'archived_final_quote_cells':quote_cells,
      'quote_conflicts_not_used':len(qconflicts),'summary':allstats,'all_125_month_gate_not_tested':True,
      'no_t15_proof':True,'mechanism_hypotheses_not_causal_proof':True,'shortlist':[],
      'actual_bets_placed':False,'production_modified':False,'new_jra_or_d1_fetch':False}
    (OUT/'simulation-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('SIM_DEVELOPMENT_DONE',json.dumps({k:v for k,v in report.items() if k not in ('august_focus_qualifying_models','shortlist')},ensure_ascii=False),flush=True)
    return report
if __name__=='__main__':
    d.build=mech.build;d.search=search;d.main()
