"""E058 final guarded build: one 12 s integration, no performance comparison."""
import argparse,json,subprocess,sys
from pathlib import Path
from diagnose_reach_common_runtime import REPO,OLD,sha,save,read
ROOT=REPO/"artifacts/reach_delta_passive_20261016"
from verify_reach_delta_passive import audit as passive_audit,self_test as passive_self_test
import run_reach_temporal_study as s
import reach_runtime_bundle as runtime
from reach_execution_context import read_context,validate_stage
from verify_reach_receiver_common import audit,fault_checks
def main():
    p=argparse.ArgumentParser();p.add_argument('--mode',choices=['run','audit'],required=True);a=p.parse_args()
    out=ROOT/'verification/integration_01';inv=ROOT/'runs/integration_01'
    if a.mode=='run':
        out.mkdir(parents=True,exist_ok=False);c=read_context();validate_stage('command_udp',c)
        build=read(ROOT/'verification/build_01/report.json');s.require(build['passed'],'build failed')
        for f,h in build['source_hashes'].items():s.require(sha(REPO/f)==h,'source drift '+f)
        exe=ROOT/'bin/Release/GE3.exe';s.require(sha(exe)==build['executable_sha256'],'EXE drift')
        old=read(OLD/'verification/smoke_01/plan.json');s.require(sha(OLD/'verification/smoke_01/plan.json')==(OLD/'verification/smoke_01/plan.sha256').read_text().strip(),'old plan seal')
        runtime.verify(OLD/'bin/Release',old['runtime']);dll=runtime.stage(OLD/'bin/Release',exe.parent)
        cmd=list(old['command']);cmd[0]=sys.executable;cmd[cmd.index('--name')+1]='integration_01';cmd[cmd.index('--build-name')+1]=ROOT.name
        cmd+=['--delta-passive-completion','on']
        # Conditions are still those sealed for the context diagnostic.
        parent=REPO/'artifacts/reach_early_pair_20261005/verification/prepared_02';parent_plan=read(parent/'plan.json')
        for f,h in parent_plan['condition_sha256'].items():s.require(sha(parent/f)==h,'condition drift '+f)
        model=Path(cmd[cmd.index('--prediction-model')+1]);s.require(sha(model)==parent_plan['model_sha256'] and sha(Path(str(model)+'.cal'))==parent_plan['cal_sha256'],'model drift')
        expected=read(OLD/'verification/smoke_01/expected.json');expected['receiver_recovery']['delta_passive_completion']=True
        plan=dict(scope='E058 ON integration; 12 s once; no OFF/ON performance comparison',command=cmd,
                  context=c,exe_sha256=sha(exe),runtime=dll,expected=expected,
                  source_hashes=build['source_hashes'],trials=1,retry=False,
                  tool_hashes={str(f.relative_to(REPO)):sha(f) for f in (REPO/'tools').glob('*reach*.py')})
        save(out/'plan.json',plan);(out/'plan.sha256').write_text(sha(out/'plan.json'))
        with (out/'launch.txt').open('wb') as log:r=subprocess.run(cmd,cwd=REPO,stdout=log,stderr=subprocess.STDOUT)
        save(out/'execution.json',dict(exit_code=r.returncode));s.require(r.returncode==0,'integration failed; no retry')
    plan=read(out/'plan.json');s.require(sha(out/'plan.json')==(out/'plan.sha256').read_text().strip(),'plan seal')
    launch=read(inv/'launch.json');s.require(launch['exit_code']==0 and not launch['timed_out'],'launch invalid')
    s.require(launch['executable_sha256']==plan['exe_sha256'],'launched EXE drift');runtime.verify(ROOT/'bin/Release',plan['runtime'])
    sessions=list((inv/'sessions').iterdir());s.require(len(sessions)==1,'session count');session=sessions[0]
    s.require(read(session/'config.effective.json')==plan['expected'],'effective config drift')
    context=read(session/'execution_context.json');s.require(context['video_supported'] and not context['app_container'] and context['query_error']==0,'native preflight')
    video=read(session/'robot_video_summary.json');s.require(video['validation_passed'] and video['captured']==360 and video['encoded']==360 and video['decoded']>0,'video output incomplete')
    before=read(session/'pipeline_before_stop.json');s.require(before['encoded']==360 and before['pacer_sent']>0 and before['reassembled']>0 and before['decoded']>0,'pre-stop stage counts')
    s.require(read(session/'pipeline_checkpoint.json')['stage']=='stopped','shutdown incomplete')
    passive=passive_audit(session);s.require(passive['passive_entries']>0,'passive path not exercised; no retry')
    for f in ('receiver_recovery_model.json','receiver_comparison_model.json'):s.require(read(session/f)['delta_passive_completion'] is True,'model flag drift')
    result=dict(passed=True,passive=passive,passive_auditor_tests=passive_self_test(),scope=plan['scope'],session=str(session),context=context,common=audit(session),faults=fault_checks(session),video=video,
                action=s.action_audit(session),budget=s.budget_audit(session),decode=s.decode_audit(session),state=s.state_audit(session),before_stop=before)
    save(out/'report.json',result);save(out/'evidence_sha256.json',{str(f.relative_to(REPO)):sha(f) for folder in (session,out) for f in folder.rglob('*') if f.is_file() and f.name!='evidence_sha256.json'})
    print(json.dumps(dict(passed=True,common=result['common'],passive=passive,before_stop=before)))
if __name__=='__main__':main()
