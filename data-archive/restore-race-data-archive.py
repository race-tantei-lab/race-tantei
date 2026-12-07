#!/usr/bin/env python3
"""Archive existing public-racing research artifacts, no external racing-data queries.
Content-addressed, exact-byte restore, separate branch, immutable receipts.
Inventory earlier/expired artifacts without claiming that unavailable bytes are saved.
"""
import argparse,collections,datetime,fnmatch,gzip,hashlib,io,json,os,re,subprocess,sys,zipfile
from pathlib import Path,PurePosixPath
import requests
ROOT=Path(__file__).resolve().parents[1]
def sha(b):return hashlib.sha256(b).hexdigest()
def dump(p,data):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(data,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')
def safe_path(n):
    p=PurePosixPath(n)
    if p.is_absolute() or '..' in p.parts or not p.name or '\\' in n:raise ValueError(n)
    return p
def category(name,path):
    n=path.lower();base=PurePosixPath(n).name
    if 'cash-models/' in n or base.endswith(('.model','.cbm','.lgb','.joblib','.pkl')) or ('model' in base and base.endswith('.txt')):return 'models'
    if 'recovered-cash/' in n or base.startswith('official-') and base.endswith('.jsonl'):return 'recovery'
    if base in ('late.json.gz','cash-sources.json.gz','official-urls.json','cash-conflicts.json') or re.fullmatch(r'independent-year-result-\d{4}\.json',base):return 'source_data'
    if 'recovery-base/' in n or base.startswith('targets-') or 'manifest' in base or 'completeness' in base or 'coverage' in base or 'inventory' in base:return 'inventory_and_quality'
    if 'feature' in base or base.endswith('.npz'):return 'derived'
    return 'research_results'
def acceptable(path):
    # No credential/config/log dump. Only research datasets/outputs, trained
    # models and plain result manifests from known racing artifact names.
    n=path.lower();p=PurePosixPath(n)
    if any(re.search(r'(^|[._-])(secret|token|password|credential|private[_-]?key|env)([._-]|$)',x) for x in p.parts):return False
    if any(x in ('.git','.github','node_modules','logs') for x in p.parts):return False
    return n.endswith(('.json','.jsonl','.json.gz','.jsonl.gz','.csv','.csv.gz','.tsv','.tsv.gz','.npz','.npy','.parquet','.txt','.txt.gz','.model','.cbm','.lgb','.pkl','.joblib','.bin','.gz','.md'))
def store(root,b):
    # Store exact original bytes, gzip for text, stable hash/filename. Large
    # files are split into bounded chunks to comply with git file limits.
    h=sha(b);base=root/'objects'/'sha256'/h[:2]/h
    chunks=[];size=32*1024*1024
    for i,lo in enumerate(range(0,max(1,len(b)),size)):
        x=b[lo:lo+size];p=base.with_name(h+f'.{i:04d}.gz')
        if not p.exists():
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(gzip.compress(x,compresslevel=5,mtime=0))
        else:
            assert gzip.decompress(p.read_bytes())==x,('OBJECT_COLLISION_OR_CORRUPTION',str(p))
        chunks.append(str(p.relative_to(root)))
    return {'sha256':h,'bytes':len(b),'objects':chunks}
def verified_bytes(root,entry):
    b=b''.join(gzip.decompress((root/x).read_bytes()) for x in entry['objects'])
    assert len(b)==entry['bytes'] and sha(b)==entry['sha256'],entry
    return b
def api(session,repo,path,**kwargs):
    r=session.get(f'https://api.github.com/repos/{repo}/{path}',timeout=(20,180),**kwargs)
    r.raise_for_status();return r
def inventory(session,repo):
    rows=[];page=1
    while True:
        j=api(session,repo,'actions/artifacts',params={'per_page':100,'page':page}).json()
        a=j['artifacts'];rows.extend(a)
        if len(a)<100:break
        page+=1
        if page>100:raise RuntimeError('ARTIFACT_INVENTORY_PAGINATION_LIMIT')
    return rows
def archive(args):
    root=Path(args.archive).resolve()/'data-archive';root.mkdir(parents=True,exist_ok=True)
    plan=json.loads((ROOT/'data-management/archive-plan.json').read_text())
    session=requests.Session();session.headers.update({'Authorization':'Bearer '+os.environ['GH_TOKEN'],'Accept':'application/vnd.github+json'})
    repo=os.environ['GITHUB_REPOSITORY']
    known={str(a['id']):a for a in plan['required_artifacts']}
    # Repository-wide artifact inventory, including old and expired outputs.
    allmeta=inventory(session,repo)
    earlier_pattern=re.compile(r'^(independent-(?:full-year-roi|year-full-roi)-\d{4}|independent-2026-aug-nov-full-roi)$')
    metadata={str(a['id']):a for a in allmeta}
    required=set(known)
    earlier={str(a['id']) for a in allmeta if earlier_pattern.fullmatch(a['name']) and not a['expired']}
    # Preserve earlier independent official-data caches too. No unrelated
    # artifacts copied from a public repository without checking the purpose.
    targets=required|earlier
    receipts=[];blocked=[];files=0;total_bytes=0;objects=set();counts=collections.Counter()
    saved_ids=set()
    for aid in sorted(targets,key=int):
        a=metadata.get(aid)
        if a is None:
            try:a=api(session,repo,f'actions/artifacts/{aid}').json()
            except Exception as e:
                blocked.append({'id':aid,'reason':'NOT_ACCESSIBLE','required':aid in required});continue
        name=a['name'];run_id=a.get('workflow_run',{}).get('id') or known.get(aid,{}).get('run_id')
        if aid in required:assert name==known[aid]['name'],(aid,name)
        receipt_path=root/'manifests'/f'{aid}.json'
        if receipt_path.exists():
            rec=json.loads(receipt_path.read_text())
            for f in rec['files']:verified_bytes(root,f)
            receipts.append(rec);saved_ids.add(aid);continue
        if a.get('expired'):
            blocked.append({'id':aid,'name':name,'reason':'EXPIRED','required':aid in required});continue
        if int(a.get('size_in_bytes') or 0)>150_000_000:
            blocked.append({'id':aid,'name':name,'reason':'ABOVE_PREEXISTING_SAFE_ARCHIVE_LIMIT_150MB','required':aid in required});continue
        print('ARCHIVE_DOWNLOADING_EXISTING',aid,name,flush=True)
        try:
            raw=api(session,repo,f'actions/artifacts/{aid}/zip').content
            z=zipfile.ZipFile(io.BytesIO(raw))
            assert z.testzip() is None
            fs=[];skip=[]
            for info in z.infolist():
                if info.is_dir():continue
                p=str(safe_path(info.filename))
                if not acceptable(p):
                    skip.append({'path':p,'bytes':info.file_size,'reason':'UNREVIEWED_OR_NON_RACING_FORMAT'});continue
                data=z.read(info)
                f={'path':p,'category':category(name,p),**store(root,data)}
                assert verified_bytes(root,f)==data
                fs.append(f)
            if not fs:
                blocked.append({'id':aid,'name':name,'reason':'NO_REVIEWED_DATA_FILES','required':aid in required});continue
            rec={'artifact_id':aid,'artifact_name':name,'run_id':run_id,'original_zip_sha256':sha(raw),'original_zip_bytes':len(raw),
                 'source_expiry':a.get('expires_at'),'files':fs,'skipped_files':skip,'file_count':len(fs)}
            dump(receipt_path,rec);receipts.append(rec);saved_ids.add(aid)
            print('ARCHIVE_RECEIPT',aid,len(fs),len(skip),flush=True)
        except Exception as e:
            blocked.append({'id':aid,'name':name,'reason':type(e).__name__+': '+str(e)[:250],'required':aid in required})
    for rec in receipts:
        for f in rec['files']:
            verified_bytes(root,f)
            files+=1;total_bytes+=f['bytes'];objects.add(f['sha256']);counts[f['category']]+=1
    # Inventory all source Git data/model paths at exact checked out commit.
    gitrows=subprocess.check_output(['git','-C',str(ROOT),'ls-tree','-r','-l','HEAD'],text=True).splitlines()
    tracked=[]
    for line in gitrows:
        meta,p=line.split('\t',1);parts=meta.split()
        if p.startswith(('data/','models/','analysis-results/','config/','src/v1/ten-year-history-data/')) or (p.startswith('src/v1/') and p.endswith(('-model.json','-model-data.ts'))):
            tracked.append({'path':p,'blob_sha':parts[2],'bytes':int(parts[3]) if parts[3].isdigit() else None})
    tracked_summary=collections.Counter(x['path'].split('/')[0] for x in tracked)
    dump(root/'tracked-git-data-inventory.json',{'source_commit':subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip(),'files':tracked,'categories':dict(tracked_summary)})
    publicmeta=[]
    for a in allmeta:
        aid=str(a['id'])
        publicmeta.append({'id':aid,'name':a['name'],'size_bytes':a.get('size_in_bytes'),'expires_at':a.get('expires_at'),
                           'expired':a.get('expired'),'run_id':(a.get('workflow_run') or {}).get('id'),
                           'state':'archived' if aid in saved_ids else 'expired' if a.get('expired') else 'catalogued_not_archived'})
    dump(root/'repository-artifact-inventory.json',{'artifacts':publicmeta,'total':len(publicmeta)})
    incomplete=[x for x in receipts if x['artifact_id'] in required and x['skipped_files']]
    cat={'created_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'archive_branch':'archive/race-data',
         'required_artifacts':len(required),'required_archived':len(required&saved_ids),'earlier_official_artifacts_archived':len(earlier&saved_ids),
         'manifests':len(receipts),'files':files,'original_bytes':total_bytes,'unique_file_objects':len(objects),'categories':dict(counts),
         'git_tracked_files':len(tracked),'git_tracked_categories':dict(tracked_summary),'all_repo_artifacts_catalogued':len(publicmeta),
         'blocked':blocked,'required_skipped_files':[{ 'id':x['artifact_id'],'files':x['skipped_files']} for x in incomplete],
         'canonical_artifacts':plan['canonical_artifacts'],'known_counts':plan['known_counts'],
         'all_required_saved':len(required&saved_ids)==len(required) and not incomplete,
         'no_new_jra_or_d1_fetch':True,'production_modified':False,'integrity_verified':True,
         'scope_limitation':'Known December research artifacts + earlier independent official caches; other artifacts are catalogued, not necessarily archived.'}
    dump(root/'catalog.json',cat)
    (root/'DATA_REGISTRY.md').write_bytes((ROOT/'data-management/DATA_REGISTRY.md').read_bytes())
    print('ARCHIVE_CATALOG',json.dumps(cat,ensure_ascii=False),flush=True)
def restore(args):
    root=Path(args.archive).resolve()
    rec=json.loads((root/'manifests'/f'{args.artifact}.json').read_text())
    dest=Path(args.dest).resolve();dest.mkdir(parents=True,exist_ok=True)
    for f in rec['files']:
        p=dest/safe_path(f['path']);b=verified_bytes(root,f)
        if p.exists():
            assert p.read_bytes()==b,('REFUSE_OVERWRITE',str(p))
        else:
            p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
    print('RESTORE_VERIFIED',rec['artifact_id'],len(rec['files']),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='command',required=True)
    q=sub.add_parser('archive');q.add_argument('--archive',required=True)
    q=sub.add_parser('restore');q.add_argument('--archive',required=True);q.add_argument('--artifact',required=True);q.add_argument('--dest',required=True)
    args=p.parse_args()
    if args.command=='archive':archive(args)
    else:restore(args)
