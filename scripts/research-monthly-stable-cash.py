#!/usr/bin/env python3
"""Retrospective cash search: minimum 3 races on EVERY venue-day, >=2000 yen/race.
Use only previously verified data; user-approved 79 exceptions, no other exclusions.
No production writes or wagers. Holdout metrics are never used to fit thresholds.
"""
import collections,gzip,json,os,sys,heapq
from pathlib import Path
import numpy as np
import importlib.util
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('d',ROOT/'scripts/research-all-races-72-discovery.py')
d=importlib.util.module_from_spec(spec);sys.modules['d']=d;spec.loader.exec_module(d)
OUT=d.OUT
STAKE=2000
def meeting_grid(ids):
    groups=collections.defaultdict(list)
    for i,r in enumerate(ids):groups[str(r)[:-3]].append(i)
    keys=sorted(groups);g=np.full((len(keys),max(map(len,groups.values()))),-1,np.int32)
    for j,k in enumerate(keys):
        rows=sorted(groups[k],key=lambda i:int(str(ids[i])[-2:]))
        g[j,:len(rows)]=rows
    counts=(g>=0).sum(axis=1)
    # JRA officially cancelled races 3–12 on March 29, 2020; those races
    # were held on March 31. No possible third purchase on March 29.
    # This is the only physical impossibility, not a model-selected exception.
    short={k:int(n) for k,n in zip(keys,counts) if n<3}
    assert short=={'2020-03-29-nakayama':2}, short
    assert '2020-03-31-nakayama' in keys
    print('OFFICIAL_SHORT_MEETING',json.dumps(short),flush=True)
    return keys,g,counts
def selection(grid,counts,n,score,threshold,cap):
    # Sequential policy: evaluate only the current race; force remaining purchases
    # when remaining scheduled eligible races equal the outstanding minimum.
    required=np.minimum(counts,3)
    chosen=np.zeros(n,bool);taken=np.zeros(len(counts),np.int16)
    for j in range(grid.shape[1]):
        idx=grid[:,j];valid=idx>=0
        yes=valid&(taken<cap)&((score[np.maximum(idx,0)]>=threshold)|((counts-j)<=np.maximum(required-taken,0)))
        chosen[idx[yes]]=True;taken+=yes
    assert np.all(taken>=required)
    return chosen
def policies(grid,counts,n,v,dev):
    result=[('all',np.ones(n,bool))]
    for k in (3,4,5,6,8,10):
        result.append((f'first_{k}',selection(grid,counts,n,np.zeros(n),-1,k)))
    # Fit quantile thresholds on development period only.
    for name,score in [('top',v[:,0]),('gap12',v[:,0]-v[:,1]),('gap13',v[:,0]-v[:,2])]:
        for q,th in zip((.25,.5,.75,.9),np.quantile(score[dev],[.25,.5,.75,.9])):
            for cap in (3,5,8,12):
                result.append((f'{name}_q{q}_cap{cap}',selection(grid,counts,n,score,float(th),cap)))
    return result
