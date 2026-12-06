#!/usr/bin/env python3
"""Read-only chronological ablation. Final win-odds settlement proxy, not six-market/T15 ROI."""
import base64,gzip,json,collections,re,math
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier

ROOT=Path(__file__).resolve().parents[1]
def num(v,default=0.):
    try:
        x=float(v)
        return x if math.isfinite(x) else default
    except (ValueError,TypeError): return default
def sec(v):
    try:
        s=str(v)
        if ':' in s:
            a,b=s.split(':',1);return float(a)*60+float(b)
        return float(s)
    except: return 0.
def klass(n):
    n=str(n or '').upper().translate(str.maketrans('Ｇ１２３ⅠⅡⅢ','G123123'))
    for pat,k in [(r'G\s*1(?!\d)|JPN\s*1(?!\d)',8),(r'G\s*2(?!\d)|JPN\s*2(?!\d)',7),(r'G\s*3(?!\d)|JPN\s*3(?!\d)',6),(r'3勝|1600万',4),(r'2勝|1000万',3),(r'1勝|500万',2),(r'未勝利',1),(r'新馬',0),(r'オープン|OPEN|リステッド',5)]:
        if re.search(pat,n): return k
    return -1
def mean(v):return sum(v)/len(v) if v else 0.
def arr(h,k,n):return [r[k] for r in h[-n:]]
def rate(s,k):return (s[k]+(0.08 if k==1 else 0.24)*12)/(s[0]+12)
def stats(s):return [s[0],rate(s,1),rate(s,2)]
def upd(s,pos):s[0]+=1;s[1]+=pos==1;s[2]+=pos<=3
def dbin(d):return int(np.searchsorted([1200,1600,2000,2400,3000],d,side='right'))

