"""Six targeted runs, reusing frozen E035 conditions. Never retry a failed run."""
import argparse,json,shutil
from pathlib import Path
import run_reach_temporal_study as study

def main():
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','run']);p.add_argument('--name',default='targeted_02');p.add_argument('--build-report',default='build_02');a=p.parse_args()
    assert a.name.replace('_','').isalnum()
    previous=study.ROOT/'verification/matrix_01';study.ROOT=study.REPO/'artifacts/reach_recovery_20261003'
    out=study.ROOT/'verification'/a.name
    if a.mode=='run':return study.run(out)
    out.mkdir(parents=True,exist_ok=False)
    old=study.read(previous/'plan.json');build=study.read(study.ROOT/'verification'/a.build_report/'report.json');assert build['passed']
    sources=dict(build['source_hashes'])
    for f,h in sources.items():assert study.sha(study.REPO/f)==h,f
    for f in (study.REPO/'tools').glob('*.py'):sources[f.relative_to(study.REPO).as_posix()]=study.sha(f)
    for f in ('tools/test_reach_recovery.cpp','tools/reach_recovery_tests.vcxproj'):sources[f]=study.sha(study.REPO/f)
    for f in old['condition_sha256']:
        dest=out/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(previous/f,dest)
    blocks=[b for b in old['blocks'] if b['id'] in ('normal_T2_1_1','mixed_T2','delayed_T2')]
    assert sum(len(b['modes']) for b in blocks)==6
    plan=dict(created=study.now(),scope='targeted common receiver correction; exploratory engineering check, not statistical superiority',
        blocks=blocks,trials=6,duration_s=60,source_sha256=sources,condition_sha256=old['condition_sha256'],
        exe_sha256=study.sha(study.ROOT/'bin/Release/GE3.exe'),model_sha256=old['model_sha256'],cal_sha256=old['cal_sha256'],
        previous_plan_sha256=study.sha(previous/'plan.json'),
        acceptance='all causal/budget/coverage audits; normal T2 task success; delayed/mixed task results reported separately; no replacement',
        failure_policy='finish current block then stop on audit/native failure; retain all outcomes',
        changes='190ms capture-relative reassembly window, 20ms gap-only reorder wait; control age 200ms and two-image gate unchanged',
        excluded='software encoder, all 18 poses, repeated efficacy trials; not needed for this local correction')
    study.save(out/'plan.json',plan);(out/'plan.sha256').write_text(study.sha(out/'plan.json'))
    shutil.copyfile(study.ROOT/'bin/Release/GE3.exe',out/'GE3.frozen.exe')
    for f in sources:
        dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(study.REPO/f,dest)
    print(json.dumps({'prepared':str(out),'trials':6,'plan_sha256':study.sha(out/'plan.json')}));return 0

if __name__=='__main__':raise SystemExit(main())
