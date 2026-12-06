#!/usr/bin/env python3
"""Independent JRA published daily PDF recovery, not retrying blocked race HTML.
Retain only exact full market matches. All unknown glyphs are constrained by
archived winning combinations and any existing verified cash. No guessing.
"""
import collections, gzip, hashlib, io, itertools, json, os, re, subprocess, sys, tempfile, time, urllib.parse
from pathlib import Path
import requests
from bs4 import BeautifulSoup
import fitz
from pypdf import PdfReader
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'recovered-cash'
BASE=ROOT/'recovery-base'
OUT.mkdir(exist_ok=True)
MARKETS=('単勝','ワイド','馬連','馬単','3連複','3連単')
HEAD=re.compile(r'(?<!\d)\d{5}(\d{1,2})月(\d{1,2})日.{0,90}?第\d{1,2}日第(\d{1,2})競走')
TYPE=re.compile(r'単勝|複勝|枠連|馬連|馬単|ワイド|3連複|3連単')
AMOUNT=re.compile(r'([0-9][0-9,]*)円')
TRAN=str.maketrans('０１２３４５６７８９，．','0123456789,.')
CIRCLED={chr(0x2460+i):i+1 for i in range(18)}
def norm(s):
    s=re.sub(r'\(cid:(\d+)\)',lambda m:chr(0xF0000+int(m[1])) if int(m[1])<65534 else '�',s)
    return re.sub(r'[ \u3000\t\r\n\f\u00a0]','',s.translate(TRAN))
def decode_section(sec,expected,known):
    a=sec.find('払戻金')
    if a<0:raise ValueError('NO_PAYOUT_SECTION')
    sec=sec[a+3:]; sec=re.sub(r'^[・･]?給付金','',sec)
    end=sec.find('票数')
    if end<0:raise ValueError('NO_END_PAYOUT')
    sec=sec[:end]
    parsed=collections.defaultdict(list)
    for m in list(TYPE.finditer(sec)):
        bt=m.group()
        if bt not in MARKETS:continue
        end=TYPE.search(sec,m.end());end=end.start() if end else len(sec)
        body=sec[m.end():end];last=0
        for amt in AMOUNT.finditer(body):
            token=body[last:amt.start()]
            # All horse labels must be distinct glyphs, not naked numbers,
            # replacement characters, or arbitrary punctuation.
            if re.search(r'[0-9,円�]',token):raise ValueError('UNDECODABLE_GLYPH')
            token=tuple(c for c in token if c not in '-－‐ー→()（）,，')
            n=1 if bt=='単勝' else 3 if bt.startswith('3') else 2
            if len(token)!=n or len(set(token))!=n:raise ValueError('INVALID_GLYPH_COUNT')
            val=int(amt[1].replace(',',''))
            if val<=0 or val%10:raise ValueError('INVALID_YEN')
            parsed[bt].append((token,val));last=amt.end()
        if body[last:]:raise ValueError('EXTRA_PAYOUT_TEXT')
    if any(len(parsed[bt])!=len(expected[bt]) for bt in MARKETS):raise ValueError('MARKET_COUNT_MISMATCH')
    glyphs=set(c for bt in MARKETS for token,_ in parsed[bt] for c in token)
    horses=set(int(h) for bt in MARKETS for c in expected[bt] for h in c.split('-'))
    if len(glyphs)!=len(horses) or len(horses)>6:raise ValueError('GLYPH_HORSE_COUNT_MISMATCH')
    fixed={g:CIRCLED[g] for g in glyphs if g in CIRCLED}
    if not set(fixed.values())<=horses:raise ValueError('CIRCLED_MISMATCH')
    unknown=sorted(glyphs-set(fixed));remain=sorted(horses-set(fixed.values()))
    possibilities=set()
    for vals in itertools.permutations(remain):
        mapping={**fixed,**dict(zip(unknown,vals))}
        records=[]
        for bt in MARKETS:
            got={}
            for token,v in parsed[bt]:
                hs=[mapping[g] for g in token]
                if bt in ('ワイド','馬連','3連複'):hs.sort()
                c='-'.join(map(str,hs))
                got[c]=v
            if set(got)!=set(expected[bt]):break
            if any(known.get((bt,c),v)!=v for c,v in got.items()):break
            records.extend((bt,c,v) for c,v in got.items())
        else:possibilities.add(tuple(sorted(records)))
    if len(possibilities)!=1:raise ValueError('AMBIGUOUS_OR_CONFLICTING_PAYOUT')
    return next(iter(possibilities))
