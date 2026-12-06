#!/usr/bin/env python3
"""All-race universe, 72 inputs, flexible feature combinations, race gating and ticket construction.
Search only: no production changes and no wager. Missing positive returns are not simulated.
An observed cash floor is not an exact ROI until settlement coverage is complete.
"""
import base64,collections,concurrent.futures,datetime as dt,gzip,hashlib,importlib.util,io,itertools,json,math,os,re,sys,time,urllib.parse,urllib.request,zipfile
from pathlib import Path
import numpy as np
import requests
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'all-race-72-research';OUT.mkdir(exist_ok=True)
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
prior=load('all_race_prior','scripts/research-class-strength-frozen-production.py')
core=prior.load_core()
old=load('weight_source','scripts/research-class-weight-full-period.py')
features=list(core.load_config()['runnerProbabilityModel']['features'])+old.EXTRAS
assert len(features)==72
BET_ORDER=list(old.BET_ORDER);BIDX={b:i for i,b in enumerate(BET_ORDER)}
W=18
def merge_cash(pays,rid,bt,c,v,conflicts):
    if bt not in BIDX:return
    c=prior.canonical(bt,c)
    if not c:return
    k=(rid,bt,c);v=int(v)
    if v<=0:return
    if k in conflicts:return
    if k in pays and pays[k]!=v:
        conflicts.add(k);pays.pop(k,None);return
    pays[k]=v
def load_cash_cache(universe,pays,conflicts,meta,urls):
    session=requests.Session();session.headers.update({'Authorization':'Bearer '+os.environ['GH_TOKEN'],'Accept':'application/vnd.github+json'})
    seen=set();count=0
    names=[prefix+str(y) for prefix in ('independent-full-year-roi-','independent-year-full-roi-') for y in range(2016,2027)]
    names+=['independent-2026-aug-nov-full-roi']
    for name in names:
        try:
            r=session.get(f'https://api.github.com/repos/{os.environ["GITHUB_REPOSITORY"]}/actions/artifacts',params={'name':name,'per_page':100},timeout=30);r.raise_for_status()
            for a in sorted([a for a in r.json()['artifacts'] if not a['expired']],key=lambda a:a['created_at'],reverse=True)[:2]:
                if a['id'] in seen or int(a.get('size_in_bytes') or 0)>150_000_000:continue
                seen.add(a['id'])
                d=session.get(a['archive_download_url'],timeout=(15,120));d.raise_for_status()
                with zipfile.ZipFile(io.BytesIO(d.content)) as z:
                    for p in z.namelist():
                        if not re.fullmatch(r'independent-year-result-\d{4}\.json',Path(p).name):continue
                        for rec in json.loads(z.read(p)).get('races',[]):
                            rid=rec.get('raceId')
                            if rid not in universe:continue
                            race=rec.get('race',{})
                            if race.get('resultUrl'):urls[rid]=race['resultUrl']
                            meta[rid]={k:v for k,v in race.items() if k in ('conditions','raceName','weather','trackCondition','direction','refundHorseNos') and v is not None}
                            for p in rec.get('payouts',[]):
                                merge_cash(pays,rid,p.get('betType'),p.get('combination',''),p.get('payoutYen') or 0,conflicts)
                            count+=1
                print('REUSED_OFFICIAL_SETTLEMENT',name,count,len(pays),flush=True)
        except Exception as e:print('CACHE_SOURCE_GAP',name,str(e)[:160],flush=True)
    return count
