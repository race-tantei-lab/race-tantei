#!/usr/bin/env python3
"""Full historical universe, chronological mechanism and direct-cash model.
Every eligible race is included in evaluation. No calendar-year or recent
period preference. The two boundary months have unequal exposure: retain
every yen in total and observed annual results; separately report incomplete
months, never average unweighted monthly ROI. No retrospective current odds.
No new JRA/D1 requests; no production changes; no real bets.
"""
import collections,datetime as dt,itertools,importlib.util,json,os,sys,math
from pathlib import Path
import numpy as np
import lightgbm as lgb
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'full-history-cash';OUT.mkdir(exist_ok=True)
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
mech=load('full_mech','scripts/research-mechanism-informed-cash.py')
a=mech.a;d=a.d;m=a.m
ORIGINAL_FEATURE_BUILD=d.build
STAKE=2000
WINDOW=int(os.environ['FULL_WINDOW'])
NAMES=list(mech.NAMES)+list(d.features)
NI={n:i for i,n in enumerate(NAMES)}
RANK_NAMES=['ability_prior','distance_ability','early_capacity','late_capacity','learned_ability',
            'direct_cash20','direct_cash100','ability_cash20','ability_cash100',
            'slow_pace','fast_pace','class_ability_cash']
SCHEMES=('surface_distance','venue_surface','class_surface','venue_distance','field_distance','race_phase','all')
HORIZONS=(1,3,6,12,24,0)
SHRINK=(12,48,144)
CAPS=(8000,30000,100000,1000000000)
RISKS=(0.,.5,1.25)
QUOTAS=(3,5,8,12)
GATES=(0.,.40,.70,.90)
def combined(universe,days,meta):
    # Both original 72 and 55 mechanism features. Chronological date barrier
    # in both implementations. No retrospective current finishing position or odds.
    b=mech.build(universe,days,meta)
    orig=ORIGINAL_FEATURE_BUILD(universe,days,meta)
    for k in (1,2,3,4):
        assert np.array_equal(b[k],orig[k]),('FEATURE_ALIGNMENT',k)
    return (np.concatenate([b[0],orig[0]],axis=2),)+b[1:]
def zscale(x,mask):
    z=np.where(mask,x,np.nan)
    count=np.sum(np.isfinite(z),axis=1)
    mu=np.divide(np.nansum(z,axis=1),count,out=np.zeros(len(z),np.float32),where=count>0)
    delta=z-mu[:,None]
    sd=np.sqrt(np.divide(np.nansum(delta*delta,axis=1),count,out=np.ones(len(z),np.float32),where=count>0))
    return np.where(mask,np.nan_to_num(delta/np.maximum(sd[:,None],1e-5),nan=0.,posinf=0.,neginf=0.).clip(-5,5),0).astype(np.float32)
def frows(X,Z,mask,ix):
    return np.concatenate([X[ix][mask[ix]],Z[ix][mask[ix]]],axis=1)
