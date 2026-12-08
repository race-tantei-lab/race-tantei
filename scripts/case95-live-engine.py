#!/usr/bin/env python3
"""Frozen Case95 runtime preparation and pre-race inference.
Original feature calculations and ticket generation are imported from pinned
source; no historical weights or 1,071 fixed rules are retrained/refitted.
No production writes in this preparation/parity tool.
"""
import argparse,collections,copy,datetime as dt,gzip,hashlib,importlib.util,inspect,io,json,os,pickle,sys
from pathlib import Path
import numpy as np
import lightgbm as lgb

ID='RT-20261208-CASE95-W12'
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
def require_replace(s,a,b):
    if s.count(a)!=1:raise RuntimeError('ORIGINAL_CODE_MISMATCH '+a)
    return s.replace(a,b)
def archive_file(archive,record,path):
    matches=[f for m in record['preservation']['source_manifest_entries'] for f in m['files'] if f['path']==path]
    assert len(matches)==1,path
    f=matches[0];b=b''.join(gzip.decompress((archive/p).read_bytes()) for p in f['objects'])
    assert len(b)==f['bytes'] and hashlib.sha256(b).hexdigest()==f['sha256']
    return b
class Runtime:
    def __init__(self,source,archive):
        os.environ['FULL_WINDOW']='12'
        self.source=source;self.archive=archive
        self.record=json.loads((archive/'frozen-models'/f'{ID}.json').read_text())
        assert self.record['model_id']==ID and self.record['case']==95
        self.full=load('case95_original_full',source/'scripts/research-full-history-context-cash.py')
        self.d=self.full.d;self.mech=self.full.mech
        b=lambda path:archive_file(archive,self.record,path)
        self.rules=next(x for x in json.loads(b('fitted-context-rules.json')) if x['case']==95)
        self.mapping={tuple(k):int(v) for k,v in self.rules['mapping']};assert len(self.mapping)==1071
        self.index=json.loads(b('base-policy-index.json'));assert len(self.index)==624
        self.weights={k:lgb.Booster(model_str=b('full-history-cash/weights/2026-11/'+k+'.txt').decode()) for k in ('ability','cash20','cash100')}
        self.snapshot={}
    def state_build(self,kind,universe,days,meta,initial=None,target=None):
        fn=self.full.ORIGINAL_FEATURE_BUILD if kind=='baseline' else self.mech.build
        s=inspect.getsource(fn)
        env=dict(fn.__globals__)
        env['CASE95_TARGET']=target
        def snapshot(*states):
            if kind=='baseline':
                state,hist,rating=states
                self.snapshot[kind]=({k:dict(v) if isinstance(v,collections.defaultdict) else v for k,v in state.items()},dict(hist),dict(rating))
            else:self.snapshot[kind]=tuple(dict(x) for x in states)
        def baseline_init():
            state=self.d.prior.blank_state();hist=collections.defaultdict(lambda:collections.deque(maxlen=5));rating=collections.defaultdict(lambda:1500.)
            if initial is not None:
                saved,hh,rr=initial
                for k,v in saved.items():
                    if isinstance(state[k],collections.defaultdict):state[k].update(v)
                    else:state[k]=v
                hist.update(hh);rating.update(rr)
            return state,hist,rating
        def mech_init():
            H=collections.defaultdict(lambda:collections.deque(maxlen=32));ref=collections.defaultdict(lambda:collections.deque(maxlen=256));strength=collections.defaultdict(lambda:1500.)
            if initial is not None:
                for cur,old in zip((H,ref,strength),initial):cur.update(old)
            return H,ref,strength
        env.update(case95_baseline_init=baseline_init,case95_mech_init=mech_init,case95_snapshot=snapshot)
        if kind=='baseline':
            s=require_replace(s,'state=prior.blank_state();hist=collections.defaultdict(lambda:collections.deque(maxlen=5));rating=collections.defaultdict(lambda:1500.)','state,hist,rating=case95_baseline_init()')
            s=require_replace(s,'    return X,mask,horse,finish,np.array(ids)','    case95_snapshot(state,hist,rating)\n    return X,mask,horse,finish,np.array(ids)')
        else:
            s=require_replace(s,'H=collections.defaultdict(lambda:collections.deque(maxlen=32))\n    ref=collections.defaultdict(lambda:collections.deque(maxlen=256))\n    strength=collections.defaultdict(lambda:1500.)','H,ref,strength=case95_mech_init()')
            s=require_replace(s,'assert len(ids)==len(universe)==35682','assert len(ids)==len(universe)')
            s=require_replace(s,'    return X,mask,horse,finish,np.array(ids)','    case95_snapshot(H,ref,strength)\n    return X,mask,horse,finish,np.array(ids)')
        # Only the specified future target day may have no finish records.
        s=require_replace(s,"or not any(prior.num(x.get('finishPosition'))==1 for x in results.values())","or (date!=CASE95_TARGET and not any(prior.num(x.get('finishPosition'))==1 for x in results.values()))")
        exec(compile(s,inspect.getsourcefile(fn),'exec'),env)
        return env['build'](universe,days,meta)
    def features(self,universe,days,meta,initial=None,target=None):
        m=self.state_build('mechanism',universe,days,meta,None if initial is None else initial['mechanism'],target)
        b=self.state_build('baseline',universe,days,meta,None if initial is None else initial['baseline'],target)
        for k in (1,2,3,4):assert np.array_equal(m[k],b[k]),('FEATURE_ALIGNMENT',k)
        return (np.concatenate([m[0],b[0]],axis=2),)+m[1:]
    def score(self,X,mask):
        # Reuse the exact scoring formulas of train_predict. Replace only
        # its training loop with loading the immutable November weights.
        fn=self.full.train_predict;s=inspect.getsource(fn)
        start=s.index('    # Direct expected return for a unit win ticket')
        end=s.index('    rank=zscale(rank,mask);c20=zscale(c20,mask);c100=zscale(c100,mask)')
        code='    G=frows(X,Z,mask,np.arange(len(mask)))\n    for key,dest in zip(("ability","cash20","cash100"),(rank,c20,c100)):\n        out=np.zeros(mask.shape,np.float32);out[mask]=CASE95_WEIGHTS[key].predict(G,num_threads=4);dest[:]=out\n'
        s=s[:start]+code+s[end:]
        s=require_replace(s,'    (OUT/\'training-chronology.json\').write_text(json.dumps(rows,ensure_ascii=False,indent=2))\n    return scores,rows','    return np.stack(scores)')
        env=dict(fn.__globals__,CASE95_WEIGHTS=self.weights);exec(compile(s,inspect.getsourcefile(fn),'exec'),env)
        Z,_=self.mech.normalize(X,mask)
        return env['train_predict'](X,Z,mask,None,None,np.zeros(len(mask)),None,None,None)
    def tickets(self,scores,mask,horse,pol):
        # Capture exact archived make_base ticket lists, without modifying
        # selection order or needing current race outcomes / final odds.
        out=[None]*len(pol);calls=0
        def capture(tickets,*_):
            nonlocal calls
            p=calls;calls+=1
            for i in np.flatnonzero(pol==p):
                rows=[]
                for (j,c),amt in zip(tickets,self.full.m.allocations(len(tickets))):
                    v=int(c[i]);h=[]
                    while v:h.append(v%19);v//=19
                    h=h[::-1];assert h and len(set(h))==len(h) and all(1<=n<=18 and n in horse[i,mask[i]] for n in h)
                    rows.append({'betType':self.d.BET_ORDER[j],'combination':'-'.join(map(str,h)),'stakeYen':amt})
                assert sum(r['stakeYen'] for r in rows)==2000
                out[i]=rows
            return np.zeros(len(pol),np.int64)
        fn=self.full.make_base;g=dict(fn.__globals__,settlement=capture)
        exec(compile(inspect.getsource(fn),inspect.getsourcefile(fn),'exec'),g)
        _,_,index=g['make_base'](scores,mask,horse,None,None,[[] for _ in pol])
        assert calls==624 and index==self.index and all(r is not None for r in out)
        return out
    def policy(self,race,field):
        D=int(self.d.prior.num(race.get('distanceM')))
        d=0 if D<=1400 else 1 if D<=1800 else 2 if D<=2400 else 3
        k=(str(race.get('venue') or ''),str(race.get('surface') or '?'),d,self.d.prior.new_race_class(race),0 if field<=8 else 1 if field<=12 else 2)
        return self.mapping.get(k,int(self.rules['default']))
    def prepare(self,out):
        # Restore source files once, never ask JRA or D1 for old data.
        assert (self.source/'recovery-base/late.json.gz').is_file()
        assert (self.source/'previous-discovery/cash-sources.json.gz').is_file()
        assert (self.source/'recovered-cash').is_dir()
        universe,days,races,pays,conflicts,meta,urls,inventory=self.d.make_universe()
        assert len(universe)==35682 and not conflicts
        X,mask,horse,finish,ids,*_=self.features(universe,days,meta)
        assert len(ids)==35682
        z=np.load(io.BytesIO(archive_file(self.archive,self.record,'full-history-cash/base-cash-and-confidence.npz')),allow_pickle=False)
        oldids=z['race_ids'].astype(str);oldpos={r:i for i,r in enumerate(oldids)}
        ix=np.array([i for i,r in enumerate(ids) if r[:7]>='2026-11' and r in oldpos],int)
        oldix=np.array([oldpos[ids[i]] for i in ix],int)
        assert len(ix)>300 and np.array_equal(horse[ix],z['horse'][oldix]) and np.array_equal(mask[ix],z['mask'][oldix])
        scores=self.score(X[ix],mask[ix]);old=z['scores'][:,oldix]
        rank=lambda a:np.argsort(-np.where(mask[ix][None,:,:],a,-1e20),axis=2,kind='stable')
        if not np.array_equal(rank(scores),rank(old)):
            raise RuntimeError('FROZEN_SCORE_RANK_PARITY_FAILED')
        case=np.load(io.BytesIO(archive_file(self.archive,self.record,'fitted-case-95.npz')),allow_pickle=False)
        pol=case['base_policy'][oldix]
        actual=self.tickets(scores,mask[ix],horse[ix],pol)
        expected=self.tickets(old,mask[ix],horse[ix],pol)
        assert actual==expected
        # The state is internal, generated from the trusted pinned data, not
        # a downloaded arbitrary pickle. Never accept user-supplied state.
        state={'modelId':ID,'throughDate':max(days),'snapshot':self.snapshot,'quarter':'2026-11','parityRaces':len(ix)}
        assert state['throughDate']=='2026-12-06'
        out.parent.mkdir(parents=True,exist_ok=True)
        out.write_bytes(gzip.compress(pickle.dumps(state,protocol=5),mtime=0))
        report={'modelId':ID,'throughDate':state['throughDate'],'parityRaces':len(ix),'all12RankOrdersExact':True,'ticketParityExact':True,'stateSha256':hashlib.sha256(out.read_bytes()).hexdigest(),'productionWrites':False}
        out.with_suffix('.json').write_text(json.dumps(report,indent=2)+'\n')
        print('CASE95_LIVE_STATE_PARITY_OK',json.dumps(report),flush=True)
    def predict(self,state_file,expected_sha,bundles_file,out):
        data=state_file.read_bytes()
        assert hashlib.sha256(data).hexdigest()==expected_sha
        state=pickle.loads(gzip.decompress(data));assert state['modelId']==ID
        obj=json.loads(bundles_file.read_text());date=obj['date']
        # First implementation is restricted to the archived learned
        # quarter. Never silently extend/replace its weights.
        assert state['throughDate']<date<='2027-01-31' and date>'2026-12-06'
        assert obj['historyCompleteThroughDate']==state['throughDate']
        assert obj['historyCompleteThroughDate']==(dt.date.fromisoformat(date)-dt.timedelta(days=1)).isoformat() or obj.get('noInterveningRaceDaysVerified') is True
        day=obj['bundles'];assert day and all(b['race']['raceDate']==date and not b['results'] and b['race']['status']=='scheduled' for b in day)
        assert all(b['race'].get('entryUrl','').startswith(('https://www.jra.go.jp/','https://jra.jp/')) for b in day)
        ids={b['race']['raceId'] for b in day};assert len(ids)==len(day)
        X,mask,horse,finish,rids,*_=self.features(ids,{date:day},{},state['snapshot'],date)
        assert len(rids)==len(ids) and not finish.any()
        scores=self.score(X,mask);meta={b['race']['raceId']:b['race'] for b in day}
        pol=np.array([self.policy(meta[r],int(mask[i].sum())) for i,r in enumerate(rids)],int)
        tickets=self.tickets(scores,mask,horse,pol)
        now=dt.datetime.now(dt.timezone.utc)
        rows=[]
        for i,r in enumerate(rids):
            start=dt.datetime.fromisoformat(meta[r]['startTimeUtc'].replace('Z','+00:00'))
            if now>=start-dt.timedelta(minutes=15):continue
            rows.append({'modelId':ID,'raceId':str(r),'basis':'prospective_unpublished','generatedAt':now.isoformat(),'startTimeUtc':start.isoformat(),'policy':int(pol[i]),'rankModel':self.index[pol[i]]['rank_model'],'ticketRule':self.index[pol[i]]['ticket_rule'],'tickets':tickets[i],'stakeYen':2000,'inputStateSha256':expected_sha})
        out.write_text(json.dumps({'modelId':ID,'date':date,'predictions':rows,'productionWrites':False},ensure_ascii=False,indent=2))
        print('CASE95_FUTURE_INFERENCE_ONLY',len(rows),flush=True)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--source',required=True,type=Path);p.add_argument('--archive',required=True,type=Path)
    p.add_argument('--state',required=True,type=Path);p.add_argument('--predict',type=Path);p.add_argument('--state-sha');p.add_argument('--output',type=Path)
    args=p.parse_args()
    rt=Runtime(args.source.resolve(),args.archive.resolve()/'data-archive')
    if args.predict:rt.predict(args.state,args.state_sha,args.predict,args.output)
    else:rt.prepare(args.state)
if __name__=='__main__':main()