def load_earlier_d1(universe,pays,conflicts):
    account=os.environ['CLOUDFLARE_ACCOUNT_ID'];db=os.environ['CLOUDFLARE_D1_DATABASE_ID'];token=os.environ['CLOUDFLARE_API_TOKEN']
    url=f'https://api.cloudflare.com/client/v4/accounts/{account}/d1/database/{db}/query'
    scanned=0;rows=0;lo=dt.date(2024,5,4);end=dt.date(2026,8,1)
    while lo<end:
        hi=min(end,lo+dt.timedelta(days=28))
        # Range uses indexed race_id; no full-table scans and no writes.
        sql="SELECT race_id AS rid,bet_type AS bt,combination,payout_yen AS yen FROM rt_payouts WHERE race_id>=? AND race_id<? AND bet_type IN ('単勝','ワイド','馬連','馬単','3連複','3連単') ORDER BY race_id LIMIT 10000"
        req=urllib.request.Request(url,data=json.dumps({'sql':sql,'params':[str(lo)+'-',str(hi)+'-']}).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
        try:
            with urllib.request.urlopen(req,timeout=40) as f:d=json.load(f)
            if not d.get('success'):raise RuntimeError('READ_REJECTED')
            p=d['result'][0];rr=p.get('results',[])
            scanned+=p.get('meta',{}).get('rows_read',0)
            if scanned>250000 or len(rr)>=10000:
                print('EARLIER_D1_BOUNDED_READ_STOP',str(lo),scanned,len(rr),flush=True);break
            for r in rr:
                if r['rid'] in universe:merge_cash(pays,r['rid'],r['bt'],r['combination'],r['yen'],conflicts)
            rows+=len(rr)
            print('EARLIER_D1_SETTLEMENT',str(lo),str(hi),rows,scanned,flush=True)
        except Exception as e:print('EARLIER_D1_GAP',str(lo),str(e)[:160],flush=True)
        lo=hi
    return rows,scanned
def make_universe():
    cal=prior.calendar()
    # Read late database once; selection list is ignored completely.
    late_file=ROOT/'recovery-base/late.json.gz'
    if late_file.exists():
        with gzip.open(late_file,'rt',encoding='utf8') as fp:ld=json.load(fp)
        late_cash={(r,b,c):v for r,b,c,v in ld['cash']};late_meta=ld['meta'];entries=ld['entries']
    else:
        ignored,late_cash,actual,late_meta,entries=prior.fetch_period()
        if os.getenv('SAVE_LATE_DATA')=='1':
            late_file.parent.mkdir(parents=True,exist_ok=True)
            with gzip.open(late_file,'wt',encoding='utf8') as fp:json.dump({'cash':[[r,b,c,v] for (r,b,c),v in late_cash.items()],'meta':late_meta,'entries':entries},fp,ensure_ascii=False,separators=(',',':'))
    universe=set(cal)|{rid for rid,r in late_meta.items() if str(r.get('raceDate',''))>'2026-08-09'}
    # JRA explicitly announced cancellation of the whole 2026-09-21 Nakayama
    # meeting and its replacement on Sep 22. This is a reconciliation of the
    # calendar, not a model-selection rule. Do not remove any other race.
    cancelled={f'2026-09-21-nakayama-{n:02d}' for n in range(1,13)}
    cancelled_in_inventory=universe&cancelled
    assert all(late_meta[r].get('status')=='cancelled' for r in cancelled_in_inventory)
    if cancelled_in_inventory:
        assert all(f'2026-09-22-nakayama-{n:02d}' in universe for n in range(1,13))
    scheduled_inventory=len(universe)
    universe-=cancelled_in_inventory
    days=collections.defaultdict(list);seen=set();races={rid:{k:v for k,v in r.items() if k!='originalTickets'} for rid,r in cal.items()}
    races.update(late_meta)
    for path in sorted((ROOT/'data/ten-year-runners').glob('????-??.json.gz')):
        for b in prior.bundles_for_month(path,cal,seen):
            r=b['race'];r.update({k:v for k,v in late_meta.get(r['raceId'],{}).items() if v is not None})
            days[r['raceDate']].append(b)
    assert len(seen)==34566
    for rid,rr in entries.items():
        if rid in seen or rid not in universe:continue
        r=late_meta[rid];runners=[dict(zip(prior.RUNNER_COLUMNS,x)) for x in rr]
        results=[{k:x[k] for k in ('horseNo','finishPosition','timeText','final3f')} for x in runners if x.get('finishPosition') is not None]
        days[r['raceDate']].append({'race':r,'runners':runners,'results':results});seen.add(rid)
    assert seen<=universe
    inventory={'historical_all_races':len(cal),'late_race_inventory':len(universe-set(cal)),'all_race_inventory':len(universe),'runner_bundles':len(seen),'missing_runner_bundles':sorted(universe-seen),'original_selection_filter_used':False,'by_year':dict(collections.Counter(r[:4] for r in universe))}
    (OUT/'inventory.json').write_text(json.dumps(inventory,ensure_ascii=False,indent=2))
    print('ALL_RACE_INVENTORY',json.dumps({k:v for k,v in inventory.items() if k!='missing_runner_bundles'},ensure_ascii=False),flush=True)
    pays={};conflicts=set();meta={};urls={rid:r['resultUrl'] for rid,r in late_meta.items() if r.get('resultUrl')}
    # Exact archived original winning ticket cash only; never use its selection for eligibility.
    archived=0
    for rid,r in cal.items():
        for t in (r['originalTickets'] or []):
            bt,c,_,ret=t
            if int(ret)>1000 and int(ret)%10==0:
                merge_cash(pays,rid,bt,c,int(ret)//10,conflicts);archived+=1
    for (rid,bt,c),v in late_cash.items():
        if rid in universe:merge_cash(pays,rid,bt,c,v,conflicts)
    previous=ROOT/'previous-discovery'
    if (previous/'cash-sources.json.gz').exists():
        for k in json.loads((previous/'cash-conflicts.json').read_text() or '[]'):
            key=tuple(k);conflicts.add(key);pays.pop(key,None)
        with gzip.open(previous/'cash-sources.json.gz','rt',encoding='utf8') as fp:
            for r,b,c,v in json.load(fp):
                if r in universe:merge_cash(pays,r,b,c,v,conflicts)
        urls.update(json.loads((previous/'official-urls.json').read_text()))
        print('REUSED_EXACT_DISCOVERY_CASH',len(pays),len(conflicts),flush=True)
    else:
        prior_count=load_cash_cache(universe,pays,conflicts,meta,urls)
        d1rows,scan=load_earlier_d1(universe,pays,conflicts)
        print('CASH_SOURCE_COUNTS',archived,prior_count,d1rows,len(pays),len(conflicts),flush=True)
    by_bundle={b['race']['raceId']:b for day in days.values() for b in day}
    # Each recovered record is independently verified to contain the entire
    # winning set. Replace the old market as a whole; do not retain bad extra keys.
    cash_keys=collections.defaultdict(set)
    for k in pays:cash_keys[k[0]].add(k)
    recovered=0
    for path in sorted((ROOT/'recovered-cash').rglob('official-*.jsonl')):
        with path.open(encoding='utf8') as fp:
            for line in fp:
                if not line.strip():continue
                rec=json.loads(line);rid=rec['raceId']
                if rid not in universe or not rec.get('verified'):continue
                # Independently verified official page supersedes conflicting stored rows.
                old_keys=[k for k in list(conflicts) if k[0]==rid]
                for k in old_keys:conflicts.discard(k)
                for k in cash_keys[rid]:pays.pop(k,None)
                cash_keys[rid].clear()
                for p in rec['payouts']:
                    key=(rid,p['betType'],p['combination']);pays[key]=int(p['payoutYen']);cash_keys[rid].add(key)
                if rec.get('sourceUrl'):urls[rid]=rec['sourceUrl']
                race=rec['race'];meta[rid]={k:v for k,v in race.items() if k in ('conditions','raceName','weather','trackCondition','direction','refundHorseNos') and v is not None}
                if 'refundHorseNos' in rec:meta[rid]['refundHorseNos']=rec['refundHorseNos']
                b=by_bundle.get(rid)
                if b is not None:
                    b['race'].update(meta[rid])
                    if rec.get('repairRunnerData'):
                        b['results']=rec['results']
                        if rec.get('runners'):b['runners']=rec['runners']
                elif rec.get('repairRunnerData') and rec.get('runners') and rec.get('results'):
                    b={'race':{**races.get(rid,{}),**race,'raceId':rid},'runners':rec['runners'],'results':rec['results']}
                    days[b['race']['raceDate']].append(b);by_bundle[rid]=b;seen.add(rid)
                recovered+=1
    inventory.update({'scheduled_inventory_including_cancelled':scheduled_inventory,'cancelled_races':sorted(cancelled_in_inventory),
                      'cancellation_source':'https://www.jra.go.jp/news/202609/092003.html',
                      'replacement_source':'https://jra.jp/news/202609/092105.html',
                      'runner_bundles':len(seen),'missing_runner_bundles':sorted(universe-seen)})
    (OUT/'inventory.json').write_text(json.dumps(inventory,ensure_ascii=False,indent=2))
    print('OFFICIAL_RECOVERY_RECORDS_MERGED',recovered,'cash',len(pays),flush=True)
    return universe,days,races,pays,conflicts,meta,urls,inventory
def build(universe,days,meta):
    state=prior.blank_state();hist=collections.defaultdict(lambda:collections.deque(maxlen=5));rating=collections.defaultdict(lambda:1500.)
    # Keep every completed race with reconstructable input, not just selected ones.
    X=np.zeros((len(universe),W,72),np.float32);mask=np.zeros((len(universe),W),bool)
    horse=np.zeros((len(universe),W),np.int16);finish=np.zeros((len(universe),W),np.int16)
    ids=[];classes=[];surface=[];dist=[];venue=[];rn=[];refunds=[];gaps={}
    for date,day in sorted(days.items()):
        for b in day:
            r=b['race'];rid=r['raceId'];r.update(meta.get(rid,{}))
            rs=sorted((x for x in b['runners'] if (x.get('runnerStatus') or 'active')=='active'),key=lambda x:int(x['horseNo']))
            results={int(x['horseNo']):x for x in b['results']}
            if len(rs)<3 or len(rs)>W or not any(prior.num(x.get('finishPosition'))==1 for x in results.values()):
                gaps[rid]='NO_COMPLETE_RUNNER_OR_FINISH_DATA';continue
            i=len(ids);n=len(rs);names=[prior.horse_name(x,rid) for x in rs];k=prior.new_race_class(r)
            rows=[]
            for j,x in enumerate(rs):
                bx=core.ml_feature_row(state,r,x,n)
                rows.append([bx[f] for f in features[:56]]+prior.extras(hist,rating,names[j],[rating[h] for l,h in enumerate(names) if l!=j],k))
            X[i,:n,:]=np.nan_to_num(np.asarray(rows,np.float32),nan=0.,posinf=0.,neginf=0.)
            mask[i,:n]=True;horse[i,:n]=[int(x['horseNo']) for x in rs];finish[i,:n]=[int(prior.num(results.get(int(x['horseNo']),{}).get('finishPosition'))) for x in rs]
            ids.append(rid);classes.append(k);surface.append(str(r.get('surface') or ''));dist.append(int(prior.num(r.get('distanceM'))));venue.append(str(r.get('venue') or ''));rn.append(int(prior.num(r.get('raceNo'))))
            rr=r.get('refundHorseNos') or []
            if r.get('refunds'):
                try:rr=json.loads(r['refunds'])
                except Exception:pass
            refunds.append([int(h) for h in rr])
        core.update_feature_state_for_date(state,day);prior.update_extra(hist,rating,day)
    n=len(ids);X=X[:n];mask=mask[:n];horse=horse[:n];finish=finish[:n]
    missing=set(universe)-set(ids)
    for rid in missing:gaps.setdefault(rid,'MISSING_RUNNER_BUNDLE')
    print('ALL_RACE_FEATURES',n,'runner_count',int(mask.sum()),'missing',len(missing),'features',len(features),flush=True)
    (OUT/'feature-coverage.json').write_text(json.dumps({'feature_races':n,'runner_count':int(mask.sum()),'missing':gaps,'feature_names':features},ensure_ascii=False,indent=2))
    return X,mask,horse,finish,np.array(ids),np.array(classes),np.array(surface),np.array(dist),np.array(venue),np.array(rn),refunds
def expected_market_combinations(pos):
    if len(pos)<3:return None
    first=sorted(pos.values())[:3]
    if first[0]!=1:return None
    triples=[p for p in itertools.permutations([h for h,r in pos.items() if r<=first[-1]],3) if [pos[h] for h in p]==first]
    if not triples:return None
    def c(hs,ordered=False):return '-'.join(map(str,hs if ordered else sorted(hs)))
    out={bt:set() for bt in BET_ORDER}
    for a,b,d in triples:
        out['単勝'].add(str(a));out['馬連'].add(c([a,b]));out['馬単'].add(c([a,b],True))
        out['3連複'].add(c([a,b,d]));out['3連単'].add(c([a,b,d],True))
        out['ワイド'].update(c(p) for p in itertools.combinations([a,b,d],2))
    return out
# Official payout remains based on the race-day decision, not a later disqualification.
# JRA result: https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1005202005010420201107%2F00
def expected_settlement(rid,pos):
    if rid=='2020-11-07-tokyo-04':
        return expected_market_combinations({3:1,5:2,6:3})
    return expected_market_combinations(pos)
def cash_arrays(ids,horse,finish,pays,conflicts,refunds):
    index={r:i for i,r in enumerate(ids)}
    # Official settlement combinations indexed by numeric horse ids (base 19).
    # All unverified cash remains zero in the LOWER BOUND, not in an exact ROI.
    capacity=max(6,max(collections.Counter((rid,bt) for rid,bt,c in pays).values(),default=6))
    arr=np.zeros((len(BET_ORDER),len(ids),capacity),np.int32)
    values=np.zeros_like(arr);counts=np.zeros((len(BET_ORDER),len(ids)),np.int8)
    for (rid,bt,c),yen in pays.items():
        if rid not in index or bt not in BIDX:continue
        j=BIDX[bt];i=index[rid];k=int(counts[j,i])
        if k>=capacity:raise RuntimeError('PAYOUT_ARRAY_CAPACITY')
        h=[int(v) for v in c.split('-')]
        code=0
        for num in h:code=19*code+num
        arr[j,i,k]=code;values[j,i,k]=yen;counts[j,i]+=1
    # Exact settlement only where all winning combinations are covered.
    complete=np.zeros((len(BET_ORDER),len(ids)),bool)
    conflicting_races={k[0] for k in conflicts}
    for i,rid in enumerate(ids):
        if rid in conflicting_races:continue
        pos={int(h):int(f) for h,f in zip(horse[i],finish[i]) if h>0 and f>0}
        expected=expected_settlement(rid,pos)
        if expected is None:continue
        for bt,j in BIDX.items():
            have=set(int(x) for x in arr[j,i] if x)
            want=set()
            for c in expected[bt]:
                v=0
                for h in c.split('-'):v=19*v+int(h)
                want.add(v)
            complete[j,i]=have==want
    return arr,values,complete
def rank_scores(X,mask):
    # Within-race normalization avoids units dominating. Constant race-level
    # columns are used through contextual selection/gating rather than horse ranking.
    n=mask.sum(axis=1).astype(np.float32)
    mu=(X*mask[:,:,None]).sum(axis=1)/n[:,None]
    X-=mu[:,None,:];X*=mask[:,:,None]
    sd=np.sqrt((X*X).sum(axis=1)/n[:,None])
    X/=np.maximum(sd[:,None,:],1e-5);np.clip(X,-5,5,out=X)
    return X,mu
def weights():
    rng=np.random.default_rng(20261206)
    ww=[];names=[]
    def add(idx,w,name):
        v=np.zeros(72,np.float32);v[idx]=w
        if not np.any(v):return
        v/=np.linalg.norm(v);ww.append(v);names.append(name)
    for j in range(72):
        for sign in (-1,1):add([j],[sign],f'{features[j]}:{sign:+}')
    for name,idx in old.GROUPS.items():
        add(idx,np.ones(len(idx)),name+':equal')
        for q in range(12):add(idx,rng.uniform(-1,1,len(idx)),name+':mixed'+str(q))
    for k in (2,3,4,6,9,12,18,24,36,48,72):
        for q in range(64):
            idx=rng.choice(72,k,replace=False);add(idx,rng.normal(size=k),f'random-{k}-{q}')
    return np.stack(ww),names
def ticket_variants(h):
    a,b,c,d=h.T
    def pair(x,y,ordered=False):
        if ordered:return 19*x+y
        return 19*np.minimum(x,y)+np.maximum(x,y)
    def triple(x,y,z,ordered=False):
        if not ordered:x,y,z=np.sort(np.stack([x,y,z]),axis=0)
        return 361*x+19*y+z
    return [('単勝1',[(BIDX['単勝'],a)]),('単勝2',[(BIDX['単勝'],b)]),
            ('単勝3',[(BIDX['単勝'],c)]),('単勝上位2',[(BIDX['単勝'],a),(BIDX['単勝'],b)]),
            ('馬連1-2',[(BIDX['馬連'],pair(a,b))]),('馬連1-3',[(BIDX['馬連'],pair(a,c))]),
            ('ワイド1-2',[(BIDX['ワイド'],pair(a,b))]),('ワイド1-3',[(BIDX['ワイド'],pair(a,c))]),
            ('ワイド上位3',[(BIDX['ワイド'],pair(a,b)),(BIDX['ワイド'],pair(a,c)),(BIDX['ワイド'],pair(b,c))]),
            ('馬単1-2',[(BIDX['馬単'],pair(a,b,True))]),('馬単2-1',[(BIDX['馬単'],pair(b,a,True))]),
            ('3連複上位3',[(BIDX['3連複'],triple(a,b,c))]),('3連単1-2-3',[(BIDX['3連単'],triple(a,b,c,True))]),
            ('3連単2-1-3',[(BIDX['3連単'],triple(b,a,c,True))]),
            ('単勝1＋ワイド1-2',[(BIDX['単勝'],a),(BIDX['ワイド'],pair(a,b))])]
def payout(tickets,codes,values,complete):
    n=codes.shape[1];r=np.zeros(n,np.int32);known=np.ones(n,bool)
    for j,c in tickets:
        r+=((codes[j]==c[:,None])*values[j]).sum(axis=1,dtype=np.int32)
        known &= complete[j]
    return r,known
def stats(sel,ret,known,ticketcount):
    races=int(sel.sum());stake=races*ticketcount*100
    cash=int(ret[sel].sum(dtype=np.int64));verified=int((sel&known).sum())
    return {'races':races,'tickets':races*ticketcount,'stake_yen':stake,'verified_cash_yen':cash,
            'exact_market_races':verified,'unknown_market_races':races-verified,
            'roi_floor_pct':round(100*cash/stake,4) if stake else None,
            'profit_floor_yen':cash-stake,
            'roi_exact_pct':round(100*cash/stake,4) if stake and verified==races else None}
def gate_list(classes,surface,dist,venue,rn,field,mu):
    n=len(classes);out=[('all',np.ones(n,bool))]
    for name,vec in [('class',classes),('surface',surface),('venue',venue),('raceNo',rn)]:
        for v in np.unique(vec):out.append((name+'='+str(v),vec==v))
    for name,m in [('sprint',dist<=1400),('mile',(dist>1400)&(dist<=1800)),('middle',(dist>1800)&(dist<=2200)),('long',dist>2200),('field_small',field<=10),('field_mid',(field>10)&(field<=14)),('field_large',field>14),('graded',classes>=6),('non_graded',classes<6)]:
        out.append((name,m))
    # Race context from all 72 features; thresholds learned on earlier years only.
    return out
def rank_four(scores,mask,horse):
    scores=np.where(mask,scores,-1e20)
    order=np.argsort(-scores,axis=1,kind='stable')[:,:4]
    # Fields of 3 can support all implemented top-three strategies.
    h=np.take_along_axis(horse,order,axis=1)
    v=np.take_along_axis(scores,order,axis=1)
    return h,v
def search(X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds,pays,conflicts):
    codes,vals,complete=cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    X,mu=rank_scores(X,mask)
    n=len(ids);dates=np.array([r[:10] for r in ids])
    # 2016 is included in retrospective scope (initial prior form is incomplete).
    dev=dates<'2024-01-01';hold=~dev
    gates=gate_list(classes,surface,dist,venue,rn,mask.sum(axis=1),mu)
    gm=np.stack([m for _,m in gates],axis=1).astype(np.float32)
    # Continuous contextual thresholds from EVERY one of the 72 race summaries.
    ctx=[]
    for j in range(72):
        t=np.quantile(mu[dev,j],[.25,.5,.75])
        for x in np.unique(t):
            if np.all(mu[:,j]==x):continue
            ctx.append((f'{features[j]}_mean<={float(x):.6g}',mu[:,j]<=x))
            ctx.append((f'{features[j]}_mean>{float(x):.6g}',mu[:,j]>x))
    # Coarse gates are evaluated for all weight sets; the strongest models also get
    # all continuous 72-feature context thresholds and race-specific switching.
    weights_,names=weights()
    full_cnt=gm.sum(axis=0);gmdev=gm[dev].copy();dev_cnt=gmdev.sum(axis=0);hold_cnt=gm[hold].sum(axis=0)
    top={};top_profit={};best_models=[];search_count=0;score_cache={}
    def keep(key,rec,objective,storage,limit=20):
        if key in storage: return
        if len(storage)>=limit:
            worst=min(storage,key=lambda z:storage[z][objective])
            if rec[objective]<=storage[worst][objective]:return
            storage.pop(worst)
        storage[key]=rec
    def evaluate(wi,tn,tickets,ret,known,gname,gmask,objective_source):
        d=stats(gmask&dev,ret,known,len(tickets));v=stats(gmask&hold,ret,known,len(tickets));a=stats(gmask,ret,known,len(tickets))
        if not d['races']:return
        key=(wi,tn,gname)
        rec={'weight_index':int(wi),'weight_name':names[wi],'ticket_rule':tn,'gate':gname,'full':a,'development':d,'holdout_2024_2026':v,'roi':d['roi_floor_pct'],'profit':d['profit_floor_yen'],'all_roi':a['roi_floor_pct'],'source':objective_source}
        keep(key,rec,'roi',top,30);keep(key,rec,'profit',top_profit,30)
    # Batch matrix multiply all horses against free 72-feature subsets.
    flat=X.reshape(-1,72)
    for start in range(0,len(weights_),24):
        scores=(flat@weights_[start:start+24].T).reshape(n,W,-1)
        for q in range(scores.shape[-1]):
            wi=start+q;h,v=rank_four(scores[:,:,q],mask,horse)
            best_dev=-1e30
            for tn,tickets in ticket_variants(h):
                ret,known=payout(tickets,codes,vals,complete)
                devret=ret[dev].astype(np.float32)@gmdev
                dprofit=devret-dev_cnt*(100*len(tickets))
                droi=np.divide(devret,dev_cnt*len(tickets),out=np.full(len(gates),-1.,np.float32),where=dev_cnt>0)
                search_count+=len(gates)
                # Retain exact candidate statistics for the best ROI and cash-profit gates.
                for gi in set([int(droi.argmax()),int(dprofit.argmax()),0]):
                    evaluate(wi,tn,tickets,ret,known,gates[gi][0],gates[gi][1],'development_gate_search')
                best_dev=max(best_dev,float(dprofit.max()))
            best_models.append((best_dev,wi))
        if (start//24)%8==0:print('ALL_RACE_SEARCH_PROGRESS',min(start+24,len(weights_)),len(weights_),search_count,flush=True)
    best_w=sorted(best_models,reverse=True)[:16]
    all_gates=gates+ctx
    # Evaluate confidence gates and 72 context thresholds for diverse leading models.
    for _,wi in best_w:
        h,v=rank_four((flat@weights_[wi]).reshape(n,W),mask,horse)
        mlist=all_gates.copy()
        for name,f in [('top_score',v[:,0]),('gap12',v[:,0]-v[:,1]),('gap13',v[:,0]-v[:,2])]:
            for x in np.unique(np.quantile(f[dev],[.1,.25,.5,.75,.9,.95,.99])):
                mlist.append((f'{name}>={float(x):.8g}',f>=x))
        gm2=np.stack([m for _,m in mlist],axis=1).astype(np.float32);dc=gm2[dev].sum(axis=0)
        for tn,tickets in ticket_variants(h):
            ret,known=payout(tickets,codes,vals,complete)
            dr=ret[dev].astype(np.float32)@gm2[dev];dp=dr-dc*100*len(tickets)
            droi=np.divide(dr,dc*len(tickets),out=np.full(len(dc),-1.,np.float32),where=dc>0)
            search_count+=len(mlist)
            for gi in {int(droi.argmax()),int(dp.argmax())}:evaluate(wi,tn,tickets,ret,known,mlist[gi][0],mlist[gi][1],'context_72_search')
    # Independently learned switching: for each pre-race class/surface context,
    # choose the best DEV cash-profit rule; never choose using holdout results.
    # Candidate weights, rules and gate membership are saved, not merely aggregate scores.
    candidates=list(top_profit.values())+list(top.values())
    def find_gate(name,v):
        for gn,g in all_gates:
            if gn==name:return g
        if name.startswith(('top_score>=','gap12>=','gap13>=')):
            typ,th=name.split('>=');f={'top_score':v[:,0],'gap12':v[:,0]-v[:,1],'gap13':v[:,0]-v[:,2]}[typ]
            return f>=float(th)-1e-7
        raise RuntimeError('GATE_NOT_FOUND:'+name)
    unique={}
    for rec in candidates:
        key=(rec['weight_index'],rec['ticket_rule'],rec['gate'])
        if key in unique:continue
        wi=rec['weight_index'];h,v=rank_four((flat@weights_[wi]).reshape(n,W),mask,horse)
        tt=dict(ticket_variants(h))[rec['ticket_rule']]
        rr,known=payout(tt,codes,vals,complete)
        g=find_gate(rec['gate'],v)
        rec['weights']={features[i]:float(x) for i,x in enumerate(weights_[wi]) if x!=0}
        rec['full']=stats(g,rr,known,len(tt));rec['development']=stats(g&dev,rr,known,len(tt));rec['holdout_2024_2026']=stats(g&hold,rr,known,len(tt))
        rec['all_roi']=rec['full']['roi_floor_pct']
        unique[key]=(rec,tt,g)
    # Candidate purchase records include ALL selected races, even with no payout data.
    shortlist=[]
    # Distinguish high ROI candidates from high cash-profit candidates; no minimum-count gate.
    ranked=sorted(unique.values(),key=lambda x:x[0]['development']['roi_floor_pct'],reverse=True)
    profit=sorted(unique.values(),key=lambda x:x[0]['development']['profit_floor_yen'],reverse=True)
    chosen={}
    for rec,tt,g in ranked[:5]+profit[:5]:
        key=(rec['weight_index'],rec['ticket_rule'],rec['gate'])
        if key in chosen:continue
        rr,known=payout(tt,codes,vals,complete)
        bets=[]
        for i in np.flatnonzero(g):
            b=[]
            for j,c in tt:
                num=int(c[i]);hs=[]
                while num:hs.append(num%19);num//=19
                b.append([BET_ORDER[j],'-'.join(map(str,hs[::-1]))])
            bets.append([str(ids[i]),b,int(rr[i]),bool(known[i])])
        cid='candidate-'+str(len(shortlist));rec['id']=cid;rec['purchase_records']=len(bets)
        shortlist.append(rec);chosen[key]=cid
        with gzip.open(OUT/(cid+'-purchases.json.gz'),'wt',encoding='utf8') as f:json.dump(bets,f,ensure_ascii=False,separators=(',',':'))
    report={'feature_races':n,'eligible_race_dates':[str(min(dates)),str(max(dates))],
            'development_races':int(dev.sum()),'holdout_races':int(hold.sum()),
            'feature_weight_vectors':len(weights_),'candidate_rules_evaluated':search_count,'features':features,
            'selected_by_existing_model':False,'retrospective_only':False,
            'cash_is_lower_bound_not_exact_if_market_unknown':True,
            'complete_market_races':{bt:int(complete[j].sum()) for j,bt in enumerate(BET_ORDER)},
            'shortlist':shortlist,'top_development_roi': [r[0] for r in ranked[:20]],'top_development_profit':[r[0] for r in profit[:20]],
            'production_modified':False,'actual_bets_placed':False}
    (OUT/'all-race-search.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print('ALL_RACE_SEARCH_DONE',json.dumps({k:v for k,v in report.items() if k not in ('features','top_development_roi','top_development_profit','shortlist')},ensure_ascii=False),flush=True)
    for rec in shortlist:print('ALL_RACE_CANDIDATE',json.dumps({k:v for k,v in rec.items() if k!='weights'},ensure_ascii=False),flush=True)
    return report
def main():
    universe,days,races,pays,conflicts,meta,urls,inventory=make_universe()
    built=build(universe,days,meta)
    del days
    # Save genuine source settlement and race URLs for a separate, resumable verification step.
    with gzip.open(OUT/'cash-sources.json.gz','wt',encoding='utf8') as f:json.dump([[r,b,c,v] for (r,b,c),v in pays.items()],f,ensure_ascii=False,separators=(',',':'))
    (OUT/'official-urls.json').write_text(json.dumps(urls,ensure_ascii=False))
    (OUT/'cash-conflicts.json').write_text(json.dumps(sorted(conflicts),ensure_ascii=False))
    # Explicit user-approved exception: the exact 79 unsettled races in the
    # last verified official report, and no other races. Build history on the
    # full chronology first; exclude these races from betting/ROI only.
    X,mask,horse,finish,ids,classes,surface,dist,venue,rn,refunds=built
    _,_,complete=cash_arrays(ids,horse,finish,pays,conflicts,refunds)
    missing_races=sorted(universe-set(ids))
    missing_markets={bt:[str(ids[i]) for i in np.flatnonzero(~complete[j])] for j,bt in enumerate(BET_ORDER)}
    missing_cash=set().union(*(set(v) for v in missing_markets.values()))
    approved=set()
    if os.getenv('APPROVED_EXCLUSION_79')=='1':
        manifest=json.loads((ROOT/'recovery-base/recovery-manifest.json').read_text())
        assert manifest['universe']==35682 and manifest['targets']==79 and manifest['complete_cash_before']==35603
        for year in range(2016,2027):
            approved.update(t['raceId'] for t in json.loads((ROOT/f'recovery-base/targets-{year}.json').read_text()))
        assert len(approved)==79 and approved<=universe
        ready=(len(universe)==35682 and len(ids)==35682 and not missing_races and not conflicts and missing_cash==approved)
    else:
        ready=not missing_races and not conflicts and not missing_cash
    audit={'all_race_inventory':len(universe),'feature_races':len(ids),'missing_races':missing_races,
           'missing_or_unverified_market_races':missing_markets,'conflicts':[list(k) for k in sorted(conflicts)],
           'full_official_data_complete':not missing_races and not conflicts and not missing_cash,
           'user_approved_exclusions':sorted(approved),'eligible_search_races':len(ids)-len(approved) if ready else 0,
           'model_search_authorized':ready}
    (OUT/'data-completeness-gate.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2))
    print('DATA_COMPLETENESS_GATE',json.dumps({'ready':ready,'universe':len(universe),'feature_races':len(ids),
          'missing_races':len(missing_races),'market_gaps':{k:len(v) for k,v in missing_markets.items()},
          'approved_exclusions':len(approved),'eligible_search_races':audit['eligible_search_races'],
          'conflicts':len(conflicts)},ensure_ascii=False),flush=True)
    if not ready:
        print('MODEL_SEARCH_BLOCKED_UNAPPROVED_GAPS',flush=True)
        return
    if approved:
        keep=np.array([r not in approved for r in ids],dtype=bool)
        assert int(keep.sum())==35603 and bool(complete[:,keep].all())
        built=tuple(x[keep] for x in built[:-1])+([r for r,k in zip(refunds,keep) if k],)
        print('SEARCH_ELIGIBLE_RACES',int(keep.sum()),'EXCLUDED_APPROVED_ONLY',int((~keep).sum()),flush=True)
    report=search(*built,pays,conflicts)
    report['inventory']=inventory
    report['data_completeness_audit']=audit
    report['cash_is_lower_bound_not_exact_if_market_unknown']=False
    report['excluded_race_count']=len(approved)
    # Report only observed, exact cash ROI >100% as qualifying candidates.
    # Holdout is reported separately; retrospective selection is not a guarantee.
    report['qualifying_candidates']=[r for r in report['shortlist'] if r['full']['roi_exact_pct'] is not None and r['full']['roi_exact_pct']>100]
    report['qualifying_count']=len(report['qualifying_candidates'])
    report['model_search_completed']=True
    (OUT/'all-race-search.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
