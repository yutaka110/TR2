"""Explicit post-run audit correction: budget event_us is relative, journals absolute.

The frozen E039 code/plan and both live trials are unchanged. Reaudits E038 wire
evidence as well. A deliberately omitted origin must be rejected by the wire clock.
"""
import json,shutil
from pathlib import Path
import run_reach_order_ack as phase
from verify_reach_closed_loop import read,rows,save
from verify_reach_command import require

def audit_wire(session,origin_delta=0):
    origin=read(session/'ip_budget_summary.json')['origin_us']+origin_delta
    chunks=rows(session/'reassembly_events.csv');encoded={r['frame_id']:r for r in rows(session/'encoded.csv')}
    v3=read(session/'receiver_recovery_model.json')['version']=='capture_recovery_v3'
    approvals={};waits={};guards=[]
    for r in chunks:
        if r['event']=='missing-ack-approved-deadline':
            require(int(r['recovery_deadline_us'])-int(r['event_us'])>12000,'late approval')
            approvals.setdefault(r['frame_id'],[]).append(r)
        if r['event']=='missing-ack-suppressed-deadline':
            require(int(r['recovery_deadline_us'])-int(r['event_us'])<=12000,'early suppression');guards.append(r)
        if r['event']=='idr-passive-wait':waits[r['frame_id']]=int(r['event_us'])
    used=set();offers=[];capture_late=[];dispatch_crossed=[];after_wait=[]
    for r in rows(session/'ip_budget.csv'):
        if r['kind']!='nack':continue
        b=bytes.fromhex(r['wire_hex']);fid=str(int.from_bytes(b[16:20],'big'));offered=origin+int(r['event_us']);send=int.from_bytes(b[24:32],'big')
        require(send<=offered,'wire offered before packet construction: clock origin mismatch')
        age=offered-int(encoded[fid]['capture_us']);offers.append(age)
        if fid in waits and offered>=waits[fid]:after_wait.append(dict(frame_id=fid,offered_us=offered))
        if age>=178000:capture_late.append(dict(frame_id=fid,capture_age_us=age,status=r['status']))
        if v3:
            eligible=[a for a in approvals.get(fid,[]) if int(a['event_us'])<=send and (fid,a['event_us']) not in used]
            require(bool(eligible),'wire missing ACK bypassed shared approval');a=eligible[-1];used.add((fid,a['event_us']))
            require(int.from_bytes(b[52:56],'big')==int(a['missing_chunks']),'approval/wire missing count mismatch')
            if offered>=int(a['recovery_deadline_us'])-12000:dispatch_crossed.append(dict(frame_id=fid,approval_us=a['event_us'],offered_us=offered,deadline_us=a['recovery_deadline_us']))
    return dict(passed=not dispatch_crossed and not after_wait,clock='ip_budget origin_us + relative event_us; other journals absolute',
        gate_suppressions=len(guards),wire_nack_offers=len(offers),approved_wire_offers=len(used),
        dispatch_crossed_cutoff=dispatch_crossed,offers_at_or_after_capture_cutoff=capture_late,
        nacks_after_passive_wait=after_wait,max_capture_age_us=max(offers,default=0),
        scope='received-header/provisional deadline approval; offline capture cutoff differences listed separately')

def main():
    study=phase.study;study.ROOT=phase.ROOT;out=phase.ROOT/'verification/small_01';correction=phase.ROOT/'verification/audit_correction_01';correction.mkdir(exist_ok=False)
    evidence=dict(reason='Original finalizer compared relative budget event_us with absolute recovery clocks and failed before producing a final report. Correct by adding ip_budget_summary.origin_us.',
        changed_native_code=False,new_native_runs=0,negative_clock_tests=0,cases=[],input_sha256={str(Path(__file__).resolve()):study.sha(Path(__file__))})
    for root,name in ((study.REPO/'artifacts/reach_passive_live_20261004','paired_01'),(phase.ROOT,'small_01')):
        source=root/'verification'/name/'report.json';evidence['input_sha256'][str(source)]=study.sha(source)
        for t in read(source)['trials']:
            s=Path(t['session']);a=audit_wire(s);require(a['passed'],'wire deadline check failed')
            try:audit_wire(s,-read(s/'ip_budget_summary.json')['origin_us'])
            except AssertionError:evidence['negative_clock_tests']+=1
            else:raise AssertionError('missing clock origin was accepted')
            evidence['cases'].append(dict(study=root.name,id=t['id'],**a))
            for name in ('ip_budget.csv','ip_budget_summary.json','reassembly_events.csv','encoded.csv','receiver_recovery_model.json'):
                evidence['input_sha256'][str(s/name)]=study.sha(s/name)
    save(correction/'report.json',evidence);shutil.copyfile(Path(__file__),correction/Path(__file__).name)
    # Keep the failed finalization marker; do not overwrite original frozen code.
    failed=out/'final'
    if failed.exists():
        require(not list(failed.iterdir()),'nonempty final output exists')
        failed.rename(out/'final_failed_01')
        save(out/'final_failed_01/reason.json',dict(error='relative budget timestamps compared with absolute recovery timestamps',replacement='final',native_trials_repeated=0))
    phase.audit_wire=audit_wire
    status=phase.finalize(out)
    final=out/'final';save(final/'audit_revision.json',dict(version=2,correction_report=str(correction/'report.json'),sha256=study.sha(correction/'report.json'),script_sha256=study.sha(Path(__file__))))
    save(final/'evidence.json',{p.name:study.sha(p) for p in final.iterdir() if p.is_file() and p.name!='evidence.json'})
    print(json.dumps(dict(corrected_wire_cases=len(evidence['cases']),negative_clock_tests=evidence['negative_clock_tests'],new_native_runs=0)))
    return status

if __name__=='__main__':raise SystemExit(main())
