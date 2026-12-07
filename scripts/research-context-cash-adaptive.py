#!/usr/bin/env python3
"""Context-conditioned, forward-only policy learning using archived race cash.
Unlike global portfolio grids, choose a whole ticket policy per race from past
settled races with matching race conditions. Use hierarchical shrinkage and
robust cash targets. All cash is actual recorded yen; no scaling hypothetical
tickets or using outcomes from the race being chosen. Research only.
"""
import collections,importlib.util,itertools,json,os,sys,datetime as dt,gzip
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'context-policy-results';OUT.mkdir(exist_ok=True)
ARCHIVE=ROOT/'permanent/data-archive'
def mod(name,p):
    spec=importlib.util.spec_from_file_location(name,ROOT/p)
    x=importlib.util.module_from_spec(spec);sys.modules[name]=x;spec.loader.exec_module(x);return x
arc=mod('arc','scripts/restore-race-data-archive.py')
prior=mod('prior','scripts/research-class-strength-frozen-production.py')
RUN='47827298659'
STAKE=2000
WINDOWS=(6,12,24)
MODES=('historical_cash','archived_final_proxy')
TICKET_POLICIES=list(itertools.product(MODES,(.55,1.,1.65),(.35,.85),(0.,.35,.75,1.2),((0,1,2),(0,1,2,3),(0,1,2,3,4,5),(1,2,4),(0,1),(3,4,5)),(2,4,8,12,20)))
assert len(TICKET_POLICIES)==1440
def read_archive(path):
    rec=json.loads(path.read_text());return rec
def obj(manifest,name):
    f=[f for f in manifest['files'] if f['path']==name]
    assert len(f)==1,(name,len(f))
    return arc.verified_bytes(ARCHIVE,f[0])
def load():
    import io
    matrices=[];ids=None;descriptions=[]
    for w in WINDOWS:
        manifest=read_archive(ARCHIVE/'research-manifests'/f'{RUN}-mechanism-simulation-value-{w}m.json')
        z=np.load(io.BytesIO(obj(manifest,'race-policy-inputs.npz')),allow_pickle=False)
        r=z['race_ids'].astype(str);ret=z['returns'];cf=z['confidence'];cv=z['coverage']
        assert ret.shape==cf.shape==cv.shape and ret.shape[0]==1440
        if ids is None:ids=r
        else:assert np.array_equal(ids,r)
        matrices.append((ret,cf,cv))
        for p in TICKET_POLICIES:descriptions.append([w,*p])
    ret,conf,cov=[np.concatenate([x[k] for x in matrices],axis=0) for k in range(3)]
    assert np.isfinite(conf).all() and np.isfinite(cov).all() and (ret>=0).all()
    # Restrict deployment-like research to policies not using retrospective final
    # odds. Proxy policies are separately labelled and never adopted.
    mode=os.environ['CONTEXT_MODE']
    keep=np.array([p[1]==mode for p in descriptions])
    return ids,ret[keep],conf[keep],cov[keep],[p for p,k in zip(descriptions,keep) if k]
def meta(ids):
    # Load original metadata without rebuilding derived runner histories.
    cal=prior.calendar()
    manifest=read_archive(ARCHIVE/'manifests/15979818712.json')
    late=json.loads(gzip.decompress(obj(manifest,'late.json.gz')))
    cal.update(late['meta'])
    out=[]
    for rid in ids:
        r=cal[rid]
        s=str(r.get('surface') or 'unknown')
        try:D=int(r.get('distanceM') or 0)
        except (ValueError,TypeError):D=0
        band=0 if D<=1400 else 1 if D<=1800 else 2 if D<=2400 else 3
        v=str(r.get('venue') or rid.split('-')[-2])
        cls=prior.new_race_class(r)
        rn=int(rid[-2:])
        out.append((s,band,v,cls,rn))
    return out
def context(r,scheme):
    s,b,v,c,n=r
    if scheme=='surface_distance':return (s,b)
    if scheme=='venue_surface':return (v,s)
    if scheme=='class_surface':return (c,s)
    if scheme=='venue_distance':return (v,s,b)
    if scheme=='race_phase':return (s,b,0 if n<=4 else 1 if n<=8 else 2)
    if scheme=='venue_class':return (v,c)
    if scheme=='all':return (0,)
    raise ValueError(scheme)
