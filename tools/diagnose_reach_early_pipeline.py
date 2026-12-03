"""E051 read-only forensic joins for E050. Never launches native code.

Window statistics describe observed histories, not altered-rate counterfactuals.
An IDR offered within 100 ms of pressure is an association, not its cause.
"""
import argparse,bisect,csv,json
from collections import Counter,defaultdict
from pathlib import Path
import run_reach_early_pair as run
from diagnose_reach_sender_response import intervals,weighted,stats
from diagnose_reach_reference_chain import diagnose as reference_diagnose

s=run.s
SOURCE=run.ROOT/'verification/prepared_02'
ROOT=s.REPO/'artifacts/reach_pipeline_diagnosis_20261005'

def csv_save(path,records):
    if not records:return
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)

def sample_window(evidence,after,until):
    return [e for e in evidence if after<int(e['event_us'])<=until and int(e['sample'])>=0]

def analyze(t,out):
    folder=Path(t['session']);origin=s.read(folder/'ip_budget_summary.json')['origin_us']
    s.require(origin==s.read(folder/'uplink_link_summary.json')['origin_us'],'clock origin mismatch')
    names=['sender_control','sender_recovery','encoded','encoder_rate','encoder_timing','feedback_evidence','pacer_timing','ip_budget','action_events','decode_events','scheduler','uplink_link','action_wire']
    data={k:s.rows(folder/(k+'.csv')) for k in names}
    controls=data['sender_control'];encoded={int(e['frame_id']):e for e in data['encoded']}
    recovery={int(e['event_us']):e for e in data['sender_recovery']}
    changes=[(int(c['event_us']),int(c['after_bps'])) for c in controls]
    etarget=[(int(c['event_us']),int(c['requested_bps'])) for c in data['encoder_rate']]
    s.require(all(e['api_applied']=='1' for e in data['encoder_rate']),'encoder request rejected')
    # Inputs in (previous update, this update] are independently checked against
    # each recorded aggregate. This covers missing classification on the same tick.
    timeline=[];last=-1
    for c in controls:
        at=int(c['event_us']);samples=sample_window(data['feedback_evidence'],last,at)
        s.require(len(samples)==int(c['samples']) and sum(int(e['sample']) for e in samples)==int(c['missing']),'sample/control join mismatch')
        rec=recovery[at];q=int(c['queue_us']);n=int(c['samples']);missing=int(c['missing'])
        guards=[]
        if q>=60000:guards.append('queue_pressure')
        if rec['loss']=='1':guards.append('verified_loss')
        if rec['silence']=='1':guards.append('feedback_silence')
        if n<8:guards.append('insufficient_samples_for_increase')
        if q>=20000:guards.append('queue_blocks_increase')
        if missing*50>=n:guards.append('loss_fraction_blocks_increase')
        if at<int(rec['review_before_us']):guards.append('cooldown_blocks_increase')
        timeline.append(dict(at_s=(at-origin)/1e6,before_bps=int(c['before_bps']),after_bps=int(c['after_bps']),samples=n,missing=missing,
            queue_ms=q/1000,reason=c['reason'],guards=';'.join(guards),preserved=int(rec['preserved_review']),review_s=(int(rec['review_before_us'])-origin)/1e6,
            output_bytes_since_update=sum(int(e['bytes']) for e in data['encoded'] if last<int(e['encoder_output_us'])<=at),
            output_idrs_since_update=sum(e['idr']=='1' for e in data['encoded'] if last<int(e['encoder_output_us'])<=at)))
        last=at
    csv_save(out/(t['id']+'_control_timeline.csv'),timeline)
    ct=[int(c['event_us']) for c in controls];admitted=[]
    for e in data['feedback_evidence']:
        if e['reason']!='missing_after_wait':continue
        now=int(e['event_us']);pending=int(e['pending_us']);idx=bisect.bisect_left(ct,now)
        s.require(int(e['sent_us'])<=pending<=now and now-pending>=40000,'loss attribution time invalid')
        c=controls[idx] if idx<len(ct) else None
        admitted.append(dict(sequence=int(e['sequence']),sent_s=(int(e['sent_us'])-origin)/1e6,report_s=(pending-origin)/1e6,
            classified_s=(now-origin)/1e6,wait_ms=(now-pending)/1000,controller_s=(int(c['event_us'])-origin)/1e6 if c else None,
            controller_reason=c['reason'] if c else 'right_censored'))
    csv_save(out/(t['id']+'_loss_timing.csv'),admitted)
    # Requests are API applications, not proof of per-image bitrate compliance.
    api_lags=[]
    for e in data['encoder_rate']:
        at=int(e['event_us']);idx=bisect.bisect_right(ct,at)-1;s.require(idx>=0,'encoder before sender decision')
        latest=controls[idx];s.require(int(latest['encoder_bps'])==int(e['requested_bps']),'encoder target provenance')
        api_lags.append((at-int(latest['event_us']))/1000)
    sent=set()
    for e in data['ip_budget']:
        b=bytes.fromhex(e['wire_hex'])
        if e['direction']=='uplink' and e['status']=='sent' and b[:4]==b'RNVP' and b[5] in (0,6):sent.add(int.from_bytes(b[8:12],'big'))
    dispatch=[e for e in data['pacer_timing'] if e['event']=='dispatch' and int(e['packet_sequence']) in sent]
    offers=[e for e in data['action_events'] if e['event']=='offer' and int(e['frame_id']) in encoded and encoded[int(e['frame_id'])]['idr']=='1']
    otimes=sorted(int(e['event_us']) for e in offers)
    queue_witness=[]
    for c in controls:
        at=int(c['event_us'])
        if int(c['queue_us'])<60000:continue
        idx=bisect.bisect_right(otimes,at)-1;gap=(at-otimes[idx])/1000 if idx>=0 else None
        queue_witness.append(dict(at_s=(at-origin)/1e6,rate_bps=int(c['before_bps']),queue_ms=int(c['queue_us'])/1000,
            reason=c['reason'],last_idr_offer_gap_ms=gap,idr_offered_in_previous_100ms=gap is not None and gap<100,
            output_bytes_previous_100ms=sum(int(e['bytes']) for e in data['encoded'] if at-100000<int(e['encoder_output_us'])<=at),
            output_idr_bytes_previous_100ms=sum(int(e['bytes']) for e in data['encoded'] if e['idr']=='1' and at-100000<int(e['encoder_output_us'])<=at)))
    csv_save(out/(t['id']+'_queue_witness.csv'),queue_witness)
    terminal=int(t['integration']['motion']['terminal']['applied_us'])-origin
    def phase(lo,hi):
        absolute=lambda rs,key:[e for e in rs if origin+lo<=int(e[key])<origin+hi]
        enc=absolute(data['encoded'],'encoder_output_us');dec=absolute(data['decode_events'],'event_us')
        dis=absolute(dispatch,'event_us');cs=absolute(controls,'event_us');ip=[e for e in data['ip_budget'] if lo<=int(e['event_us'])<hi]
        link=[e for e in data['uplink_link'] if lo<=int(e['event_us'])<hi]
        cost=Counter()
        for e in ip:cost[e['kind']]+=int(e['attempted_ip_bytes'])
        er=Counter((e['event']+':'+e['reason']) for e in dec if e['event'] in ('input_rejected','reference_uncertain','recognition_rejected'))
        return dict(start_s=lo/1e6,end_s=hi/1e6,encoded_count=len(enc),encoded_bytes=sum(int(e['bytes']) for e in enc),
            idr_count=sum(e['idr']=='1' for e in enc),idr_bytes=sum(int(e['bytes']) for e in enc if e['idr']=='1'),
            encoded_frame_bytes=stats([int(e['bytes']) for e in enc]),idr_frame_bytes=stats([int(e['bytes']) for e in enc if e['idr']=='1']),
            encoder_output_mbps=sum(int(e['bytes']) for e in enc)*8/(hi-lo),
            time_weighted_encoder_target_mbps=weighted(intervals(etarget,origin+lo,origin+hi,1500000))/1e6,
            time_weighted_pacer_mbps=weighted(intervals(changes,origin+lo,origin+hi,3500000))/1e6,
            capture_to_encoder_ms=stats([(int(e['encoder_output_us'])-int(e['capture_us']))/1000 for e in enc]),
            dispatch_wait_ms=stats([(int(e['event_us'])-int(e['enqueue_us']))/1000 for e in dis]),
            dispatch_by_frame_type={k:stats([(int(e['event_us'])-int(e['enqueue_us']))/1000 for e in dis if encoded[int(e['frame_id'])]['idr']==k]) for k in ('0','1')},
            pressure_updates=sum(int(c['queue_us'])>=60000 for c in cs),pressure_near_idr=sum(w['idr_offered_in_previous_100ms'] for w in queue_witness if lo<=w['at_s']*1e6<hi),
            attempted_ip_bytes=sum(cost.values()),ip_by_kind=dict(cost),tail_drops=sum(e['event']=='tail_drop' for e in link),
            decoded=sum(e['event']=='decoded_output' for e in dec),decode_reasons=dict(er))
    phases={name:phase(lo,hi) for name,lo,hi in [('startup_0_2',0,2000000),('recovery_2_6',2000000,6000000),('late_6_60',6000000,60000000),('common_0_6',0,6000000),('preterminal',0,terminal),('full_0_60',0,60000000)]}
    # Whole-record accounting is explicit; frame output/shutdown drain can cross
    # the fixed window boundary. Do not silently force whole-session counts into 60s.
    dec=data['decode_events'];ec=Counter(e['event'] for e in dec);reasons=Counter(e['reason'] for e in dec if e['event']=='input_rejected');cost=Counter()
    for e in data['ip_budget']:cost[e['kind']]+=int(e['attempted_ip_bytes'])
    s.require(sum(cost.values())==s.read(folder/'ip_budget_summary.json')['attempted_ip_bytes'],'IP total mismatch')
    s.require(ec['reassembled']==ec['input_accepted']+ec['input_rejected'],'decoder input funnel mismatch')
    s.require(ec['input_accepted']==ec['decoded_output']+ec['input_abandoned'],'decoder output funnel mismatch')
    # Distinct frame membership prevents a duplicate event from balancing totals.
    sets={k:{int(e['frame_id']) for e in dec if e['event']==k} for k in ('reassembled','input_accepted','input_rejected','decoded_output','input_abandoned')}
    for k,values in sets.items():s.require(len(values)==ec[k],'duplicate '+k)
    s.require(sets['reassembled']==sets['input_accepted']|sets['input_rejected'] and not sets['input_accepted']&sets['input_rejected'],'frame input partition')
    s.require(sets['input_accepted']==sets['decoded_output']|sets['input_abandoned'] and not sets['decoded_output']&sets['input_abandoned'],'frame output partition')
    chain=reference_diagnose(folder);s.save(out/(t['id']+'_reference_episodes.json'),chain)
    episodes=[e for e in chain['episodes'] if e['end']=='reference_broken'];real=[e for e in episodes if not e['gap_directly_to_accepted_idr']]
    early=[x for x in timeline if x['at_s']<2]
    return dict(id=t['id'],session=str(folder),origin_us=origin,terminal_s=terminal/1e6,
        early_updates=early,early_decrease_count=sum(x['after_bps']<x['before_bps'] for x in early),early_hold_count=sum(x['reason']=='hold' for x in early),
        missing_samples=len(admitted),missing_classification_wait_ms=stats([e['wait_ms'] for e in admitted]),
        missing_reported_before_2s_but_classified_after=sum(e['report_s']<2<=e['classified_s'] for e in admitted),
        missing_classified_before_2s_but_applied_after=sum(e['classified_s']<2 and e['controller_s'] is not None and e['controller_s']>=2 for e in admitted),
        encoder_api_changes=len(api_lags),encoder_decision_to_api_ms=stats(api_lags),phases=phases,
        whole_record=dict(encoded_frames=len(encoded),encoded_bytes=sum(int(e['bytes']) for e in encoded.values()),
            decoded_events=dict(ec),input_rejection_reasons=dict(reasons),ip_by_kind=dict(cost),attempted_ip_bytes=sum(cost.values()),
            encoded_after_60s=sum(int(e['encoder_output_us'])>=origin+60000000 for e in encoded.values()),
            decoder_events_after_60s=dict(Counter(e['event'] for e in dec if int(e['event_us'])>=origin+60000000))),
        references={k:v for k,v in chain.items() if k!='episodes'},
        non_immediate_idr_breaks=len(real),non_immediate_first_missing_labels=dict(Counter(label for e in real for label in e['first_missing']['evidence_labels'])),
        non_immediate_recovery_wait_ms=stats([e['recovery_wait_us']/1000 for e in real if e['recovery_wait_us'] is not None]),
        non_immediate_breaks_before_task=sum(e['end_us']<origin+terminal for e in real),
        non_immediate_breaks_after_2s=sum(e['end_us']>=origin+2000000 for e in real),
        non_immediate_breaks_detail=[dict(at_s=(e['end_us']-origin)/1e6,missing_frame=e['first_missing_frame'],span=e['missing_span'],labels=e['first_missing']['evidence_labels'],wait_ms=e['recovery_wait_us']/1000 if e['recovery_wait_us'] is not None else None) for e in real],
        caveats=['API accepted bitrate is a requested mean, not a per-frame size guarantee.','queue_us derives from queued payload bytes, not complete on-wire IP workload.','IDR proximity uses a declared descriptive 100ms window; does not prove causation.','Frame-gap guard is conservative receiver policy, not extracted H.264 dependency graph.','Control aggregate grouping validates observed samples; no alternate-network outcome is simulated.'])

