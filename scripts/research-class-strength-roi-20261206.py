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
def main():
    chunks=sorted((ROOT/'src/v1/ten-year-history-data').glob('bin-*.ts'))
    encoded=''.join(json.loads(re.search(r'export default (".*");',p.read_text()).group(1)) for p in chunks)
    races=json.loads(gzip.decompress(base64.b64decode(encoded)))['races']
    assert len(races)==34566
    meta={r[0]:r for r in races}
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
    venues_code={v:i for i,v in enumerate(sorted(set(r[2] for r in races)))}
    for path in sorted((ROOT/'data/ten-year-runners').glob('*.json.gz')):
        with gzip.open(path,'rt') as f: entries=json.load(f)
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
            eligible=tickets is not None and min(odds)>0 and pos.count(1)==1 and len(active)==len([r for r in rr if r[14] in (None,'','active')])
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
            if eligible:groups.append((start,len(Y),int(day[:4]),k))
    X=np.asarray(X,dtype=np.float32);C=np.asarray(C,dtype=np.float32);E=np.asarray(E,dtype=np.float32);CE=np.asarray(CE,dtype=np.float32);Y=np.asarray(Y);O=np.asarray(O);G=np.asarray(G)
    print('DATA',len(Y),len(groups),X.shape,flush=True)
    variants={'baseline_reconstructed':X,'past_class':np.column_stack([X,C]),'opponents_elo':np.column_stack([X,E]),'class_adjusted_finish':np.column_stack([X,CE]),'all':np.column_stack([X,C,E,CE])}
    result={}
    for name,F in variants.items():
        all_returns=[];annual={};graded=[]
        for year in range(2022,2027):
            train=(G>=2017)&(G<year);test=G==year
            model=HistGradientBoostingClassifier(max_iter=100,max_leaf_nodes=31,learning_rate=.07,l2_regularization=4,random_state=20261206,early_stopping=False)
            model.fit(F[train],Y[train]);p=np.zeros(len(Y));p[test]=model.predict_proba(F[test])[:,1]
            rr=[]
            for a,b,y,k in groups:
                if y!=year:continue
                q=p[a:b];od=O[a:b];q=q/max(q.sum(),1e-12)
                top=sorted(range(b-a),key=lambda i:(-q[i]*od[i],od[i],i))[:5]
                i=max(top,key=lambda i:(math.log(max(q[i],1e-12))+.4*math.log(od[i]),q[i],-i))
                ret=float(od[i]*100) if Y[a+i] else 0.
                rr.append(ret)
                if k>=6:graded.append(ret)
            all_returns+=rr;annual[str(year)]={'races':len(rr),'roi_pct':round(sum(rr)/max(1,len(rr)),3)}
            print('YEAR',name,year,annual[str(year)],flush=True)
        a=np.array(all_returns);z=np.array(graded)
        result[name]={'races':len(a),'roi_pct':round(float(a.mean()),3),'ex_max_pct':round(float((a.sum()-a.max())/len(a)),3),'hit_pct':round(float((a>0).mean()*100),3),'graded_races':len(z),'graded_roi_pct':round(float(z.mean()),3) if len(z) else None,'annual':annual}
        print('RESULT',name,json.dumps(result[name]),flush=True)
    print('FINAL',json.dumps(result),flush=True)
    Path('class-strength-results.json').write_text(json.dumps(result,indent=2))
if __name__=='__main__':main()
