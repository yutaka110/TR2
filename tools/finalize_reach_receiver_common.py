"""Freeze E056 evidence, keeping the failed app integration separate from component success."""
import json,hashlib
from pathlib import Path
from verify_reach_receiver_common import audit,fault_checks,self_test,require
REPO=Path(__file__).resolve().parents[1]
ROOT=REPO/'artifacts/reach_receiver_common_20261016'
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def main():
    out=ROOT/'verification/final_01';out.mkdir(exist_ok=False)
    build=read(ROOT/'verification/build_01/report.json');units=read(ROOT/'verification/units_03/report.json')
    require(build['passed'] and units['passed'],'build/unit failure')
    for report,field in ((build,'source_hashes'),(units,'source_sha256')):
        for f,h in report[field].items():require(sha(REPO/f)==h,'tested source drift: '+f)
    require(sha(ROOT/'bin/Release/GE3.exe')==build['executable_sha256'],'EXE drift')
    components=ROOT/'verification/units_03/evidence/common_components'
    component=dict(scope='actual C++ receiver/pacer component events; deterministic receiver clock; not full application',
                   audit=audit(components),faults=fault_checks(components));save(out/'component_audit.json',component)
    save(out/'auditor_self_test.json',self_test())
    launch=read(ROOT/'runs/smoke_01/launch.json');session=ROOT/'runs/smoke_01/sessions/D9EF21BD-D7D3-4EFB-A88B-88AD59C870BD'
    checkpoint=read(session/'pipeline_checkpoint.json');uplink=read(session/'uplink_link_summary.json')
    require(launch['exit_code']==0xc0000008 and not launch['timed_out'] and launch['session_summary'] is None,'unexpected integration result')
    integration=dict(passed=False,attempts=1,duration_s=12,retries=0,exit_code_hex='0xC0000008',last_checkpoint=checkpoint,
                     uplink_offered_packets=uplink['offered_packets'],common_journal_bytes=(session/'receiver_common.csv').stat().st_size,
                     pacer_journal_bytes=(session/'pacer_outcomes.csv').stat().st_size,
                     cause='unresolved; Windows report identifies ntdll.dll invalid handle, not the originating handle/stack',
                     status='invalid, no end-to-end audit or performance claim')
    save(out/'integration_failure.json',integration)
    result=dict(implementation='implemented',component_passed=True,integration_passed=False,
                cpp_checks=dict(actions=11550,receiver_sender_pacer=931,new_receiver=80,new_pacer=528,total=12481),
                component_audit=component,integration=integration,default_enabled=False,delta_passive_implemented=False,
                gate='G4 HOLD',progress='28/38; G4 4/5; gates 4/7; G5 not run',
                next='diagnose zero video output and invalid handle at shutdown; complete common integration before delta passive flag')
    save(out/'report.json',result)
    save(out/'evidence_sha256.json',{str(p.relative_to(REPO)):sha(p) for p in ROOT.rglob('*') if p.is_file() and p.name!='evidence_sha256.json' and not any(x in p.parts for x in ('bin','obj','research_source'))})
    print(json.dumps(dict(component_passed=True,integration_passed=False,component=component['audit']),ensure_ascii=False))
if __name__=='__main__':main()
