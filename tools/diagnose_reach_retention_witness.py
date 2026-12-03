"""E051 saved-log witnesses for metadata eviction during an incomplete send.
No native execution; no invented packet-arrival times. Relay dispatch is not
receiver receipt, and same-time cross-thread ordering is treated as ambiguous.
"""
import argparse,bisect,json
from pathlib import Path
from run_reach_temporal_study import read,rows,save,sha,require

def inspect(session,detail):
    origin=read(session/'ip_budget_summary.json')['origin_us'];enc={int(e['frame_id']):e for e in rows(session/'encoded.csv')}
    inserted=[e for e in rows(session/'action_events.csv') if e['event']=='defer'];times=[int(e['event_us']) for e in inserted]
    require(times==sorted(times),'queue insertion time ordering')
    first={int(e['frame_id']):e for e in inserted};wire=rows(session/'action_wire.csv');reassembly=rows(session/'reassembly_events.csv')
    link=rows(session/'uplink_link.csv');frames={};packets={}
    for e in link:
        if e['wire_hex']:
            b=bytes.fromhex(e['wire_hex'])
            if b[:4]==b'RNVP' and b[5] in (0,6):packets[e['packet_id']]=int.from_bytes(b[16:20],'big')
        if e['packet_id'] in packets:frames.setdefault(packets[e['packet_id']],[]).append(e)
    result=[]
    for ep in detail:
        fid=ep['missing_frame'];capture=int(enc[fid]['capture_us']);start=int(first[fid]['event_us']);generation=first[fid]['generation']
        cut=origin+round(ep['at_s']*1e6);reject=[e for e in wire if int(e['frame_id'])==fid and e['status']=='metadata_unavailable' and int(e['event_us'])<=cut]
        expiry=[e for e in reassembly if int(e['frame_id'])==fid and e['event'] in ('expired','expired-no-slack') and int(e['event_us'])<=cut]
        proof=[]
        for e in reject:
            at=int(e['event_us']);newer=[q for q in inserted if start<int(q['event_us'])<at]
            samegen=all(q['generation']==generation for q in newer) and e['active_generation']==generation
            fourth=newer[3] if len(newer)>=4 else None
            proof.append(dict(at_s=(at-origin)/1e6,kind=e['kind'],chunk=int(e['chunk_index']),capture_age_ms=(at-capture)/1000,
                newer_insertions=len(newer),same_generation_without_idr_switch=samegen,fourth_newer_frame=int(fourth['frame_id']) if fourth else None,
                fourth_inserted_s=(int(fourth['event_us'])-origin)/1e6 if fourth else None,
                strict_four_frame_eviction_witness=bool(fourth and samegen),before_200ms_control_deadline=at<capture+200000))
        f_events=frames.get(fid,[])
        result.append(dict(missing_frame=fid,span=ep['span'],capture_s=(capture-origin)/1e6,encoded_s=(int(enc[fid]['encoder_output_us'])-origin)/1e6,
            break_s=ep['at_s'],wait_to_next_idr_ms=ep['wait_ms'],packet_drop_events=sum(e['event'] in ('tail_drop','trace_drop') for e in f_events),
            metadata_rejections=proof,expiry=[dict(at_s=(int(e['event_us'])-origin)/1e6,age_ms=(int(e['event_us'])-capture)/1000,
                received=int(e['received_chunks']),total=int(e['total_chunks']),deadline_s=(int(e['recovery_deadline_us'])-origin)/1e6) for e in expiry],
            relay_dispatch_s=[int(e['actual_send_us'])/1e6 for e in f_events if e['event']=='delivered']))
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--analysis',required=True,type=Path);a=p.parse_args();out=a.analysis.resolve();d=read(out/'analysis.json')
    require(not (out/'retention_witness.json').exists(),'retain prior witness report')
    result=[]
    for r in d['results']:
        case=inspect(Path(r['session']),r['non_immediate_breaks_detail'])
        result.append(dict(id=r['id'],first_missing_frames=len(case),with_metadata_unavailable=sum(bool(c['metadata_rejections']) for c in case),
            with_four_frame_eviction_witness=sum(any(p['strict_four_frame_eviction_witness'] for p in c['metadata_rejections']) for c in case),
            with_network_drop=sum(c['packet_drop_events']>0 for c in case),frames=case))
    report=dict(analysis_complete=True,native_trials=0,results=result,
        scope='First missing frame of each non-immediate-IDR reference break only; not all missing images. Four-frame eviction inferred from unchanged generation, four strictly earlier insertions and production source bound. No cache-erasure event is logged.',
        limitations='A metadata rejection before 200ms does not prove remaining packets could meet the recovery deadline. No counterfactual task improvement. Relay dispatch is not receiver receipt.')
    save(out/'retention_witness.json',report)
    repo=Path(__file__).resolve().parents[1]
    evidence=read(out/'evidence.json');evidence['inputs'][str(Path(__file__).resolve())]=sha(Path(__file__))
    evidence['inputs'][str(repo/'research/ReachActionExecution.cpp')]=sha(repo/'research/ReachActionExecution.cpp')
    evidence['outputs']['retention_witness.json']=sha(out/'retention_witness.json');save(out/'evidence.json',evidence)
    print(json.dumps([{k:v for k,v in r.items() if k!='frames'} for r in result]))
if __name__=='__main__':main()
