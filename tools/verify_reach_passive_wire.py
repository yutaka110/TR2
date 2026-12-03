"""Post-run corroboration using every offered wire NACK, including last-chunk ACKs.

No native runs. Keeps the predeclared study result unchanged. This is observational,
not a proof that all ACK-generation paths enforce the passive cutoff.
"""
import argparse
import hashlib
import json
from pathlib import Path
from verify_reach_closed_loop import read,rows,save


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def audit(study):
    source=Path(__file__).resolve();report=read(study/'report.json')
    result=dict(passed=True,native_trials_added=0,scope='post-run raw wire corroboration',trials=[],
        limitation='Periodic NACK cutoff is guarded. The preexisting incomplete LastChunk ACK path is not globally suppressed by this comparison setting; no late wire NACK was observed in these trials.',
        input_sha256={str(source):sha(source),str(study/'report.json'):sha(study/'report.json')})
    for t in report['trials']:
        s=Path(t['session']);waits={r['frame_id']:int(r['event_us']) for r in rows(s/'reassembly_events.csv') if r['event']=='idr-passive-wait'}
        late=[];offered=0
        for r in rows(s/'ip_budget.csv'):
            b=bytes.fromhex(r['wire_hex'])
            if b[:4]!=b'RNVP' or len(b)<56 or b[5]!=1 or int.from_bytes(b[52:56],'big')==0:continue
            offered+=1;fid=str(int.from_bytes(b[16:20],'big'))
            if fid in waits and int(r['event_us'])>=waits[fid]:
                late.append(dict(frame_id=fid,event_us=r['event_us'],status=r['status']))
        result['trials'].append(dict(id=t['id'],waited_idrs=len(waits),all_offered_wire_nacks=offered,nacks_after_wait=late))
        result['passed'] &= not late
        for f in ('ip_budget.csv','reassembly_events.csv'):result['input_sha256'][str(s/f)]=sha(s/f)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--study',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=False);r=audit(a.study)
    save(a.output/'report.json',r);print(json.dumps({k:v for k,v in r.items() if k!='input_sha256'}))
    raise SystemExit(0 if r['passed'] else 1)
