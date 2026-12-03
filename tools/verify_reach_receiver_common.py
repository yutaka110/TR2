"""E056 independent conservation/deadline audit. Reads saved journals only."""
import argparse,csv,json,copy
from collections import Counter
from pathlib import Path

def require(ok,reason):
    if not ok:raise ValueError(reason)

def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

def audit_rows(receiver,pacer):
    require(receiver and pacer,'missing common journals')
    ledger={};reserve=release=0;completed=0;peak=0;peak_frames=0;outcomes=Counter()
    for r in receiver:
        n=lambda k:int(r[k]);key=(n('stream_id'),n('frame_id'));event=r['event']
        require(0<=n('reserved_bytes')<=8388608 and 0<=n('pending_frames')<=16,'capacity exceeded')
        require(0<=n('tombstones')<=4096,'unbounded history')
        peak=max(peak,n('reserved_bytes'));peak_frames=max(peak_frames,n('pending_frames'))
        if event=='reserve':
            require(key not in ledger and 1<=n('chunk_count')<=656,'duplicate/invalid reservation')
            ledger[key]=2400*n('chunk_count');reserve+=1
        elif event=='release':
            require(key in ledger,'release without reservation');del ledger[key];release+=1
        require(sum(ledger.values())==n('reserved_bytes'),'reservation conservation')
        if event=='packet':
            require(n('recv_return_us')<=n('apply_begin_us')<=n('event_us'),'receive/apply order')
            outcomes[r['outcome']]+=1
            if r['outcome']=='completed':
                require(n('apply_begin_us')<=n('publish_check_us')<n('deadline_us'),'late publication')
                require(n('publish_check_us')<=n('event_us'),'publication/event order');completed+=1
    require(receiver[-1]['event']=='clear' and not ledger and int(receiver[-1]['pending_frames'])==0,'missing zero end state')
    enqueued={};terminal={};terminal_counts=Counter()
    identities=('enqueue_us','deadline_us','stream_id','frame_id','sequence','chunk_index','packet_type','ip_bytes')
    reasons={'dispatch','drop_expired','drop_credit_deadline','drop_cancelled','drop_queue_full','drop_shutdown','drop_disabled','drop_reset'}
    for r in pacer:
        key=int(r['enqueue_order'])
        if r['event']=='enqueue':
            require(key>0 and key not in enqueued,'duplicate enqueue');enqueued[key]=r
        else:
            require(r['event'] in reasons and key in enqueued and key not in terminal,'missing or duplicate pacer terminal')
            require(all(r[k]==enqueued[key][k] for k in identities),'pacer identity drift')
            require(int(r['event_us'])>=int(enqueued[key]['event_us']),'pacer time reversal')
            terminal[key]=r;terminal_counts[r['event']]+=1
    require(enqueued.keys()==terminal.keys(),'pacer enqueue without terminal')
    return dict(passed=True,reservations=reserve,releases=release,completed=completed,peak_reserved_bytes=peak,
                peak_frames=peak_frames,receiver_outcomes=dict(outcomes),pacer_enqueues=len(enqueued),pacer_terminals=dict(terminal_counts))

def audit(session):return audit_rows(rows(session/'receiver_common.csv'),rows(session/'pacer_outcomes.csv'))

def fault_rows(rx,tx):
    faults=[]
    a=copy.deepcopy(rx);a[-1]['reserved_bytes']='1';faults.append(('leaked_reservation',a,tx))
    a=copy.deepcopy(rx);next(r for r in a if r['event']=='packet' and r['outcome']=='completed')['publish_check_us']=next(r for r in a if r['event']=='packet' and r['outcome']=='completed')['deadline_us'];faults.append(('deadline_equality',a,tx))
    a=copy.deepcopy(rx);a[-1]['pending_frames']='17';faults.append(('frame_capacity',a,tx))
    a=copy.deepcopy(rx);a[-1]['tombstones']='4097';faults.append(('history_capacity',a,tx))
    b=copy.deepcopy(tx);b.append(copy.deepcopy(next(r for r in b if r['event']!='enqueue')));faults.append(('duplicate_terminal',rx,b))
    b=copy.deepcopy(tx);b.pop(next(i for i,r in enumerate(b) if r['event']!='enqueue'));faults.append(('missing_terminal',rx,b))
    b=copy.deepcopy(tx);next(r for r in b if r['event']!='enqueue')['sequence']='4294967295';faults.append(('identity_drift',rx,b))
    for name,a,b in faults:
        try:audit_rows(a,b)
        except ValueError:continue
        raise ValueError('fault escaped: '+name)
    return dict(passed=True,rejected=[name for name,_,_ in faults])

def fault_checks(session):
    return fault_rows(rows(session/'receiver_common.csv'),rows(session/'pacer_outcomes.csv'))

def self_test():
    # Deliberately synthetic journal: tests the auditor, never certifies live wiring.
    base=dict(event='reserve',outcome='pending',stream_id='1',frame_id='1',chunk_count='3',reserved_bytes='7200',
              pending_frames='1',tombstones='0',recv_return_us='100',apply_begin_us='110',event_us='111',publish_check_us='0',deadline_us='190000')
    rx=[base,dict(base,event='release',reserved_bytes='0'),
        dict(base,event='packet',outcome='completed',reserved_bytes='0',pending_frames='0',publish_check_us='115',event_us='120'),
        dict(base,event='clear',reserved_bytes='0',pending_frames='0',event_us='121')]
    p=dict(event='enqueue',event_us='10',enqueue_order='1',enqueue_us='10',deadline_us='190000',stream_id='1',frame_id='1',sequence='1',chunk_index='0',packet_type='1',ip_bytes='1272')
    tx=[p,dict(p,event='dispatch',event_us='11')]
    return dict(scope='synthetic auditor test, not live integration',positive=audit_rows(rx,tx),faults=fault_rows(rx,tx))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('session',type=Path,nargs='?');p.add_argument('--self-test',action='store_true');a=p.parse_args()
    if a.self_test:print(json.dumps(self_test(),indent=2))
    else:
        p.error('session required') if a.session is None else None
        print(json.dumps(dict(audit=audit(a.session),faults=fault_checks(a.session)),indent=2))
