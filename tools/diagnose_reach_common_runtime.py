"""E057: sealed E056 binary, one 12 s context diagnostic, then saved-log audit."""
import argparse,ctypes,json,subprocess,sys,hashlib
from ctypes import wintypes as w
from pathlib import Path
import run_reach_temporal_study as study
from verify_reach_receiver_common import audit,fault_checks
import reach_runtime_bundle as runtime
REPO=Path(__file__).resolve().parents[1]
OLD=REPO/'artifacts/reach_receiver_common_20261016'
ROOT=REPO/'artifacts/reach_common_runtime_20261016'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def context():
    kernel=ctypes.WinDLL('kernel32',use_last_error=True);adv=ctypes.WinDLL('advapi32',use_last_error=True)
    kernel.GetCurrentProcess.restype=w.HANDLE
    kernel.CloseHandle.argtypes=[w.HANDLE]
    adv.OpenProcessToken.argtypes=[w.HANDLE,w.DWORD,ctypes.POINTER(w.HANDLE)]
    adv.GetTokenInformation.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD)]
    adv.IsTokenRestricted.argtypes=[w.HANDLE];adv.IsTokenRestricted.restype=w.BOOL
    token=w.HANDLE();study.require(adv.OpenProcessToken(kernel.GetCurrentProcess(),8,ctypes.byref(token)),'OpenProcessToken failed')
    try:
        result={'is_restricted':bool(adv.IsTokenRestricted(token))}
        for name,kind in [('is_app_container',29),('is_elevated',20),('elevation_type',18)]:
            value=w.DWORD();size=w.DWORD()
            study.require(adv.GetTokenInformation(token,kind,ctypes.byref(value),4,ctypes.byref(size)),name+' query failed')
            result[name]=value.value
        return result
    finally:kernel.CloseHandle(token)
def main():
    p=argparse.ArgumentParser();p.add_argument('--mode',choices=['context','run','audit'],required=True);a=p.parse_args()
    out=ROOT/'verification/context_01';inv=OLD/'runs/context_01'
    if a.mode=='context':
        target=ROOT/'verification/restricted_context.json';study.require(not target.exists(),'context already saved');save(target,context());print(read(target));return
    if a.mode=='run':
        out.mkdir(parents=True,exist_ok=False)
        old=read(OLD/'verification/smoke_01/plan.json');study.require(sha(OLD/'verification/smoke_01/plan.json')==(OLD/'verification/smoke_01/plan.sha256').read_text().strip(),'old plan seal')
        for f,h in old['source_sha256'].items():study.require(sha(REPO/f)==h,'C++ source drift '+f)
        exe=OLD/'bin/Release/GE3.exe';study.require(sha(exe)==old['exe_sha256'],'EXE drift');runtime.verify(exe.parent,old['runtime'])
        cmd=list(old['command']);cmd[0]=sys.executable;cmd[cmd.index('--name')+1]='context_01'
        plan=dict(scope='E057 diagnostic, same EXE/DLL/config as failed E056; execution context changed; not performance comparison',
                  command=cmd,trials=1,duration_s=12,retry=False,context=context(),exe_sha256=sha(exe),
                  old_plan_sha256=sha(OLD/'verification/smoke_01/plan.json'),expected=read(OLD/'verification/smoke_01/expected.json'),runtime=old['runtime'])
        study.require(not plan['context']['is_restricted'] and not plan['context']['is_app_container'],'full app diagnostic requires ordinary user token')
        save(out/'plan.json',plan);(out/'plan.sha256').write_text(sha(out/'plan.json'))
        with (out/'launch.txt').open('wb') as log:r=subprocess.run(cmd,cwd=REPO,stdout=log,stderr=subprocess.STDOUT)
        save(out/'execution.json',dict(exit_code=r.returncode));study.require(r.returncode==0,'context diagnostic failed; stop, no retry')
    plan=read(out/'plan.json');study.require(sha(out/'plan.json')==(out/'plan.sha256').read_text().strip(),'plan seal')
    launch=read(inv/'launch.json');study.require(launch['exit_code']==0 and not launch['timed_out'],'invalid launch')
    study.require(launch['executable_sha256']==plan['exe_sha256'],'launched EXE drift');runtime.verify(OLD/'bin/Release',plan['runtime'])
    sessions=list((inv/'sessions').iterdir());study.require(len(sessions)==1,'session count');session=sessions[0]
    study.require(read(session/'config.effective.json')==plan['expected'],'effective config drift')
    result=dict(passed=True,scope=plan['scope'],session=str(session),context=plan['context'],common=audit(session),faults=fault_checks(session),
        video=read(session/'robot_video_summary.json'),action=study.action_audit(session),budget=study.budget_audit(session),decode=study.decode_audit(session),state=study.state_audit(session))
    save(out/'report.json',result);save(out/'evidence_sha256.json',{str(f.relative_to(REPO)):sha(f) for folder in (session,out) for f in folder.rglob('*') if f.is_file() and f.name!='evidence_sha256.json'})
    print(json.dumps(dict(passed=True,common=result['common'],video=result['video']),ensure_ascii=False))
if __name__=='__main__':main()
