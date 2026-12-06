#!/usr/bin/env python3
"""Read-only annual forward tests of feature-group split-gain weights.
Existing frozen production is separately compared after its training cutoff.
No synthetic quotes, no write to D1, no production deployment.
"""
import base64,collections,concurrent.futures,datetime as dt,gzip,hashlib,importlib.util,io,itertools,json,math,os,re,sys,time,urllib.parse,urllib.request,zipfile
from pathlib import Path
import numpy as np
import lightgbm as lgb
import requests
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'class-weight-research'
OUT.mkdir(exist_ok=True)
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
prior=load('prior_race_level','scripts/research-class-strength-frozen-production.py')
core=prior.load_core()
policy=load('canonical_policy','scripts/build-ten-year-public-history-assets.py')
cfg=core.load_config()['runnerProbabilityModel']
features=cfg['features'];params=dict(cfg['params'])
assert len(features)==56
MARKETS=prior.MARKETS
BET_ORDER=list(policy.BET_ORDER)
EXTRAS=['knownClassLast5','lastKnownClass','avgClassLast5','maxWinningClassLast5','maxTop3ClassLast5','gradedTop3Last5','g1Top3Last5','classChangeFromTop3','horseElo','opponentMeanElo','eloGap','lastOpponentElo','meanOpponentEloLast5','top3OpponentEloLast5','classAdjustedFinish','opponentAdjustedFinish']
FEATURES=features+EXTRAS
GROUPS={'class':list(range(56,64))+[70],'opponent':list(range(64,70))+[71],
        'recent_form':list(range(24,36))+[70,71],'suitability':list(range(36,47))+[3,4,5,11],
        'jockey_trainer':list(range(47,56))}
# Feature-contribution modifies split gain rather than mere input scaling,
# which would not normally change tree-based model importance.
VARIANTS={'all72':None}
for name,idx in GROUPS.items():
    VARIANTS[name+'_strong']=[1.0 if i in idx else 0.55 for i in range(72)]
VARIANTS['class_opponent_strong']=[1.0 if i in GROUPS['class']+GROUPS['opponent'] else 0.55 for i in range(72)]
CACHE_NAMES=[('independent-full-year-roi-',y) for y in range(2016,2027)]
CACHE_NAMES += [('independent-year-full-roi-',y) for y in range(2016,2027)]
CACHE_NAMES += [('independent-2026-aug-nov-full-roi','')]
def canonical_cash(bt,c):
    return prior.canonical(bt,c)
def rows_from_vector(row):
    hs=list(map(int,row.get('horses',[])))
    if len(hs)<3 or len(set(hs))!=len(hs):return None
    if isinstance(row.get('officialOdds'),dict):return {'raceId':str(row['raceId']),'horses':hs,'officialOdds':row['officialOdds']}
    out={}
    for bt in BET_ORDER:
        vals=row.get(MARKETS[bt])
        pos=list(policy.positions(bt,len(hs)))
        if not isinstance(vals,list) or len(vals)!=len(pos):return None
        valid={}
        for p,v in zip(pos,vals):
            if policy.odd(v) is not None and policy.odd(v)>0:valid[policy.combo(bt,p,hs)]=v
        # The older vector file did not distinguish no-bet cells from parser misses.
        # Do not silently use incomplete market vectors as complete data.
        if len(valid)!=len(pos):return None
        out[MARKETS[bt]]=valid
    return {'raceId':str(row['raceId']),'horses':hs,'officialOdds':out}
def unpack_cash(records,pays,meta,urls,selected):
    for r in records:
        rid=str(r.get('raceId') or r.get('race',{}).get('raceId') or '')
        if rid not in selected:continue
        race=r.get('race',{})
        if race.get('resultUrl'):urls[rid]=race['resultUrl']
        meta[rid]={k:v for k,v in race.items() if k in ('conditions','raceName','weather','trackCondition','direction','refundHorseNos') and v is not None}
        for p in r.get('payouts',[]):
            bt=p.get('betType');c=canonical_cash(bt,p.get('combination','')) if bt in MARKETS else None
            if c:
                v=int(p.get('payoutYen') or 0)
                if v<=0:continue
                k=(rid,bt,c)
                if k in pays and pays[k]!=v:raise RuntimeError('OFFICIAL_PAYOUT_CONFLICT:'+str(k))
                pays[k]=v
