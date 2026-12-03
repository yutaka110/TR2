"""Independent E044 sender-known feedback, rate changes and transition audit."""
from collections import Counter
from run_reach_temporal_study import rows,read,require

def audit(session):
    cfg=read(session/'config.effective.json')['sender_control']
    enabled=cfg['congestion_control'];guard=cfg['idr_transition_guard']
    maximum=read(session/'config.effective.json')['sender_pacing']['packet_spacing_rate_bps']
    if enabled or guard:
        model=read(session/'sender_control_model.json')
        require(model['version']=='sender_control_v1' and model['congestion_control']==enabled and model['idr_transition_guard']==guard and model['maximum_bps']==maximum,'sender model/config mismatch')
    controls=rows(session/'sender_control.csv') if enabled or guard else []
    recovery={}
    if (session/'sender_recovery_model.json').exists():
        from verify_reach_floor_recheck import audit as recovery_audit
        recovery=recovery_audit(session)
    elif read(session/'config.effective.json').get('sender_recovery',{}).get('floor_recheck',False):
        require(False,'recovery model missing')
    preserved=set(recovery.get('preserved_times_us',[]))
    verified=cfg.get('validate_feedback',False);extra={};evidence=[];touch=[]
    if verified or cfg.get('conditional_transition',False):
        from verify_reach_feedback_evidence import audit as evidence_audit
        extra,evidence,touch=evidence_audit(session)
    feedback=rows(session/'prediction_feedback.csv');atoms={};lastseq=0;lastsample=0
    for f in feedback:
        part=[];b=bytes.fromhex(f['wire_hex'])
        if b[5]==5:
            base=int.from_bytes(b[44:48],'big')
            for at in range(60,len(b),8):
                seq=base+int.from_bytes(b[at:at+2],'big');flags=b[at+2]
                if seq<=lastseq or not flags&3:continue
                part.append(bool(flags&2));lastseq=seq
        atoms[int(f['id'])]=part
    previous_id=0;rate=maximum;last_event=None;last_increase=None;changes=[]
    if enabled: require(controls,'congestion control did not run')
    else:require(not controls,'disabled congestion changed rate')
    for c in controls:
        now=int(c['event_us']);fid=int(c['feedback_id']);samples=[]
        require(fid>=previous_id,'feedback went backwards')
        if fid:require(feedback[fid-1]['event_us']==c['feedback_us'] and int(c['feedback_us'])<=now,'future/unreceived feedback')
        for i in range(previous_id+1,fid+1):
            samples+=atoms[i]
            if atoms[i]:lastsample=int(feedback[i-1]['event_us'])
        if verified:
            samples=[int(e['sample']) for e in evidence if int(e['sample'])>=0 and (last_event is None or int(e['event_us'])>last_event) and int(e['event_us'])<=now]
            lastsample=max((t for t in touch if t<=now),default=0)
        require(int(c['samples'])==len(samples) and int(c['missing'])==sum(samples) and int(c['last_sample_us'])==lastsample,'feedback window mismatch')
        if last_event is not None: require(now-last_event>=200000,'controller period shortened')
        before=int(c['before_bps']);after=int(c['after_bps']);queued=int(c['queued_bytes'])*8000000//before
        require(before==rate and int(c['queue_us'])==queued,'rate/backlog provenance')
        silence=lastsample and now-lastsample>=500000
        loss=len(samples)>=8 and sum(samples)*20>=len(samples)
        reason=c['reason']
        if reason in ('local_backlog','feedback_silence','reported_loss'):
            require(after==max(1000000,before*4//5),'multiplicative decrease wrong')
            require(queued>=60000 if reason=='local_backlog' else queued<60000 and (silence or not lastsample) if reason=='feedback_silence' else queued<60000 and not silence and loss,'decrease evidence missing')
            if now not in preserved:last_increase=now
        elif reason=='cautious_increase':
            require(len(samples)>=8 and sum(samples)*50<len(samples) and queued<20000 and not silence,'increase without fresh low-loss evidence')
            if last_increase is not None:require(now-last_increase>=1000000,'increase too fast')
            require(after==min(maximum,before+100000),'increase/clamp wrong');last_increase=now
        else:require(reason=='hold' and after==before and queued<60000 and not silence and not loss,'unexplained hold/rate change')
        require(1000000<=after<=maximum and int(c['encoder_bps'])==min(1500000,after*55//100),'rate/source bound')
        if after!=before:changes.append(c)
        rate=after;previous_id=fid;last_event=now
    timing=rows(session/'pacer_timing.csv');due=0;current=maximum;seen_changes=[];intervals=0
    for e in timing:
        kind=e['event'];now=int(e['event_us'])
        if kind=='rate_change':
            require(int(e['due_us'])>=due,'rate update erased interval');due=int(e['due_us']);current=int(e['rate_bps']);seen_changes.append(current)
        if kind=='dispatch':require(now>=due,'dispatch before completion-based interval')
        if kind=='sent_interval':
            require(int(e['rate_bps'])==current,'unrecorded pacer rate')
            require(int(e['due_us'])==int(e['start_us'])+(int(e['ip_bytes'])*8000000+current-1)//current,'wrong IP interval')
            due=int(e['due_us']);intervals+=1
    require(seen_changes==[int(c['after_bps']) for c in changes],'controller/pacer change mismatch')
    require(intervals>0,'no actual paced transmissions')
    if enabled:
        applied=rows(session/'encoder_rate.csv');prior=1500000
        for e in applied:
            require(e['api_applied']=='1' and int(e['before_bps'])==prior,'encoder rejected control')
            latest=next((c for c in reversed(controls) if int(c['event_us'])<=int(e['event_us'])),None)
            target=int(latest['encoder_bps']) if latest else min(1500000,maximum*55//100)
            require(int(e['requested_bps'])==target,'encoder used unissued target');prior=target
    else:applied=[]
    wire=rows(session/'action_wire.csv');old=[r for r in wire if r['status']=='sent' and r['generation']!=r['active_generation']]
    # action_audit verifies authorization, sender generation, grace and IDR commit.
    # Independently join their real budget-admission timestamps here.
    origin=read(session/'ip_budget_summary.json')['origin_us'];allowed={}
    for r in old:allowed[(int(r['frame_id']),int(r['chunk_index']),r['kind'])]=int(r['transition_until_us'])
    count=0
    for r in rows(session/'ip_budget.csv'):
        if r['direction']!='uplink' or r['status']!='sent':continue
        b=bytes.fromhex(r['wire_hex'])
        if b[:4]!=b'RNVP' or b[5] not in (0,6):continue
        key=(int.from_bytes(b[16:20],'big'),int.from_bytes(b[20:22],'big'),r['kind'])
        if key in allowed:require(origin+int(r['event_us'])<allowed[key],'old generation sent beyond grace');count+=1
    require(count==len(old),'old generation budget join mismatch')
    if not guard:require(not old,'old generation sent with guard off')
    return dict(passed=True,congestion=enabled,transition_guard=guard,evidence=extra,recovery=recovery,updates=len(controls),rate_changes=len(changes),
        minimum_rate_bps=min([maximum]+[int(c['after_bps']) for c in controls]),maximum_rate_bps=maximum,
        reasons=dict(Counter(c['reason'] for c in controls)),encoder_changes=len(applied),
        completed_intervals=intervals,old_generation_packets_completed=len(old),old_generation_frames=len({r['frame_id'] for r in old}))