def main():
    p=argparse.ArgumentParser();p.add_argument('--name',required=True);a=p.parse_args();s.require(a.name.replace('_','').isalnum(),'invalid name')
    out=ROOT/'verification'/a.name;out.mkdir(parents=True,exist_ok=False)
    run.s.ROOT=run.ROOT;run.verify(SOURCE);ev=s.read(SOURCE/'final/evidence.json')
    checked=0
    for f,h in ev['inputs'].items():s.require(s.sha(Path(f))==h,'input hash changed '+f);checked+=1
    for f,h in ev['outputs'].items():s.require(s.sha(SOURCE/'final'/f)==h,'output hash changed '+f);checked+=1
    report=s.read(SOURCE/'report.json');s.require(report['complete'] and report['measurement_passed'],'source trial invalid')
    s.save(out/'analysis_plan.json',dict(created=s.now(),source=str(SOURCE),source_plan_sha256=s.sha(SOURCE/'plan.json'),tool_sha256=s.sha(Path(__file__)),
        native_trials=0,window_semantics='[lo,hi); sender sample consumption (previous update, update]; whole-record totals separate from fixed windows',
        windows_s=[[0,2],[2,6],[6,60],[0,6],[0,'own terminal'],[0,60]],idr_proximity_ms=100,scope='Post-hoc descriptive joins; no threshold change or efficacy claim'))
    results=[analyze(t,out) for t in report['trials']]
    kinds=set(results[0]['whole_record']['ip_by_kind'])|set(results[1]['whole_record']['ip_by_kind'])
    delta={k:results[1]['whole_record']['ip_by_kind'].get(k,0)-results[0]['whole_record']['ip_by_kind'].get(k,0) for k in sorted(kinds)}
    s.require(sum(delta.values())==results[1]['whole_record']['attempted_ip_bytes']-results[0]['whole_record']['attempted_ip_bytes'],'IP delta partition')
    decision=dict(analysis_complete=True,native_trials=0,verified_evidence_hashes=checked,results=results,ip_delta_by_kind=delta,
        G4_gate_passed=False,default_promoted=False,task_effect_demonstrated=False)
    s.save(out/'analysis.json',decision)
    # All source session files were covered by the input evidence; hash the report
    # and analysis implementation as additional provenance for the new findings.
    inputs=dict(ev['inputs']);inputs[str(SOURCE/'final/decision.json')]=s.sha(SOURCE/'final/decision.json');inputs[str(Path(__file__).resolve())]=s.sha(Path(__file__))
    s.save(out/'evidence.json',dict(inputs=inputs,outputs={p.name:s.sha(p) for p in out.iterdir() if p.is_file()}))
    print(json.dumps(dict(analysis_complete=True,native_trials=0,verified_hashes=checked,ip_delta_by_kind=delta,
        summaries=[{k:r[k] for k in ('id','early_decrease_count','early_hold_count','encoder_decision_to_api_ms','non_immediate_idr_breaks','non_immediate_first_missing_labels')} for r in results])))

if __name__=='__main__':main()
