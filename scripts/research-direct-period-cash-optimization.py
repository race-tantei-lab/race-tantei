#!/usr/bin/env python3
"""Direct empirical cash optimization, with separate chronological replay.
Use fixed recurring pre-race context, not month/year, race ID, outcome or
final odds, as the rule input. Full-history fitting is EXPLICITLY in-sample.
Fit and evaluate a separate rolling past-only version; never pass fitted
history as out-of-sample results. Preserve exact 2,000 yen ticket policies.
"""
import collections,gzip,importlib.util,io,itertools,json,os,sys
from pathlib import Path
import numpy as np
from scipy.optimize import linprog,milp,Bounds,LinearConstraint
from scipy import sparse
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'direct-cash-opt';OUT.mkdir(exist_ok=True)
A=ROOT/'permanent/data-archive'
RUN='47839316852';WINDOW=int(os.environ['OPT_WINDOW'])
STAKE=2000
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    o=importlib.util.module_from_spec(spec);sys.modules[name]=o;spec.loader.exec_module(o);return o
arc=module('arc','scripts/restore-race-data-archive.py')
prior=module('prior','scripts/research-class-strength-frozen-production.py')
def get(manifest,name):
    f=[x for x in manifest['files'] if x['path'].endswith('/'+name) or x['path']==name]
    assert len(f)==1,(name,len(f))
    return arc.verified_bytes(A,f[0])
def read():
    m=json.loads((A/'research-manifests'/f'{RUN}-full-history-cash-{WINDOW}.json').read_text())
    z=np.load(io.BytesIO(get(m,'base-cash-and-confidence.npz')),allow_pickle=False)
    ids=z['race_ids'].astype(str);R=z['returns'].astype(np.int64);C=z['confidence'];field=z['mask'].sum(axis=1)
    assert len(ids)==35603 and R.shape==C.shape and R.shape[0]==624 and (R>=0).all()
    meta=prior.calendar()
    m0=json.loads((A/'manifests/15979818712.json').read_text())
    late=json.loads(gzip.decompress(get(m0,'late.json.gz')))
    meta.update(late['meta'])
    rows=[]
    for i,r in enumerate(ids):
        a=meta[r];s=str(a.get('surface') or '?');v=str(a.get('venue') or r.split('-')[-2])
        D=int(prior.num(a.get('distanceM')));d=0 if D<=1400 else 1 if D<=1800 else 2 if D<=2400 else 3
        c=prior.new_race_class(a);n=int(r[-2:]);f=int(field[i]);b=0 if f<=8 else 1 if f<=12 else 2
        rows.append((v,s,d,c,n,b))
    return ids,R,C,rows,json.loads(get(m,'base-policy-index.json'))
