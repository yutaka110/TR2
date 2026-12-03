"""E058 saved-log audit: receiver-local decisions, then offline outcome joins."""
from collections import Counter
from verify_reach_receiver_common import rows,require

def audit_rows(common,reassembly,encoded,decode,enabled):
    key=lambda r:(int(r['stream_id']),int(r['frame_id']))
    sources={key(r):r for r in encoded};entries={};active=set();terminal={};packets=Counter()
    for r in common:
        k=key(r);event=r['event'];t=int(r['event_us']);d=int(r['deadline_us'])
        if event=='reserve':active.add(k)
        if event=='delta_passive_enter':
            require(enabled and k in active and k not in entries,'unexpected/duplicate passive entry')
            require(int(r['capture_known'])==1 and t<d,'unknown or expired passive entry')
            src=sources[k];require(int(src['idr'])==0 and d==int(src['capture_us'])+190000,'non-delta or wrong deadline')
            require(r['outcome'] in ('request_slack','predicted_too_late'),'unknown entry reason')
            if r['outcome']=='request_slack':require(t>=d-12000,'premature slack entry')
            entries[k]=r
        if event=='release':
            active.discard(k)
            if k in entries:terminal[k]=r['outcome']
        if event=='packet' and k in entries and t>=int(entries[k]['event_us']):
            # Count only applied packets, not late/tombstoned traffic after retirement.
            if r['outcome'] in ('data_stored','fec_stored','completed','duplicate'):
                packets['fec' if int(r['fec']) else 'retransmit' if int(r['flags'])&16 else 'original']+=1
    journal={}
    for r in reassembly:
        k=key(r);t=int(r['event_us'])
        if r['event']=='delta-passive-enter':
            require(k not in journal,'duplicate reassembly entry');journal[k]=r
        if k in entries and t>=int(entries[k]['event_us']):
            require(r['event'] not in ('nack-sent','missing-ack-approved-deadline'),'request restarted while passive')
    require(entries.keys()==journal.keys()==terminal.keys(),'entry/terminal journals disagree')
    for k,r in entries.items():
        j=journal[k];require(j['event_us']==r['event_us'] and j['outcome']==r['outcome'] and j['recovery_deadline_us']==r['deadline_us'],'entry metadata mismatch')
    outcomes={}
    for kind in ('reassembled','decoded_output','recognition_accepted','control_used'):
        outcomes[kind]=len({key(r) for r in decode if r['event']==kind and key(r) in entries})
    return dict(passed=True,passive_entries=len(entries),entry_reasons=dict(Counter(r['outcome'] for r in entries.values())),
                terminal_reasons=dict(Counter(terminal.values())),applied_packets_after_entry=dict(packets),outcomes=outcomes,
                scope='offline joins; no ground truth or future events used by receiver; no performance inference')

def audit(session,enabled=True):
    return audit_rows(rows(session/'receiver_common.csv'),rows(session/'reassembly_events.csv'),rows(session/'encoded.csv'),rows(session/'decode_events.csv'),enabled)

def self_test():
    import copy
    base=dict(stream_id='1',frame_id='1',event_us='178000',deadline_us='190000',capture_known='1',outcome='request_slack')
    common=[dict(base,event='reserve'),dict(base,event='delta_passive_enter'),
            dict(base,event='packet',outcome='data_stored',fec='0',flags='0'),
            dict(base,event='release',outcome='completed')]
    journal=[dict(base,event='delta-passive-enter',recovery_deadline_us='190000')]
    encoded=[dict(stream_id='1',frame_id='1',capture_us='0',idr='0')]
    result=audit_rows(common,journal,encoded,[],True)
    require(result['applied_packets_after_entry']=={'original':1},'stored packet not counted')
    faults=[]
    a=copy.deepcopy(common);a[1]['capture_known']='0';faults.append((a,journal,encoded,True))
    a=copy.deepcopy(common);a[1]['event_us']='190000';faults.append((a,journal,encoded,True))
    a=copy.deepcopy(encoded);a[0]['idr']='1';faults.append((common,journal,a,True))
    faults.append((common,journal,encoded,False))
    faults.append((common,journal+[dict(journal[0],event='missing-ack-approved-deadline')],encoded,True))
    faults.append((common[:-1],journal,encoded,True))
    faults.append((common,journal*2,encoded,True))
    for a,b,c,on in faults:
        try:audit_rows(a,b,c,[],on)
        except ValueError:continue
        raise ValueError('passive auditor accepted a fault')
    return dict(passed=True,positive=1,rejected_faults=len(faults))

if __name__=='__main__':
    import json
    print(json.dumps(self_test()))