def cached_sources(selected,pays,meta,urls):
    quotes={};sources=collections.Counter()
    token=os.environ['GH_TOKEN'];repo=os.environ['GITHUB_REPOSITORY']
    session=requests.Session();session.headers.update({'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json'})
    def query(name):
        r=session.get(f'https://api.github.com/repos/{repo}/actions/artifacts',params={'name':name,'per_page':100},timeout=30);r.raise_for_status()
        return [a for a in r.json()['artifacts'] if not a['expired']]
    names=[prefix+str(year) for prefix,year in CACHE_NAMES]
    # Explicit known cached late-2026 results from the preceding research.
    names+=['frozen-production-vs-race-level-results','class-strength-canonical-six-market-results']
    used=set()
    for name in names:
        artifacts=query(name)
        for a in sorted(artifacts,key=lambda a:a['created_at'],reverse=True)[:2]:
            if a['id'] in used:continue
            used.add(a['id'])
            if int(a.get('size_in_bytes') or 0)>150_000_000:continue
            try:
                # Requests strips Authorization on cross-host redirect.
                r=session.get(a['archive_download_url'],timeout=(15,120));r.raise_for_status()
                with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                    count=0
                    for p in z.namelist():
                        base=Path(p).name
                        if re.fullmatch(r'independent-year-result-\d{4}\.json',base):
                            data=json.loads(z.read(p))
                            unpack_cash(data.get('races',[]),pays,meta,urls,selected)
                        elif re.fullmatch(r'independent-year-final-odds-\d{4}\.jsonl\.gz',base) or base=='class-six-official-odds.jsonl.gz':
                            with gzip.GzipFile(fileobj=io.BytesIO(z.read(p))) as stream:
                                for line in stream:
                                    q=json.loads(line);rid=str(q.get('raceId',''))
                                    if rid not in selected or rid in quotes:continue
                                    x=rows_from_vector(q)
                                    if x is not None:quotes[rid]=x;count+=1
                    sources[name]+=count
                    print('CACHED_OFFICIAL_ARTIFACT',name,a['id'],count,'total',len(quotes),flush=True)
            except RuntimeError:raise
            except Exception as e:print('CACHE_ARTIFACT_UNAVAILABLE',name,a['id'],str(e)[:160],flush=True)
    return quotes,sources
def official_archive_urls(months):
    endpoint='https://www.jra.go.jp/JRADB/accessS.html'
    headers={'User-Agent':'Mozilla/5.0 (compatible; RaceTanteiResearch/1.0)','Accept-Language':'ja-JP,ja;q=0.9','Referer':'https://www.jra.go.jp/'}
    def page(cname):
        req=urllib.request.Request(endpoint,data=urllib.parse.urlencode({'cname':cname}).encode(),headers=headers,method='POST')
        with urllib.request.urlopen(req,timeout=25) as f:
            s=f.read(4_000_000).decode('cp932','replace')
        if re.search(r'captcha|アクセスが集中|利用を制限|Access Denied|Service Unavailable',s,re.I):raise RuntimeError('JRA_ACCESS_LIMIT')
        return s
    def cnames(s,typ):
        return sorted(set(re.findall(r'(?:pw|sw)01'+typ+r'[a-zA-Z0-9]+/[0-9A-Fa-f]{2}',s,re.I)))
    index=page('pw01skl00999999/B3')
    checks=dict(re.findall(r'objParam\s*\[\s*["\'](\d{4})["\']\s*\]\s*=\s*["\']([0-9A-Fa-f]{2})["\']',index))
    venue=['','sapporo','hakodate','fukushima','niigata','tokyo','nakayama','chukyo','kyoto','hanshin','kokura']
    out={}
    for month in sorted(months):
        try:
            checksum=checks.get(month[2:])
            if not checksum:raise RuntimeError('MONTH_CHECKSUM_NOT_AVAILABLE')
            meetings=cnames(page('pw01skl10'+month+'/'+checksum),'srl')
            for meeting in meetings:
                try:
                    for cn in cnames(page(meeting),'sde'):
                        m=re.search(r'(?:pw|sw)01sde(?:10|01)(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(\d{8})',cn,re.I)
                        if not m:continue
                        v,y,meet,day,rn,date=m.groups()
                        if not 1<=int(v)<=10:continue
                        rid=date[:4]+'-'+date[4:6]+'-'+date[6:]+'-'+venue[int(v)]+'-'+rn
                        out[rid]=endpoint+'?CNAME='+cn.replace('sw01sde','pw01sde')
                except Exception as e:print('ARCHIVE_MEETING_GAP',meeting,str(e)[:100],flush=True)
            print('ARCHIVE_MONTH_LINKS',month,len(out),flush=True)
        except Exception as e:print('ARCHIVE_MONTH_GAP',month,str(e)[:100],flush=True)
    return out