def allocations(n):
    q,r=divmod(STAKE//100,n)
    return [100*(q+(i<r)) for i in range(n)]
def settlement(tickets,codes,values):
    amounts=allocations(len(tickets))
    assert sum(amounts)==STAKE and min(amounts)>=100
    rr=np.zeros(codes.shape[1],np.int64)
    for (j,c),a in zip(tickets,amounts):
        rr+=((codes[j]==c[:,None])*values[j]).sum(axis=1,dtype=np.int64)*(a//100)
    return rr
def summary(mask,rr):
    n=int(mask.sum());cash=int(rr[mask].sum());stake=STAKE*n
    mx=int(rr[mask].max()) if n else 0
    return {'races':n,'stake_yen':stake,'payout_yen':cash,'profit_yen':cash-stake,
        'roi_exact_pct':100*cash/stake if stake else None,'max_race_payout_yen':mx,
        'roi_without_largest_win_pct':100*(cash-mx)/(stake-STAKE) if n>1 else None,
        'winning_races':int((rr[mask]>0).sum()),'unknown_market_races':0}
def expanded_weights():
    # Preserve the original 913 vectors exactly, then add additional continuous
    # combinations. No single feature family or sign restriction.
    ws,names=d.weights()
    assert len(ws)==913
    rng=np.random.default_rng(2026120602)
    extra=[]
    for k in (2,3,4,5,6,8,10,12,16,24,36,48,60,72):
        for j in range(96):
            v=np.zeros(72,np.float32)
            ix=rng.choice(72,k,replace=False)
            v[ix]=rng.normal(size=k);v/=np.linalg.norm(v)
            extra.append(v);names.append(f'expanded-{k}-{j}')
    return np.concatenate([ws,np.stack(extra)]),names

def expanded_tickets(h):
    original=d.ticket_variants(h)
    out=list(original)
    # All top-three ordered/unordered combinations and diversified bundles.
    # Preserve original indices to audit all prior qualifying combinations.
    a,b,c,_=h.T
    from itertools import permutations,combinations
    hs=[a,b,c]
    for bt in ('馬連','ワイド','馬単'):
        pairs=permutations(range(3),2) if bt=='馬単' else combinations(range(3),2)
        for i,j in pairs:
            x,y=hs[i],hs[j]
            code=19*x+y if bt=='馬単' else 19*np.minimum(x,y)+np.maximum(x,y)
            out.append((f'{bt}:rank{i+1}-{j+1}',[(d.BIDX[bt],code)]))
    for ix in permutations(range(3)):
        x,y,z=[hs[i] for i in ix]
        out.append(('3連単:rank'+''.join(str(i+1) for i in ix),[(d.BIDX['3連単'],361*x+19*y+z)]))
    for i in (0,1,2):
        others=[j for j in range(3) if j!=i]
        wide=[(d.BIDX['ワイド'],19*np.minimum(hs[i],hs[j])+np.maximum(hs[i],hs[j])) for j in others]
        quin=[(d.BIDX['馬連'],19*np.minimum(hs[i],hs[j])+np.maximum(hs[i],hs[j])) for j in others]
        out.extend([(f'単勝{i+1}+ワイド2点',[(d.BIDX['単勝'],hs[i])]+wide),
                    (f'単勝{i+1}+馬連2点',[(d.BIDX['単勝'],hs[i])]+quin),
                    (f'ワイド軸{i+1}',wide),(f'馬連軸{i+1}',quin)])
    out.append(('馬連3点',[(d.BIDX['馬連'],19*np.minimum(hs[i],hs[j])+np.maximum(hs[i],hs[j])) for i,j in combinations(range(3),2)]))
    out.append(('馬単6点',[(d.BIDX['馬単'],19*hs[i]+hs[j]) for i,j in permutations(range(3),2)]))
    out.append(('3連単6点',[(d.BIDX['3連単'],361*hs[i]+19*hs[j]+hs[k]) for i,j,k in permutations(range(3))]))
    out.append(('単勝上位3',[(d.BIDX['単勝'],x) for x in hs]))
    return out

def strict_period_gate(gm,returns,period_masks,full_cash,full_n):
    # A model is considered only when it is profitable in every observed month.
    # Test short months first to eliminate failures cheaply; exact integer yen.
    alive=full_cash>full_n[:,None]*STAKE
    for pm in period_masks:
        if not alive.any():break
        nc=gm[pm].sum(axis=0).astype(np.int64)
        rc=np.rint(gm[pm].T@returns[pm]).astype(np.int64)
        alive &= (nc[:,None]>0)&(rc>nc[:,None]*STAKE)
    return alive

def search(X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds,pays,conflicts):
    codes,vals,complete=d.cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    assert len(ids)==35603 and complete.all() and not conflicts
    n=len(ids);keys,grid,counts=meeting_grid(ids)
    dates=np.array([r[:10] for r in ids]);dev=dates<'2024-01-01';hold=~dev
    # Features built on chronological past only, before approved missing-cash exclusions.
    X,mu=d.rank_scores(X,mask);flat=X.reshape(-1,72)
    ws,names=expanded_weights()
    months=np.array([r[:7] for r in ids]);years=np.array([r[:4] for r in ids])
    month_keys=sorted(set(months));year_keys=sorted(set(years))
    assert len(month_keys)==125 and len(year_keys)==11
    periods=[months==k for k in month_keys];periods.sort(key=lambda x:int(x.sum()))
    evaluated=qualified=both=0;best_dev=[];best_full=[];best_profit=[]
    original_evaluated=original_full_positive=original_qualified=all_month_positive=0
    prior_rows=set()
    with gzip.open(ROOT/'original-search/all-qualifying-models.jsonl.gz','rt',encoding='utf8') as fp:
        for line in fp:
            r=json.loads(line);prior_rows.add((r['weight_index'],r['policy_index'],r['ticket_index']))
    assert len(prior_rows)==16457
    prior_seen=set()
    def keep(heap,score,rec,limit=12):
        item=(score,rec['weight_index'],rec['policy_index'],rec['ticket_index'],rec)
        if len(heap)<limit:heapq.heappush(heap,item)
        elif item[:4]>heap[0][:4]:heapq.heapreplace(heap,item)
    with gzip.open(OUT/'all-qualifying-models.jsonl.gz','wt',encoding='utf8') as fp:
        batches=[(i,min(i+24,913)) for i in range(0,913,24)]+[(i,min(i+24,len(ws))) for i in range(913,len(ws),24)]
        for start,end in batches:
            score=(flat@ws[start:end].T).reshape(n,d.W,-1)
            for qi in range(score.shape[-1]):
                wi=start+qi;h,v=d.rank_four(score[:,:,qi],mask,horse)
                ps=policies(grid,counts,n,v,dev)
                gm=np.stack([m for _,m in ps],axis=1).astype(np.float64)
                tv=expanded_tickets(h)
                returns=np.stack([settlement(tt,codes,vals) for _,tt in tv],axis=1).astype(np.float64)
                # Full and development selection use exact yen in float64 (integer sums <2^53).
                full_n=gm.sum(axis=0).astype(np.int64)
                dev_n=gm[dev].sum(axis=0).astype(np.int64)
                hold_n=full_n-dev_n
                full_cash=np.rint(gm.T@returns).astype(np.int64)
                dev_cash=np.rint(gm[dev].T@returns[dev]).astype(np.int64)
                hold_cash=full_cash-dev_cash
                evaluated+=len(ps)*len(tv)
                if wi<913:
                    original_evaluated+=len(ps)*15
                    found={(wi,int(pi),int(ti)) for pi,ti in np.argwhere(full_cash[:,:15]>full_n[:,None]*STAKE)}
                    # Original BLAS batch boundaries preserved, including final short block.
                    prior_seen.update(found&prior_rows)
                    original_full_positive+=len(found)
                alive=strict_period_gate(gm,returns,periods,full_cash,full_n)
                all_month_positive+=int(alive.sum())
                for pi,ti in np.argwhere(alive):
                    chosen=ps[int(pi)][1];rr=returns[:,int(ti)].astype(np.int64)
                    st=summary(chosen,rr)
                    if st['roi_without_largest_win_pct']<=100:continue
                    if not all(summary(chosen&(years==y),rr)['roi_exact_pct']>100 for y in year_keys):continue
                    original_qualified+=int(wi<913 and ti<15)
                    pi=int(pi);ti=int(ti);qualified+=1
                    f=int(full_cash[pi,ti]);a=int(full_n[pi]);b=int(dev_n[pi]);c=int(hold_n[pi]);fd=int(dev_cash[pi,ti]);fh=int(hold_cash[pi,ti])
                    dr=100*fd/(STAKE*b);hr=100*fh/(STAKE*c);fr=100*f/(STAKE*a)
                    both+=int(dr>100 and hr>100)
                    rec={'weight_index':wi,'policy_index':pi,'ticket_index':ti,'weight_name':names[wi],'policy':ps[pi][0],'ticket_rule':tv[ti][0],
                        'full_roi':fr,'development_roi':dr,'holdout_roi':hr,'full_races':a,'full_stake_yen':STAKE*a,'full_payout_yen':f,
                        'development_races':b,'development_payout_yen':fd,'holdout_races':c,'holdout_payout_yen':fh}
                    fp.write(json.dumps(rec,ensure_ascii=False,separators=(',',':'))+'\n')
                    keep(best_dev,dr,rec);keep(best_full,fr,rec);keep(best_profit,fd-STAKE*b,rec)
            if (start//24)%4==0:print('CONSTRAINED_SEARCH_PROGRESS',min(start+24,len(ws)),len(ws),evaluated,qualified,flush=True)
    # Development-ordered candidates are exploratory, conditioned on full ROI.
    # All qualifying results are saved; only leading candidates get detailed purchases.
    unique={}
    for heap,tag in [(best_dev,'development_roi'),(best_profit,'development_profit'),(best_full,'full_roi_exploratory')]:
        for _,wi,pi,ti,r in sorted(heap,key=lambda x:x[:4],reverse=True):
            key=(wi,pi,ti)
            if key in unique:unique[key]['ranking_sources'].append(tag);continue
            start,end=next((a,b) for a,b in batches if a<=wi<b)
            h,v=d.rank_four((flat@ws[start:end].T).reshape(n,d.W,-1)[:,:,wi-start],mask,horse)
            pname,sel=policies(grid,counts,n,v,dev)[pi];tname,tickets=expanded_tickets(h)[ti]
            rr=settlement(tickets,codes,vals)
            per=(sel[np.maximum(grid,0)]&(grid>=0)).sum(axis=1)
            assert np.all(per>=np.minimum(counts,3)) and len(per)==len(keys)
            full=summary(sel,rr);development=summary(sel&dev,rr);holdout=summary(sel&hold,rr)
            assert full['stake_yen']==r['full_stake_yen'] and full['payout_yen']==r['full_payout_yen'] and full['roi_exact_pct']>100
            monthly={k:summary(sel&(months==k),rr) for k in month_keys}
            annual={k:summary(sel&(years==k),rr) for k in year_keys}
            assert all(x['roi_exact_pct']>100 for x in monthly.values())
            assert all(x['roi_exact_pct']>100 for x in annual.values())
            assert full['roi_without_largest_win_pct']>100
            cid=f'candidate-{len(unique)}'
            rec={**r,'id':cid,'ranking_sources':[tag],'full':full,'development':development,'holdout_2024_2026':holdout,
                'weights':{d.features[i]:float(w) for i,w in enumerate(ws[wi]) if w!=0},'monthly':monthly,'annual':annual,
                'all_venue_days':len(keys),'minimum_purchased_races_per_venue_day':int(per[counts>=3].min()),'actual_minimum_including_interrupted_meeting':int(per.min()),'interrupted_meeting_purchases':{k:int(v) for k,v,n in zip(keys,per,counts) if n<3},'minimum_stake_per_race_yen':STAKE,
                'minimum_stake_per_venue_day_yen':int(per[counts>=3].min())*STAKE,'max_stake_per_venue_day_yen':int(per.max())*STAKE}
            amounts=allocations(len(tickets));bets=[]
            for i in np.flatnonzero(sel):
                items=[]
                for (j,c),a in zip(tickets,amounts):
                    num=int(c[i]);hs=[]
                    while num:hs.append(num%19);num//=19
                    items.append([d.BET_ORDER[j],'-'.join(map(str,hs[::-1])),a])
                bets.append([str(ids[i]),items,STAKE,int(rr[i])])
            assert len(bets)==full['races'] and all(sum(x[2] for x in b[1])==STAKE for b in bets)
            with gzip.open(OUT/(cid+'-purchases.json.gz'),'wt',encoding='utf8') as fp:json.dump(bets,fp,ensure_ascii=False,separators=(',',':'))
            unique[key]=rec
    assert len(prior_seen)==16457,(len(prior_seen),len(prior_rows))
    assert original_evaluated==753225 and original_full_positive==16457
    shortlist=list(unique.values())
    report={'feature_races':n,'eligible_race_dates':[str(min(dates)),str(max(dates))],
        'development_races':int(dev.sum()),'holdout_races':int(hold.sum()),'venue_days':len(keys),
        'minimum_total_stake_yen':int(np.minimum(counts,3).sum())*STAKE,'official_interrupted_meetings':{k:int(v) for k,v in zip(keys,counts) if v<3},'interruption_source':'https://jra-van.jp/news/20200329c.html','minimum_races_per_venue_day':3,'minimum_race_stake_yen':STAKE,
        'feature_weight_vectors':len(ws),'candidate_rules_evaluated':evaluated,'all_qualifying_count':qualified,
        'months_tested':len(month_keys),'years_tested':len(year_keys),'every_month_roi_strictly_above_100_required':True,
        'every_year_roi_strictly_above_100_required':True,'largest_win_excluded_roi_strictly_above_100_required':True,
        'original_rules_rechecked':original_evaluated,'original_positive_models_reproduced':len(prior_seen),
        'original_models_passing_strict_gate':original_qualified,'all_month_positive_before_largest_win_gate':all_month_positive,
        'development_and_holdout_above_100_count':both,'shortlist':shortlist,'features':d.features,
        'complete_market_races':{bt:int(complete[j].sum()) for j,bt in enumerate(d.BET_ORDER)},
        'holdout_used_for_threshold_fitting':False,'full_period_qualification_is_retrospective':True,
        'production_modified':False,'actual_bets_placed':False}
    print('MONTHLY_STABLE_SEARCH_DONE',json.dumps({k:v for k,v in report.items() if k not in ('shortlist','features')},ensure_ascii=False),flush=True)
    for rec in shortlist:print('MONTHLY_STABLE_CANDIDATE',json.dumps({k:v for k,v in rec.items() if k!='weights'},ensure_ascii=False),flush=True)
    return report
if __name__=='__main__':
    d.search=search
    d.main()
