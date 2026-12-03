"""E047 independent replay of pressure, actual-rate and review clocks."""
from collections import Counter
from run_reach_temporal_study import read,rows,require

def audit(session):
    cfg=read(session/'config.effective.json');enabled=cfg.get('sender_recovery',{}).get('floor_recheck',False)
    model=read(session/'sender_recovery_model.json')
    require(model==dict(version='sender_recovery_v1',floor_recheck=enabled,review_interval_us=1000000,queue_high_us=60000,queue_low_us=20000,scope='preserve review only for queue-only pressure at minimum rate; loss and silence reset cooldown'),'recovery model mismatch')
    if enabled:require(cfg['sender_control']['congestion_control'] and cfg['sender_control']['validate_feedback'],'recovery without verified congestion')
    cs=rows(session/'sender_control.csv');log=rows(session/'sender_recovery.csv');maximum=cfg['sender_pacing']['packet_spacing_rate_bps']
    require(len(log)==len(cs)+1 and log[0]['event']=='initialize','missing/extra clock records')
    init=log[0];last=int(init['event_us']);review=last+1000000;pressure=changed=0;rate=maximum;preserved=[];increases=[];resets=[]
    require(int(init['before_bps'])==int(init['after_bps'])==maximum and int(init['review_after_us'])==review,'invalid clock initialization')
    require(all(int(init[k])==0 for k in ('last_pressure_us','last_rate_change_us','review_before_us','loss','silence','floor_queue_only','preserved_review')),'initial clock/flags not empty')
    for c,e in zip(cs,log[1:]):
        now=int(c['event_us']);before=int(c['before_bps']);after=int(c['after_bps']);queue=int(c['queue_us']);samples=int(c['samples']);missing=int(c['missing']);feedback=int(c['last_sample_us'])
        require(e['event']=='update' and int(e['event_us'])==now and now-last>=200000,'clock/control period mismatch')
        require(before==rate==int(e['before_bps']) and after==int(e['after_bps']) and int(e['review_before_us'])==review,'before state mismatch')
        silence=now-(feedback if feedback else review-1000000)>=500000;loss=samples>=8 and missing*20>=samples
        floor_only=before==1000000 and queue>=60000 and not silence and not loss
        preserve=enabled and floor_only;reason='hold';expected=before
        if queue>=60000 or silence or loss:
            pressure=now;expected=max(1000000,before*4//5)
            reason='local_backlog' if queue>=60000 else 'feedback_silence' if silence else 'reported_loss'
            if not preserve:review=now+1000000
            if before==expected==1000000 and not preserve:resets.append(now)
        elif samples>=8 and missing*50<samples and queue<20000 and now>=review:
            expected=min(maximum,before+100000);review=now+1000000;reason='cautious_increase'
        if before!=expected:changed=now
        require(after==expected and c['reason']==reason,'recovery branch or rate mismatch')
        values=dict(last_pressure_us=pressure,last_rate_change_us=changed,review_after_us=review,loss=int(loss),silence=int(silence),floor_queue_only=int(floor_only),preserved_review=int(preserve))
        require(all(int(e[k])==v for k,v in values.items()),'recovery clock/guard mismatch')
        if preserve:preserved.append(now)
        if before==1000000 and after>before:increases.append(now)
        rate=after;last=now
    return dict(passed=True,enabled=enabled,updates=len(cs),preserved_review_updates=len(preserved),floor_cooldown_resets=len(resets),recoveries_from_floor=len(increases),
        preserved_times_us=preserved,recovery_times_us=increases)