def enough_cash(rid,pays):
    counts=collections.Counter(bt for r,bt,c in pays if r==rid)
    return all(counts[bt]>=(3 if bt=='ワイド' else 1) for bt in BET_ORDER)
def acquire_missing(selected,quotes,pays,meta,urls,races):
    # One official source, five threads; no repeated polling or unrestricted crawling.
    # Persist every success before the next batch; no estimated odds.
    missing=set(selected)-set(quotes)
    cash_ids={rid for rid,bt,c in pays}
    need_cash=set(selected)-cash_ids
    todo=missing|need_cash
    unresolved={r for r in todo if r not in urls}
    if unresolved:urls.update(official_archive_urls({r[:7].replace('-','') for r in unresolved}))
    hist=prior.import_script('historical_quote_parser','scripts/research-enrich-official-history-odds.py')
    errors={};done=0
    def one(rid):
        race=races.get(rid)
        url=urls.get(rid)
        if not race or not url:return rid,None,'NO_VERIFIED_RACE_URL'
        try:
            if rid in quotes:
                opener=urllib.request.build_opener()
                raw,_=hist.open_retry(opener,urllib.request.Request(url,headers={'User-Agent':hist.USER_AGENT,'Accept-Language':'ja-JP,ja;q=0.9'}),attempts=2,timeout=15)
                cash,res=prior.parse_official_result(BeautifulSoup(raw.decode('cp932','replace'),'html.parser'))
                return rid,(quotes[rid],cash,res),None
            return rid,prior.odds_page(race,url,hist,policy),None
        except Exception as e:return rid,None,str(e)[:180]
    with gzip.open(OUT/'acquired-odds.jsonl.gz','wt',encoding='utf8') as out, concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        # Bounded batches permit partial output if a runner reaches its explicit timeout.
        ordered=sorted(todo)
        for start in range(0,len(ordered),100):
            for future in concurrent.futures.as_completed([pool.submit(one,rid) for rid in ordered[start:start+100]]):
                rid,data,err=future.result();done+=1
                if data:
                    q,cash,_=data
                    if any((rid,bt,c) in pays and pays[(rid,bt,c)]!=v for (bt,c),v in cash.items()):
                        errors[rid]='PAYOUT_SOURCE_CONFLICT';continue
                    quotes[rid]=q
                    for (bt,c),v in cash.items():pays[(rid,bt,c)]=v
                    out.write(json.dumps({'quote':q,'cash':[[bt,c,v] for (bt,c),v in cash.items()]},ensure_ascii=False,separators=(',',':'))+'\n')
                else:errors[rid]=err
            out.flush()
            print('MISSING_OFFICIAL_DATA_PROGRESS',done,len(todo),len(quotes),len(errors),flush=True)
            (OUT/'acquisition-gaps.json').write_text(json.dumps(errors,ensure_ascii=False))
    return errors
