"""E054 saved-evidence joins. Never launches GE3 or invents packet receive times."""
import argparse,csv,html,json,re
from collections import Counter,defaultdict
from pathlib import Path
import run_reach_flight_pair as pair
s=pair.s
SOURCE=pair.ROOT/'verification/paired_01'
ROOT=s.REPO/'artifacts/reach_arrival_deadline_20261005'

def relation(dispatch,retired,deadline):
    # The relay timestamp is sampled BEFORE sendto: it is a receive lower bound.
    if dispatch is None:return 'no_relay_dispatch'
    if retired is None:return 'no_retirement'
    if dispatch>retired:return 'dispatch_after_retirement'
    if dispatch==retired:return 'same_timestamp_unresolved'
    return 'dispatch_before_retirement_receive_time_unknown'

def checks():
    s.require(relation(101,100,110)=='dispatch_after_retirement','strict after')
    s.require(relation(100,100,110)=='same_timestamp_unresolved','same time')
    s.require(relation(99,100,110)=='dispatch_before_retirement_receive_time_unknown','before is not receipt')
    s.require(relation(None,100,110)=='no_relay_dispatch','absent dispatch')
    s.require(relation(99,None,110)=='no_retirement','completed case')
    s.require(178000+12000>=190000 and 177999+12000<190000,'12 ms equality')
    return 6

def header(row):
    b=bytes.fromhex(row['wire_hex'])
    if b[:4]!=b'RNVP' or b[5] not in (0,6):return None
    fid=int.from_bytes(b[16:20],'big');flags=int.from_bytes(b[36:40],'big')
    return dict(frame=fid,sequence=int.from_bytes(b[8:12],'big'),chunk=int.from_bytes(b[20:22],'big'),chunks=int.from_bytes(b[22:24],'big'),
                kind='retransmission' if flags&16 else 'fec' if b[5]==6 else 'video_idr' if flags&1 else 'video_delta',length=len(b),stream=int.from_bytes(b[12:16],'big'))

def packet_checks(p,rx,tx):
    key=(p['sequence'],p['frame'],p['chunk'],p['length'])
    s.require(tx[key]==1,'send trace identity/count mismatch')
    if p['terminal']=='delivered':s.require(rx[key]==1,'delivered packet lacks unique receiver receipt')
    else:s.require(rx[key]==0,'dropped packet has receiver receipt')

