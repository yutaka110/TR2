"""E052 independent metadata lifetime replay; does not infer receiver delivery."""
from collections import Counter, defaultdict
from copy import deepcopy
from verify_reach_closed_loop import read, rows
from verify_reach_command import require


def audit(session, records=None):
    require(read(session/'config.effective.json')['sender_lifetime']['retain_inflight'] is True, 'retention not enabled')
    model=read(session/'flight_metadata_model.json')
    require(model['capacity']==16 and model['candidate_frames']==4 and model['deadline_us']==200000
            and model['payload_retained'] is False and model['repairs_extended'] is False, 'lifetime model changed')
    records=rows(session/'flight_metadata.csv') if records is None else records
    wire=rows(session/'action_wire.csv')
    selected={int(c['decision_id']):c for c in rows(session/'action_candidates.csv') if c['selected']=='1'}
    encoded={int(c['frame_id']):c for c in rows(session/'encoded.csv')}
    events=rows(session/'action_events.csv')
    sources=[c for c in events if c['event']=='defer']
    sends=defaultdict(list);lookup={}
    for w in wire:
        k=(int(w['event_us']),int(w['frame_id']),int(w['chunk_index']),w['kind'])
        require(k not in lookup,'ambiguous wire identity');lookup[k]=w
        if w['status']=='sent' and w['kind']!='retransmission':sends[int(w['authorization_id'])].append(w)
    cache={};uses=set();intervals=[];peak=0;previous=0;counts=Counter()
    for r in records:
        at=int(r['event_us']);fid=int(r['frame_id']);cap=int(r['capture_us']);aid=int(r['authorization_id']);g=int(r['group'])
        require(at>=previous,'lifetime time reversed');previous=at
        source=encoded[fid];size=int(source['bytes'])+56;n=(size+1199)//1200
        require(cap==int(source['capture_us']),'capture provenance')
        expected={(False,i) for i in range(n)}|({(True,i) for i in range(0,n,g) if n-i>1} if g else set())
        cutoff=int(r['wire_event_us']) if r['event']=='use' else at
        sent={(w['kind']=='fec',int(w['chunk_index'])) for w in sends[aid] if int(w['event_us'])<=cutoff}
        require(sent<=expected,'unselected fragment counted')
        require(int(r['remaining_original'])==len(expected-sent),'remaining fragments mismatch')
        event=r['event'];detail=r['detail'];counts[event+':'+detail]+=1
        if event=='evict_candidate':
            if detail=='retained':
                c=selected[aid]
                require(fid not in cache and len(cache)<16 and len(expected-sent)>0,'illegal retention admission')
                require(c['kind'] in ('FRESH','PROTECT') and c['frame_id']==r['frame_id'] and c['generation']==r['generation']
                        and c['stream_id']==r['stream_id'] and int(c['group'])==g and int(c['event_us'])<=at,'retention authorization')
                require(0<=at-cap<200000,'expired metadata retained')
                current=next(s for s in reversed(sources) if int(s['event_us'])<=at)
                require(current['generation']==r['generation'],'old generation admitted')
                cache[fid]=(aid,at)
            elif detail=='capacity_rejected':require(len(cache)==16,'false capacity rejection')
            require(int(r['cache_size'])==len(cache),'admission cache size mismatch')
        elif event in ('use','release'):
            require(fid in cache and cache[fid][0]==aid,'use/release without retention')
            require(int(r['cache_size'])==len(cache),'release/use cache size mismatch')
            if event=='use':
                k=(int(r['wire_event_us']),fid,int(r['chunk_index']),r['kind']);require(k in lookup and k not in uses,'missing/duplicate wire use')
                w=lookup[k];uses.add(k)
                require(w['status']==detail and cap==int(w['capture_us']) and r['generation']==w['generation'],'wire provenance')
                require(cache[fid][1]<=int(w['event_us'])<=at and 0<=int(w['event_us'])-cap<200000,'use outside lifetime')
                require(w['generation']==w['active_generation'],'retention extended old generation')
                if detail=='sent':require(w['kind']!='retransmission' and int(w['authorization_id'])==aid,'retention extended repair')
            else:
                if detail=='original_complete':require(not expected-sent,'premature completion')
                elif detail=='deadline':require(at-cap>=200000,'early deadline release')
                elif detail=='future_capture':require(at<cap,'false future capture')
                elif detail in ('generation_changed','stream_changed','frame_id_reused'):
                    current=next(s for s in reversed(sources) if int(s['event_us'])<=at)
                    if detail=='generation_changed':require(current['generation']!=r['generation'],'false generation release')
                else:require(detail=='shutdown','unknown release')
                intervals.append((fid,cache.pop(fid)[1],at))
        else:require(False,'unknown lifetime event')
        peak=max(peak,len(cache))
    require(not cache,'metadata survives shutdown')
    expected_uses={k for k in lookup if any(k[1]==fid and lo<=k[0]<=hi for fid,lo,hi in intervals)}
    require(uses==expected_uses,'missing retention use log')
    return dict(passed=True,events=len(records),peak_retained=peak,counts=dict(counts),retained_wire_uses=len(uses))


def fault_checks(session):
    base=rows(session/'flight_metadata.csv');variants=[]
    for event,field,value in [('evict_candidate','remaining_original','9999'),('use','authorization_id','99999999'),
                              ('use','wire_event_us','1'),('release','cache_size','999')]:
        copy=deepcopy(base);target=next(r for r in copy if r['event']==event);target[field]=value;variants.append(copy)
    copy=deepcopy(base);i=next(i for i,r in enumerate(copy) if r['event']=='use');del copy[i];variants.append(copy)
    copy=deepcopy(base);i=next(i for i,r in enumerate(copy) if r['event']=='release');del copy[i];variants.append(copy)
    rejected=0
    for copy in variants:
        try:audit(session,copy)
        except (AssertionError,KeyError,StopIteration):rejected+=1
    require(rejected==len(variants),'modified lifetime evidence accepted')
    return dict(passed=True,modified_logs_rejected=rejected)