def build_data(days,quotes,pays,selected,meta):
    state=prior.blank_state();hist=collections.defaultdict(lambda:collections.deque(maxlen=5));rating=collections.defaultdict(lambda:1500.)
    X=[];Y=[];D=[];groups={};gaps=collections.Counter();freeze=core.load_feature_state();cutoff=freeze['throughDate']
    pay_by_race=collections.defaultdict(dict)
    for (rid,bt,c),v in pays.items():pay_by_race[rid][(bt,c)]=v
    for date,day in sorted(days.items()):
        if date>cutoff and state is not freeze:state=freeze
        for b in day:
            r=b['race'];rid=r['raceId'];r.update(meta.get(rid,{}))
            if r.get('raceDate')!=date:raise RuntimeError('DATE_MISMATCH')
            rs=sorted((x for x in b['runners'] if (x.get('runnerStatus') or 'active')=='active'),key=lambda x:int(x['horseNo']))
            if len(rs)<3:continue
            results={int(x['horseNo']):x for x in b['results']}
            y=[int(prior.num(results.get(int(x['horseNo']),{}).get('finishPosition'))==1) for x in rs]
            if not any(y):
                if rid in selected:gaps['MISSING_FINISH']+=1
                continue
            names=[prior.horse_name(x,rid) for x in rs];k=prior.new_race_class(r)
            rows=[]
            for i,x in enumerate(rs):
                bx=core.ml_feature_row(state,r,x,len(rs))
                ex=prior.extras(hist,rating,names[i],[rating[h] for j,h in enumerate(names) if j!=i],k)
                rows.append([bx[f] for f in features]+ex)
            offset=len(Y);X.extend(rows);Y.extend(y);D.extend([date]*len(y))
            if rid in selected:
                q=quotes.get(rid)
                if q is None:gaps['MISSING_OFFICIAL_QUOTES']+=1;continue
                # Preserve actual known active field, with no silent dropping of mismatched horses.
                if q['horses']!=[int(x['horseNo']) for x in rs]:gaps['FIELD_MISMATCH']+=1;continue
                cash=pay_by_race[rid]
                if not all(sum(bt==t for bt,c in cash)>=(3 if t=='ワイド' else 1) for t in BET_ORDER):
                    gaps['MISSING_SIX_MARKET_PAYOUT']+=1;continue
                if any(('単勝',str(int(rs[i]['horseNo']))) not in cash for i,label in enumerate(y) if label):
                    gaps['MISSING_WINNER_SETTLEMENT']+=1;continue
                refunds=r.get('refundHorseNos',[])
                if r.get('refunds'):
                    try:refunds=json.loads(r['refunds'])
                    except Exception:pass
                groups[rid]={'date':date,'offset':offset,'n':len(rs),'quotes':q,'cash':cash,'refunds':set(map(int,refunds or [])),'class':k}
        core.update_feature_state_for_date(state,day);prior.update_extra(hist,rating,day)
    print('CAUSAL_DATASET',len(Y),len(groups),dict(gaps),flush=True)
    return np.asarray(X,dtype=np.float32),np.asarray(Y,dtype=np.int8),np.asarray(D),groups,gaps
def fit(X,Y,mask,variant):
    if variant=='baseline56':cols=56;weight=None
    else:cols=72;weight=VARIANTS[variant]
    kw={**params,'n_jobs':4,'verbosity':-1}
    if weight is not None:kw['feature_contri']=weight
    model=lgb.LGBMClassifier(**kw);model.fit(X[mask,:cols],Y[mask])
    assert model.booster_.num_trees()==500
    return model.booster_,cols
POS={}
def positions_for(n):
    if n not in POS:
        dic={}
        for bt in BET_ORDER:dic[bt]=np.array(list(policy.positions(bt,n)),dtype=np.int16)
        trio=dic['3連複'];tri=dic['3連単'];pairs=dic['ワイド']
        trio_index={tuple(p):i for i,p in enumerate(trio)}
        to_trio=np.array([trio_index[tuple(sorted(p))] for p in tri],dtype=np.int32)
        pair_index={tuple(p):i for i,p in enumerate(pairs)}
        trio_to_pairs=np.array([[pair_index[(a,b)],pair_index[(a,c)],pair_index[(b,c)]] for a,b,c in trio],dtype=np.int32)
        POS[n]=(dic,to_trio,trio_to_pairs)
    return POS[n]
def prepare_market(group):
    q=group['quotes'];hs=q['horses'];n=len(hs)
    pos,idx,pairs=positions_for(n)
    out={}
    for bt,p in pos.items():
        cs=np.array([policy.combo(bt,x,hs) for x in p])
        market=q['officialOdds'].get(MARKETS[bt],{})
        odd=np.array([policy.odd(market.get(c)) or 0 for c in cs],dtype=np.float64)
        out[bt]=(cs,odd)
    return pos,idx,pairs,out
