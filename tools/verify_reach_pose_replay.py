"""Replay saved measured corners through native uncertainty code, then audit truth separately.

Does not pretend to re-decode historical images or replay a changed closed loop.
"""
import csv
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'artifacts/reach_pose_uncertainty_20260930'

def rows(p):
    with p.open(newline='') as f:return list(csv.DictReader(f))

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--name',required=True);args=parser.parse_args()
    if not args.name.replace('_','').isalnum():raise ValueError('invalid name')
    out=BASE/'verification'/args.name;out.mkdir(parents=True,exist_ok=False)
    old=ROOT/'artifacts/reach_g4_pilot_20260926/verification/pilot_04/completion_report.json'
    trials=json.loads(old.read_text())['trials']
    # Also preserve the preceding, separately diagnosed counterexamples.
    for base,run,task in (
        ('reach_pipeline_fixed_v2_20260926','reacquisition_smoke_02','T2'),
        ('reach_pipeline_fixed_20260926','pilot_03_mixed_small_queue_T2_01_joint','T2')):
        for session in (ROOT/'artifacts'/base/'runs'/run/'sessions').glob('*'):
            trials.append(dict(id=run,session=str(session),case='historical_'+task))
    evaluations={};inputs={};fixture=[]
    for t in trials:
        session=Path(t['session']);task='T1' if t['case']=='normal_T1' else 'T2'
        truth={r['frame_id']:r for r in rows(session/'capture_evaluation.csv')}
        for r in rows(session/'observations.csv'):
            if float(r['min_side_px'])<20:continue
            uid=t['id']+'_'+r['frame_id'];v=truth[r['frame_id']]
            fixture.append([uid,4 if task=='T1' else 2.8,r['x_m'],r['y_m'],r['yaw_rad'],*[r[k] for k in ('tl_u','tl_v','tr_u','tr_v','br_u','br_v','bl_u','bl_v')]])
            error=math.hypot(float(r['x_m'])-float(v['x_m']),float(r['y_m'])-float(v['y_m']))
            yaw_error=abs(math.remainder(float(r['yaw_rad'])-float(v['yaw_rad']),2*math.pi))
            evaluations[uid]=dict(trial=t['id'],frame_id=r['frame_id'],old_valid=int(r['valid']),old_reason=r['reason'],error_m=error,yaw_error_rad=yaw_error,
                old_allowance_m=float(r['position_error_m']),old_yaw_allowance_rad=float(r['yaw_error_rad']),true_x=float(v['x_m']),true_y=float(v['y_m']),true_yaw=float(v['yaw_rad']))
        for n in ('observations.csv','capture_evaluation.csv'):
            p=session/n;inputs[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
    with (out/'corners_input.csv').open('w',newline='') as f:
        writer=csv.writer(f);writer.writerow(['id','marker_x','x','y','yaw','tl_u','tl_v','tr_u','tr_v','br_u','br_v','bl_u','bl_v']);writer.writerows(fixture)
    exe=BASE/'verification/envelope_01/bin/reach_pose_envelope_probe.exe'
    run=subprocess.run([str(exe),str(out/'corners_input.csv'),str(out/'envelopes.csv')],capture_output=True)
    (out/'stdout.txt').write_bytes(run.stdout);(out/'stderr.txt').write_bytes(run.stderr);run.check_returncode()
    combined=[];old_violations=new_violations=old_accepted=excluded=wide=0;failures=[]
    for b in rows(out/'envelopes.csv'):
        e=evaluations[b['id']];valid=int(b['enclosure_valid']);violation=False
        old_accepted+=e['old_valid']
        old_bad=e['old_valid'] and (e['error_m']>e['old_allowance_m'] or e['yaw_error_rad']>e['old_yaw_allowance_rad'])
        old_violations+=old_bad
        if valid:
            violation=e['error_m']>float(b['position_allowance'])+1e-7 or e['yaw_error_rad']>float(b['yaw_allowance'])+1e-7
            contains=float(b['x_min'])-1e-7<=e['true_x']<=float(b['x_max'])+1e-7 and float(b['y_min'])-1e-7<=e['true_y']<=float(b['y_max'])+1e-7 and float(b['yaw_min'])-1e-7<=e['true_yaw']<=float(b['yaw_max'])+1e-7
            if not contains or violation:failures.append(b['id'])
            new_violations+=violation
            wide+=float(b['position_allowance'])>.25 or float(b['yaw_allowance'])>.3
        else:excluded+=1
        combined.append(dict(id=b['id'],**e,**{k:v for k,v in b.items() if k!='id'},old_violation=bool(old_bad),new_violation=violation))
    with (out/'audit.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(combined[0]));writer.writeheader();writer.writerows(combined)
    result=dict(passed=not failures,scope='saved-corner uncertainty replay, not decoded pixel replay or counterfactual task success',
        inputs=len(fixture),old_accepted=old_accepted,old_accepted_violations=old_violations,new_enclosure_violations=new_violations,
        out_of_domain_rejections=excluded,enclosures_exceeding_controller_thresholds=wide,failed_ids=failures,
        native_test=json.loads(run.stdout),truth_passed_to_native=False)
    (out/'report.json').write_text(json.dumps(result,indent=2));(out/'inputs.json').write_text(json.dumps(inputs,indent=2))
    print(json.dumps(result));return 0 if result['passed'] else 1

if __name__=='__main__':raise SystemExit(main())