import datetime as dt, os, urllib.request
def fetch_period():
    # Date/id range bounded reads; no writes, no migration, no unbounded scans.
    account=os.environ['CLOUDFLARE_ACCOUNT_ID'];db=os.environ['CLOUDFLARE_D1_DATABASE_ID'];token=os.environ['CLOUDFLARE_API_TOKEN']
    url=f'https://api.cloudflare.com/client/v4/accounts/{account}/d1/database/{db}/query'
    scanned=0
    def read(sql,args,cap):
        nonlocal scanned
        assert sql.strip().upper().startswith('SELECT ')
        req=urllib.request.Request(url,data=json.dumps({'sql':sql,'params':args}).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
        with urllib.request.urlopen(req,timeout=45) as res: response=json.load(res)
        assert response.get('success'),str(response.get('errors'))
        result=response['result'][0];rows=result.get('results',[])
        scanned+=result.get('meta',{}).get('rows_read',0)
        if scanned>250000 or len(rows)>=cap:raise RuntimeError('BOUNDED_READ_LIMIT')
        return rows
    states=read("SELECT state_key AS key,state_value AS value FROM rt_system_state WHERE state_key>=? AND state_key<? ORDER BY state_key LIMIT 150",['final_daily_selection:2026-08-01','final_daily_selection:2026-12-07'],150)
    selected=set()
    for st in states:
        p=json.loads(st['value'])
        for r in p.get('selected',[]):selected.add(str(r['raceId']))
    assert selected,'NO_ACTUAL_SELECTIONS'
    pays={}; actual=collections.defaultdict(list);new_meta={};entries=collections.defaultdict(list)
    lo=dt.date(2026,8,1);end=dt.date(2026,12,7)
    while lo<end:
        hi=min(end,lo+dt.timedelta(days=7));a,b=str(lo),str(hi)
        # Range on the indexed race ID, with actual recorded settlement.
        pay=read("SELECT race_id AS rid,combination,payout_yen AS yen FROM rt_payouts WHERE race_id>=? AND race_id<? AND bet_type='単勝' ORDER BY race_id LIMIT 500",[a+'-',b+'-'],500)
        for p in pay:pays[(str(p['rid']),str(p['combination']))]=int(p['yen'])
        bet=read("SELECT race_id AS rid,stake_yen AS stake,return_yen AS ret,settlement_status AS settlement,locked_at AS locked FROM rt_public_bets WHERE race_id>=? AND race_id<? AND source_prediction_id=-2 AND course='ライト' ORDER BY race_id LIMIT 500",[a+'-',b+'-'],500)
        for r in bet:actual[str(r['rid'])].append(r)
        if hi>dt.date(2026,8,10):
            a=max(a,'2026-08-10')
            rrs=read("""SELECT r.race_id AS rid,r.race_date AS day,r.venue,r.race_no AS no,r.race_name AS name,r.start_time_jst AS tm,r.surface,r.distance_m AS dist,
             u.horse_no AS hn,u.frame_no AS fn,u.horse_name AS horse,u.sex_age AS sex,u.assigned_weight AS aw,u.jockey,u.trainer,u.horse_weight AS hw,u.weight_change AS wc,u.popularity,u.win_odds AS odds,z.finish_position AS pos,z.time_text AS time,z.final3f AS f3,u.runner_status AS status
             FROM rt_races r JOIN rt_runners u ON u.race_id=r.race_id LEFT JOIN rt_results z ON z.race_id=r.race_id AND z.horse_no=u.horse_no
             WHERE r.race_id>=? AND r.race_id<? AND r.status='finished' ORDER BY r.race_id,u.horse_no LIMIT 3000""",[a+'-',b+'-'],3000)
            for r in rrs:
                rid=r['rid'];new_meta[rid]=[rid,r['day'],r['venue'],r['no'],r['name'],r['tm'],r['surface'],r['dist'],[] if rid in selected else None]
                entries[rid].append([r[k] for k in ['hn','fn','horse','sex','aw','jockey','trainer','hw','wc','popularity','odds','pos','time','f3','status']])
        print('PERIOD_READ',str(lo),str(hi),'rows_read',scanned,'selected',len(selected),'race_data',len(entries),flush=True)
        lo=hi
    return selected,pays,actual,new_meta,list(entries.items())
def archive_entries(meta,new_entries):
    for path in sorted((ROOT/'data/ten-year-runners').glob('*.json.gz')):
        with gzip.open(path,'rt') as f: yield json.load(f)
    yield new_entries

def main():
    chunks=sorted((ROOT/'src/v1/ten-year-history-data').glob('bin-*.ts'))
    encoded=''.join(json.loads(re.search(r'export default (".*");',p.read_text()).group(1)) for p in chunks)
    races=json.loads(gzip.decompress(base64.b64decode(encoded)))['races']
    assert len(races)==34566
    meta={r[0]:r for r in races}
    selected,pays,actual,new_meta,new_entries=fetch_period()
    meta.update(new_meta)
    for r in races:
        if r[1]>='2026-08-01':r[8]=[] if r[0] in selected else None
    print('SELECTED_COVERAGE',len(selected),sum(r in meta for r in selected),flush=True)
    names=collections.Counter((klass(r[4]),str(r[4])) for r in races)
    print('CLASS_COVERAGE',dict(collections.Counter(klass(r[4]) for r in races)),flush=True)
    print('UNKNOWN_EXAMPLES',[(n,c) for (k,n),c in names.most_common(25) if k<0],flush=True)
    history=collections.defaultdict(list); totals=collections.defaultdict(lambda:[0,0,0]); surfaces=collections.defaultdict(lambda:[0,0,0]); distances=collections.defaultdict(lambda:[0,0,0]); venues=collections.defaultdict(lambda:[0,0,0]); jockey=collections.defaultdict(lambda:[0,0,0]); trainer=collections.defaultdict(lambda:[0,0,0]); pair=collections.defaultdict(lambda:[0,0,0])
    elo=collections.defaultdict(lambda:1500.); dates=[]; X=[]; C=[]; E=[]; CE=[]; Y=[]; O=[]; G=[]; groups=[]; lastday=None; pending=[]
    def apply():
        for key,j,t,s,d,v,pos,row,delta in pending:
            history[key].append(row);history[key]=history[key][-5:]
            for st in [totals[key],surfaces[key,s],distances[key,d],venues[key,v],jockey[j],trainer[t],pair[key,j]]:upd(st,pos)
            elo[key]+=delta
        pending.clear()
    venues_code={v:i for i,v in enumerate(sorted(set(r[2] for r in meta.values())))}
    for entries in archive_entries(meta,new_entries):
        for rid,rr in sorted(entries,key=lambda x:(meta[x[0]][1],x[0])):
            _,day,v,rno,rname,tm,s,d,tickets=meta[rid];d=num(d);k=klass(rname)
            if day!=lastday:apply();lastday=day
            active=[r for r in rr if r[14] in (None,'','active') and num(r[11])>0]
            if len(active)<3:continue
            n=len(active); keys=[str(r[2] or rid+':'+str(r[0])) for r in active]; ratings=[elo[h] for h in keys]
            f3sorted=sorted([(num(r[13]),i) for i,r in enumerate(active) if num(r[13])>0])
            f3rank={i:1-j/max(1,len(f3sorted)-1) for j,(_,i) in enumerate(f3sorted)}
            # Drop no-odds/ambiguous dead-heat races from evaluation, not from histories.
            odds=[num(r[10]) for r in active];pos=[int(num(r[11])) for r in active]
            eligible=day>='2026-08-01' and rid in selected and min(odds)>0 and pos.count(1)==1 and len(active)==len([r for r in rr if r[14] in (None,'','active')]) and (rid,str(active[pos.index(1)][0])) in pays
            start=len(Y)
            for i,r in enumerate(active):
                h=keys[i];j=str(r[5] or '');t=str(r[6] or '');hist=history[h];last=hist[-1] if hist else [0]*8
                age=re.search(r'\d+',str(r[3] or ''));age=int(age.group()) if age else 0
                days=(__import__('datetime').date.fromisoformat(day)-__import__('datetime').date.fromisoformat(last[0])).days if hist else 999
                m=int(day[5:7]);db=dbin(d)
                # Reconstructed common baseline; no current weather/track condition/direction in archive.
                x=[num(r[0]),venues_code[v],rno,{'芝':0,'ダート':1}.get(s,2),d,n,math.sin(2*math.pi*m/12),math.cos(2*math.pi*m/12),k,num(r[1]),num(r[0])/n,{'牡':0,'牝':1,'セ':2,'騸':2}.get(str(r[3] or '')[:1],3),age,num(r[7]),num(r[8]),num(r[4]),*stats(totals[h]),min(days,999),not hist,last[1],mean(arr(hist,1,3)),mean(arr(hist,1,5)),last[2],sum(arr(hist,2,3)),last[3],mean(arr(hist,3,3)),mean(arr(hist,3,5)),last[4],mean(arr(hist,4,3)),mean(arr(hist,4,5)),*stats(surfaces[h,s]),*stats(distances[h,db]),*stats(venues[h,v]),abs(d-last[5]) if hist else 0,*stats(jockey[j]),*stats(trainer[t]),*stats(pair[h,j])]
                # history row: date, relative finish, top3, relative closing speed, m/s, distance, class, mean opponent rating.
                known=[a for a in hist if a[6]>=0];top=[a for a in known if a[2]];wins=[a for a in known if a[1]==1]
                c=[len(known),last[6] if hist else -1,mean([a[6] for a in known]),max([a[6] for a in top],default=-1),max([a[6] for a in wins],default=-1),sum(a[6]>=6 and a[2] for a in known),sum(a[6]==8 and a[2] for a in known)]
                opponent=mean([e for q,e in enumerate(ratings) if q!=i]);e=[ratings[i],opponent,ratings[i]-opponent,last[7] if hist else 1500,mean(arr(hist,7,5)) if hist else 1500,mean([a[7] for a in hist if a[2]]) if any(a[2] for a in hist) else 1500]
                ce=[mean([a[1]*(1+a[6]/8) for a in known]),mean([a[1]*(1+(a[7]-1500)/800) for a in hist]),mean([a[1]*(1+a[6]/8)*(1+(a[7]-1500)/800) for a in known])]
                X.append(x);C.append(c);E.append(e);CE.append(ce);Y.append(pos[i]==1);O.append(odds[i]);G.append(int(day[:4]));dates.append(day)
                delta=24*mean([(1. if pos[i]<pos[q] else .5 if pos[i]==pos[q] else 0.)-1/(1+10**((ratings[q]-ratings[i])/400)) for q in range(n) if q!=i])
                time=sec(r[12]);row=[day,1-(pos[i]-1)/(n-1),int(pos[i]<=3),f3rank.get(i,.5),d/time if time>0 else 0.,d,k,opponent]
                pending.append((h,j,t,s,db,v,pos[i],row,delta))
            if eligible:groups.append((start,len(Y),day,k,rid,[str(r[0]) for r in active]))
    X=np.asarray(X,dtype=np.float32);C=np.asarray(C,dtype=np.float32);E=np.asarray(E,dtype=np.float32);CE=np.asarray(CE,dtype=np.float32);Y=np.asarray(Y);O=np.asarray(O);G=np.asarray(G)
    print('DATA',len(Y),len(groups),X.shape,flush=True)
    variants={'baseline_reconstructed':X,'past_class':np.column_stack([X,C]),'opponents_elo':np.column_stack([X,E]),'class_adjusted_finish':np.column_stack([X,CE]),'all':np.column_stack([X,C,E,CE])}
    result={}
    dates=np.asarray(dates)
    # Same training cutoff as 2026 in the previous test. Histories update only after each day.
    train=(G>=2017)&(G<2026);test=dates>='2026-08-01'
    if not groups:raise RuntimeError('NO_MATCHED_RACES')
    months=sorted({g[2][:7] for g in groups})
    ids={g[4] for g in groups}
    print('MATCHED_COVERAGE',json.dumps({'selected':len(selected),'matched':len(ids),'missing':len(selected-ids),'months':{m:sum(g[2].startswith(m) for g in groups) for m in months}}),flush=True)
    for name,F in variants.items():
        model=HistGradientBoostingClassifier(max_iter=100,max_leaf_nodes=31,learning_rate=.07,l2_regularization=4,random_state=20261206,early_stopping=False)
        model.fit(F[train],Y[train]);p=np.zeros(len(Y));p[test]=model.predict_proba(F[test])[:,1]
        rows=[]
        for a,b,day,k,rid,horses in groups:
            q=p[a:b];od=O[a:b];q=q/max(q.sum(),1e-12)
            top=sorted(range(b-a),key=lambda i:(-q[i]*od[i],od[i],i))[:5]
            i=max(top,key=lambda i:(math.log(max(q[i],1e-12))+.4*math.log(od[i]),q[i],-i))
            ret=pays.get((rid,horses[i]),0)
            rows.append({'raceId':rid,'date':day,'class':k,'horse':horses[i],'odds':float(od[i]),'returnYen':ret})
        def summarize(rr):
            a=np.array([r['returnYen'] for r in rr])
            if not len(a):return {'races':0,'roi_pct':None}
            return {'races':len(a),'stake_yen':len(a)*100,'return_yen':int(a.sum()),'roi_pct':round(float(a.mean()),3),'ex_max_pct':round(float((a.sum()-a.max())/len(a)),3),'hit_pct':round(float((a>0).mean()*100),3)}
        result[name]={**summarize(rows),'monthly':{m:summarize([r for r in rows if r['date'].startswith(m)]) for m in months},'graded':summarize([r for r in rows if r['class']>=6])}
        Path('replay-'+name+'.json').write_text(json.dumps(rows,ensure_ascii=False))
        print('PERIOD_RESULT',name,json.dumps(result[name]),flush=True)
    # Separate actual two-market production record, not a direct equal-policy comparison.
    match_actual=[r for rid in ids for r in actual.get(rid,[]) if len(actual[rid])==2 and all(t['settlement']=='settled' and t['ret'] is not None for t in actual[rid])]
    actual_summary={'races':len(match_actual)//2,'stake_yen':sum(r['stake'] for r in match_actual),'return_yen':sum(r['ret'] for r in match_actual)}
    actual_summary['roi_pct']=round(actual_summary['return_yen']/actual_summary['stake_yen']*100,3) if actual_summary['stake_yen'] else None
    print('ACTUAL_TWO_TICKET_SEPARATE',json.dumps(actual_summary),flush=True)
    print('PERIOD_FINAL',json.dumps(result),flush=True)
    Path('class-strength-period-results.json').write_text(json.dumps({'models':result,'actual_separate':actual_summary,'selected_count':len(selected),'matched_count':len(ids),'missing_ids':sorted(selected-ids)},indent=2))
if __name__=='__main__':main()
