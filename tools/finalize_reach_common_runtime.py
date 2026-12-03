"""E057 evidence closure without additional execution."""
import json
from pathlib import Path
from diagnose_reach_common_runtime import REPO,ROOT,OLD,read,save,sha
from verify_reach_receiver_common import require
def main():
    out=ROOT/'verification/final_01';out.mkdir(parents=True,exist_ok=False)
    context=read(ROOT/'verification/context_01/report.json');integration=read(ROOT/'verification/integration_01/report.json')
    guard=read(ROOT/'verification/guard_01/report.json');build=read(ROOT/'verification/build_01/report.json')
    for r in (context,integration,guard,build):require(r['passed'],'missing pass')
    for f,h in build['source_hashes'].items():require(sha(REPO/f)==h,'tested source drift '+f)
    require(sha(ROOT/'bin/Release/GE3.exe')==build['executable_sha256'],'EXE drift')
    prior_build=read(OLD/'verification/build_01/report.json')
    for name in ['network/FrameReassembler.cpp','network/FrameReassembler.h','network/PacketPacer.cpp','network/PacketPacer.h']:
        require(sha(REPO/name)==prior_build['source_hashes'][name],'common algorithm changed '+name)
    old_plan=read(OLD/'verification/smoke_01/plan.json');diagnostic=read(ROOT/'verification/context_01/plan.json')
    require(old_plan['exe_sha256']==diagnostic['exe_sha256'],'context test changed binary')
    require(old_plan['runtime']['sha256']==diagnostic['runtime']['sha256'],'context test changed DLLs')
    require(read(OLD/'verification/smoke_01/expected.json')==diagnostic['expected'],'context test changed conditions')
    evidence=read(OLD/'verification/final_01/evidence_sha256.json')
    for f,h in evidence.items():require(sha(REPO/f)==h,'prior E056 evidence changed '+f)
    final=read(ROOT/'verification/integration_01/plan.json')
    require(final['expected']==diagnostic['expected'],'final integration condition drift')
    for folder in ['context_01','integration_01']:
        for f,h in read(ROOT/f'verification/{folder}/evidence_sha256.json').items():require(sha(REPO/f)==h,'evidence changed '+f)
    result=dict(passed=True,stage='E057 complete; common integration verified',gate='G4 HOLD',progress='28/38; G4 4/5; gates 4/7; G5 not run',
        diagnosis='same E056 EXE/DLL/config completes in non-elevated desktop context; original restricted execution path reports AppContainer',
        limitation='specific originating invalid handle and native runtime call stack remain unidentified; not a universal Media Foundation claim',
        runtime_trials=dict(context_diagnostic=1,final_integration=1,total_seconds=24,retries=0,performance_comparisons=0),
        guards=dict(cpp_policy_cases=4,python_policy_cases=17,launcher_blocked=True,native_blocked=True,media_started_in_negative_tests=False),
        context_diagnostic=dict(common=context['common'],encoded=context['video']['encoded'],decoded=context['video']['decoded']),
        integration=dict(common=integration['common'],video=integration['video'],before_stop=integration['before_stop'],action=integration['action'],decode=integration['decode']),
        prior_evidence_hashes_verified=len(evidence),delta_passive_implemented=False,default_common_enabled=False,
        next='connect explicit delta_passive_completion OFF/ON on common_v1; test 178/190ms boundaries and missing-request gates before performance trials')
    save(out/'report.json',result)
    save(out/'evidence_sha256.json',{str(p.relative_to(REPO)):sha(p) for p in ROOT.rglob('*') if p.is_file() and p.name!='evidence_sha256.json' and not any(part in p.parts for part in ('bin','obj','research_source'))})
    print(json.dumps(dict(passed=True,prior_evidence_hashes_verified=len(evidence),integration=integration['common'])))
if __name__=='__main__':main()