def train_predict(X,Z,mask,horse,finish,months,dates,codes,values):
    n=len(months)
    early=zscale(X[:,:,NI['relative_early_capacity']],mask)
    late=zscale(X[:,:,NI['relative_final_capacity']],mask)
    speed=zscale(X[:,:,NI['relative_whole_capacity']],mask)
    fit=zscale(X[:,:,NI['relative_distance_fit']],mask)
    mass=zscale(X[:,:,NI['relative_carried_mass']],mask)
    cls=zscale(X[:,:,NI['ability_class_gap']],mask)
    endurance=zscale(X[:,:,NI['endurance_distance_interaction']],mask)
    reliability=np.nan_to_num(X[:,:,NI['past_reliability']],nan=0.).clip(0,1)
    prior=.36*speed+.24*fit+.20*cls+.14*late+.06*early-.10*mass
    # Unknown historical speed is not an observed zero speed: its contribution
    # is shrunk to neutral, and reliability remains an input to learned models.
    prior=prior*(.5+.5*reliability)
    rank=prior.copy();c20=prior.copy();c100=prior.copy()
    # Direct expected return for a unit win ticket, INCLUDING losing tickets.
    # Actual payout retained in evaluation; caps affect learning only.
    j=d.BIDX['単勝']
    win_cash=((codes[j,:,None,:]==horse[:,:,None])*values[j,:,None,:]).sum(axis=2,dtype=np.int64)/100.
    fields=mask.sum(axis=1)
    target=1-(finish-1)/np.maximum(fields[:,None]-1,1)
    target=np.where(finish>0,target.clip(0,1),0)
    # First observed month is cold-start, evaluated with fixed mechanism
    # priors. Refit quarterly using all/rolling past months only.
    monthlist=sorted(set(months))
    date0=dt.date.fromisoformat(dates[0]);rows=[]
    for q,start in enumerate(range(0,len(monthlist),3)):
        block=monthlist[start:start+3];first=block[0]
        train=np.flatnonzero(months<first)
        if WINDOW:
            t=a.monthly_index(first)
            train=train[np.array([a.monthly_index(x)>=t-WINDOW for x in months[train]],dtype=bool)]
        test=np.flatnonzero(np.isin(months,block))
        assert not len(train) or max(months[train])<first
        if not len(train):
            rows.append({'test_months':block,'train_races':0,'method':'fixed_mechanism_prior'})
            continue
        F=frows(X,Z,mask,train);G=frows(X,Z,mask,test)
        w=np.broadcast_to((12/np.maximum(fields[train],1))[:,None],mask[train].shape)[mask[train]]
        labels=(target[train][mask[train]],np.minimum(win_cash[train][mask[train]],20),np.minimum(win_cash[train][mask[train]],100))
        folder=OUT/'weights'/first;folder.mkdir(parents=True,exist_ok=True)
        for name,label,dest in zip(('ability','cash20','cash100'),labels,(rank,c20,c100)):
            mdl=lgb.LGBMRegressor(objective='regression',n_estimators=85,learning_rate=.055,num_leaves=31,
                min_child_samples=80,reg_lambda=15,random_state=20261207,n_jobs=4,verbosity=-1)
            mdl.fit(F,label,sample_weight=w)
            out=np.zeros(mask[test].shape,np.float32);out[mask[test]]=mdl.predict(G,num_threads=4)
            dest[test]=out
            mdl.booster_.save_model(str(folder/(name+'.txt')))
        rows.append({'test_months':block,'train_races':len(train),'train_first':str(min(months[train])),'train_last':str(max(months[train]))})
        print('FULL_HISTORY_TRAIN_BLOCK',first,len(train),len(test),flush=True)
        del F,G
    rank=zscale(rank,mask);c20=zscale(c20,mask);c100=zscale(c100,mask)
    scores=[prior,.48*fit+.25*speed+.20*cls-.12*mass,.55*early+.30*speed+.15*cls-.10*mass,
            .50*late+.25*fit+.20*endurance+.15*cls-.10*mass,rank,c20,c100,
            .70*rank+.30*c20,.65*rank+.35*c100,.65*rank+.25*early+.10*late-.10*mass,
            .60*rank+.30*late+.20*endurance-.10*early-.10*mass,.50*rank+.20*cls+.30*c20]
    (OUT/'training-chronology.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
    return scores,rows
def settlement(tickets,codes,values,refund_matrix):
    amounts=m.allocations(len(tickets))
    assert sum(amounts)==STAKE and min(amounts)>=100
    rr=np.zeros(codes.shape[1],np.int64);ix=np.arange(len(rr))
    for (j,c),amt in zip(tickets,amounts):
        c=np.asarray(c,np.int32);pay=((codes[j]==c[:,None])*values[j]).sum(axis=1,dtype=np.int64)
        refund=np.zeros(len(c),bool);v=c.copy()
        for k in range(3):
            h=v%19;refund|=refund_matrix[ix,h];v//=19
        rr+=np.where(refund,100,pay)*(amt//100)
    return rr
def make_base(scores,mask,horse,codes,values,refunds):
    rs=[];conf=[];descs=[]
    refund_matrix=np.zeros((len(horse),19),bool)
    for i,hs in enumerate(refunds):
        for h in hs:
            if 1<=h<=18:refund_matrix[i,h]=True
    for name,s in zip(RANK_NAMES,scores):
        h,v=d.rank_four(s,mask,horse)
        gap=np.maximum(0,v[:,0]-v[:,1]).astype(np.float32)
        variants=m.expanded_tickets(h)
        # Add diversified portfolios with differing structures. Preserve all
        # six markets and stake 2,000 exactly. No price data manufactured.
        a0,b0,c0=h[:,:3].T
        pair=lambda x,y:19*np.minimum(x,y)+np.maximum(x,y)
        trio=lambda x,y,z:361*np.sort(np.stack([x,y,z]),axis=0)[0]+19*np.sort(np.stack([x,y,z]),axis=0)[1]+np.sort(np.stack([x,y,z]),axis=0)[2]
        variants.extend([('単勝＋馬連',[(d.BIDX['単勝'],a0),(d.BIDX['馬連'],pair(a0,b0))]),
                        ('ワイド＋3連複',[(d.BIDX['ワイド'],pair(a0,b0)),(d.BIDX['3連複'],trio(a0,b0,c0))]),
                        ('単勝＋馬単＋3連複',[(d.BIDX['単勝'],a0),(d.BIDX['馬単'],19*a0+b0),(d.BIDX['3連複'],trio(a0,b0,c0))])])
        for k,(label,tickets) in enumerate(variants):
            rs.append(settlement(tickets,codes,values,refund_matrix));conf.append(gap)
            descs.append({'rank_model':name,'ticket_rule':label,'ticket_index':k,'ticket_count':len(tickets)})
    return np.stack(rs),np.stack(conf),descs
def context_rows(scheme,surface,dist,venue,classes,rn,field):
    result=[]
    for s,D,v,c,r,n in zip(surface,dist,venue,classes,rn,field):
        b=0 if D<=1400 else 1 if D<=1800 else 2 if D<=2400 else 3
        f=0 if n<=8 else 1 if n<=12 else 2
        if scheme=='surface_distance':key=(s,b)
        elif scheme=='venue_surface':key=(v,s)
        elif scheme=='class_surface':key=(c,s)
        elif scheme=='venue_distance':key=(v,s,b)
        elif scheme=='field_distance':key=(f,s,b)
        elif scheme=='race_phase':key=(s,b,(r-1)//4)
        else:key=(0,)
        result.append(key)
    return result
def cash_summary(st,rr,hit,mx):
    stake=int(np.sum(st));pay=int(np.sum(rr));n=stake//STAKE
    maximum=int(np.max(mx)) if len(mx) else 0
    return {'stake_yen':stake,'payout_yen':pay,'profit_yen':pay-stake,'roi_exact_pct':100*pay/stake if stake else None,
      'roi_ex_max_keep_stake_pct':100*(pay-maximum)/stake if stake else None,'maximum_race_payout_yen':maximum,
      'races':n,'hit_races':int(np.sum(hit)),'hit_rate_pct':100*int(np.sum(hit))/n if n else None}
def search(X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds,pays,conflicts):
    assert len(ids)==35603
    codes,values,complete=d.cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    assert complete.all() and not conflicts
    # Race ids are chronological; reorder explicitly, including feature arrays.
    order=np.argsort(ids,kind='stable')
    X,mask,horse,finish,ids,classes,surface,dist,venue,rn=[v[order] for v in (X,mask,horse,finish,ids,classes,surface,dist,venue,rn)]
    codes=codes[:,order];values=values[:,order];refunds=[refunds[i] for i in order]
    months=np.array([r[:7] for r in ids]);dates=np.array([r[:10] for r in ids])
    monthlist=sorted(set(months));M=len(monthlist);assert M==125,(M,monthlist[0],monthlist[-1])
    mi=np.searchsorted(monthlist,months);N=len(ids)
    assert monthlist[0]=='2016-08' and monthlist[-1]=='2026-12'
    Z,_=mech.normalize(X,mask)
    scores,training=train_predict(X,Z,mask,horse,finish,months,dates,codes,values)
    R,C,descs=make_base(scores,mask,horse,codes,values,refunds);P=len(descs)
    # Save chronological race-level reusable predictions and settlement arrays,
    # including actual rank orders for reproduction of candidate buys.
    np.savez_compressed(OUT/'base-cash-and-confidence.npz',returns=R,confidence=C,race_ids=ids,horse=horse,mask=mask,scores=np.stack(scores))
    (OUT/'base-policy-index.json').write_text(json.dumps(descs,ensure_ascii=False))
    del Z,X,scores
    groups=collections.defaultdict(list)
    for i,r in enumerate(ids):groups[r[:-3]].append(i)
    short={k:len(v) for k,v in groups.items() if len(v)<3}
    assert short=={'2020-03-29-nakayama':2},short
    grids=[]
    for month in monthlist:
        gs=[np.array(v,np.int32) for k,v in sorted(groups.items()) if k.startswith(month)]
        grid=np.full((len(gs),max(map(len,gs))),-1,np.int32)
        for j,g in enumerate(gs):grid[j,:len(g)]=g
        grids.append(grid)
    # All complete calendar months, no arbitrary recent-time holdout. Boundary
    # partial months are included in weighted full ROI and annual observed ROI,
    # shown separately, and do not have the same weight as a completed month.
    fullmonth=np.array([j not in (0,M-1) for j in range(M)])
    years=sorted(set(r[:4] for r in ids));year_masks=[np.array([mo.startswith(y) for mo in monthlist]) for y in years]
    nmonth=np.bincount(mi,minlength=M)
    rule_configs=list(itertools.product(HORIZONS,SHRINK,CAPS,RISKS))
    L=len(rule_configs)
    candidate_count=0;allcount=0;allmonthly=0;total_positive=0;allannual=0;best=[];manifest=[]
    # Stable candidate test starts with actual cash profitability, then all
    # yearly and full calendar-month results. No count of failed models as
    # successful candidates; no result selected by the final months.
    def process(st,cash,hits,mx,rule_keys,scheme,choices=None,mean_pred=None,gate_scores=None):
        nonlocal allcount,candidate_count,total_positive,allannual,allmonthly
        n=len(st);allcount+=n
        assert np.all(st>0)
        total=cash.sum(axis=1);sp=st.sum(axis=1)
        ex=(total-mx.max(axis=1))>sp
        prof=total>sp
        ann=np.logical_and.reduce([cash[:,yy].sum(axis=1)>st[:,yy].sum(axis=1) for yy in year_masks])
        mo=np.all(cash[:,fullmonth]>st[:,fullmonth],axis=1)
        total_positive+=int(prof.sum());allannual+=int((prof&ann).sum());allmonthly+=int((prof&mo).sum())
        ok=np.flatnonzero(prof&ex&ann&mo)
        candidate_count+=len(ok)
        for k in ok:
            rr=cash[k];ss=st[k];hh=hits[k];mm=mx[k]
            key=rule_keys[k]
            rec={'id':f'{scheme}-{k}','scheme':scheme,'rule':key,'window_months':WINDOW,
              'full':cash_summary(ss,rr,hh,mm),
              'annual':{year:cash_summary(ss[yy],rr[yy],hh[yy],mm[yy]) for year,yy in zip(years,year_masks)},
              'monthly':{month:cash_summary(ss[j:j+1],rr[j:j+1],hh[j:j+1],mm[j:j+1]) for j,month in enumerate(monthlist)},
              'boundary_months_partial':[monthlist[0],monthlist[-1]],'all_complete_months_profitable':True,
              'all_observed_years_profitable':True,'current_final_odds_used':False,'minimum_stake_yen':STAKE,
              'minimum_races_per_venue_day':3,'physical_two_race_exception':short}
            if choices is not None:
                ri,kind,q,quant=key
                # Preserve actual race decisions and input basis.
                p=OUT/'candidates'/rec['id'];p.mkdir(parents=True,exist_ok=True)
                np.savez_compressed(p/'policy-decisions.npz',race_ids=ids,base_policy=choices[ri],
                    gate_score=gate_scores[kind][ri],expected_cash=mean_pred[ri])
            (OUT/'candidates').mkdir(exist_ok=True)
            (OUT/'candidates'/f"{rec['id']}.json").write_text(json.dumps(rec,ensure_ascii=False,indent=2))
            best.append(rec)
        # Persist every evaluated policy cash table, never overwrite input cash.
        np.savez_compressed(OUT/f'{scheme}-monthly-results.npz',stake=st,cash=cash,hits=hits,max_return=mx,months=monthlist)
        (OUT/f'{scheme}-rule-index.json').write_text(json.dumps(rule_keys,ensure_ascii=False))
        manifest.append({'scheme':scheme,'rules':n,'full_profit':int(prof.sum()),'all_annual_profit':int((prof&ann).sum()),'all_complete_months_profit':int((prof&mo).sum()),'qualified':len(ok)})
        print('FULL_HISTORY_CONTEXT_RESULT',json.dumps(manifest[-1],ensure_ascii=False),flush=True)
    # Test predeclared static policies over identical full periods as useful
    # controls. Not a repeat of old feature-grid searches: these rankings are
    # trained chronologically from the new mechanism/cash architecture.
    def replay(vals,gate_scores,keys,selection_ids,scheme,choices=None,pred=None):
        K=len(keys);st=np.zeros((K,M),np.int64);cash=np.zeros_like(st);hits=np.zeros_like(st);mx=np.zeros_like(st)
        kindex={key:i for i,key in enumerate(keys)}
        L0=vals.shape[0]
        for kind,S in gate_scores.items():
            for j,grid in enumerate(grids):
                hist=np.flatnonzero((mi<j)&(mi>=max(0,j-3)))
                cnt=(grid>=0).sum(axis=1);required=np.minimum(cnt,3)
                for quant in GATES:
                    threshold=np.quantile(S[:,hist],quant,axis=1) if len(hist) and quant else np.full(L0,-np.inf)
                    for q in QUOTAS:
                        taken=np.zeros((L0,len(cnt)),np.int16)
                        rsum=np.zeros(L0,np.int64);rmx=np.zeros(L0,np.int64);rh=np.zeros(L0,np.int64)
                        for col in range(grid.shape[1]):
                            ix=grid[:,col];valid=ix>=0;safe=np.maximum(ix,0)
                            yes=valid[None,:]&(taken<q)&((S[:,safe]>=threshold[:,None])|((cnt-col)[None,:]<=np.maximum(required[None,:]-taken,0)))
                            taken+=yes
                            rr=np.where(yes,vals[:,safe],0)
                            rsum+=rr.sum(axis=1);rmx=np.maximum(rmx,rr.max(axis=1));rh+=(rr>0).sum(axis=1)
                        assert np.all(taken>=required[None,:])
                        dest=[kindex[(ri,kind,q,quant)] for ri in range(L0)]
                        st[dest,j]=taken.sum(axis=1)*STAKE;cash[dest,j]=rsum;mx[dest,j]=rmx;hits[dest,j]=rh
        process(st,cash,hits,mx,keys,scheme,choices,pred,gate_scores)
    keys=list(itertools.product(range(P),['rank_gap'],QUOTAS,GATES))
    replay(R,{'rank_gap':C},keys,None,'static-new-model')
    # Learned ticket policy selected by past actual net cash in matching
    # circumstances. Pool sparse groups toward the global rate by sample size.
    # Every current month receives policies fitted only on prior months.
    for scheme in SCHEMES:
        ctx=context_rows(scheme,surface,dist,venue,classes,rn,mask.sum(axis=1))
        by=collections.defaultdict(list)
        for i,k in enumerate(ctx):by[k].append(i)
        choice=np.zeros((L,N),np.int16);pred=np.zeros((L,N),np.float32)
        for cap in CAPS:
            sub=[i for i,k in enumerate(rule_configs) if k[2]==cap]
            rr=np.minimum(R,cap).astype(np.float32)/STAKE
            rr2=np.minimum(rr,20)**2
            g1=np.stack([rr[:,mi==j].sum(axis=1,dtype=np.float64) for j in range(M)],axis=1)
            g2=np.stack([rr2[:,mi==j].sum(axis=1,dtype=np.float64) for j in range(M)],axis=1)
            g1=np.concatenate([np.zeros((P,1)),np.cumsum(g1,axis=1)],axis=1)
            g2=np.concatenate([np.zeros((P,1)),np.cumsum(g2,axis=1)],axis=1)
            gn=np.r_[0,np.cumsum(nmonth)]
            for k,ix0 in by.items():
                ix=np.array(ix0,np.int32);jm=mi[ix];counts=np.bincount(jm,minlength=M);cn=np.r_[0,np.cumsum(counts)]
                ls=np.zeros((P,M),np.float64);l2=np.zeros_like(ls)
                for j in np.flatnonzero(counts):
                    take=ix[jm==j];ls[:,j]=rr[:,take].sum(axis=1,dtype=np.float64);l2[:,j]=rr2[:,take].sum(axis=1,dtype=np.float64)
                ls=np.concatenate([np.zeros((P,1)),np.cumsum(ls,axis=1)],axis=1)
                l2=np.concatenate([np.zeros((P,1)),np.cumsum(l2,axis=1)],axis=1)
                for j in np.flatnonzero(counts):
                    test=ix[jm==j]
                    for ri in sub:
                        h,sh,_,risk=rule_configs[ri];lo=0 if not h else max(0,j-h)
                        ng=gn[j]-gn[lo];nl=cn[j]-cn[lo]
                        # Cold-start policy is fixed before observed outcomes.
                        if not ng:
                            choice[ri,test]=0;pred[ri,test]=.75;continue
                        glob=(g1[:,j]-g1[:,lo]+.75*24)/(ng+24)
                        glob2=(g2[:,j]-g2[:,lo]+24)/(ng+24)
                        mean=(ls[:,j]-ls[:,lo]+sh*glob)/(nl+sh)
                        sec=(l2[:,j]-l2[:,lo]+sh*glob2)/(nl+sh)
                        sd=np.sqrt(np.maximum(0,sec-np.minimum(mean,20)**2))
                        score=mean-risk*sd/np.sqrt(nl+sh)
                        p=int(np.argmax(score));choice[ri,test]=p;pred[ri,test]=score[p]
            del rr,rr2,g1,g2
        vals=R[choice,np.arange(N)[None,:]]
        confidence=C[choice,np.arange(N)[None,:]]
        gate_scores={'expected_cash':pred,'cash_and_rank':pred*np.log1p(confidence)}
        keys=list(itertools.product(range(L),gate_scores.keys(),QUOTAS,GATES))
        (OUT/f'{scheme}-learning-index.json').write_text(json.dumps(rule_configs))
        np.savez_compressed(OUT/f'{scheme}-choices.npz',choice=choice,pred=pred)
        replay(vals,gate_scores,keys,None,scheme,choice,pred)
        del vals,confidence,gate_scores,choice,pred
    best.sort(key=lambda c:(c['full']['roi_ex_max_keep_stake_pct'],c['full']['roi_exact_pct']),reverse=True)
    report={'feature_races':N,'all_eligible_races_evaluated':True,'first_race':str(ids[0]),'last_race':str(ids[-1]),
       'months':monthlist,'complete_months':int(fullmonth.sum()),'partial_boundary_months':[monthlist[0],monthlist[-1]],
       'annual_periods':years,'full_period_weighted_cash':True,'no_recent_period_preference':True,
       'window_months':WINDOW,'feature_count':len(NAMES),'base_policies':P,'rules_actually_evaluated':allcount,
       'full_period_profit_count':total_positive,'full_and_annual_profit_count':allannual,'full_and_complete_month_profit_count':allmonthly,
       'qualifying_count':candidate_count,'shortlist':best[:10],'schemes':manifest,
       'cold_start_evaluated_not_excluded':True,'past_month_training_only':True,'current_final_odds_used':False,
       'stored_cash_not_independently_reverified_all_amounts':True,'pre_race_timestamp_coverage_not_proven_all_inputs':True,
       'source_data_refetched':False,'production_modified':False,'actual_bets_placed':False}
    (OUT/'full-history-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('FULL_HISTORY_DEVELOPMENT_DONE',json.dumps({k:v for k,v in report.items() if k!='shortlist'},ensure_ascii=False),flush=True)
    for c in best[:10]:print('FULL_HISTORY_QUALIFYING_MODEL',json.dumps({k:v for k,v in c.items() if k not in ('monthly','annual')},ensure_ascii=False),flush=True)
    return report
if __name__=='__main__':
    d.build=combined;d.search=search;d.main()
