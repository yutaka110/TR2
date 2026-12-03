"""Join passive IDR waits to actual MF pixels, recognition and applied motion.

This complements decode/integration/temporal audits, not a structural decoder model.
"""
from collections import defaultdict
from verify_reach_closed_loop import read, rows
from verify_reach_command import require


def audit(session, enabled, gap=None, require_capture=None):
    config=read(session/'config.effective.json')
    expected=dict(idr_passive_completion=enabled)
    if gap is not None:expected['decode_gap_wait_us']=gap
    if require_capture is not None:expected['require_capture_for_missing_ack']=require_capture
    require(config['receiver_recovery']==expected,'receiver config mismatch')
    model=read(session/'receiver_recovery_model.json')
    if require_capture is not None:require(model['require_capture_for_missing_ack']==require_capture,'capture request gate mismatch')
    require(model['version'] in ('capture_recovery_v2','capture_recovery_v3'),'unknown receiver version')
    if model['version']=='capture_recovery_v3':require(model['missing_ack_deadline_gate'] is True,'unified missing ACK gate missing')
    for k,v in dict(capture_window_us=190000,image_deadline_us=200000,
                    decode_gap_wait_us=gap or 20000,idr_reference_window_us=0,idr_passive_completion=enabled,
                    keyframe_deadline_rescue=False).items():
        require(model[k]==v,'receiver model mismatch '+k)
    encoded={r['frame_id']:r for r in rows(session/'encoded.csv')}
    events=rows(session/'decode_events.csv');chunks=rows(session/'reassembly_events.csv')
    frame_events=defaultdict(dict)
    for r in events:
        frame_events[r['frame_id']][r['event']]=r
    waits={};nacks_after=[]
    for r in chunks:
        fid=r['frame_id'];now=int(r['event_us'])
        if r['event']=='idr-passive-wait':
            require(enabled and fid not in waits,'OFF/duplicate passive wait')
            require(encoded[fid]['idr']=='1' and int(r['missing_chunks'])>0,'passive wait not incomplete IDR')
            deadline=int(r['recovery_deadline_us']);capture=int(encoded[fid]['capture_us'])
            require(deadline in (capture+190000,int(r['send_us'])+190000),'passive deadline extended')
            require(0<deadline-now<=12000,'passive wait outside no-slack region')
            waits[fid]=r
        if fid in waits and r['event'].startswith('nack-sent'):nacks_after.append(r)
    require(not nacks_after,'new NACK issued after passive cutoff')
    witnesses=[];recovered_generations=set()
    for fid,w in waits.items():
        e=frame_events[fid];done=e.get('reassembled');decoded=e.get('decoded_output')
        if decoded:recovered_generations.add(decoded['generation'])
        witnesses.append(dict(frame_id=int(fid),wait_us=int(w['event_us']),deadline_us=int(w['recovery_deadline_us']),
            reassembled=bool(done),completion_age_us=int(done['event_us'])-int(encoded[fid]['capture_us']) if done else None,
            completion_after_logged_deadline=bool(done and int(done['event_us'])>int(w['recovery_deadline_us'])),
            decoded=bool(decoded),recognized='recognition_accepted' in e,control_used='control_used' in e,
            generation=int(decoded['generation']) if decoded else None))
    # Track descendants using actual MF generation IDs, not inferred P chains.
    descendants=[r for r in events if r['event']=='recognition_accepted' and r['generation'] in recovered_generations and r['frame_id'] not in waits]
    commands=rows(session/'commands.csv')
    source_ids=set(waits)|{r['frame_id'] for r in descendants}
    motion_commands={r['sequence'] for r in commands if r['source_frame_id'] in source_ids and (float(r['v_m_s'])!=0 or float(r['w_rad_s'])!=0)}
    applied=rows(session/'udp_applied_commands.csv')
    world=rows(session/'world.csv');require(len(applied)==len(world),'motion window mismatch')
    applied_motion=sum(r['sequence'] in motion_commands and r['live']=='1' and
        (float(w['v_m_s'])!=0 or float(w['w_rad_s'])!=0) for r,w in zip(applied,world))
    return dict(passed=True,enabled=enabled,waited_idrs=len(waits),completed=sum(w['reassembled'] for w in witnesses),
        decoded=sum(w['decoded'] for w in witnesses),recognized=sum(w['recognized'] for w in witnesses),
        control_used=sum(w['control_used'] for w in witnesses),recognized_descendants=len(descendants),
        moving_commands_from_recovered_generations=len(motion_commands),applied_motion_ticks=applied_motion,
        completion_after_logged_deadline=sum(w['completion_after_logged_deadline'] for w in witnesses),
        new_nacks_after_wait=len(nacks_after),witnesses=witnesses)