def extract_variants(raw):
    # Raw text order plus page-column extraction, since daily PDFs are two-column.
    try:
        proc=subprocess.run(['pdftotext','-raw','-enc','UTF-8','-','-'],input=raw,capture_output=True,check=True)
        yield 'poppler-raw',proc.stdout.decode('utf-8','strict')
    except Exception:pass
    try:
        doc=fitz.open(stream=raw,filetype='pdf')
        yield 'fitz-raw','\n'.join(pg.get_text('text',sort=False) for pg in doc)
        yield 'fitz-columns','\n'.join(pg.get_text('text',clip=fitz.Rect(x0,0,x1,pg.rect.height),sort=True) for pg in doc for x0,x1 in [(0,pg.rect.width/2),(pg.rect.width/2,pg.rect.width)])
    except Exception:pass
    try:
        pdf=PdfReader(io.BytesIO(raw))
        yield 'pypdf-raw','\n'.join(pg.extract_text() or '' for pg in pdf.pages)
    except Exception:pass
def parse_pdf(raw,venue,year,targets,known):
    got=collections.defaultdict(set);errors=collections.defaultdict(set)
    for parser,text in extract_variants(raw):
        text=norm(text)
        heads=list(HEAD.finditer(text))
        for i,m in enumerate(heads):
            mo,day,no=map(int,m.groups())
            if not (1<=mo<=12 and 1<=day<=31 and 1<=no<=12):continue
            rid=f'{year}-{mo:02d}-{day:02d}-{venue}-{no:02d}'
            if rid not in targets:continue
            section=text[m.end():heads[i+1].start() if i+1<len(heads) else len(text)]
            try:
                rec=decode_section(section,targets[rid]['expected'],known.get(rid,{}))
                got[rid].add(rec)
            except Exception as e:errors[rid].add(parser+':'+str(e))
    return got,errors
def official_get(session,url):
    u=urllib.parse.urlsplit(url)
    if u.scheme!='https' or u.hostname!='www.jra.go.jp' or not u.path.startswith('/datafile/seiseki/report/'):raise ValueError('NON_OFFICIAL_REPORT_URL')
    # Only independently published documents; bounded rate; never bypass access controls.
    r=session.get(url,timeout=(12,45))
    if r.status_code in (403,429,503):raise PermissionError(f'JRA_REPORT_ACCESS_LIMIT:{r.status_code}')
    r.raise_for_status()
    if not r.content.startswith(b'%PDF') and re.search(r'captcha|アクセスが集中|利用を制限|Access Denied',r.text[:10000],re.I):
        raise PermissionError('JRA_REPORT_ACCESS_LIMIT')
    time.sleep(1.0)
    return r.content
def manual_post_disqualification():
    # The official result page and original published meeting PDF agree.
    # Preserve the final sporting finish order in the runner history; use actual cash.
    rid='2020-11-07-tokyo-04'
    pp=[('単勝','3',170),('馬連','3-5',760),('馬単','3-5',930),('ワイド','3-5',270),('ワイド','3-6',160),('ワイド','5-6',420),('3連複','3-5-6',680),('3連単','3-5-6',2720)]
    record={'raceId':rid,'verified':True,'race':{},'payouts':[{'betType':b,'combination':c,'payoutYen':v} for b,c,v in pp],
       'repairRunnerData':False,'refundHorseNos':[],'sourceUrl':'https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1005202005010420201107%2F00','source':'JRA_OFFICIAL_POST_DISQUALIFICATION_SETTLEMENT',
       'secondarySource':'https://www.jra.go.jp/datafile/seiseki/report/2020/2020-5tokyo1.pdf'}
    (OUT/'official-z-post-disqualification.jsonl').write_text(json.dumps(record,ensure_ascii=False)+'\n')