def main():
    ids,R,C,V,desc=load();N=len(ids);P=len(desc)
    meta_rows=meta(ids)
    dates=np.array([r[:10] for r in ids])
    months=np.array([r[:7] for r in ids]);unique=sorted(set(dates))
    assert sorted(set(months))==[f'2026-{m:02d}' for m in range(1,13)]
    # Sort chronologically so all past-day masks are explicit.
    order=np.argsort(ids,kind='stable');ids=ids[order];R=R[:,order];C=C[:,order];V=V[:,order];dates=dates[order];months=months[order];meta_rows=[meta_rows[i] for i in order]
    date_ord=np.array([dt.date.fromisoformat(x).toordinal() for x in dates],np.int32)
    day_keys=np.array([r[:-3] for r in ids]);meetings=collections.defaultdict(list)
    for i,k in enumerate(day_keys):meetings[k].append(i)
    assert min(map(len,meetings.values()))>=3
    # Mechanism-specific contexts and hierarchical shrinkage. All model cash
    # is capped only for learning; settlement always uses original cash.
    schemes=('surface_distance','venue_surface','class_surface','venue_distance','race_phase','venue_class','all')
    horizons=(28,56,91,182,365)
    shrink=(8,24,64,160)
    caps=(6000,12000,30000,100000,1000000000)
    risks=(0.,.35,1.)
    confidence_gates=(0.,.35,.65,.85)
    quotas=(3,5,8,12)
    mode=os.environ['CONTEXT_MODE']
    # Select policy by conditional historical net cash. Penalty for volatility
    # and excess concentration learned using only already settled dates.
    rules=list(itertools.product(schemes,horizons,shrink,caps,risks))
    L=len(rules)
    choice=np.zeros((L,N),np.int16)
    pred=np.zeros((L,N),np.float32)
    # Exact returns are integer yen. Precompute capped prior cumulative sums
    # with race-level hit observations to permit fast moving-date updates.
    print('CONTEXT_INPUT',json.dumps({'race_count':N,'base_policies':P,'context_rules':L,'mode':mode},ensure_ascii=False),flush=True)
    for scheme in schemes:
        groups=collections.defaultdict(list)
        for i,r in enumerate(meta_rows):groups[context(r,scheme)].append(i)
        rows=[i for i,k in enumerate(rules) if k[0]==scheme]
        by={(h,k,c,r):i for i,(_,h,k,c,r) in enumerate(rules) if i in rows}
        for cap in caps:
            rr=np.minimum(R,cap).astype(np.float32)/STAKE
            # At the candidate-policy level, use second moment of net return
            # with a bounded learning target to reduce jackpot dependence.
            sq=np.square(np.minimum(rr,20.0))
            cumul=np.concatenate([np.zeros((P,1),np.float64),np.cumsum(rr,axis=1,dtype=np.float64)],axis=1)
            cum2=np.concatenate([np.zeros((P,1),np.float64),np.cumsum(sq,axis=1,dtype=np.float64)],axis=1)
            for key,ix0 in groups.items():
                ix=np.array(ix0,np.int32);days=date_ord[ix]
                local=np.concatenate([np.zeros((P,1),np.float64),np.cumsum(rr[:,ix],axis=1,dtype=np.float64)],axis=1)
                loc2=np.concatenate([np.zeros((P,1),np.float64),np.cumsum(sq[:,ix],axis=1,dtype=np.float64)],axis=1)
                for day in np.unique(days):
                    test=ix[days==day]
                    end=int(np.searchsorted(date_ord,day,'left'))
                    lend=int(np.searchsorted(days,day,'left'))
                    for horizon in horizons:
                        start=int(np.searchsorted(date_ord,day-horizon,'left'))
                        lstart=int(np.searchsorted(days,day-horizon,'left'))
                        ng=end-start;nl=lend-lstart
                        if ng==0:
                            # January start: fixed neutral policy defined before
                            # seeing this race's results, no hindsight initialization.
                            for k,penalty in itertools.product(shrink,risks):
                                ri=by[horizon,k,cap,penalty];choice[ri,test]=0;pred[ri,test]=0
                            continue
                        g=(cumul[:,end]-cumul[:,start]+.75*24)/(ng+24)
                        g2=(cum2[:,end]-cum2[:,start]+24)/(ng+24)
                        lr=local[:,lend]-local[:,lstart];l2=loc2[:,lend]-loc2[:,lstart]
                        for k in shrink:
                            mu=(lr+k*g)/(nl+k)
                            second=(l2+k*g2)/(nl+k)
                            sd=np.sqrt(np.maximum(0,second-np.minimum(mu,20)**2))
                            for penalty in risks:
                                ri=by[horizon,k,cap,penalty]
                                score=mu-penalty*sd/np.sqrt(nl+k)
                                # pick best conditional cash estimate; no
                                # current payout, finish, or future dates.
                                j=int(np.argmax(score));choice[ri,test]=j;pred[ri,test]=float(score[j])
            print('CONTEXT_BLOCK',scheme,cap,flush=True)
            del cumul,cum2,rr,sq
    # Cache policy selection arrays; each is a new contextual model, not
    # an arithmetic recombination of month-by-month ex post best results.
    vals=R[choice,np.arange(N)[None,:]]
    conf=C[choice,np.arange(N)[None,:]]
    cover=V[choice,np.arange(N)[None,:]]
    # Sequential race gate: score uses the already chosen context policy,
    # optional confidence and predicted hit coverage. Preserve 3+ purchases.
    gates=('context_cash','context_times_conf','context_times_coverage','confidence','coverage')
    monthlist=sorted(set(months));M=len(monthlist)
    grids=[]
    for mo in monthlist:
        gs=[np.array(v,np.int32) for k,v in sorted(meetings.items()) if k.startswith(mo)]
        grid=np.full((len(gs),max(map(len,gs))),-1,np.int32)
        for j,g in enumerate(gs):grid[j,:len(g)]=g
        grids.append(grid)
    RCOUNT=L*len(gates)*len(confidence_gates)*len(quotas)
    st=np.zeros((RCOUNT,M),np.int64);cash=np.zeros_like(st);mx=np.zeros_like(st);hits=np.zeros_like(st)
    policy_keys=list(itertools.product(range(L),gates,confidence_gates,quotas))
    keyidx={k:i for i,k in enumerate(policy_keys)}
    for g in gates:
        if g=='context_cash':S=pred
        elif g=='context_times_conf':S=pred*np.log1p(np.maximum(conf,0))
        elif g=='context_times_coverage':S=pred*np.sqrt(np.maximum(cover,0))
        elif g=='confidence':S=conf
        else:S=cover
        for mi,grid in enumerate(grids):
            hist=np.flatnonzero(months<monthlist[mi])
            cnt=(grid>=0).sum(axis=1)
            for quantile in confidence_gates:
                thr=np.quantile(S[:,hist],quantile,axis=1) if len(hist) and quantile>0 else np.full(L,-np.inf)
                for q in quotas:
                    taken=np.zeros((L,len(cnt)),np.int16);pay=np.zeros(L,np.int64);maxpay=np.zeros(L,np.int64);hit=np.zeros(L,np.int64)
                    for col in range(grid.shape[1]):
                        i=grid[:,col];ok=i>=0;safe=np.maximum(i,0)
                        yes=ok[None,:]&(taken<q)&((S[:,safe]>=thr[:,None])|((cnt-col)[None,:]<=np.maximum(3-taken,0)))
                        taken+=yes
                        rr=np.where(yes,vals[:,safe],0)
                        pay+=rr.sum(axis=1);maxpay=np.maximum(maxpay,rr.max(axis=1));hit+=(rr>0).sum(axis=1)
                    assert taken.min()>=3
                    keys=[keyidx[(i,g,quantile,q)] for i in range(L)]
                    st[keys,mi]=taken.sum(axis=1)*STAKE;cash[keys,mi]=pay;mx[keys,mi]=maxpay;hits[keys,mi]=hit
        print('CONTEXT_GATE_COMPLETE',g,flush=True)
    focus=np.array([mo>='2026-08' for mo in monthlist])
    ok=np.all(cash[:,focus]>st[:,focus],axis=1)&(cash[:,focus].sum(axis=1)-mx[:,focus].max(axis=1)>st[:,focus].sum(axis=1))
    candidates=[]
    for k in np.flatnonzero(ok):
        i,g,quant,q=policy_keys[k]
        rr=cash[k];ss=st[k];mm=mx[k];hh=hits[k]
        rec={'index':int(k),'context_rule':rules[i],'gate':g,'quantile':quant,'quota_cap':q,
             'monthly':{mo:{'stake_yen':int(ss[j]),'payout_yen':int(rr[j]),'roi_pct':float(100*rr[j]/ss[j]),
                            'hit_races':int(hh[j]),'races':int(ss[j]//STAKE)} for j,mo in enumerate(monthlist)},
             'august_roi_pct':float(100*rr[focus].sum()/ss[focus].sum()),
             'august_ex_max_roi_pct':float(100*(rr[focus].sum()-mm[focus].max())/ss[focus].sum()),
             'all_2026_months_profitable':bool(np.all(rr>ss)),
             'final_odds_proxy_not_t15':mode=='archived_final_proxy','all_125_months_not_tested':True}
        candidates.append(rec)
        print('CONTEXT_CANDIDATE',json.dumps(rec,ensure_ascii=False),flush=True)
    np.savez_compressed(OUT/'context-policy-cash.npz',st=st,cash=cash,max_return=mx,hits=hits,months=monthlist,choice=choice,pred=pred,race_ids=ids)
    (OUT/'context-policy-index.json').write_text(json.dumps({'base':desc,'rules':rules,'policy_keys':policy_keys},ensure_ascii=False))
    result={'mode':mode,'race_count':N,'base_policies':P,'context_models':L,'policies_actually_evaluated':RCOUNT,
      'months':monthlist,'focus_count':len(candidates),'focus_candidates':candidates,
      'all_2026_months_count':sum(x['all_2026_months_profitable'] for x in candidates),
      'august_total_profit_count':int(np.sum(cash[:,focus].sum(axis=1)>st[:,focus].sum(axis=1))),
      'august_monthly_profit_counts':dict(zip(monthlist[7:],np.sum(cash[:,focus]>st[:,focus],axis=0).tolist())),
      'all_125_months_not_tested':True,'same_day_outcomes_not_used':True,'source_data_refetched':False,
      'production_modified':False,'actual_bets_placed':False}
    (OUT/'context-report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print('CONTEXT_DEVELOPMENT_DONE',json.dumps({k:v for k,v in result.items() if k!='focus_candidates'},ensure_ascii=False),flush=True)
if __name__=='__main__':main()