def select_fast(prob,group,market):
    pos,tidx,tpair,od=market
    p=np.asarray(prob,dtype=np.float64);w=p/p.sum()
    a,b,c=pos['3連単'].T
    p3=w[a]*w[b]/np.maximum(1e-15,1-w[a])*w[c]/np.maximum(1e-15,1-w[a]-w[b])
    pt=np.bincount(tidx,weights=p3,minlength=len(pos['3連複']))
    pw=np.bincount(tpair.ravel(),weights=np.repeat(pt,3),minlength=len(pos['ワイド']))
    a,b=pos['馬単'].T
    p2=w[a]*w[b]/np.maximum(1e-15,1-w[a])
    a,b=pos['馬連'].T
    pm=w[a]*w[b]/np.maximum(1e-15,1-w[a])+w[b]*w[a]/np.maximum(1e-15,1-w[b])
    probs={'単勝':w,'ワイド':pw,'馬連':pm,'馬単':p2,'3連複':pt,'3連単':p3}
    best=[]
    for bt in BET_ORDER:
        cs,odd=od[bt];pr=probs[bt]
        valid=np.flatnonzero((odd>0)&(pr>0)&np.isfinite(odd))
        if not len(valid):raise RuntimeError('MISSING_MARKET:'+bt)
        rank=valid[np.lexsort((cs[valid],odd[valid],-(pr[valid]*odd[valid])))[:5]]
        score=np.log(pr[rank])+0.4*np.log(odd[rank])
        j=np.lexsort((cs[rank],-pr[rank],-score))[0];i=rank[j]
        best.append((float(score[j]),bt,str(cs[i]),float(odd[i]),float(pr[i])))
    best.sort(key=lambda t:(-t[0],BET_ORDER.index(t[1]),t[2]))
    return best[:2]
def settle(tickets,g):
    vals=[]
    for _,bt,c,odd,p in tickets:
        v=100 if any(int(h) in g['refunds'] for h in c.split('-')) else g['cash'].get((bt,c),0)
        vals.append(int(v)*10)
    return sum(vals)
def summary(rows):
    if not rows:return {'races':0,'roi':None}
    ret=sum(r[2] for r in rows);stake=2000*len(rows)
    return {'races':len(rows),'stake':stake,'return':ret,'profit':ret-stake,'roi':round(ret/stake*100,4),
            'roi_ex_max':round((ret-max(r[2] for r in rows))/stake*100,4),'hit_races':sum(r[2]>0 for r in rows)}
