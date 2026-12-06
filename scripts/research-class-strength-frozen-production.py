#!/usr/bin/env python3
"""Read-only paired 56/72-feature LightGBM, six official final-odds markets, actual cash payouts."""
import base64,gzip,json,collections,re,math
from pathlib import Path
import numpy as np
import lightgbm as lgb
import itertools, hashlib, sys, time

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
def reconstruct_official_pc_result_urls(bundles):
    """Reconstruct same-race JRA URL from verified, finished neighbor CNAMEs.

    CNAME byte relation was independently verified against JRA official
    result pages on Sep19 Nakayama races 1-12 and Sep22 Nakayama 9-12.
    Do not generalize without a same-date / same-venue / same-meeting
    authentic finished-results CNAME anchor.
    """
    from collections import defaultdict, Counter
    def offset(no):
        if no<=9:return ((no-1)*0xB5)&255
        return (8*0xB5-0x0B+(no-10)*0xB5)&255
    regex=re.compile(
      r"pw01sde01([0-9]{2})([0-9]{4})([0-9]{2})([0-9]{2})"
      r"([0-9]{2})([0-9]{8})/([0-9A-Fa-f]{2})",re.I)
    keys={}
    anchors=defaultdict(list)
    for b in bundles:
        race=b["race"]
        day=str(race["raceDate"])
        code=venue_code(race["venue"])
        meet=int(race["meetingNo"]);meet_day=int(race["meetingDay"])
        key=(day,code,meet,meet_day)
        keys[str(race["raceId"])]=(key,int(race["raceNo"]))
        if race.get("status")!="finished":continue
        raw=urllib.parse.unquote(str(race.get("resultUrl") or ""))
        m=regex.search(raw)
        if not m:continue
        v,year,mm,dd,no,ymd,suffix=m.groups()
        if (int(v)!=code or int(year)!=int(day[:4])
           or int(mm)!=meet or int(dd)!=meet_day
           or int(no)!=int(race["raceNo"]) or ymd!=day.replace("-","")):
            continue
        anchors[key].append((int(no),(int(suffix,16)-offset(int(no)))%256))
    bases={}
    rejected=0
    for key,rows in anchors.items():
        votes=Counter(base for _,base in rows)
        best,n=votes.most_common(1)[0]
        if n < max(1,(len(rows)+1)//2):
           rejected+=1
           continue
        bases[key]=best
    recovered={}
    for rid,(key,rno) in keys.items():
        if key not in bases:continue
        day,v,m,d=key
        cs=(bases[key]+offset(rno))&255
        cname=(f"pw01sde01{v:02d}{day[:4]}{m:02d}{d:02d}"
               f"{rno:02d}{day.replace('-','')}/{cs:02X}")
        recovered[rid]="https://www.jra.go.jp/JRADB/accessS.html?CNAME="+cname
    print("JRA_FINAL_OFFICIAL_CNAME_RECOVERY_MAP",json.dumps({
        "allRaceRows":len(bundles),"validSameDateVenueGroups":len(bases),
        "recoveredCandidateUrls":len(recovered),
        "ambiguousGroupsRejected":rejected,
        "usesOnlyFinishedJraSameDateAnchor":True},ensure_ascii=False),flush=True)
    return recovered



import concurrent.futures, importlib.util, http.cookiejar, urllib.parse
from bs4 import BeautifulSoup
VENUES={"札幌":1,"函館":2,"福島":3,"新潟":4,"東京":5,"中山":6,"中京":7,"京都":8,"阪神":9,"小倉":10}
def venue_code(v):
    return int(v) if str(v).isdigit() else VENUES[str(v)]
def norm(s):return str(s).translate(str.maketrans('０１２３４５６７８９','0123456789')).strip()
def horse_number(s):
    v=norm(s)
    return str(int(v)) if re.fullmatch(r'\d{1,2}',v) and 1<=int(v)<=18 else None
RUNNER_COLUMNS=("horseNo","frameNo","horseName","sexAge","assignedWeight",
                "jockey","trainer","horseWeight","weightChange","popularity",
                "winOdds","finishPosition","timeText","final3f","runnerStatus")
CALENDAR_FIELDS=("raceId","raceDate","venue","raceNo","raceName",
                 "startTimeJst","surface","distanceM","originalTickets")


def load_core():
    path=ROOT/"scripts/ten-year-production-core.py"
    spec=importlib.util.spec_from_file_location("causal_research_core",path)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    return m


def calendar():
    folder=ROOT/"src/v1/ten-year-history-data"
    chunks=sorted(folder.glob("bin-*.ts"))
    if len(chunks)!=9:raise RuntimeError(f"PUBLIC_CALENDAR_ARCHIVE_MISSING:{len(chunks)}")
    buf=""
    for path in chunks:
        raw=path.read_text(encoding="utf-8").strip()
        if not(raw.startswith("export default ") and raw.endswith(";")):
            raise ValueError(f"BAD_CALENDAR_CHUNK:{path}")
        buf+=json.loads(raw[len("export default "):-1])
    payload=json.loads(gzip.decompress(base64.b64decode(buf)))
    rows=payload["races"]
    if len(rows)!=34566:raise RuntimeError("PUBLIC_RACE_COUNT_NOT_34566")
    return {str(row[0]):dict(zip(CALENDAR_FIELDS,row)) for row in rows}


def blank_state():
    return {
        "throughDate": "2016-08-09",
        "horse_hist":collections.defaultdict(lambda:collections.deque(maxlen=5)),
        "horse_total":collections.defaultdict(lambda:[0,0,0]),
        "horse_surface":collections.defaultdict(lambda:[0,0,0]),
        "horse_dist":collections.defaultdict(lambda:[0,0,0]),
        "horse_venue":collections.defaultdict(lambda:[0,0,0]),
        "jockey":collections.defaultdict(lambda:[0,0,0]),
        "trainer":collections.defaultdict(lambda:[0,0,0]),
        "pair":collections.defaultdict(lambda:[0,0,0]),
    }


def bundles_for_month(path,months_calendar,seen):
    with gzip.open(path,"rt",encoding="utf-8") as fh:
        month=json.load(fh)
    bundles=[]
    for rid,runner_list in month:
        rid=str(rid)
        if rid in seen:raise RuntimeError(f"DUPLICATE_RACE:{rid}")
        seen.add(rid)
        base=months_calendar.get(rid)
        if not base:raise RuntimeError(f"PUBLIC_CALENDAR_RACE_MISSING:{rid}")
        race={
            "raceId":rid,"raceDate":base["raceDate"],
            "venue":base["venue"],"raceNo":base["raceNo"],
            "raceName":base["raceName"],
            "startTimeJst":base["startTimeJst"],
            "surface":base["surface"],"distanceM":base["distanceM"],
            # Unavailable in retained pre-2024 metadata. We will not
            # present them as observed or use after-race outcomes as proxies.
            "weather":None,"trackCondition":None,"direction":None,
        }
        runners=[dict(zip(RUNNER_COLUMNS,runner)) for runner in runner_list]
        results=[{"horseNo":x["horseNo"],"finishPosition":x["finishPosition"],
                  "timeText":x["timeText"],"final3f":x["final3f"]}
                 for x in runners if x.get("finishPosition") is not None]
        bundles.append({"race":race,"runners":runners,"results":results,
                        "originalTickets":base["originalTickets"]})
    return sorted(bundles,key=lambda b:(b["race"]["raceDate"],b["race"]["venue"],
                                        int(b["race"]["raceNo"] or 0)))



MARKETS={'単勝':'win','ワイド':'wide','馬連':'umaren','馬単':'umatan','3連複':'trio','3連単':'trifecta'}
UNORDERED={'ワイド','馬連','3連複'}
def canonical(bt,s):
    ns=re.findall(r'\d+',norm(s))
    n=1 if bt=='単勝' else 3 if bt in ('3連複','3連単') else 2
    if len(ns)!=n or any(not 1<=int(h)<=18 for h in ns) or len(set(map(int,ns)))!=n:return None
    h=list(map(int,ns))
    if bt in UNORDERED:h.sort()
    return '-'.join(map(str,h))
def import_script(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
def odds_page(race,url,hist,choose):
    # Restrict to verified race identity and official source.
    decoded=urllib.parse.unquote(str(url or ''))
    m=re.search(r'(?:pw|sw)01sde(?:10|01)(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(\d{8})',decoded,re.I)
    if not m:raise RuntimeError('NO_OFFICIAL_RESULT_ID')
    v,y,meet,md,no,day=m.groups()
    if int(v)!=venue_code(race['venue']) or int(no)!=int(race['raceNo']) or day!=race['raceDate'].replace('-',''):raise RuntimeError('WRONG_RACE_ID')
    parts=urllib.parse.urlsplit(url)
    if parts.hostname not in ('www.jra.go.jp','jra.go.jp','sp.jra.jp'):raise RuntimeError('NON_JRA_URL')
    if 'sw01sde' in decoded.lower():url=urllib.parse.urlunsplit(parts._replace(netloc='sp.jra.jp'))
    opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    req=urllib.request.Request(url,headers={'User-Agent':hist.USER_AGENT,'Accept-Language':'ja-JP,ja;q=0.9'})
    buf,_=hist.open_retry(opener,req,attempts=2,timeout=15)
    html=buf.decode('cp932','replace');soup=BeautifulSoup(html,'html.parser')
    core=v+y+meet+md+no+day
    def cnames(page,code):
        return sorted(set(re.findall(r'(?:pw|sw)'+code+r'ou(?:10|S3)'+re.escape(core)+r'Z/[0-9A-Fa-f]{2}',page,re.I)))
    def post(cname):
        host='https://sp.jra.jp' if cname.lower().startswith('sw') else 'https://www.jra.go.jp'
        req=urllib.request.Request(host+'/JRADB/accessO.html',data=urllib.parse.urlencode({'cname':cname}).encode(),headers={'User-Agent':hist.USER_AGENT,'Referer':url,'Content-Type':'application/x-www-form-urlencoded'},method='POST')
        data,_=hist.open_retry(opener,req,attempts=2,timeout=15)
        return data.decode('cp932','replace')
    first=cnames(html,'151')
    if len(first)!=1:raise RuntimeError('OFFICIAL_WIN_LINK_COUNT_'+str(len(first)))
    h151=post(first[0]);s151=BeautifulSoup(h151,'html.parser')
    win=hist.parse_win(s151)
    if not win:
        for tr in s151.find_all('tr'):
            a=tr.find('td',class_='umaban');b=tr.find('td',class_='oztan')
            if a and b:
                h=horse_number(a.get_text(strip=True));o=num(b.get_text(strip=True).replace(',',''))
                if h and o>=1:win[int(h)]=o
    if len(win)<3:raise RuntimeError('NO_OFFICIAL_WIN_ODDS')
    pages={}
    for c in ('154','155','156','157','158'):
        names=cnames(h151,c)
        if len(names)!=1:
            # use the same race identity; the parser previously supported only desktop tabs.
            names=sorted(set(x for p in ('pw','sw') for t in ('10','S3') for x in hist.extract_odds_cnames(h151,p+c+'ou',t+core)))
        if len(names)!=1:raise RuntimeError('OFFICIAL_MARKET_LINK_COUNT_'+c+'_'+str(len(names)))
        pages[c]=BeautifulSoup(post(names[0]),'html.parser')
    markets={'単勝':{str(k):v for k,v in win.items()},'馬連':hist.parse_pair_page(pages['154'],'umaren'),'ワイド':hist.parse_pair_page(pages['155'],'wide',wide=True),'馬単':hist.parse_pair_page(pages['156'],'umatan',ordered=True),'3連複':hist.parse_trio(pages['157']),'3連単':hist.parse_trifecta(pages['158'])}
    horses=sorted(win);official={}
    for bt,vals in markets.items():
        vals={canonical(bt,'-'.join(map(str,c)) if isinstance(c,tuple) else c):v for c,v in vals.items()}
        expected={choose.combo(bt,p,horses) for p in choose.positions(bt,len(horses))}
        present={c for c in expected if choose.odd(vals.get(c)) is not None and choose.odd(vals.get(c))>0}
        missing=expected-present
        # A published dash / zero means no offered price, not an invented number.
        # Only accept missing combinations if the official table explicitly contains
        # a recognized no-quote cell for each. The deployed policy skips such rows.
        if missing:
            no_quote=set()
            if bt=='3連単':
                for table in pages['158'].find_all('table',class_='tan3'):
                    li=table.find_parent('li')
                    m=re.search(r'1着\s*(\d+)\s*2着\s*(\d+)\s*3着',' '.join(li.stripped_strings) if li else '')
                    if not m:continue
                    a,b=map(int,m.groups())
                    for tr in table.find_all('tr'):
                        cells=[norm(' '.join(t.stripped_strings)) for t in tr.find_all(['th','td'])]
                        if len(cells)>=2 and cells[0].isdigit():
                            k=canonical(bt,f'{a}-{b}-{cells[0]}')
                            if re.fullmatch(r'(?:[-－―—–−ー]{2,}|0(?:\.0+)?|発売なし|投票なし|未発売)',cells[1]):no_quote.add(k)
            if not missing<=no_quote:raise RuntimeError('INCOMPLETE_MARKET_'+bt+'_'+str(len(present))+'/'+str(len(expected)))
            print('OFFICIAL_EXPLICIT_NO_QUOTE',race['raceId'],bt,len(missing),flush=True)
        official[MARKETS[bt]]={c:vals[c] for c in present}
    payout,results=parse_official_result(soup)
    return {'raceId':race['raceId'],'horses':horses,'officialOdds':official},payout,results

def parse_official_result(soup):
    # Actual official cash supplement. Existing ledger overlap must agree.
    text=norm(' '.join(soup.stripped_strings))
    text=re.sub(r'\s*[－–—−-]\s*','-',text)
    at=text.rfind('払戻金 単勝')
    if at<0:
        q=text.rfind('3連単');at=text.rfind('払戻金',0,q) if q>=0 else -1
    payout={}
    if at>=0:
        for bt in MARKETS:
            sec=re.search(re.escape(bt)+r'\s+(.*?)(?=\s+(?:単勝|複勝|枠連|馬連|ワイド|馬単|3連複|3連単|勝馬の紹介|開催選択へ戻る)|$)',text[at:],re.S)
            n=1 if bt=='単勝' else 3 if bt in ('3連複','3連単') else 2
            if sec:
                for c,amt in re.findall(r'(?<!\d)(\d{1,2}(?:-\d{1,2}){'+str(n-1)+r'})\s+([\d,]+)\s*円\s+\d+\s*番人気',sec[1]):
                    k=canonical(bt,c)
                    if k:payout[(bt,k)]=int(amt.replace(',',''))
    results={}
    for tr in soup.find_all('tr'):
        cells=[norm(c.get_text(' ',strip=True)) for c in tr.find_all(['td','th'],recursive=False)]
        if len(cells)>=14:
            h=horse_number(cells[2])
            if h and re.fullmatch(r'\d{1,2}',cells[0]) and cells[3]:
                results[int(h)]={'horseNo':int(h),'finishPosition':int(cells[0]),'timeText':cells[7],'final3f':num(cells[10],None),'horseName':cells[3]}
    return payout,results
def recover(selected,pays,races,choose):
    hist=import_script('class_six_odds_parser','scripts/research-enrich-official-history-odds.py')
    subs=reconstruct_official_pc_result_urls([{'race':x} for x in races.values() if x.get('meetingNo') and x.get('meetingDay') and x.get('venue')])
    cached={}
    cache=Path('previous-six/class-six-official-odds.jsonl.gz')
    if cache.exists():
        with gzip.open(cache,'rt',encoding='utf8') as stream:
            for line in stream:
                row=json.loads(line)
                rid=row['raceId']
                if rid not in selected:continue
                horses=row['horses']; assert len(horses)>=3
                for bt in MARKETS:
                    expected={choose.combo(bt,p,horses) for p in choose.positions(bt,len(horses))}
                    assert set(row['officialOdds'][MARKETS[bt]])==expected
                cached[rid]=row
        print('REUSED_PREVIOUS_VERIFIED_SIX_ODDS',len(cached),flush=True)
        assert len(cached)==362
    else:raise RuntimeError('EXPECTED_PREVIOUS_OFFICIAL_ODDS_ARTIFACT_MISSING')
    tasks=sorted(cached if os.getenv('CACHE_ONLY')=='1' else selected);errors={};verified={};supplements=0
    def one(rid):
        race=races.get(rid)
        if not race:return rid,None,'NO_D1_RACE'
        urls=list(dict.fromkeys(x for x in (race.get('resultUrl'),subs.get(rid)) if x))
        err='NO_JRA_URL'
        if rid in cached:
            # Cash/result repair only; no repeat of the six-market acquisition.
            for url in urls:
                try:
                    parsed=urllib.parse.urlsplit(url)
                    if parsed.hostname not in ('www.jra.go.jp','jra.go.jp','sp.jra.jp'):continue
                    ident=re.search(r'(?:pw|sw)01sde(?:10|01)(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(\d{8})',urllib.parse.unquote(url),re.I)
                    if not ident or int(ident[1])!=venue_code(race['venue']) or int(ident[5])!=int(race['raceNo']) or ident[6]!=race['raceDate'].replace('-',''):continue
                    opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                    raw,_=hist.open_retry(opener,urllib.request.Request(url,headers={'User-Agent':hist.USER_AGENT,'Accept-Language':'ja-JP,ja;q=0.9'}),attempts=2,timeout=15)
                    cash,res=parse_official_result(BeautifulSoup(raw.decode('cp932','replace'),'html.parser'))
                    if cash or res:return rid,(cached[rid],cash,res),None
                except Exception:continue
            return rid,(cached[rid],{},{}),None
        for url in urls:
            try:return rid,odds_page(race,url,hist,choose),None
            except Exception as e:err=str(e)[:200]
        return rid,None,err
    with gzip.open('class-six-official-odds.jsonl.gz','wt',encoding='utf8') as out, concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futures=[pool.submit(one,rid) for rid in tasks]
        for i,fu in enumerate(concurrent.futures.as_completed(futures),1):
            rid,data,err=fu.result()
            if data:
                quotes, cash, results=data
                if any((rid,bt,c) in pays and pays[(rid,bt,c)]!=yen for (bt,c),yen in cash.items()):
                    errors[rid]='PAYOUT_SOURCE_CONFLICT'
                else:
                    for (bt,c),yen in cash.items():
                        if (rid,bt,c) not in pays:pays[(rid,bt,c)]=yen;supplements+=1
                    verified[rid]=(quotes,results)
                    out.write(json.dumps(quotes,ensure_ascii=False,separators=(',',':'))+'\n')
            else:errors[rid]=err
            if i%25==0 or i==len(tasks):print('SIX_ODDS_PROGRESS',i,len(tasks),len(verified),len(errors),flush=True)
    Path('class-six-odds-gaps.json').write_text(json.dumps(errors,ensure_ascii=False,indent=2))
    print('SIX_ODDS_COVERAGE',json.dumps({'selected':len(selected),'verified_all_combinations':len(verified),'errors':collections.Counter(errors.values()),'official_cash_supplements':supplements},ensure_ascii=False),flush=True)
    return verified,errors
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
    pays={}; actual=collections.defaultdict(list);new_meta={};entries=collections.defaultdict(list);archive_map={}
    lo=dt.date(2026,8,1);end=dt.date(2026,12,7)
    while lo<end:
        hi=min(end,lo+dt.timedelta(days=7));a,b=str(lo),str(hi)
        # Range on the indexed race ID, with actual recorded settlement.
        pay=read("SELECT race_id AS rid,bet_type AS bt,combination,payout_yen AS yen FROM rt_payouts WHERE race_id>=? AND race_id<? AND bet_type IN ('単勝','ワイド','馬連','馬単','3連複','3連単') ORDER BY race_id LIMIT 3000",[a+'-',b+'-'],3000)
        for p in pay:
            c=canonical(p['bt'],p['combination'])
            if c:pays[(str(p['rid']),p['bt'],c)]=int(p['yen'])
        bet=read("SELECT race_id AS rid,bet_type AS bt,combination,stake_yen AS stake,return_yen AS ret,settlement_status AS settlement,locked_at AS locked FROM rt_public_bets WHERE race_id>=? AND race_id<? AND source_prediction_id=-2 AND course='ライト' ORDER BY race_id LIMIT 500",[a+'-',b+'-'],500)
        for r in bet:actual[str(r['rid'])].append(r)
        race_rows=read("SELECT race_id AS raceId,race_date AS raceDate,venue,meeting_no AS meetingNo,meeting_day AS meetingDay,race_no AS raceNo,result_url AS resultUrl,status,race_name AS raceName,conditions,surface,distance_m AS distanceM,weather,track_condition AS trackCondition,direction,start_time_jst AS startTimeJst,refund_horse_nos_json AS refunds FROM rt_races WHERE race_id>=? AND race_id<? ORDER BY race_id LIMIT 400",[a+'-',b+'-'],400)
        for r in race_rows:archive_map[r['raceId']]=r
        if hi>dt.date(2026,8,10):
            a=max(a,'2026-08-10')
            rrs=read("""SELECT r.race_id AS rid,r.race_date AS day,r.venue,r.race_no AS no,r.race_name AS name,r.start_time_jst AS tm,r.surface,r.distance_m AS dist,
             u.horse_no AS hn,u.frame_no AS fn,u.horse_name AS horse,u.sex_age AS sex,u.assigned_weight AS aw,u.jockey,u.trainer,u.horse_weight AS hw,u.weight_change AS wc,u.popularity,u.win_odds AS odds,z.finish_position AS pos,z.time_text AS time,z.final3f AS f3,u.runner_status AS status
             FROM rt_races r JOIN rt_runners u ON u.race_id=r.race_id LEFT JOIN rt_results z ON z.race_id=r.race_id AND z.horse_no=u.horse_no
             WHERE r.race_id>=? AND r.race_id<? ORDER BY r.race_id,u.horse_no LIMIT 3000""",[a+'-',b+'-'],3000)
            for r in rrs:
                rid=r['rid'];new_meta[rid]=[rid,r['day'],r['venue'],r['no'],r['name'],r['tm'],r['surface'],r['dist'],[] if rid in selected else None]
                entries[rid].append([r[k] for k in ['hn','fn','horse','sex','aw','jockey','trainer','hw','wc','popularity','odds','pos','time','f3','status']])
        print('PERIOD_READ',str(lo),str(hi),'rows_read',scanned,'selected',len(selected),'race_data',len(entries),flush=True)
        lo=hi
    return selected,pays,actual,archive_map,entries

def new_race_class(r):
    # Distinguish genuinely unknown named races from known open races.
    text=str(r.get('raceName') or '')+' '+str(r.get('conditions') or '')
    if 'メイクデビュー' in text:return 0
    return klass(text)
def horse_name(r,rid):return str(r.get('horseName') or '__'+rid+':'+str(r['horseNo']))
def extras(hist,ratings,h,opponents,k):
    hs=list(hist.get(h,[]));rated=[x for x in hs if x[0]>=0];wins=[x for x in rated if x[1]==1];top=[x for x in rated if x[1]<=3]
    opp=mean(opponents) if opponents else 1500.
    return [len(rated),rated[-1][0] if rated else -1,mean([x[0] for x in rated]) if rated else -1,max([x[0] for x in wins],default=-1),max([x[0] for x in top],default=-1),sum(x[0]>=6 for x in top),sum(x[0]==8 for x in top),k-max([x[0] for x in top],default=k) if k>=0 else 0,ratings[h],opp,ratings[h]-opp,hs[-1][2] if hs else 1500,mean([x[2] for x in hs]) if hs else 1500,mean([x[2] for x in hs if x[1]<=3]) if any(x[1]<=3 for x in hs) else 1500,mean([x[3]*(1+x[0]/8) for x in rated]),mean([x[3]*(1+(x[2]-1500)/800) for x in hs])]
def update_extra(hist,ratings,day):
    changes=[]
    for b in day:
        race=b['race'];rid=race['raceId'];k=new_race_class(race)
        active=[r for r in b['runners'] if (r.get('runnerStatus') or 'active')=='active']
        names={int(r['horseNo']):horse_name(r,rid) for r in active}
        pos={int(r['horseNo']):int(num(r.get('finishPosition'))) for r in b['results'] if num(r.get('finishPosition'))>0 and int(r['horseNo']) in names}
        if len(pos)<2:continue
        for h,p in pos.items():
            name=names[h];a=ratings[name];others=[ratings[names[j]] for j in pos if j!=h]
            delta=24*mean([(1. if p<q else .5 if p==q else 0.)-1/(1+10**((ratings[names[j]]-a)/400)) for j,q in pos.items() if j!=h])
            changes.append((name,(k,p,mean(others),max(0.,1-(p-1)/max(1,len(active)-1))),delta))
    for h,row,d in changes:hist[h].append(row);ratings[h]+=d
def main():
    core=load_core();choose=import_script('canonical_six_ticket_policy','scripts/build-ten-year-public-history-assets.py')
    cfg=core.load_config()['runnerProbabilityModel'];features=list(cfg['features']);assert len(features)==56
    params=dict(cfg['params']);assert params['n_estimators']==500 and params['num_leaves']==127
    selected,pays,actual,races,entries=fetch_period()
    verified,errors=recover(selected,pays,races,choose)
    # Strictly chronological history; augment retained archive with recorded later races.
    cal=calendar();seen=set();days=collections.defaultdict(list)
    for path in sorted((ROOT/'data/ten-year-runners').glob('????-??.json.gz')):
        for b in bundles_for_month(path,cal,seen):
            rid=b['race']['raceId'];b['race'].update({k:v for k,v in races.get(rid,{}).items() if v is not None})
            days[b['race']['raceDate']].append(b)
    for rid,rr in entries.items():
        if rid in seen:continue
        race=races[rid];runners=[dict(zip(RUNNER_COLUMNS,x)) for x in rr]
        results=[{k:x[k] for k in ('horseNo','finishPosition','timeText','final3f')} for x in runners if x.get('finishPosition') is not None]
        days[race['raceDate']].append({'race':race,'runners':runners,'results':results})
        seen.add(rid)
    hist=collections.defaultdict(lambda:collections.deque(maxlen=5));rating=collections.defaultdict(lambda:1500.);state=blank_state()
    X=[];E=[];Y=[];groups={};gaps=dict(errors);train_dates=set();class_counts=collections.Counter();incomplete_history=set()
    frozen=core.load_feature_state();freeze_date=frozen['throughDate'];assert freeze_date=='2026-08-09',freeze_date
    for date,day in sorted(days.items()):
        if date>freeze_date and state['throughDate']!=freeze_date and state is not frozen:state=frozen
        for b in day:
            race=b['race'];rid=race['raceId'];k=new_race_class(race);class_counts[k]+=1
            runners=sorted((r for r in b['runners'] if (r.get('runnerStatus') or 'active')=='active'),key=lambda x:int(x['horseNo']))
            results={int(x['horseNo']):x for x in b['results']}
            if rid in verified:
                quotes,official_results=verified[rid]
                byno={int(x['horseNo']):x for x in runners}
                for h,x in official_results.items():
                    if h in byno and norm(byno[h].get('horseName')).replace(' ','')==norm(x['horseName']).replace(' ',''):
                        if not num(results.get(h,{}).get('finishPosition')):results[h]=x
                b['results']=list(results.values())
            n=len(runners)
            if n<3:continue
            if date>='2026-08-01' and not any(num(x.get('finishPosition'))==1 for x in results.values()):incomplete_history.add(rid)
            train='2016-08-10'<=date<=freeze_date
            evaluate=date>='2026-08-01' and rid in verified and rid in selected
            if not train and not evaluate:continue
            if evaluate:
                quotes=verified[rid][0]
                if [int(r['horseNo']) for r in runners]!=quotes['horses']:
                    gaps[rid]='FIELD_MISMATCH';evaluate=False
                    if not train:continue
                if any(sum((rid,bt,c) in pays for c in quotes['officialOdds'][MARKETS[bt]])<(3 if bt=='ワイド' else 1) for bt in MARKETS):
                    gaps[rid]='MISSING_SIX_MARKET_PAYOUT';evaluate=False
                    if not train:continue
                winners=[int(x['horseNo']) for x in results.values() if num(x.get('finishPosition'))==1]
                if not winners or any((rid,'単勝',str(h)) not in pays for h in winners):
                    gaps[rid]='MISSING_WINNER_SETTLEMENT';evaluate=False
                    if not train:continue
            names=[horse_name(r,rid) for r in runners]
            bx=[];ex=[];yy=[]
            for i,r in enumerate(runners):
                datum=core.ml_feature_row(state,race,r,n)
                bx.append([datum[f] for f in features])
                ex.append(extras(hist,rating,names[i],[rating[h] for j,h in enumerate(names) if i!=j],k))
                yy.append(int(num(results.get(int(r['horseNo']),{}).get('finishPosition'))==1))
            if train:
                if not any(yy):continue
                X.extend(bx);E.extend(ex);Y.extend(yy);train_dates.add(date)
            if evaluate:groups[rid]=(date,quotes,np.asarray(bx,dtype=np.float64),np.asarray(ex,dtype=np.float64),race)
        # Entire date's outcome only now enters either feature state.
        core.update_feature_state_for_date(state,day);update_extra(hist,rating,day)
    print('CANONICAL_TRAINING',json.dumps({'rows':len(Y),'dates':len(train_dates),'last_date':max(train_dates),'baseline_features':len(features),'added_features':len(E[0]),'params':params,'class_counts':class_counts,'missing_history_races':len(incomplete_history),'same_day_results_in_features':False},ensure_ascii=False),flush=True)
    assert max(train_dates)==freeze_date
    print('MATCHED_EVALUATION_RACES',len(groups),'gaps',dict(collections.Counter(gaps.values())),flush=True)
    if not groups:raise RuntimeError('NO_MATCHED_SIX_MARKET_RACES')
    X=np.asarray(X,dtype=np.float64);E=np.asarray(E,dtype=np.float64);Y=np.asarray(Y)
    # Frozen production weights, not a surrogate; only augmented model is retrained.
    original=core.MODEL_PATH
    digest=hashlib.sha256(original.read_bytes()).hexdigest()
    print('FROZEN_PRODUCTION_MODEL',str(original),digest,flush=True)
    assert digest==cfg['modelWeightsSha256'],(digest,cfg['modelWeightsSha256'])
    baseline=lgb.Booster(model_file=str(original))
    assert baseline.num_trees()==500 and baseline.num_feature()==56 and baseline.feature_name()==features
    F=np.column_stack([X,E])
    candidate=lgb.LGBMClassifier(**params,n_jobs=4,verbosity=-1)
    candidate.fit(F,Y);candidate.booster_.save_model('class-six-race_level_72.txt')
    models={'production_frozen_56':baseline,'race_level_72':candidate.booster_}
    print('MODEL_FIT','race_level_72',candidate.booster_.num_trees(),F.shape,flush=True)
    reports={};race_rows={n:[] for n in models}
    for rid,(date,quotes,bx,ex,race) in sorted(groups.items()):
        horses=quotes['horses'];refunds=set()
        try:refunds=set(map(int,json.loads(race.get('refunds') or '[]')))
        except Exception:pass
        chosen={}
        for name,model in models.items():
            F=bx if name=='production_frozen_56' else np.column_stack([bx,ex])
            p=model.predict(F)
            chosen[name]=choose.choose(list(zip(horses,p)),quotes)
        for name,tickets in chosen.items():
            if len(tickets)!=2 or len(set(t[1] for t in tickets))!=2:raise RuntimeError('BAD_TICKET_POLICY')
            cash=[]
            for _,bt,c,odd,prob in tickets:
                cash.append({'betType':bt,'combination':c,'officialFinalOdds':odd,'probability':prob,'payout100':100 if any(int(h) in refunds for h in c.split('-')) else pays.get((rid,bt,c),0)})
            race_rows[name].append({'raceId':rid,'date':date,'tickets':cash,'returnYen':10*sum(t['payout100'] for t in cash)})
    def summary(rows):
        if not rows:return {'races':0,'roi_pct':None}
        stake=2000*len(rows);ret=sum(r['returnYen'] for r in rows);mx=max(r['returnYen'] for r in rows)
        return {'races':len(rows),'stake_yen':stake,'return_yen':ret,'roi_pct':round(100*ret/stake,3),'ex_max_pct':round(100*(ret-mx)/stake,3),'hit_races':sum(r['returnYen']>0 for r in rows)}
    for name,rows in race_rows.items():
        rep=summary(rows);rep['monthly']={m:summary([r for r in rows if r['date'].startswith(m)]) for m in ['2026-08','2026-09','2026-10','2026-11','2026-12']}
        rep['market_counts']=dict(collections.Counter(t['betType'] for r in rows for t in r['tickets']))
        rep['post_training_only']=summary([r for r in rows if r['date']>freeze_date])
        rep['training_overlap_aug1_9']=summary([r for r in rows if r['date']<=freeze_date])
        reports[name]=rep
        Path('class-six-'+name+'-tickets.json').write_text(json.dumps(rows,ensure_ascii=False))
        print('CLASS_SIX_RESULT',name,json.dumps(rep,ensure_ascii=False),flush=True)
    # Actual original historical bets (different purpose: not same-policy comparison).
    same=[r for rid in groups for r in actual.get(rid,[]) if len(actual[rid])==2 and all(t['settlement']=='settled' and t['ret'] is not None for t in actual[rid])]
    st=sum(r['stake'] for r in same);ret=sum(r['ret'] for r in same)
    settled_by_id={rid:rows for rid,rows in actual.items() if len(rows)==2 and all(t['settlement']=='settled' and t['ret'] is not None for t in rows)}
    frozen_rows={r['raceId']:r for r in race_rows['production_frozen_56']}
    common=set(settled_by_id)&set(frozen_rows)
    matches=sum({(t['bt'],canonical(t['bt'],t['combination'])) for t in settled_by_id[rid]}=={(t['betType'],t['combination']) for t in frozen_rows[rid]['tickets']} for rid in common)
    print('ACTUAL_TICKET_PARITY',matches,len(common),flush=True)
    report={'selected':len(selected),'matched':len(groups),'missing':len(selected-set(groups)),'gap_reasons':dict(collections.Counter(gaps.get(rid,'NO_MATCHED_INPUT') for rid in selected-set(groups))),'models':reports,'actual_separate':{'races':len(same)//2,'stake_yen':st,'return_yen':ret,'roi_pct':100*ret/st if st else None},'policy':'existing exact production weight file versus augmented retrain, same six-market two-ticket policy and identical final quotes','production_weight_sha256':digest,'production_training_end':freeze_date,'actual_ticket_matches':matches,'actual_ticket_common_races':len(common),'post_training_feature_state':'original frozen feature state advanced by preceding dates','official_final_odds_not_T15':True,'original_expired_feature_archive_reconstructed':True,'production_modified':False,'incomplete_prior_history_count':len(incomplete_history)}
    Path('class-six-final.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    Path('class-six-exclusions.json').write_text(json.dumps({rid:gaps.get(rid,'NO_MATCHED_INPUT') for rid in sorted(selected-set(groups))},ensure_ascii=False,indent=2))
    print('CLASS_SIX_FINAL',json.dumps(report,ensure_ascii=False),flush=True)
if __name__=='__main__':main()
