#!/usr/bin/env python3
"""Mechanism-informed race model. Physically interpretable pre-race state, not
random feature selection. Observational hypotheses, not identified causal effects.
Race phase speed = measured distance / measured time, not inferred corner position.
Every history update occurs after the ENTIRE date. Unknowns remain NaN.
Cash training and settlement reuse the existing audited ticket engine.
"""
import collections,datetime as dt,importlib.util,json,math,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('cash',ROOT/'scripts/research-learned-cash-regression.py')
a=importlib.util.module_from_spec(spec);sys.modules['cash']=a;spec.loader.exec_module(a)
d=a.d;prior=d.prior;core=d.core
NAMES=[
 'distance_m','carried_mass_fraction','carried_mass_change_kg','horse_mass_change_fraction',
 'days_recovery','starts_last_28d','starts_last_90d','distance_load_last_28d_km','distance_load_last_90d_km',
 'previous_distance_change_fraction','same_surface_starts','similar_course_distance_starts','same_track_condition_starts',
 'past_reliability','early_speed_residual','final600_speed_residual','whole_speed_residual','early_speed_variability',
 'final600_speed_variability','whole_speed_variability','recent_speed_trend','recent_final600_trend',
 'distance_matched_early_residual','distance_matched_final_residual','distance_matched_whole_residual',
 'surface_matched_whole_residual','track_matched_whole_residual','course_matched_final_residual',
 'historical_endurance_gradient','endurance_distance_interaction','prior_load_matched_speed','prior_weight_response_gradient',
 'recent_recovery_speed_gradient','rest_distance_interaction','ability_class_gap','prior_opponent_strength',
 'class_move','relative_early_capacity','relative_final_capacity','relative_whole_capacity','predicted_early_pressure',
 'high_pressure_final_capacity','pressure_endurance_interaction','relative_carried_mass','relative_distance_fit',
 'field_size','same_jockey_history','surface_change','prior_speed_observations','track_observed','distance_matched_observations',
 'phase_speed_observations','prior_opponent_observations','distance_match_reliability','pace_observed_fraction'
]
NAN=float('nan')
def num(v):
    try:
        x=float(v);return x if math.isfinite(x) else NAN
    except (ValueError,TypeError):return NAN
def mean(v):
    x=[float(z) for z in v if math.isfinite(float(z))]
    return float(np.mean(x)) if x else NAN
def wmean(rows,field,weight):
    v=[(float(r[field]),float(weight(r))) for r in rows if math.isfinite(float(r[field])) and weight(r)>0]
    return sum(x*w for x,w in v)/sum(w for x,w in v) if v else NAN
def sd(v):
    x=[float(z) for z in v if math.isfinite(float(z))]
    return float(np.std(x)) if len(x)>=2 else NAN
def slope(rows,x,y):
    p=[(r[x],r[y]) for r in rows if math.isfinite(r[x]) and math.isfinite(r[y])]
    if len(p)<3:return NAN
    xx,yy=np.asarray(p).T
    if np.var(xx)<1e-8:return NAN
    return float(np.cov(xx,yy,bias=True)[0,1]/np.var(xx))
def meta(r):
    return str(r.get('surface') or ''),int(prior.num(r.get('distanceM'))),str(r.get('venue') or ''),str(r.get('trackCondition') or ''),prior.new_race_class(r)
def group_keys(s,D,v,t,k):
    # Back off from matched track/class/course to broad distance/surface.
    return [(s,D,v,t,k),(s,D,v,k),(s,D,k),(s,D),(s,int(round(D/200))*200,'bin')]
def reference(ref,keys,f):
    for k in keys:
        hist=ref.get((k,f))
        if hist is not None and len(hist)>=8:return float(np.median(hist))
    return NAN
def phase(res,D):
    tm=core.parse_time(res.get('timeText'));f3=num(res.get('final3f'))
    tm=num(tm)
    whole=D/tm if D>0 and tm>0 else NAN
    # Jump races are not treated as flat races; 600 m phase definition is
    # used only when a valid split and distance exist.
    end=600/f3 if f3>0 and tm>f3 and D>600 else NAN
    early=(D-600)/(tm-f3) if D>600 and tm>f3 and f3>0 else NAN
    return [early,end,whole]
