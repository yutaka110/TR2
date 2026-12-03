"""E052 one predeclared 12 s connection test, never a performance comparison."""
import argparse,json,subprocess,sys
from pathlib import Path
import run_reach_temporal_study as s
import reach_runtime_bundle as runtime
from verify_reach_flight_metadata import audit,fault_checks
from run_reach_early_pair import extra

ROOT=s.REPO/'artifacts/reach_flight_metadata_20261005'
PARENT=s.REPO/'artifacts/reach_early_pair_20261005/verification/prepared_02'

def main():
    p=argparse.ArgumentParser();p.add_argument('--mode',choices=['run','audit'],required=True);a=p.parse_args()
    out=ROOT/'verification/smoke_01';invocation=ROOT/'runs/smoke_01'
    if a.mode=='run':
        out.mkdir(parents=True,exist_ok=False)
        build=s.read(ROOT/'verification/build_02/report.json');s.require(build['passed'],'build failed')
        for f,h in build['source_hashes'].items():s.require(s.sha(s.REPO/f)==h,'source changed after build: '+f)
        exe=ROOT/'bin/Release/GE3.exe';s.require(s.sha(exe)==build['executable_sha256'],'executable changed')
        parent=s.read(PARENT/'plan.json');s.require(s.sha(PARENT/'plan.json')==(PARENT/'plan.sha256').read_text().strip(),'parent plan hash')
        for f,h in parent['condition_sha256'].items():s.require(s.sha(PARENT/f)==h,'parent condition hash')
        runtime.verify(PARENT/'runtime',parent['runtime']);dll=runtime.stage(PARENT/'runtime',exe.parent)
        model=s.REPO/'artifacts/reach_g4_prediction_20260924/verification/study_02/paths.csv'
        s.require(s.sha(model)==parent['model_sha256'] and s.sha(Path(str(model)+'.cal'))==parent['cal_sha256'],'model hash')
        command=[sys.executable,'-X','utf8',str(s.REPO/'tools/run_reach_g1.py'),'--build-name',ROOT.name,'--name','smoke_01',
            '--stage','command_udp','--task','T2','--duration','12','--timeout','45','--baseline','G4-04','--baseline-lambda','1',
            '--state-feedback','--scheduler-variant','joint','--prediction-model',str(model),'--link-config',str(PARENT/'early_recovery.json'),
            '--budget-config',str(PARENT/'budget.json'),'--packet-trace','--process-priority','above_normal','--precise-wait',
            '--idr-passive-completion','on','--decode-gap-wait-us','80000','--require-capture-for-missing-ack','on',
            '--packet-spacing-rate-bps','3500000','--sender-congestion','on','--idr-transition-guard','on',
            '--validate-feedback','on','--conditional-transition','off','--floor-recheck','on','--retain-inflight','on']
        expected=s.read(PARENT/'early_recheck.requested.json');expected['duration_s']=12;expected['sender_lifetime']={'retain_inflight':True}
        s.save(out/'expected.json',expected)
        plan=dict(scope='12 s one-run integration only; no retries, no task success or comparative performance claim',command=command,
                  duration_s=12,trials=1,exe_sha256=s.sha(exe),runtime=dll,source_sha256=build['source_hashes'],
                  expected_sha256=s.sha(out/'expected.json'),parent_plan_sha256=s.sha(PARENT/'plan.json'),
                  tool_sha256={str(f.relative_to(s.REPO)):s.sha(f) for f in (s.REPO/'tools').glob('*reach*.py')})
        s.save(out/'plan.json',plan);(out/'plan.sha256').write_text(s.sha(out/'plan.json'))
        with (out/'launch.txt').open('wb') as log:r=subprocess.run(command,cwd=s.REPO,stdout=log,stderr=subprocess.STDOUT)
        s.save(out/'execution.json',dict(exit_code=r.returncode))
        s.require(r.returncode==0,'short run failed; retained without retry')
    plan=s.read(out/'plan.json');s.require(s.sha(out/'plan.json')==(out/'plan.sha256').read_text().strip(),'plan hash')
    s.require(s.sha(out/'expected.json')==plan['expected_sha256'],'expected config changed')
    launch=s.read(invocation/'launch.json');s.require(launch['exit_code']==0 and not launch['timed_out'],'launch failed')
    s.require(launch['executable_sha256']==plan['exe_sha256'],'launched executable mismatch');runtime.verify(ROOT/'bin/Release',plan['runtime'])
    sessions=list((invocation/'sessions').iterdir());s.require(len(sessions)==1,'session count');session=sessions[0]
    s.require(s.read(session/'config.effective.json')==s.read(out/'expected.json'),'effective configuration drift')
    result=dict(scope=plan['scope'],session=str(session),lifetime=audit(session),faults=fault_checks(session),
        action=s.action_audit(session),budget=s.budget_audit(session),decode=s.decode_audit(session),state=s.state_audit(session),extra=extra(session))
    result['passed']=True;s.save(out/'report.json',result)
    s.save(out/'evidence_sha256.json',{str(f.relative_to(s.REPO)):s.sha(f) for root in (session,out) for f in root.rglob('*') if f.is_file() and f.name!='evidence_sha256.json'})
    print(json.dumps(dict(passed=True,lifetime=result['lifetime'],faults=result['faults'])))
    return 0

if __name__=='__main__':raise SystemExit(main())
