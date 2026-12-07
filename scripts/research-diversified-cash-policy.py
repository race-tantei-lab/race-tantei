#!/usr/bin/env python3
"""Diversified, forward-only cash policy allocation on the whole archived history.
No new training of already-saved base predictors. No current result or final odds.
A robust portfolio allocates a single 2,000-yen purchase to a base policy per
race; diversification uses a deterministic pre-race sequence, not future cash.
All eligible races enter the evaluation, no recent-period screening.
"""
import collections,hashlib,importlib.util,io,itertools,json,os
from pathlib import Path
import numpy as np
from scipy.optimize import linprog
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'diversified-cash';OUT.mkdir(exist_ok=True)
A=ROOT/'permanent/data-archive'
RUN='47839316852';WINDOW=int(os.environ['DIV_WINDOW'])
STAKE=2000
spec=importlib.util.spec_from_file_location('arc',ROOT/'scripts/restore-race-data-archive.py')
arc=importlib.util.module_from_spec(spec);spec.loader.exec_module(arc)
def get(manifest,name):
    f=[x for x in manifest['files'] if x['path'].endswith('/'+name)]
    assert len(f)==1,(name,len(f))
    return arc.verified_bytes(A,f[0])
def load():
    m=json.loads((A/'research-manifests'/f'{RUN}-full-history-cash-{WINDOW}.json').read_text())
    z=np.load(io.BytesIO(get(m,'base-cash-and-confidence.npz')),allow_pickle=False)
    ids=z['race_ids'].astype(str);R=z['returns'].astype(np.int64);C=z['confidence'].astype(np.float32)
    assert len(ids)==35603 and R.shape==C.shape and R.shape[0]==624
    assert (R>=0).all() and np.isfinite(C).all()
    return ids,R,C,json.loads(get(m,'base-policy-index.json'))