def main():
    manual_post_disqualification()
    import importlib.util
    spec=importlib.util.spec_from_file_location('discovery',ROOT/'scripts/research-all-races-72-discovery.py')
    m=importlib.util.module_from_spec(spec);sys.modules['discovery']=m;spec.loader.exec_module(m)
    universe,days,races,pays,conflicts,meta,urls,inventory=m.make_universe()
    known=collections.defaultdict(dict)
    for (rid,bt,c),v in pays.items():known[rid][(bt,c)]=v
    session=requests.Session()
    session.headers.update({'User-Agent':'RaceTanteiResearch/1.0 (public JRA report verification)'})
    blocked=False
    for year in (2016,2017,2019):
        ts=json.loads((BASE/f'targets-{year}.json').read_text())
        targets={x['raceId']:x for x in ts if x.get('expected') and not x.get('repairRunnerData')}
        got={};errors=collections.defaultdict(set);downloaded=0
        try:
            index_url=f'https://www.jra.go.jp/datafile/seiseki/report/{year}.html'
            index=BeautifulSoup(official_get(session,index_url),'html.parser')
            links=collections.defaultdict(list)
            for a in index.find_all('a',href=True):
                url=urllib.parse.urljoin(index_url,a['href'])
                mt=re.fullmatch(r'/datafile/seiseki/report/'+str(year)+r'/'+str(year)+r'-(\d+)([a-z]+)(\d+)\.pdf',urllib.parse.urlsplit(url).path,re.I)
                if mt and url not in [t[2] for t in links[mt[2].lower()]]:
                    links[mt[2].lower()].append((int(mt[1]),int(mt[3]),url))
            for venue in sorted({rid[11:-3] for rid in targets}):
                dates=sorted({rid[:10] for rid in universe if rid.startswith(str(year)+'-') and rid[11:-3]==venue})
                reports=sorted(links.get(venue,[]))
                # Archive dates are complete for 2017/2019; 2016 begins in August.
                # Alignment is only a download optimization: PDF headers must independently match.
                if year==2016 and len(reports)>=len(dates):reports=reports[-len(dates):]
                if len(reports)!=len(dates):
                    print('PDF_CALENDAR_LINK_COUNT_MISMATCH',year,venue,len(dates),len(reports),flush=True)
                    continue
                required={rid[:10] for rid in targets if rid[11:-3]==venue}
                for date,(_,_,url) in zip(dates,reports):
                    if date not in required:continue
                    try:
                        raw=official_get(session,url)
                        if not raw.startswith(b'%PDF'):raise ValueError('NOT_PDF')
                        downloaded+=1
                        wanted={rid:t for rid,t in targets.items() if rid[:10]==date and rid[11:-3]==venue}
                        result,errs=parse_pdf(raw,venue,year,wanted,known)
                        for rid,cands in result.items():
                            if len(cands)!=1:errors[rid].add('PARSER_DISAGREEMENT');continue
                            cands=next(iter(cands))
                            rec={'raceId':rid,'verified':True,'race':{},'payouts':[{'betType':b,'combination':c,'payoutYen':v} for b,c,v in cands],
                                'repairRunnerData':False,'sourceUrl':url,'source':'JRA_OFFICIAL_DAILY_PDF',
                                'pdfSha256':hashlib.sha256(raw).hexdigest()}
                            # Do not replace verified runner/refund metadata with guesses.
                            got[rid]=rec
                            with (OUT/f'official-pdf-{year}.jsonl').open('a',encoding='utf8') as fp:fp.write(json.dumps(rec,ensure_ascii=False)+'\n')
                        for rid,es in errs.items():errors[rid].update(es)
                        if downloaded%20==0:print('DAILY_PDF_RECOVERY',year,downloaded,len(got),len(targets),flush=True)
                    except PermissionError:raise
                    except Exception as e:
                        print('DAILY_PDF_READ_GAP',date,venue,str(e)[:200],flush=True)
        except PermissionError as e:
            print('DAILY_PDF_SOURCE_LIMIT',str(e),flush=True);blocked=True
        remaining={r:sorted(errors.get(r,{'NOT_VERIFIED_FROM_PDF'})) for r in targets if r not in got}
        summary={'year':year,'requested':len(targets),'downloaded_reports':downloaded,'recovered':len(got),'missing':len(remaining),'access_limit':blocked}
        (OUT/f'pdf-summary-{year}.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        (OUT/f'pdf-gaps-{year}.json').write_text(json.dumps(remaining,ensure_ascii=False,indent=2))
        print('DAILY_PDF_RECOVERY_DONE',json.dumps(summary),flush=True)
        if blocked:break
if __name__=='__main__':main()