def analyze(session,post,episodes):
    origin=s.read(session/'ip_budget_summary.json')['origin_us'];s.require(origin==s.read(session/'uplink_link_summary.json')['origin_us'],'clock origin mismatch')
    encoded={int(e['frame_id']):e for e in s.rows(session/'encoded.csv')}
    flight=s.rows(session/'flight_metadata.csv');wire=s.rows(session/'action_wire.csv');reassembly=s.rows(session/'reassembly_events.csv');dec=s.rows(session/'decode_events.csv')
    stderr=(session.parent.parent/'stderr.txt').read_text(encoding='utf-8')
    traces={kind:Counter(tuple(map(int,m.groups())) for m in re.finditer(r'^packet_'+kind+r',(\d+),(\d+),(\d+),(\d+)\s*$',stderr,re.M)) for kind in ('rx','tx')}
    budget=s.rows(session/'ip_budget.csv');link=s.rows(session/'uplink_link.csv');links=defaultdict(list)
    for e in link:links[e['packet_id']].append(e)
    material={}
    for events in links.values():
        e=events[0];h=header(e)
        if h is None:continue
        terminal=[x for x in events if x['event'] in ('delivered','tail_drop','trace_drop','cancelled_at_close','propagation_cancelled_at_close')]
        s.require(len(terminal)==1,'relay terminal partition');t=terminal[0]
        material[e['wire_hex']]=dict(**h,packet_id=int(e['packet_id']),terminal=t['event'],
            dispatch_us=origin+int(t['actual_send_us']) if t['event']=='delivered' else None,
            relay_arrival_us=origin+int(e['arrival_us']),scheduled_us=origin+int(t['scheduled_delivery_us']) if t['event']=='delivered' else None)
    packets=[];bykey={}
    for b in budget:
        if b['direction']!='uplink' or b['status']!='sent' or header(b) is None:continue
        s.require(b['wire_hex'] in material,'sent packet absent from link');p=dict(material[b['wire_hex']]);p['budget_send_us']=origin+int(b['event_us'])
        s.require(p['relay_arrival_us']>=p['budget_send_us'],'relay arrival before send admission');packet_checks(p,traces['rx'],traces['tx'])
        p['received']=traces['rx'][(p['sequence'],p['frame'],p['chunk'],p['length'])]==1
        packets.append(p)
        if p['kind']!='retransmission':
            key=(p['frame'],p['chunk'],p['kind']);s.require(key not in bykey,'ambiguous original packet');bykey[key]=p
    retained_packets=[];wire_keys={(e['event_us'],e['frame_id'],e['chunk_index'],e['kind']):e for e in wire}
    for e in flight:
        if e['event']!='use' or e['detail']!='sent':continue
        w=wire_keys[(e['wire_event_us'],e['frame_id'],e['chunk_index'],e['kind'])];p=dict(bykey[(int(e['frame_id']),int(e['chunk_index']),e['kind'])])
        s.require(int(w['event_us'])<=p['budget_send_us']<=int(e['event_us']),'retained send clock join')
        p['wire_us']=int(w['event_us']);p['use_log_us']=int(e['event_us']);retained_packets.append(p)
    targets=sorted({p['frame'] for p in retained_packets if p['kind']!='fec'})
    s.require(targets==post['results'][1]['retained']['original_data_frame_ids'] and len(targets)==25,'target set drift')
    breaks=[e for e in episodes['episodes'] if e['end']=='reference_broken' and not e.get('gap_directly_to_accepted_idr',False)]
    s.require(len(breaks)==7,'reference cohort drift')
    focus=sorted(set(targets)|{e['first_missing_frame'] for e in breaks});frames=[]
    for fid in focus:
        cap=int(encoded[fid]['capture_us']);rs=[e for e in reassembly if int(e['frame_id'])==fid];ds=[e for e in dec if int(e['frame_id'])==fid]
        retired=[e for e in rs if e['outcome']=='expired'];complete=[e for e in rs if e['event']=='completed']
        s.require(len(retired)+len(complete)==1,'frame terminal partition');ret=retired[0] if retired else None
        deadline=int(ret['recovery_deadline_us']) if ret else cap+190000;at=int(ret['event_us']) if ret else None
        if ret:
            s.require(deadline==cap+190000,'capture deadline differs')
            if ret['event']=='expired-no-slack':s.require(at<deadline and at+12000>=deadline,'early expiry outside slack rule')
            else:s.require(ret['event']=='expired' and at>=deadline,'unexpected retirement')
        rejection=[dict(event_us=int(e['event_us']),reason=e['reason']) for e in ds if e['event']=='input_rejected']
        selected=[dict(p) for p in retained_packets if p['frame']==fid];all_packets=[p for p in packets if p['frame']==fid]
        for p in selected:
            p.update(capture_us=cap,retirement_us=at,deadline_us=deadline,arrival_relation=relation(p['dispatch_us'],at,deadline),
                send_age_ms=(p['budget_send_us']-cap)/1000,dispatch_age_ms=(p['dispatch_us']-cap)/1000 if p['dispatch_us'] else None)
        missing={int(x) for x in ret['missing_indices'].split(';') if x} if ret else set()
        absent=[]
        for idx in missing:
            candidates=[p for p in all_packets if p['chunk']==idx and p['kind'] in ('video_delta','video_idr')]
            absent.append(dict(chunk=idx,original_send_recorded=bool(candidates),packets=[dict(p,arrival_relation=relation(p['dispatch_us'],at,deadline)) for p in candidates]))
        frame=dict(frame=fid,target=fid in targets,capture_us=cap,capture_s=(cap-origin)/1e6,retirement_event=ret['event'] if ret else None,
            retirement_us=at,retirement_age_ms=(at-cap)/1000 if at else None,deadline_us=deadline,missing_at_retirement=sorted(missing),missing_details=absent,
            reassembled=bool(complete),completed_us=int(complete[0]['event_us']) if complete else None,rejection=rejection,
            decoded=any(e['event']=='decoded_output' for e in ds),retained_packets=selected,
            network_drop_packets=sum(p['terminal'] in ('tail_drop','trace_drop') for p in all_packets),
            receiver_packets=sum(p['received'] for p in all_packets),sender_status=dict(Counter(e['status'] for e in wire if int(e['frame_id'])==fid)))
        frames.append(frame)
    targets_rows=[f for f in frames if f['target']];fmap={f['frame']:f for f in frames}
    detail=[]
    for e in breaks:
        f=fmap[e['first_missing_frame']];s.require(f['retirement_us']<e['end_us'],'break before retirement')
        detail.append(dict(first_missing_frame=e['first_missing_frame'],missing_span=e['missing_span'],break_s=(e['end_us']-origin)/1e6,
            retirement_event=f['retirement_event'],retirement_before_break_ms=(e['end_us']-f['retirement_us'])/1000,
            next_accepted_idr=e['next_accepted_idr'],recovery_wait_ms=e['recovery_wait_us']/1000 if e['recovery_wait_us'] is not None else None,
            network_drop_packets=f['network_drop_packets'],retained_data_target=f['target']))
    data=[p for f in targets_rows for p in f['retained_packets'] if p['kind']!='fec']
    return dict(origin_us=origin,packet_receipts_checked=len(packets),targets=targets,frames=frames,breaks=detail,
        summary=dict(target_frames=len(targets_rows),retirement_events=dict(Counter(f['retirement_event'] or 'completed' for f in targets_rows)),
            reassembled=sum(f['reassembled'] for f in targets_rows),decoded=sum(f['decoded'] for f in targets_rows),
            input_rejections=dict(Counter(e['reason'] for f in targets_rows for e in f['rejection'])),
            retained_data_packets=len(data),retained_data_receipts=sum(p['received'] for p in data),
            retained_data_relations=dict(Counter(p['arrival_relation'] for p in data)),
            frames_dispatch_after_retirement=sum(any(p['arrival_relation']=='dispatch_after_retirement' for p in f['retained_packets'] if p['kind']!='fec') for f in targets_rows),
            frames_network_drop=sum(f['network_drop_packets']>0 for f in targets_rows),
            missing_original_not_sent=sum(not m['original_send_recorded'] for f in targets_rows for m in f['missing_details']),
            seven_breaks_after_early_retirement=all(e['retirement_event']=='expired-no-slack' for e in detail)))

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--name',default='analysis_01');args=parser.parse_args();s.require(args.name.replace('_','').isalnum(),'unsafe name')
    pair.verify(SOURCE);ev=s.read(SOURCE/'evidence.json');inputs={}
    for f,h in ev['inputs'].items():s.require(s.sha(Path(f))==h,'source evidence changed');inputs[f]=h
    for f,h in ev['outputs'].items():s.require(s.sha(SOURCE/f)==h,'output evidence changed');inputs[str(SOURCE/f)]=h
    delivery=s.read(SOURCE/'delivery.json')
    post=SOURCE/'postflight.json';s.require(s.sha(post)==delivery['sha256'][str(post.resolve())],'postflight changed');inputs[str(post)]=s.sha(post)
    report=s.read(SOURCE/'report.json');s.require(report['passed'],'invalid source pair');session=Path(report['trials'][1]['session'])
    stderr=session.parent.parent/'stderr.txt';inputs[str(stderr)]=s.sha(stderr)
    out=ROOT/'verification'/args.name;out.mkdir(parents=True,exist_ok=False)
    s.save(out/'analysis_plan.json',dict(created=s.now(),stage='E054',scope='Post-hoc descriptive diagnosis of saved ON 25 retained-data frames and 7 reference breaks. No native run or threshold modification.',
        rules='Exact identities from wire bytes and sequence/frame/chunk/length; relay pre-send time is a lower bound, never receive time. Strict later-than-retirement proves late dispatch; equal/earlier leaves receive time unknown.',
        limitation='packet_rx has identity but no timestamp. Missing original send is not attributed to a particular pacer drop without a per-packet record.',
        input_hashes=inputs,tool_sha256=s.sha(Path(__file__)),boundary_checks=checks(),native_trials=0))
    result=analyze(session,s.read(post),s.read(SOURCE/'on.reference.json'));result.update(passed=True,native_trials=0,verified_prior_hashes=len(ev['inputs'])+len(ev['outputs'])+1)
    # Negative evidence checks: missing receipt and changed length must be detected.
    fake=dict(sequence=1,frame=2,chunk=3,length=100,terminal='delivered');key=(1,2,3,100);negative=0
    for rx,tx in [(Counter(),Counter({key:1})),(Counter({(1,2,3,99):1}),Counter({key:1})),(Counter({key:2}),Counter({key:1}))]:
        try:packet_checks(fake,rx,tx)
        except AssertionError:negative+=1
    s.require(negative==3,'negative identity checks');result['negative_checks']=negative;s.save(out/'analysis.json',result)
    for name,records in [('frames.csv',[{k:v for k,v in f.items() if not isinstance(v,(dict,list))} for f in result['frames']]),('retained_packets.csv',[p for f in result['frames'] for p in f['retained_packets']]),('breaks.csv',result['breaks'])]:
        with (out/name).open('w',newline='',encoding='utf-8') as file:
            w=csv.DictWriter(file,fieldnames=list(records[0]));w.writeheader();w.writerows(records)
    body='<h1>Reach-RT E054｜元断片の到着・回復期限・参照断絶</h1><p>保存ログのみ。追加試行0回、G4 HOLD・既定OFF。受信ログに断片ごとの時刻はなく、中継の送出時刻を受信時刻とは扱いません。</p><pre>'+html.escape(json.dumps(result['summary'],ensure_ascii=False,indent=2))+'</pre>'
    body+='<table><tr><th>画像</th><th>25対象</th><th>受信側終端</th><th>撮影から ms</th><th>未完成断片</th><th>復号拒否</th></tr>'
    for f in result['frames']:
        vals=[f['frame'],f['target'],f['retirement_event'] or 'completed',f['retirement_age_ms'],f['missing_at_retirement'],[e['reason'] for e in f['rejection']]]
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in vals)+'</tr>'
    body+='</table><p><a href="analysis.json">時刻と全照合</a> · <a href="retained_packets.csv">保持断片</a> · <a href="breaks.csv">参照断絶</a></p>'
    (out/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E054</title><style>body{font:16px/1.6 system-ui;margin:32px;color:#17384d;background:#f3f7fb}td,th{padding:8px;border:1px solid #bbcedd}table{border-collapse:collapse;background:white}</style>'+body+'</html>',encoding='utf-8')
    for f,h in inputs.items():s.require(s.sha(Path(f))==h,'input changed during analysis')
    s.save(out/'evidence.json',dict(inputs=inputs,tool_sha256=s.sha(Path(__file__)),outputs={p.name:s.sha(p) for p in out.iterdir() if p.is_file()}))
    print(json.dumps(dict(passed=True,summary=result['summary'],packets=result['packet_receipts_checked'],boundaries=6,negative_checks=negative,native_trials=0)))

if __name__=='__main__':main()