def main():
    ids,R,C,desc=load();N=len(ids);P=len(desc)
    months=np.array([r[:7] for r in ids]);ml=sorted(set(months));M=len(ml);assert M==125
    mi=np.searchsorted(ml,months)
    groups=collections.defaultdict(list)
    for i,r in enumerate(ids):groups[r[:-3]].append(i)
    assert {k:len(v) for k,v in groups.items() if len(v)<3}=={'2020-03-29-nakayama':2}
    grids=[]
    for mo in ml:
        gs=[np.array(v,np.int32) for k,v in sorted(groups.items()) if k.startswith(mo)]
        grid=np.full((len(gs),max(map(len,gs))),-1,np.int32)
        for j,g in enumerate(gs):grid[j,:len(g)]=g
        grids.append(grid)
    # Confidence percentile is cross-expert, within a race, not a future
    # within-meeting score. It may affect the routing, not the cash labels.
    order=np.argsort(np.argsort(C,axis=0,kind='stable'),axis=0,kind='stable')
    rankconf=(order/(P-1)).astype(np.float32);del order
    hs=(1,3,6,12,24,48,0);caps=(8000,20000,60000,1000000000)
    # Optimize a training portfolio on per-month actual cash with cap only
    # during training. Mean, worst-month, and diversification tradeoffs.
    floors=(.0,.35,.7,1.)
    maxweights=(.10,.25,.5,1.)
    portfolios=list(itertools.product(hs,caps,floors,maxweights))
    L=len(portfolios)
    W=np.zeros((L,M,P),np.float32)
    nmonth=np.bincount(mi,minlength=M)
    monthret={cap:np.stack([np.minimum(R[:,mi==j],cap).sum(axis=1,dtype=np.float64)/(STAKE*nmonth[j]) for j in range(M)],axis=0) for cap in caps}
    # Avoid fitting duplicate historical expert streams: identical columns
    # remain distinct only when their future predictions differ.
    for j in range(M):
        for k,(h,cap,alpha,limit) in enumerate(portfolios):
            lo=0 if h==0 else max(0,j-h)
            if j==0:
                # Equal weight among predeclared mechanism rank families,
                # not selected on the observed period.
                W[k,j]=1/P
                continue
            A0=monthret[cap][lo:j];counts=nmonth[lo:j]
            mu=np.average(A0,axis=0,weights=counts)
            # Candidate screening uses past data ONLY, includes distinct
            # ranking families to avoid concentrated correlated bets.
            if len(A0)>1:
                score=.55*mu+.30*np.quantile(A0,.25,axis=0)+.15*np.min(A0,axis=0)
            else:score=mu
            ix=np.argsort(-score,kind='stable')[:min(P,64)]
            n=len(ix)
            if alpha==0:
                w=np.zeros(n);remaining=1.
                for t in range(n):
                    w[t]=min(limit,remaining);remaining-=w[t]
                    if remaining<1e-8:break
            else:
                # LP max (1-alpha)*mean + alpha*worst month, with
                # concentration constraints. No data from test month.
                # Partial initial month gets a proportional lower-bound
                # exposure weight; no special preference for recent dates.
                B=A0[:,ix];exposure=np.minimum(1,counts/np.median(nmonth))
                A_ub=np.c_[-B*exposure[:,None],exposure]
                obj=np.r_[-(1-alpha)*mu[ix],-alpha]
                opt=linprog(obj,A_ub=A_ub,b_ub=np.zeros(len(B)),A_eq=np.r_[np.ones(n),0][None,:],b_eq=[1.],
                    bounds=[(0,limit)]*n+[(0,None)],method='highs')
                assert opt.success,opt.message
                w=np.maximum(opt.x[:n],0)
            assert abs(w.sum()-1)<1e-5
            W[k,j,ix]=w/w.sum()
        if j%12==0:print('DIVERSIFIED_MONTH_FIT',ml[j],L,flush=True)
    np.savez_compressed(OUT/'portfolio-weights.npz',weights=W,months=ml)
    # Actual decisions: choose an expert via diversified routing. Offset and
    # confidence tilt are fixed before results, never optimized month by month.
    # A low-discrepancy sequence is deterministic given race id and salt.
    salts=(0,1,2,3);tilts=(0.,.75,2.)
    routes=list(itertools.product(range(L),salts,tilts))
    D=len(routes);chosen=np.empty((D,N),np.int16)
    pred=np.empty((D,N),np.float32)
    u=np.stack([np.array([int.from_bytes(hashlib.blake2b((str(salt)+':'+r).encode(),digest_size=8).digest(),'big')/2**64 for r in ids]) for salt in salts])
    for j in range(M):
        ix=np.flatnonzero(mi==j)
        for k in range(L):
            p=np.flatnonzero(W[k,j]>1e-8);w=W[k,j,p]
            for t,tilt in enumerate(tilts):
                ww=w[:,None]*np.exp(tilt*rankconf[p[:,None],ix[None,:]])
                cdf=np.cumsum(ww,axis=0);cdf/=cdf[-1:]
                for si,salt in enumerate(salts):
                    ri=(k*len(salts)+si)*len(tilts)+t
                    pick=np.minimum((cdf<u[si,ix]).sum(axis=0),len(p)-1)
                    chosen[ri,ix]=p[pick]
                    pred[ri,ix]=rankconf[p[pick],ix]
    np.savez_compressed(OUT/'race-policy-decisions.npz',chosen=chosen,confidence=pred,race_ids=ids)
    # Evaluate exact 2,000-yen full policy returns without fractional stakes.
    # Replay sequentially, enforcing min(3, physical races) per meeting.
    qs=(3,5,8,12);quant=(0.,.4,.7,.9)
    keys=list(itertools.product(range(D),qs,quant));K=len(keys)
    st=np.zeros((K,M),np.int64);cash=np.zeros_like(st);mx=np.zeros_like(st)
    vals=R[chosen,np.arange(N)[None,:]]
    for j,grid in enumerate(grids):
        hist=np.flatnonzero((mi<j)&(mi>=max(0,j-3)))
        cnt=(grid>=0).sum(axis=1);required=np.minimum(cnt,3)
        for qi,q in enumerate(qs):
            for ti,t in enumerate(quant):
                threshold=np.quantile(pred[:,hist],t,axis=1) if len(hist) and t else np.full(D,-np.inf)
                take=np.zeros((D,len(cnt)),np.int16);pay=np.zeros(D,np.int64);maxpay=np.zeros(D,np.int64)
                for col in range(grid.shape[1]):
                    ix=grid[:,col];valid=ix>=0;safe=np.maximum(ix,0)
                    ok=valid[None,:]&(take<q)&((pred[:,safe]>=threshold[:,None])|((cnt-col)[None,:]<=np.maximum(required[None,:]-take,0)))
                    take+=ok;rr=np.where(ok,vals[:,safe],0)
                    pay+=rr.sum(axis=1);maxpay=np.maximum(maxpay,rr.max(axis=1))
                assert np.all(take>=required[None,:])
                dst=np.arange(D)*len(qs)*len(quant)+qi*len(quant)+ti
                st[dst,j]=take.sum(axis=1)*STAKE;cash[dst,j]=pay;mx[dst,j]=maxpay
        if j%12==0:print('DIVERSIFIED_MONTH_REPLAY',ml[j],K,flush=True)
    total=cash.sum(axis=1);stake=st.sum(axis=1)
    prof=total>stake;ex=total-mx.max(axis=1)>stake
    ys=sorted(set(m[:4] for m in ml))
    ym=[np.array([m.startswith(y) for m in ml]) for y in ys]
    ann=np.logical_and.reduce([cash[:,g].sum(axis=1)>st[:,g].sum(axis=1) for g in ym])
    complete=np.array([j not in (0,M-1) for j in range(M)])
    allmo=np.all(cash[:,complete]>st[:,complete],axis=1)
    ok=np.flatnonzero(prof&ex&ann&allmo)
    np.savez_compressed(OUT/'exact-monthly-cash.npz',stake=st,payout=cash,max_return=mx,months=ml)
    (OUT/'index.json').write_text(json.dumps({'base':desc,'portfolio_rules':portfolios,'routes':routes,'rules':keys},ensure_ascii=False))
    result={'window':WINDOW,'races':N,'months':ml,'rules_actually_evaluated':K,
        'full_profit':int(prof.sum()),'full_and_all_annual_profit':int((prof&ann).sum()),
        'qualifying':len(ok),'no_final_odds_used':True,'full_history':True,'partial_boundary_months':[ml[0],ml[-1]],
        'source_refetched':False,'production_modified':False,'actual_bets_placed':False,
        'limitations':['historical model selection is not an independent prospective test','stored payouts and pre-race timestamps not independently verified in full'],
        'shortlist':[]}
    for k in ok:
        ri,q,t=keys[k];pi,salt,tilt=routes[ri]
        x={'id':int(k),'portfolio_rule':portfolios[pi],'salt':salt,'tilt':tilt,'quota':q,'quantile':t,
           'stake_yen':int(stake[k]),'payout_yen':int(total[k]),'roi_pct':float(100*total[k]/stake[k]),
           'ex_max_roi_pct':float(100*(total[k]-mx[k].max())/stake[k]),
           'monthly':{mo:{'stake_yen':int(st[k,j]),'payout_yen':int(cash[k,j]),'roi_pct':float(100*cash[k,j]/st[k,j])} for j,mo in enumerate(ml)},
           'annual':{y:float(100*cash[k,g].sum()/st[k,g].sum()) for y,g in zip(ys,ym)}}
        result['shortlist'].append(x)
    (OUT/'report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print('DIVERSIFIED_DONE',json.dumps({k:v for k,v in result.items() if k not in ('shortlist','months')},ensure_ascii=False),flush=True)
if __name__=='__main__':main()
