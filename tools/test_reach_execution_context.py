"""E057 rejected startup tests. No camera, encoder, network trial or robot starts."""
import json,os,subprocess,sys
from diagnose_reach_common_runtime import REPO,ROOT,OLD,read,save
from reach_execution_context import read_context,validate_stage
def check(ok,why):
    if not ok:raise AssertionError(why)
def main():
    out=ROOT/'verification/guard_01';out.mkdir(parents=True,exist_ok=False)
    actual=read_context();check(actual['app_container'],'this test must run in AppContainer')
    cases=[]
    for stage in ['foundation','robot_video','visual_control','command_udp']:
        for app,error in [(False,0),(True,0),(False,5),(True,5)]:
            expected=stage=='foundation' or (not app and not error)
            try:validate_stage(stage,{'app_container':app,'query_error':error});allowed=True
            except ValueError:allowed=False
            check(allowed==expected,'policy matrix');cases.append(dict(stage=stage,app_container=app,query_error=error,allowed=allowed))
    try:validate_stage('robot_video',{})
    except ValueError:pass
    else:raise AssertionError('missing token evidence accepted')
    probe=subprocess.run([str(ROOT/'verification/build_01/bin/reach_context_tests.exe')],capture_output=True,text=True,timeout=5)
    check(probe.returncode==0,'native token probe failed');native=json.loads(probe.stdout)
    check(native['app_container'] and not native['video_supported'] and native['query_error']==0,'native token mismatch')
    cmd=[sys.executable,str(REPO/'tools/run_reach_g1.py'),'--build-name',ROOT.name,'--name','guard_launcher_01','--stage','robot_video']
    result=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',timeout=10)
    save(out/'launcher_result.json',dict(command=cmd,exit_code=result.returncode,stdout=result.stdout,stderr=result.stderr))
    inv=ROOT/'runs/guard_launcher_01';failure=read(inv/'preflight_failure.json')
    check(result.returncode==2 and not failure['process_created'] and not (inv/'sessions').exists(),'launcher started unsupported video')
    # Invoke the binary directly to prove the C++ guard cannot be bypassed by omitting the launcher.
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(('RNVP_','TR2_NETWORK_','TR2_REACH_','TR2_RESEARCH_'))}
    env.update(TR2_RESEARCH_MODE='reach_rt',TR2_REACH_HEADLESS='1',
               TR2_REACH_CONFIG=str(OLD/'verification/smoke_01/expected.json'),TR2_REACH_OUTPUT_ROOT=str(out/'native_sessions'))
    result=subprocess.run([str(ROOT/'bin/Release/GE3.exe')],cwd=ROOT,capture_output=True,env=env,timeout=10)
    save(out/'native_result.json',dict(exit_code=result.returncode,stdout=result.stdout.decode('utf-8',errors='replace'),stderr=result.stderr.decode('utf-8',errors='replace')))
    sessions=list((out/'native_sessions').iterdir());check(len(sessions)==1,'native session count');session=sessions[0]
    summary=read(session/'summary.json');context=read(session/'execution_context.json')
    check(result.returncode==2 and summary['status']=='invalid' and 'AppContainer' in summary['reason'],'native guard failed')
    check(context['app_container'] and not context['video_supported'],'native guard evidence')
    check(all(v==0 for v in summary['clock_tick_counts'].values()) and not (session/'receiver_common.csv').exists(),'native guard started media')
    report=dict(passed=True,python_policy_cases=17,cpp_policy_cases=4,actual_context=actual,native_probe=native,
                launcher_process_created=False,native_exit_code=2,native_summary=summary,trial_started=False,cases=cases)
    save(out/'report.json',report);print(json.dumps(dict(passed=True,python_cases=17,cpp_cases=4,trial_started=False)))
if __name__=='__main__':main()