def compare_year(X,Y,D,groups,year,late=False):
    if late:
        mask=D<='2026-08-09'
        test={rid:g for rid,g in groups.items() if g['date']>'2026-08-09'}
        frozen=core.MODEL_PATH
        assert hashlib.sha256(frozen.read_bytes()).hexdigest()==cfg['modelWeightsSha256']
        baseline=(lgb.Booster(model_file=str(frozen)),56)
        baseline_name='production_frozen_56'
    else:
        mask=D<str(year)+'-01-01'
        test={rid:g for rid,g in groups.items() if g['date'][:4]==str(year) and (year!=2026 or g['date']<='2026-08-09')}
        if not test:return {}
        if mask.sum()<1000:return {}
        baseline=fit(X,Y,mask,'baseline56')
        baseline_name='baseline56'
    if not test:return {}
    models={baseline_name:baseline}
    for v in VARIANTS:
        models[v]=fit(X,Y,mask,v)
        print('WEIGHT_MODEL_FIT',year,late,v,int(mask.sum()),flush=True)
    ids=sorted(test);indices=np.concatenate([np.arange(test[rid]['offset'],test[rid]['offset']+test[rid]['n']) for rid in ids])
    preds={name:model.predict(X[indices,:cols]) for name,(model,cols) in models.items()}
    result=collections.defaultdict(list);k=0
    for j,rid in enumerate(ids):
        g=test[rid];n=g['n'];p={name:v[k:k+n] for name,v in preds.items()};k+=n
        normalized={name:v/v.sum() for name,v in p.items()}
        for mix in (0.25,0.5,0.75):
            normalized[f'base_all72_mix{int(mix*100)}']=normalized[baseline_name]*(1-mix)+normalized['all72']*mix
        normalized['class_opponent_50_50']=0.5*(normalized['class_strong']+normalized['opponent_strong'])
        normalized['class_form_50_50']=0.5*(normalized['class_strong']+normalized['recent_form_strong'])
        normalized['race_regime']=normalized['class_opponent_strong'] if g['class']>=5 else normalized['recent_form_strong'] if g['class']<=1 else normalized['suitability_strong']
        market=prepare_market(g)
        for name,v in normalized.items():
            tickets=select_fast(v,g,market)
            if j<2:
                exact=policy.choose(list(zip(g['quotes']['horses'],v)),g['quotes'])
                assert [(t[1],t[2]) for t in exact]==[(t[1],t[2]) for t in tickets],('POLICY_PARITY',name,rid,exact,tickets)
            result[name].append((rid,g['date'],settle(tickets,g),[(t[1],t[2],t[3]) for t in tickets]))
    report={name:summary(rows) for name,rows in result.items()}
    tag='live' if late else str(year)
    (OUT/f'weight-results-{tag}.json').write_text(json.dumps(result,ensure_ascii=False))
    (OUT/f'weight-summary-{tag}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('ANNUAL_WEIGHT_RESULT',tag,json.dumps(report,ensure_ascii=False),flush=True)
    return result
def main():
    cal=prior.calendar();selected={rid for rid,r in cal.items() if r['originalTickets'] is not None}
    late,pays,actual,races,entries=prior.fetch_period()
    selected.update(late);meta={};urls={rid:r['resultUrl'] for rid,r in races.items() if r.get('resultUrl')}
    # Reuse actual historical selected race identifiers, not a new race selection.
    race_map={rid:{k:v for k,v in r.items() if k!='originalTickets'} for rid,r in cal.items()}
    race_map.update(races)
    quotes,sources=cached_sources(selected,pays,meta,urls)
    print('CACHE_SCOPE',json.dumps({'selected':len(selected),'quotes':len(quotes),'source_counts':dict(sources),'years':dict(collections.Counter(r[:4] for r in quotes))},ensure_ascii=False),flush=True)
    # First independently evaluate every available year without repeating acquisition.
    days=collections.defaultdict(list);seen=set()
    for path in sorted((ROOT/'data/ten-year-runners').glob('????-??.json.gz')):
        for b in prior.bundles_for_month(path,cal,seen):
            r=b['race'];r.update({k:v for k,v in races.get(r['raceId'],{}).items() if v is not None});days[r['raceDate']].append(b)
    for rid,rr in entries.items():
        if rid in seen:continue
        r=races[rid];runners=[dict(zip(prior.RUNNER_COLUMNS,x)) for x in rr]
        results=[{k:x[k] for k in ('horseNo','finishPosition','timeText','final3f')} for x in runners if x.get('finishPosition') is not None]
        days[r['raceDate']].append({'race':r,'runners':runners,'results':results})
    mode=os.getenv('RESEARCH_STAGE','cached')
    if mode=='acquire':
        acquire_missing(selected,quotes,pays,meta,urls,race_map)
    X,Y,D,groups,gaps=build_data(days,quotes,pays,selected,meta)
    assert len(X)==len(Y) and X.shape[1]==72
    results=collections.defaultdict(list);annual={}
    for year in range(2017,2027):
        r=compare_year(X,Y,D,groups,year)
        if r:
            annual[str(year)]={name:summary(rows) for name,rows in r.items()}
            for name,rows in r.items():results[name].extend(rows)
    live=compare_year(X,Y,D,groups,2026,late=True)
    aggregate={name:summary(rows) for name,rows in results.items()}
    # A model tuned using 2017-2023 is evaluated separately in 2024-2026,
    # and against the actual frozen production after Aug 9.
    dev={name:summary([r for r in rows if r[1]<'2024-01-01']) for name,rows in results.items()}
    val={name:summary([r for r in rows if r[1]>='2024-01-01']) for name,rows in results.items()}
    ordered=sorted([n for n in dev if dev[n]['races']>0],key=lambda n:(dev[n]['roi_ex_max'],dev[n]['roi']),reverse=True)
    best=ordered[0] if ordered else None
    coverage={str(y):{'selected':sum(r[:4]==str(y) for r in selected),'official_quotes':sum(r[:4]==str(y) for r in quotes),'matched':sum(g['date'][:4]==str(y) for g in groups.values())} for y in range(2016,2027)}
    report={'stage':mode,'selected_races':len(selected),'matched':len(groups),'coverage_by_year':coverage,'gaps':dict(gaps),
            'annual_forward_2017_to_2026_08_09':aggregate,'annual':annual,'development_2017_2023':dev,'untouched_2024_to_2026_08_09':val,
            'best_by_development_robust_roi':best,'late_2026_actual_production_comparison':{name:summary(rows) for name,rows in live.items()},
            '2016_role':'warmup only: retained source begins 2016-08-10; no earlier causal training data',
            'official_final_odds_not_T15':True,'exact_original_56_feature_schema_but_reconstructed_inputs':True,'production_modified':False,
            'candidates':list(VARIANTS),'no_synthetic_odds':True,'no_actual_bets':True}
    (OUT/'weight-final.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('ALL_PERIOD_WEIGHT_RESULT',json.dumps(report,ensure_ascii=False),flush=True)
if __name__=='__main__':main()
