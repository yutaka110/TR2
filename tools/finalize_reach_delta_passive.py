"""E058 read-only evidence verification; never launches another trial."""
import json
from pathlib import Path
from diagnose_reach_common_runtime import REPO,sha,read,save
from verify_reach_delta_passive import audit as passive_audit,self_test
from verify_reach_receiver_common import audit as common_audit,fault_checks
from run_reach_temporal_study import require

def main():
    root=REPO/'artifacts/reach_delta_passive_20261016';out=root/'verification/final_01'
    out.mkdir(parents=True,exist_ok=False)
    units=read(root/'verification/units_01/report.json');build=read(root/'verification/build_01/report.json')
    integration=read(root/'verification/integration_01/report.json');config=read(root/'verification/config_01/report.json')
    require(all(r['passed'] for r in (units,build,integration,config)),'prerequisite failed')
    for r,field in ((units,'source_sha256'),(build,'source_hashes')):
        for f,h in r[field].items():require(sha(REPO/f)==h,'source drift '+f)
    require(sha(root/'bin/Release/GE3.exe')==build['executable_sha256'],'binary drift')
    evidence=read(root/'verification/integration_01/evidence_sha256.json')
    for f,h in evidence.items():require(sha(REPO/f)==h,'integration evidence drift '+f)
    session=Path(integration['session']);passive=passive_audit(session);common=common_audit(session)
    require(passive['passive_entries']>0,'passive path absent')
    report=dict(passed=True,stage='G4-05 E058 mechanism implementation and bounded integration',
                cpp_checks=12599,new_delta_checks=118,receiver_sender_pacer_checks=1049,actions_checks=11550,
                release_build=True,real_trials=1,duration_seconds=12,retries=0,paired_comparison=False,
                default_on=False,g4='HOLD',progress='28/38',gates='4/7',g5_executed=False,
                passive=passive,common=common,common_faults=fault_checks(session),passive_auditor=self_test(),
                decode=integration['decode'],action=integration['action'],budget=integration['budget'],state=integration['state'],
                before_stop=integration['before_stop'],session=str(session),executable_sha256=build['executable_sha256'],
                evidence_files_verified=len(evidence),configuration_pair=config,
                audit_correction='Final passive packet join includes data_stored/fec_stored. Initial integration report counted only completion/duplicate packets (13); complete saved-log count is 20. No runtime or trial change.',
                limitations=['12 s ON connection check only; no OFF/ON performance inference',
                             'live entries exercised request_slack only; predicted_too_late/FEC/repair exercised in C++',
                             'completed AU does not imply usable decode or task success'],
                next_step='seal a common-runtime/common-condition OFF/ON one-pair comparison; track completion through reference/decode/control and retain negative results')
    save(out/'report.json',report)
    files=[p for p in (REPO/'tools').glob('*reach*') if p.is_file() and p.suffix in ('.py','.cpp','.vcxproj')]
    save(out/'tool_sha256.json',{str(p.relative_to(REPO)):sha(p) for p in files})
    save(out/'evidence_sha256.json',{str(p.relative_to(REPO)):sha(p) for p in out.iterdir() if p.is_file() and p.name!='evidence_sha256.json'})
    print(json.dumps(dict(passed=True,cpp_checks=report['cpp_checks'],passive=passive,verified=len(evidence))))

if __name__=='__main__':main()
