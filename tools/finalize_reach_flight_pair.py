"""Read-only E053 postflight: seal verification and same-run frame attribution."""
import json
from collections import Counter,defaultdict
from pathlib import Path
import run_reach_flight_pair as pair
s=pair.s

def inspect(trial):
    session=Path(trial['session']);wire=s.rows(session/'action_wire.csv');encoded={r['frame_id']:r for r in s.rows(session/'encoded.csv')}
    inserted=[r for r in s.rows(session/'action_events.csv') if r['event']=='defer'];entry={r['frame_id']:r for r in inserted}
    decode=s.rows(session/'decode_events.csv');origin=s.read(session/'ip_budget_summary.json')['origin_us']
    events=defaultdict(set)
    for r in decode:events[r['event']].add(r['frame_id'])
    detail=[]
    for w in wire:
        if w['status']!='metadata_unavailable' or w['kind']=='retransmission':continue
        fid=w['frame_id'];at=int(w['event_us']);cap=int(encoded[fid]['capture_us']);e=entry[fid]
        later=[r for r in inserted if int(e['event_us'])<int(r['event_us'])<at]
        same=e['generation']==w['active_generation'] and all(r['generation']==e['generation'] for r in later)
        detail.append(dict(frame=int(fid),kind=w['kind'],chunk=int(w['chunk_index']),at_s=(at-origin)/1e6,age_ms=(at-cap)/1000,
            same_generation=same,newer_insertions=len(later),within_200ms=0<=at-cap<200000,
            strict_four_frame_witness=same and len(later)>=4 and 0<=at-cap<200000,
            reassembled_in_same_run=fid in events['reassembled'],decoded_in_same_run=fid in events['decoded_output']))
    result=dict(id=trial['id'],original_rejection_details=detail,
        before_deadline_same_generation_four_newer_packets=sum(r['strict_four_frame_witness'] for r in detail),
        original_rejection_classes=dict(Counter(r['kind'] for r in detail)))
    if trial['id']=='on':
        flight=s.rows(session/'flight_metadata.csv');retained={r['frame_id'] for r in flight if r['detail']=='retained'}
        lookup={(r['event_us'],r['frame_id'],r['chunk_index'],r['kind']):r for r in wire}
        sent=[lookup[(r['wire_event_us'],r['frame_id'],r['chunk_index'],r['kind'])] for r in flight if r['event']=='use' and r['detail']=='sent']
        data={r['frame_id'] for r in sent if r['kind']!='fec'}
        result['retained']=dict(images=len(retained),sent_packets=len(sent),sent_classes=dict(Counter(r['kind'] for r in sent)),
            original_data_frames=len(data),original_data_frame_ids=sorted(map(int,data)),
            original_data_frames_reassembled=len(data&events['reassembled']),original_data_frames_decoded=len(data&events['decoded_output']),
            original_data_frames_control_used=len(data&events['control_used']),
            all_retained_frames_decoded=len(retained&events['decoded_output']),
            caveat='Same-run joins only; decoding may precede trailing FEC. Does not identify frames rescued relative to OFF.')
    return result

def main():
    out=pair.ROOT/'verification/paired_01';pair.verify(out);evidence=s.read(out/'evidence.json');checked=0
    for file,h in evidence['inputs'].items():s.require(s.sha(Path(file))==h,'changed session evidence');checked+=1
    for file,h in evidence['outputs'].items():s.require(s.sha(out/file)==h,'changed output evidence');checked+=1
    report=s.read(out/'report.json');s.require(report['passed'],'pair not valid')
    for t in report['trials']:
        invocation=Path(t['session']).parent.parent;launch=s.read(invocation/'launch.json')
        s.require(launch['executable_sha256']==s.read(out/'plan.json')['exe_sha256'],'launch hash changed')
        source=s.read(invocation/'source_hashes.json')
        for f,h in s.read(out/'plan.json')['source_sha256'].items():s.require(source.get(f.replace('\\','/'))==h,'launch source mismatch: '+f)
    result=dict(passed=True,input_output_hashes_checked=checked,native_trials_added=0,
        results=[inspect(t) for t in report['trials']],tool_sha256=s.sha(Path(__file__)))
    a,b=[t['metrics'] for t in report['trials']];kinds=set(a['ip_by_kind'])|set(b['ip_by_kind'])
    result['ip_delta_by_kind']={k:b['ip_by_kind'].get(k,0)-a['ip_by_kind'].get(k,0) for k in sorted(kinds)}
    s.require(sum(result['ip_delta_by_kind'].values())==b['attempted_ip_bytes']-a['attempted_ip_bytes'],'IP difference partition')
    target=out/'postflight.json';s.require(not target.exists(),'retain prior postflight');s.save(target,result)
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