def ctx(a,scheme):
    v,s,d,c,n,b=a
    return {'course':(v,s,d),'course_class':(v,s,d,c),'course_field':(v,s,d,b),
            'surface_class_field':(s,d,c,b),'course_phase':(v,s,d,(n-1)//4),
            'course_class_field':(v,s,d,c,b),'class_field_phase':(s,d,c,b,(n-1)//4)}[scheme]
def grid(ids):
    g=collections.defaultdict(list)
    for i,r in enumerate(ids):g[r[:-3]].append(i)
    assert {k:len(v) for k,v in g.items() if len(v)<3}=={'2020-03-29-nakayama':2}
    return g
def selection(g,q):
    return np.array(sorted(i for ix in g.values() for i in ix[:q]),np.int32)
def blocks(R,mi,indices,labels,M,cap):
    # Sparse list of only observed context/month pairs. Candidate cash and
    # actual race counts retained separately; no averaging month returns.
    groups=collections.defaultdict(list)
    for i in indices:groups[labels[i]].append(i)
    result=[]
    for key,ix0 in sorted(groups.items(),key=lambda x:str(x[0])):
        ix=np.array(ix0,np.int32);jm=mi[ix]
        mo=np.unique(jm)
        sums=np.stack([np.minimum(R[:,ix[jm==j]],cap).sum(axis=1,dtype=np.int64) for j in mo],axis=1)
        result.append((key,ix,mo,sums))
    return result
def solve(B,R,mi,trainmonths,M,quota,variant,limit):
    # Training constraints are all observed years and all complete months.
    # Boundary partial months contribute to total and annual actual cash.
    # No special treatment of 2026 or any recent period.
    tm=np.array(trainmonths,np.int32);tmset=set(map(int,tm))
    N=np.zeros(M,np.int64)
    for _,ix,_,_ in B:
        np.add.at(N,mi[ix],1)
    train=np.array([i for i in tm if N[i]>0],np.int32)
    assert len(train)
    yearly=collections.defaultdict(list)
    for j in train:yearly[(2016*12+7+int(j))//12].append(j)
    complete=[int(j) for j in train if j not in (0,M-1)]
    periods=[np.array([j]) for j in complete]+[np.array(v) for v in yearly.values()]+[train]
    denominators=np.array([N[p].sum()*STAKE for p in periods],np.float64)
    assert (denominators>0).all()
    # Candidate screening uses only TRAINING months, with best cash
    # alternatives for each individual month and each observed year.
    # This is not a filter on test outcomes.
    rec=[];f=[];offset=0
    for key,ix,mo,S in B:
        keep=np.isin(mo,train);ms=mo[keep];X=S[:,keep]
        if not len(ms):continue
        X0=X.sum(axis=1)
        picks=set(np.argsort(-X0,kind='stable')[:32].tolist())
        for col in range(len(ms)):picks.update(np.argsort(-X[:,col],kind='stable')[:3].tolist())
        for pp in yearly.values():
            k=np.isin(ms,pp)
            if k.any():picks.update(np.argsort(-X[:,k].sum(axis=1),kind='stable')[:8].tolist())
        picks=np.array(sorted(picks),np.int32)
        # Exact identical training settlement vectors add no optimization
        # information. Keep a reproducible representative.
        _,ixu=np.unique(X[picks],axis=0,return_index=True);picks=picks[np.sort(ixu)]
        a=np.zeros((len(picks),len(periods)),np.float64)
        for k,pp in enumerate(periods):
            keep=np.isin(ms,pp)
            if keep.any():a[:,k]=X[picks][:,keep].sum(axis=1)/denominators[k]
        f.append(a);rec.append((key,picks,offset,a));offset+=len(picks)
    assert offset
    G=len(rec);K=len(periods);F=np.concatenate(f,axis=0)
    # Maximize the weakest period's cash ratio, with total cash reward.
    # The integer variables correspond to exactly one actual ticket policy
    # per recurring context, not fractional impossible allocations.
    ri=np.repeat(np.arange(G),[len(p) for _,p,_,_ in rec])
    E=sparse.csr_matrix((np.ones(offset),(ri,np.arange(offset))),shape=(G,offset))
    Aeq=sparse.hstack([E,sparse.csr_matrix((G,1))],format='csr')
    Aub=sparse.hstack([-sparse.csr_matrix(F.T),sparse.csr_matrix(np.ones((K,1)))],format='csr')
    c=np.r_[-variant*F[:,-1],-1.]
    cons=LinearConstraint(sparse.vstack([Aeq,Aub],format='csr'),np.r_[np.ones(G),np.full(K,-np.inf)],np.r_[np.ones(G),np.zeros(K)])
    # LP solution is useful to initialize deterministic coordinate
    # improvement. MILP is bounded; never claim global optimality.
    lp=linprog(c,A_ub=Aub,b_ub=np.zeros(K),A_eq=Aeq,b_eq=np.ones(G),bounds=[(0,1)]*offset+[(0,None)],method='highs')
    assert lp.success,lp.message
    init=np.array([int(np.argmax(lp.x[o:o+len(p)])) for _,p,o,_ in rec],np.int32)
    options={'time_limit':float(limit),'mip_rel_gap':.01}
    opt=milp(c,integrality=np.r_[np.ones(offset),0],bounds=Bounds(np.zeros(offset+1),np.r_[np.ones(offset),np.inf]),constraints=cons,options=options)
    starts=[init]
    if opt.x is not None and np.isfinite(opt.x).all():
        starts.append(np.array([int(np.argmax(opt.x[o:o+len(p)])) for _,p,o,_ in rec],np.int32))
    starts.append(np.array([int(np.argmax(a[:,-1])) for _,p,o,a in rec],np.int32))
    def improve(choice):
        cur=sum((a[choice[g]] for g,(_,_,_,a) in enumerate(rec)),np.zeros(K))
        def objective(x):
            return np.min(x,axis=-1)+variant*x[...,-1]-.25*np.maximum(0,1-x).mean(axis=-1)
        for sweep in range(12):
            moved=0
            for g,(_,p,o,a) in enumerate(rec):
                old=choice[g];candidate=cur[None,:]-a[old]+a
                j=int(np.argmax(objective(candidate)))
                if objective(candidate[j])>objective(cur)+1e-10:
                    choice[g]=j;cur=candidate[j];moved+=1
            if not moved:break
        return float(objective(cur)),choice,cur
    best=max((improve(x.copy()) for x in starts),key=lambda x:x[0])
    mapping={key:int(p[best[1][g]]) for g,(key,p,o,a) in enumerate(rec)}
    # Unknown contexts get a global past-trained policy; first observation
    # block is separately evaluated with a fixed, predeclared prior.
    glob=np.zeros(R.shape[0],np.int64)
    for _,_,mo,S in B:glob+=S[:,np.isin(mo,train)].sum(axis=1)
    default=int(np.argmax(glob))
    return mapping,default,{'groups':G,'variables':offset,'minimum_training_period_roi':float(best[2].min()*100),
        'lp_upper_bound':float(-lp.fun),'solver_status':int(opt.status),'solver_message':str(opt.message)}
def eval_cash(R,indices,labels,mapping,default,mi,ml):
    p=np.array([mapping.get(labels[i],default) for i in indices],np.int32)
    r=R[p,indices]
    M=len(ml);st=np.bincount(mi[indices],minlength=M).astype(np.int64)*STAKE
    cash=np.zeros(M,np.int64);np.add.at(cash,mi[indices],r)
    mx=np.zeros(M,np.int64);np.maximum.at(mx,mi[indices],r)
    return st,cash,mx,p,r
def summarize(st,cash,mx,ml):
    assert (st>0).all()
    total=int(cash.sum());stake=int(st.sum())
    years=sorted(set(x[:4] for x in ml))
    annual={}
    for y in years:
        k=np.array([x.startswith(y) for x in ml]);s=int(st[k].sum());v=int(cash[k].sum());annual[y]={'stake_yen':s,'payout_yen':v,'roi_pct':100*v/s}
    monthly={m:{'stake_yen':int(st[j]),'payout_yen':int(cash[j]),'roi_pct':float(100*cash[j]/st[j])} for j,m in enumerate(ml)}
    full=100*total/stake;ex=100*(total-int(mx.max()))/stake
    ok=full>100 and ex>100 and all(v['roi_pct']>100 for v in annual.values()) and all(monthly[m]['roi_pct']>100 for m in ml[1:-1])
    return {'stake_yen':stake,'payout_yen':total,'roi_pct':full,'ex_max_roi_pct':ex,'annual':annual,'monthly':monthly,
       'minimum_complete_month_roi_pct':min(monthly[m]['roi_pct'] for m in ml[1:-1]),'minimum_year_roi_pct':min(v['roi_pct'] for v in annual.values()),'qualifies_historical_cash_gate':ok}
def main():
    ids,R,C,rows,desc=read();ml=sorted(set(r[:7] for r in ids));M=len(ml);assert M==125
    mi=np.searchsorted(ml,[r[:7] for r in ids]);meet=grid(ids)
    schemes=('course','course_class','course_field','surface_class_field','course_phase','course_class_field','class_field_phase')
    # Both fitting and evaluation cover every month. Several purchase
    # frequencies, not a recently profitable subset of races or dates.
    cases=list(itertools.product(schemes,(3,5,8,12),(30000,1000000000),(.03,.25)))
    results=[];maps=[];chron=[]
    for ci,(scheme,q,cap,variant) in enumerate(cases):
        lab=[ctx(r,scheme) for r in rows];ix=selection(meet,q)
        B=blocks(R,mi,ix,lab,M,cap)
        mapping,default,diagnostics=solve(B,R,mi,range(M),M,q,variant,18)
        st,cash,mx,p,r=eval_cash(R,ix,lab,mapping,default,mi,ml)
        result=summarize(st,cash,mx,ml)
        info={'case':ci,'scheme':scheme,'quota':q,'training_payout_cap':cap,'objective_total_weight':variant,'fit_scope':'entire historical period, in-sample','solver':diagnostics,**result}
        results.append(info)
        maps.append({'case':ci,'default':default,'mapping':[[list(k),v] for k,v in mapping.items()]})
        print('DIRECT_CASE',json.dumps({k:v for k,v in info.items() if k not in ('annual','monthly','solver')},ensure_ascii=False),flush=True)
        if result['qualifies_historical_cash_gate']:
            np.savez_compressed(OUT/f'fitted-case-{ci}.npz',race_ids=ids[ix],base_policy=p,payout=r,stake=np.full(len(ix),STAKE,np.int64))
        # Save immediately, so no successful result is lost if later case fails.
        (OUT/'fitted-results.json').write_text(json.dumps(results,ensure_ascii=False))
        (OUT/'fitted-context-rules.json').write_text(json.dumps(maps,ensure_ascii=False))
    # Separate forward validation for the best historical settings AND fixed
    # unselected settings. Each fold fits only previous months. Hyperparameter
    # ranking across full data is exploratory, not independent holdout proof.
    ranked=sorted(results,key=lambda x:(x['qualifies_historical_cash_gate'],x['minimum_complete_month_roi_pct'],x['ex_max_roi_pct']),reverse=True)
    check=sorted(set([x['case'] for x in ranked[:4]]+[0,17,34,51]))
    for ci in check:
        scheme,q,cap,variant=cases[ci];lab=[ctx(r,scheme) for r in rows];ix=selection(meet,q)
        B=blocks(R,mi,ix,lab,M,cap)
        pp=np.zeros(len(ix),np.int32);rr=np.zeros(len(ix),np.int64);folds=[]
        for start in range(0,M,12):
            test=np.flatnonzero((mi[ix]>=start)&(mi[ix]<start+12))
            if start:
                mapping,default,diag=solve(B,R,mi,range(start),M,q,variant,12)
            else:
                mapping={};default=0;diag={'cold_start_fixed_prior':True}
            chosen=np.array([mapping.get(lab[i],default) for i in ix[test]],np.int32)
            pp[test]=chosen;rr[test]=R[chosen,ix[test]]
            folds.append({'test_months':ml[start:start+12],'train_months':ml[:start],'solver':diag,'default':default,'mapping':[[list(k),v] for k,v in mapping.items()]})
        st=np.bincount(mi[ix],minlength=M).astype(np.int64)*STAKE;cash=np.zeros(M,np.int64);mx=np.zeros(M,np.int64)
        np.add.at(cash,mi[ix],rr);np.maximum.at(mx,mi[ix],rr)
        result=summarize(st,cash,mx,ml)
        chron.append({'case':ci,'scheme':scheme,'quota':q,'fit_scope':'past months only, no test outcome',**result})
        (OUT/'forward-results.json').write_text(json.dumps(chron,ensure_ascii=False))
        (OUT/f'forward-folds-{ci}.json').write_text(json.dumps(folds,ensure_ascii=False))
        np.savez_compressed(OUT/f'forward-case-{ci}.npz',race_ids=ids[ix],base_policy=pp,payout=rr,stake=np.full(len(ix),STAKE,np.int64))
        print('DIRECT_FORWARD',json.dumps({k:v for k,v in chron[-1].items() if k not in ('annual','monthly')},ensure_ascii=False),flush=True)
    (OUT/'base-policy-index.json').write_text(json.dumps(desc,ensure_ascii=False))
    report={'window':WINDOW,'eligible_races':len(ids),'months':ml,'fitted_cases':len(results),'forward_cases':len(chron),
      'historical_fit_qualifying':sum(x['qualifies_historical_cash_gate'] for x in results),
      'forward_qualifying':sum(x['qualifies_historical_cash_gate'] for x in chron),
      'fit_not_out_of_sample':True,'forward_settings_exploratory_not_independent_proof':True,'source_refetched':False,
      'production_modified':False,'actual_bets_placed':False,'stored_amounts_and_timestamps_not_fully_reverified':True,
      'partial_boundary_months':[ml[0],ml[-1]],'physical_two_race_exception':'2020-03-29-nakayama'}
    (OUT/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('DIRECT_OPTIMIZATION_DONE',json.dumps({k:v for k,v in report.items() if k!='months'},ensure_ascii=False),flush=True)
if __name__=='__main__':main()
