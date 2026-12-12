#!/usr/bin/env python3
"""Publish archived case 95 history exactly; never train, refit, or query JRA/D1.
Run with immutable archive and original research source checkouts.
Historical rows are NOT predictions that were actually published before racing.
"""
import ast, collections, gzip, hashlib, io, itertools, json, sys, types
from pathlib import Path
import numpy as np
root=Path(__file__).resolve().parents[1]
A=Path(sys.argv[1])/'data-archive'
S=Path(sys.argv[2])/'scripts'
OUT=root/'worker-assets/_internal/case95'
OUT.mkdir(parents=True,exist_ok=True)
ID='RT-20261208-CASE95-W12'
record=json.loads((A/'frozen-models'/f'{ID}.json').read_text())
assert record['case']==95 and record['context_rules']==1071
def get(path):
    fs=[f for m in record['preservation']['source_manifest_entries'] for f in m['files'] if f['path']==path]
    assert len(fs)==1,path
    f=fs[0];b=b''.join(gzip.decompress((A/p).read_bytes()) for p in f['objects'])
    assert len(b)==f['bytes'] and hashlib.sha256(b).hexdigest()==f['sha256']
    return b
def load_npz(path):return np.load(io.BytesIO(get(path)),allow_pickle=False)
z=load_npz('full-history-cash/base-cash-and-confidence.npz')
case=load_npz('fitted-case-95.npz')
rules=next(x for x in json.loads(get('fitted-context-rules.json')) if x['case']==95)
result=next(x for x in json.loads(get('fitted-results.json')) if x['case']==95)
idx=json.loads(get('base-policy-index.json'))
ids=z['race_ids'].astype(str);R=z['returns'];mask=z['mask'];horse=z['horse'];scores=z['scores']
pol=case['base_policy'].astype(int);cash=case['payout'].astype(np.int64);stake=case['stake'].astype(np.int64)
assert len(ids)==len(pol)==35603 and np.array_equal(ids,case['race_ids'].astype(str))
assert len(set(ids))==len(ids) and len(rules['mapping'])==1071 and len(idx)==624
assert np.array_equal(cash,R[pol,np.arange(len(ids))]) and np.all(stake==2000)
assert int(cash.sum())==result['payout_yen']==1032786280
assert int(stake.sum())==result['stake_yen']==71206000
assert (cash.sum()-cash.max())/stake.sum()*100==result['ex_max_roi_pct']
# Execute the actual archived function ASTs, without their import-time data
# acquisition or training paths. Ticket code is not rewritten or reselected.
def definition(file,name,env):
    p=S/file
    a=next(x for x in ast.parse(p.read_text()).body if isinstance(x,ast.FunctionDef) and x.name==name)
    exec(compile(ast.Module(body=[a],type_ignores=[]),str(p),'exec'),env)
    return env[name]
bet_names=['単勝','ワイド','馬連','馬単','3連複','3連単']
env={'np':np,'BIDX':{x:i for i,x in enumerate(bet_names)}}
rank=definition('research-all-races-72-discovery.py','rank_four',env)
ticket=definition('research-all-races-72-discovery.py','ticket_variants',env)
d=types.SimpleNamespace(rank_four=rank,ticket_variants=ticket,BIDX=env['BIDX'])
env['d']=d
expanded=definition('research-monthly-stable-cash.py','expanded_tickets',env)
alloc=definition('research-monthly-stable-cash.py','allocations',{'STAKE':2000})
NAMES=list(dict.fromkeys(x['rank_model'] for x in idx))
assert len(NAMES)==12
rows=[None]*len(ids)
calls=0
def capture(tickets,codes,values,refund_matrix):
    global calls
    policy=calls;calls+=1
    expected=idx[policy]
    assert len(tickets)==expected['ticket_count']
    chosen=np.flatnonzero(pol==policy)
    for i in chosen:
        items=[]
        for (bt,c),amount in zip(tickets,alloc(len(tickets))):
            n=int(c[i]);h=[]
            while n:
                h.append(n%19);n//=19
            h=h[::-1];assert len(h)==(1 if bt==0 else 3 if bt>=4 else 2) and len(set(h))==len(h) and all(1<=x<=18 for x in h)
            assert all(x in horse[i,mask[i]] for x in h)
            items.append({'betType':bet_names[bt],'combination':'-'.join(map(str,h)),'stakeYen':amount})
        assert sum(t['stakeYen'] for t in items)==2000 and rows[i] is None
        rows[i]={'raceId':str(ids[i]),'policy':int(policy),'rankModel':expected['rank_model'],'ticketRule':expected['ticket_rule'],'tickets':items,'stakeYen':int(stake[i]),'returnYen':int(cash[i]),'basis':'retrospective'}
    return np.zeros(len(ids),np.int64)
g={'np':np,'d':d,'m':types.SimpleNamespace(expanded_tickets=expanded),'RANK_NAMES':NAMES,'settlement':capture}
make=definition('research-full-history-context-cash.py','make_base',g)
_,_,reconstructed=make(scores,mask,horse,None,None,[[] for _ in ids])
assert calls==624 and reconstructed==idx and all(x is not None for x in rows)
def dump(path,x):
    path.write_text(json.dumps(x,ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf8')
months=collections.defaultdict(list)
for r in rows:months[r['raceId'][:7]].append(r)
assert len(months)==125
for k,rs in sorted(months.items()):
    x=result['monthly'][k]
    assert sum(r['stakeYen'] for r in rs)==x['stake_yen']
    assert sum(r['returnYen'] for r in rs)==x['payout_yen']
    dump(OUT/(k+'.json'),{'modelId':ID,'month':k,'races':rs})
# Aggregate immutable historical records by venue and month; keep live separate.
venue_months=collections.defaultdict(lambda:[0,0,0])
for r in rows:
    rid=r['raceId']; venue=rid[11:-3]; month=rid[:7]
    v=venue_months[(venue,month)]
    v[0]+=1;v[1]+=r['stakeYen'];v[2]+=r['returnYen']
assert sum(v[0] for v in venue_months.values())==35603
assert sum(v[1] for v in venue_months.values())==71206000
assert sum(v[2] for v in venue_months.values())==1032786280
dump(OUT/'venue-months.json',{'modelId':ID,'basis':'retrospective','months':[[v,m,*totals] for (v,m),totals in sorted(venue_months.items())]})
dump(OUT/'summary.json',{'modelId':ID,'basis':'retrospective','start':min(ids)[:10],'end':max(ids)[:10],
    'raceCount':len(rows),'roiPct':result['roi_pct'],'exMaxRoiPct':result['ex_max_roi_pct'],
    'stakeYen':result['stake_yen'],'returnYen':result['payout_yen'],'annual':result['annual'],'monthly':result['monthly'],
    'rules':1071,'liveStatus':'not_started','payoutAudit':'not_all_independently_verified'})
print('CASE95_PUBLIC_ARCHIVE_VERIFIED',len(rows),len(months),result['roi_pct'],flush=True)
