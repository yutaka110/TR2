"""Replay successful-send history and causal feedback decisions independently."""
from collections import Counter,deque
from run_reach_temporal_study import rows,read,require

def audit(session):
    cfg=read(session/'config.effective.json')['sender_control']
    model=read(session/'sender_evidence_model.json')
    require(model==dict(version='sender_evidence_v1',validate_feedback=cfg.get('validate_feedback',False),conditional_transition=cfg.get('conditional_transition',False),history_capacity=4096,history_lifetime_us=2000000,missing_wait_us=40000,transition_estimate_rate_bps=1000000,transition_dispatch_margin_us=2000,idr_schedule_margin_us=20000),'evidence model mismatch')
    evidence=rows(session/'feedback_evidence.csv') if cfg.get('validate_feedback') else []
    feedback=rows(session/'prediction_feedback.csv');atoms=[];touch=[]
    for f in feedback:
        b=bytes.fromhex(f['wire_hex'])
        if b[5]!=5:continue
        stream=int.from_bytes(b[12:16],'big');base=int.from_bytes(b[44:48],'big')
        for at in range(60,len(b),8):atoms.append((int(f['event_us']),int(f['id']),stream,(base+int.from_bytes(b[at:at+2],'big'))&0xffffffff,b[at+2]))
    if cfg.get('validate_feedback'):
        observed=[tuple(int(e[k]) for k in ('event_us','feedback_id','stream_id','sequence','flags')) for e in evidence if e['reason']!='missing_after_wait']
        require(observed==atoms,'feedback atom omissions/alterations')
        sends=rows(session/'sent_evidence.csv');origin=read(session/'ip_budget_summary.json')['origin_us'];actual={}
        for e in rows(session/'ip_budget.csv'):
            b=bytes.fromhex(e['wire_hex'])
            if e['direction']=='uplink' and e['status']=='sent' and b[:4]==b'RNVP' and b[5] in (0,6):
                key=(int.from_bytes(b[12:16],'big'),int.from_bytes(b[8:12],'big'))
                require(key not in actual,'sequence reused within short trial');actual[key]=(origin+int(e['event_us']),len(b)+28)
        require(len(actual)==len(sends),'history/actual transmission count mismatch')
        for t in sends:
            key=(int(t['stream_id']),int(t['sequence']));require(key in actual,'history contains unsent sequence')
            when,cost=actual[key];require(int(t['event_us'])>=when and int(t['ip_bytes'])==cost,'send completion/byte mismatch')
        records={};order=deque();stream=0;si=0;peak=0;lastfid=0
        def prune(now):
            while order and (len(records)>4096 or now>=order[0][1] and now-order[0][1]>=2000000):records.pop(order.popleft()[0],None)
        for e in evidence:
            now,fid,es,seq,flags,sent,pending,sample=(int(e[k]) for k in ('event_us','feedback_id','stream_id','sequence','flags','sent_us','pending_us','sample'))
            while si<len(sends) and int(sends[si]['event_us'])<=now:
                t=sends[si];si+=1;ts,tseq,tt=(int(t[k]) for k in ('stream_id','sequence','event_us'))
                if ts!=stream:records.clear();order.clear();stream=ts
                prune(tt);require(tseq not in records,'ambiguous retained sequence in live trial');records[tseq]=[tt,0,0];order.append((tseq,tt));prune(tt);peak=max(peak,len(records))
            prune(now);require(fid>=lastfid,'feedback evidence went backwards');lastfid=fid
            r=records.get(seq);expected_sample=-1;rs=rp=0
            if e['reason']=='missing_after_wait':
                require(es==stream and r and r[2]==0 and r[1] and now-r[1]>=40000,'missing admitted without sent/pending/wait')
                rs,rp=r[:2];r[2]=2;reason='missing_after_wait';expected_sample=1
            else:
                if es==stream:touch.append(now)
                if es!=stream:reason='wrong_stream'
                elif not r:reason='no_send_history'
                else:
                    rs,rp=r[:2]
                    if now<rs:reason='before_send';rp=0
                    elif flags&3 not in (1,2):reason='invalid_flags'
                    elif flags&1:
                        if r[2]==1:reason='duplicate_received'
                        elif r[2]==2:reason='late_received_after_sample';r[2]=1
                        else:reason='reordered_received' if rp else 'received';expected_sample=0;r[1]=0;r[2]=1
                    elif r[2]:reason='missing_after_outcome'
                    elif rp:reason='duplicate_missing'
                    else:reason='pending_missing';r[1]=rp=now
            require((reason,rs,rp,expected_sample)==(e['reason'],sent,pending,sample),'feedback history replay mismatch')
        reasons=dict(Counter(e['reason'] for e in evidence))
    else:reasons={};peak=0
    # Replay transition decisions using the selected frame cost and successful wire history.
    admission=rows(session/'transition_admission.csv') if cfg.get('conditional_transition') else []
    changes={r['generation']:r for r in rows(session/'idr_transition.csv') if r['event']=='idr_encoded'} if cfg['idr_transition_guard'] else {}
    wire=rows(session/'action_wire.csv');encoded={r['frame_id']:r for r in rows(session/'encoded.csv')}
    selected={r['frame_id']:r for r in rows(session/'action_candidates.csv') if r['selected']=='1' and r['kind'] in ('FRESH','PROTECT')}
    for e in admission:
        now,remaining,queue,old_deadline,idr_deadline,idrip,estimate=(int(e[k]) for k in ('event_us','remaining_ip','queue_ip','old_deadline_us','idr_deadline_us','idr_ip','estimate_us'))
        frames=[f for f in e['frames'].split(';') if f];summed=0;deadlines=[]
        for f in frames:
            c=selected[f];require(int(c['event_us'])<=now and int(c['generation'])+1==int(e['generation']),'future/old-generation prefix')
            sent=sum(int(w['ip_bytes']) for w in wire if w['frame_id']==f and w['status']=='sent' and w['kind']!='retransmission' and int(w['event_us'])<now)
            require(0<sent<int(c['ip_bytes']),'protection for unstarted or complete frame')
            summed+=int(c['ip_bytes'])-sent;deadlines.append(int(c['capture_us'])+200000)
        require(remaining==summed and old_deadline==min(deadlines,default=2**64-1),'remaining prefix provenance')
        # encoded.csv excludes the serialized 56-byte V3 capture/PTS/CRC header.
        enc=encoded[e['idr_frame']];size=int(enc['bytes'])+56;n=(size+1199)//1200;cost=size+72*n+1280*(n//2)
        require(idrip==cost and idr_deadline==int(enc['capture_us'])+200000 and int(enc['encoder_output_us'])<=now,'IDR deadline/cost provenance')
        expected=0
        if e['materialized']=='0':reason='idr_unavailable'
        elif not remaining:reason='no_partial_frame'
        else:
            expected=(max(remaining,queue)+1280)*8+2000
            reason='prefix_will_not_fit' if old_deadline<=now or expected>=min(40000,old_deadline-now) else 'idr_deadline_margin' if idr_deadline<=now or expected+20000+idrip*8>=idr_deadline-now else 'partial_prefix_fits'
        allowed=reason=='partial_prefix_fits'
        require(expected==estimate and reason==e['reason'] and allowed==(e['allowed']=='1'),'transition decision mismatch')
        change=changes[e['generation']];require(int(change['grace_until_us'])==now+(40000 if allowed else 0) and int(change['retained_frames'])==(len(frames) if allowed else 0),'conditional admission not applied')
    require(len(admission)==len(changes) if cfg.get('conditional_transition') else True,'missing transition decision')
    for w in wire:
        if w['status']=='sent' and w['generation']!=w['active_generation'] and cfg.get('conditional_transition'):
            e=next(e for e in admission if e['generation']==w['active_generation'])
            require(e['allowed']=='1' and w['frame_id'] in e['frames'].split(';'),'old packet escaped admission')
    return dict(passed=True,reasons=reasons,history_peak=peak,admission_reasons=dict(Counter(e['reason'] for e in admission)),admitted=sum(e['allowed']=='1' for e in admission)),evidence,touch
