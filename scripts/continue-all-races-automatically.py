#!/usr/bin/env python3
"""Continue once from the already-running annual recovery. No partial-data search.
Retry only outstanding races, bounded by progress and source access. Persist a final audit.
"""
import json,os,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'all-race-72-research';OUT.mkdir(exist_ok=True)
BASE=ROOT/'recovery-base'
CASH=ROOT/'recovered-cash'
def command(*args,env=None):
    subprocess.run(args,cwd=ROOT,env=env,check=True)
def prepare():
    command(sys.executable,'-u','scripts/prepare-all-races-cash-recovery.py')
    return json.loads((BASE/'recovery-manifest.json').read_text())
def run():
    report=prepare()
    passes=[]
    # No repeated full data retrieval: every pass prepares a new exact missing set.
    # Stop on official access limits or no progress, not on model-return preference.
    for attempt in range(1,4):
        before=report['targets']
        if not before:break
        print('CONTINUATION_MISSING_ONLY',attempt,before,flush=True)
        for year in range(2026,2015,-1):
            targets=json.loads((BASE/f'targets-{year}.json').read_text())
            if not targets:continue
            summary=CASH/f'recovery-{year}-summary.json'
            if summary.exists() and json.loads(summary.read_text()).get('sourceAccessLimit'):
                print('OFFICIAL_ACCESS_LIMIT_NOT_RETRIED',year,flush=True);continue
            command('npx','--no-install','tsx','scripts/recover-all-races-cash.mts',env={**os.environ,'RECOVERY_YEAR':str(year)})
        report=prepare()
        after=report['targets']
        passes.append({'pass':attempt,'before':before,'after':after})
        (OUT/'automatic-continuation.json').write_text(json.dumps({'passes':passes,'remaining':after,'model_started':False},indent=2))
        if after>=before:break
    # Exact audit inside discovery script is an independent hard gate; if a race
    # or market is missing, it saves the gap list and returns without searching.
    command(sys.executable,'-u','scripts/research-all-races-72-discovery.py')
    audit=json.loads((OUT/'data-completeness-gate.json').read_text())
    result=OUT/'all-race-search.json'
    final={'passes':passes,'remaining_manifest':report['targets'],'model_started':audit['model_search_authorized'],
           'model_completed':result.exists() and json.loads(result.read_text()).get('model_search_completed',False),
           'qualifying_count':json.loads(result.read_text()).get('qualifying_count',0) if result.exists() else None,
           'production_modified':False,'wagers_placed':False}
    (OUT/'automatic-continuation.json').write_text(json.dumps(final,indent=2))
    print('AUTOMATIC_CONTINUATION_FINAL',json.dumps(final),flush=True)
    if not final['model_completed']:sys.exit(2)
if __name__=='__main__':run()
