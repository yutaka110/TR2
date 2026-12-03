"""Retrospective pixel-corner errors. Evaluation truth never enters recognition."""
import csv
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'artifacts/reach_pose_uncertainty_20260930/diagnosis_01'

def main():
    OUT.mkdir(parents=True, exist_ok=False)
    prior=ROOT/'artifacts/reach_g4_pilot_20260926/verification/pilot_04/completion_report.json'
    report=json.loads(prior.read_text())
    f=640/(2*math.tan(math.radians(35)))
    errors=[]; counts={}; sources={}; output=[]
    for t in report['trials']:
        session=Path(t['session']); task='T1' if t['case']=='normal_T1' else 'T2'
        with (session/'capture_evaluation.csv').open() as stream:
            truth={r['frame_id']:r for r in csv.DictReader(stream)}
        with (session/'observations.csv').open() as stream:
            for r in csv.DictReader(stream):
                if float(r['min_side_px'])<20:continue
                v=truth[r['frame_id']]; x,y,a=(float(v[k]) for k in ('x_m','y_m','yaw_rad'))
                s,c=math.sin(a),math.cos(a); target=4 if task=='T1' else 2.8
                px=s*(target-x)+c*y; z=c*(target-x)-s*y-.1
                residuals=[]
                for i,label in enumerate(('tl','tr','br','bl')):
                    mx=-.12 if i in (0,3) else .12; my=-.12 if i<2 else .12
                    denominator=z-s*mx
                    u=320+f*(px+c*mx)/denominator; vv=180+f*my/denominator
                    residuals.extend((abs(float(r[label+'_u'])-u),abs(float(r[label+'_v'])-vv)))
                maximum=max(residuals);errors.append(maximum)
                output.append(dict(trial=t['id'], task=task, frame_id=r['frame_id'],valid=r['valid'], reason=r['reason'],max_corner_axis_error_px=maximum))
                counts[r['reason']]=counts.get(r['reason'],0)+1
        for n in ('observations.csv','capture_evaluation.csv'):
            p=session/n;sources[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
    errors.sort()
    result=dict(scope='retrospective development data, not holdout; saved corners only, no historical decoded images',
        observations=len(errors), corner_axis_error_quantiles={str(q):errors[min(len(errors)-1,int(q*len(errors)))] for q in (.5,.9,.95,.99,.999,1)},
        above={str(e):sum(x>e for x in errors) for e in (.05,.1,.25,.5,1)}, reasons=counts)
    (OUT/'report.json').write_text(json.dumps(result,indent=2))
    (OUT/'inputs.json').write_text(json.dumps(sources,indent=2))
    with (OUT/'corner_errors.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(output[0]));writer.writeheader();writer.writerows(output)
    before=OUT/'source_before';before.mkdir()
    for p in (ROOT/'research').glob('Reach*'):
        if p.is_file():(before/p.name).write_bytes(p.read_bytes())
    print(json.dumps(result))

if __name__=='__main__':main()