def identity(x,rid):return prior.horse_name(x,rid)
def build(universe,days,meta_store):
    H=collections.defaultdict(lambda:collections.deque(maxlen=32))
    ref=collections.defaultdict(lambda:collections.deque(maxlen=256))
    strength=collections.defaultdict(lambda:1500.)
    X=np.full((len(universe),d.W,len(NAMES)),np.nan,np.float32)
    mask=np.zeros((len(universe),d.W),bool);horse=np.zeros((len(universe),d.W),np.int16);finish=np.zeros_like(horse)
    ids=[];classes=[];surface=[];dist=[];venue=[];rn=[];refunds=[];cov=collections.Counter()
    for date,day in sorted(days.items()):
        today=dt.date.fromisoformat(date)
        updates=[];ref_updates=[];rating_updates=[]
        for b in day:
            r=b['race'];rid=r['raceId'];r.update(meta_store.get(rid,{}))
            s,D,v,t,k=meta(r)
            rs=sorted((x for x in b['runners'] if (x.get('runnerStatus') or 'active')=='active'),key=lambda x:int(x['horseNo']))
            results={int(x['horseNo']):x for x in b['results']}
            if len(rs)<3 or len(rs)>d.W or not any(prior.num(x.get('finishPosition'))==1 for x in results.values()):continue
            i=len(ids);n=len(rs);names=[identity(x,rid) for x in rs]
            rows=[];phase_count=0
            for name,x in zip(names,rs):
                hist=list(H[name]);recent=hist[-5:];last=hist[-1] if hist else None
                days_rest=(today-last['date']).days if last else NAN
                body=num(x.get('horseWeight'));load=num(x.get('assignedWeight'));delta=num(x.get('weightChange'))
                bodychange=delta/body if body>0 else NAN
                ratio=load/body if body>0 and load>0 else NAN
                loadchange=load-last['load'] if last else NAN
                dchange=(D-last['D'])/last['D'] if last and last['D']>0 else NAN
                same=[z for z in hist if z['s']==s]
                matched=[z for z in same if D>0 and abs(z['D']-D)/D<=.20]
                track=[z for z in matched if t and z['t']==t]
                course=[z for z in matched if z['v']==v]
                def decay(z):return math.exp(-(today-z['date']).days/180.)
                def similarity(z):return decay(z)*math.exp(-abs(z['D']-D)/max(1,D)*5)
                e=wmean(matched,'e',similarity);f=wmean(matched,'f',similarity);w=wmean(matched,'w',similarity)
                ae=wmean(same,'e',decay);af=wmean(same,'f',decay);aw=wmean(same,'w',decay)
                # Residual speed vs historical field/course baseline, with no
                # current race time, finishing position, odds or identity input.
                e0=e if math.isfinite(e) else ae;f0=f if math.isfinite(f) else af;w0=w if math.isfinite(w) else aw
                grad=slope(same,'D','w')
                endgrad=grad*(D-mean([z['D'] for z in same])) if same else NAN
                n28=[z for z in hist if (today-z['date']).days<=28];n90=[z for z in hist if (today-z['date']).days<=90]
                observations=sum(math.isfinite(z['w']) for z in hist)
                phases=sum(math.isfinite(z['e']) and math.isfinite(z['f']) for z in hist)
                phase_count+=bool(phases)
                rclass=mean([z['class'] for z in matched if z['class']>=0])
                # Weight, recovery and distance response slopes are within-horse
                # associations with limited samples, not identified interventions.
                weightmatched=[z for z in matched if math.isfinite(ratio) and math.isfinite(z['massratio']) and abs(z['massratio']-ratio)<=.015]
                sgrad=slope(matched,'massratio','w')
                restgrad=slope(matched,'rest','w')
                trend=mean([z['w'] for z in recent[-2:]])-mean([z['w'] for z in recent[:-2]])
                ftrend=mean([z['f'] for z in recent[-2:]])-mean([z['f'] for z in recent[:-2]])
                rival=mean([strength[nm] for nm in names if nm!=name])
                rlist=[D,ratio,loadchange,bodychange,days_rest,len(n28),len(n90),sum(z['D'] for z in n28)/1000,sum(z['D'] for z in n90)/1000,
                       dchange,len(same),len(matched),len(track),min(1.,observations/5),ae,af,aw,sd([z['e'] for z in same]),sd([z['f'] for z in same]),sd([z['w'] for z in same]),
                       trend,ftrend,e,f,w,wmean(same,'w',decay),wmean(track,'w',similarity),wmean(course,'f',similarity),
                       grad,endgrad,wmean(weightmatched,'w',similarity),sgrad,restgrad,days_rest*D/1000 if math.isfinite(days_rest) else NAN,
                       strength[name]-rival,mean([z['opponent'] for z in recent]),k-rclass if k>=0 else NAN,
                       e0,f0,w0,NAN,NAN,NAN,NAN,NAN,n,sum(z['jockey']==str(x.get('jockey') or '') for z in hist),
                       float(last['s']!=s) if last else NAN,observations,float(bool(t)),sum(math.isfinite(z['w']) for z in matched),
                       phases,len(hist),min(1.,len(matched)/5),NAN]
                assert len(rlist)==len(NAMES)
                rows.append(rlist)
                # Only stage result updates; nothing here is inserted into history
                # until all races on this calendar date have been scored.
                res=results.get(int(x['horseNo']),{})
                pos=prior.num(res.get('finishPosition'));ph=phase(res,D)
                if s=='障害':ph[:2]=[NAN,NAN]
                if pos>0:
                    gkeys=group_keys(s,D,v,t,k)
                    refs=[reference(ref,gkeys,j) for j in range(3)]
                    # Compare to pre-date benchmark, not today's actual opponents.
                    residual=[q-rf if math.isfinite(q) and math.isfinite(rf) else NAN for q,rf in zip(ph,refs)]
                    updates.append((name,{'date':today,'D':D,'s':s,'v':v,'t':t,'class':k,'load':load,'massratio':ratio,'rest':days_rest,
                        'e':residual[0],'f':residual[1],'w':residual[2],'opponent':rival,'jockey':str(x.get('jockey') or '')}))
                    for gk in gkeys:
                        for j,q in enumerate(ph):
                            if math.isfinite(q):ref_updates.append(((gk,j),q))
                    opponents=[(nm,prior.num(results.get(int(other['horseNo']),{}).get('finishPosition'))) for nm,other in zip(names,rs) if nm!=name]
                    changes=[(1. if pos<p else .5 if pos==p else 0.)-1/(1+10**((strength[nm]-strength[name])/400)) for nm,p in opponents if p>0]
                    if changes:rating_updates.append((name,20*mean(changes)))
            F=np.asarray(rows,np.float32)
            ix={name:j for j,name in enumerate(NAMES)}
            # Interactions with actual declared field (opposition/pace pressure).
            ev=F[:,ix['relative_early_capacity']].copy();fv=F[:,ix['relative_final_capacity']].copy();wv=F[:,ix['relative_whole_capacity']].copy()
            finite=ev[np.isfinite(ev)]
            # A proxy for pressure, not actual pace or running position. Use
            # competing horses' historical early-speed capacity only.
            pressure=float(np.mean(np.sort(finite)[-min(3,len(finite)):])) if len(finite)>=3 else NAN
            for col in ('relative_early_capacity','relative_final_capacity','relative_whole_capacity','relative_carried_mass','relative_distance_fit'):
                source={'relative_early_capacity':ev,'relative_final_capacity':fv,'relative_whole_capacity':wv,
                        'relative_carried_mass':F[:,ix['carried_mass_fraction']],'relative_distance_fit':F[:,ix['distance_matched_whole_residual']]}[col]
                F[:,ix[col]]=source-mean(source)
            F[:,ix['predicted_early_pressure']]=pressure
            F[:,ix['high_pressure_final_capacity']]=fv*pressure
            F[:,ix['pressure_endurance_interaction']]=F[:,ix['endurance_distance_interaction']]*pressure
            F[:,ix['pace_observed_fraction']]=phase_count/n
            X[i,:n]=F;mask[i,:n]=True;horse[i,:n]=[int(x['horseNo']) for x in rs]
            finish[i,:n]=[int(prior.num(results.get(int(x['horseNo']),{}).get('finishPosition'))) for x in rs]
            ids.append(rid);classes.append(k);surface.append(s);dist.append(D);venue.append(v);rn.append(int(prior.num(r.get('raceNo'))))
            rr=r.get('refundHorseNos') or []
            if r.get('refunds'):
                try:rr=json.loads(r['refunds'])
                except Exception:pass
            refunds.append([int(h) for h in rr])
            for j,name in enumerate(NAMES):cov[name]+=int(np.isfinite(F[:,j]).sum())
        # Batch by date is the information barrier.
        for key,z in updates:H[key].append(z)
        for key,z in ref_updates:ref[key].append(z)
        for name,z in rating_updates:strength[name]+=z
    assert len(ids)==len(universe)==35682
    total=int(mask.sum());report={'mechanism_features':NAMES,'observed_runner_values':dict(cov),'runner_rows':total,
      'coverage_fraction':{k:v/total for k,v in cov.items()},'same_date_outcome_used':False,
      'current_final_odds_used':False,'current_finish_or_time_used':False,
      'limitations':['actual corner passing positions unavailable across full history','training/workout and health data unavailable','track condition and body mass timestamps not complete','pace pressure is a historical-speed proxy','observational mechanisms do not identify counterfactual causal effects'],
      'sources':['https://www.jra.go.jp/facilities/race/tokyo/course/index.html','https://www.jra.go.jp/facilities/race/nakayama/course/index.html']}
    (d.OUT/'mechanism-feature-coverage.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('MECHANISM_FEATURES_BUILT',json.dumps({'races':len(ids),'runner_rows':total,'features':len(NAMES),'coverage':report['coverage_fraction']},ensure_ascii=False),flush=True)
    return X,mask,horse,finish,np.array(ids),np.array(classes),np.array(surface),np.array(dist),np.array(venue),np.array(rn),refunds

def normalize(X,mask):
    # Preserve missing observations rather than turning missing history into
    # a fabricated zero-speed observation.
    n=np.sum(np.isfinite(X)&mask[:,:,None],axis=1)
    x=np.where(mask[:,:,None],X,np.nan)
    mu=np.divide(np.nansum(x,axis=1),n,out=np.zeros_like(n,dtype=np.float32),where=n>0)
    z=x-mu[:,None,:];sd=np.sqrt(np.divide(np.nansum(z*z,axis=1),n,out=np.ones_like(mu),where=n>0))
    return np.clip(z/np.maximum(sd[:,None,:],1e-5),-5,5),mu
if __name__=='__main__':
    d.build=build
    d.rank_scores=normalize
    d.search=a.search
    d.main()
