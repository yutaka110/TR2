"""E040: saved evidence diagnosis, no live run or production policy change."""
import argparse,csv,hashlib,html,json
from pathlib import Path
from collections import Counter,defaultdict
from reach_missing_header_policy import decide,boundary_checks
REPO=Path(__file__).resolve().parents[1]
ROOT=REPO/'artifacts/reach_continuity_20261004'
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def rows(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')

def diagnose(session):
    events=rows(session/'decode_events.csv');encoded={int(e['frame_id']):e for e in rows(session/'encoded.csv')}
    origin=read(session/'uplink_link_summary.json')['origin_us']
    chunks=defaultdict(list);actions=defaultdict(list);wire=defaultdict(list)
    for r in rows(session/'reassembly_events.csv'):chunks[int(r['frame_id'])].append(r)
    for r in rows(session/'action_events.csv'):actions[int(r['frame_id'])].append(r)
    for r in rows(session/'action_wire.csv'):wire[int(r['frame_id'])].append(r)
    packets={};by_frame=defaultdict(list)
    for r in rows(session/'uplink_link.csv'):
        pid=r['packet_id']
        if r['wire_hex']:
            b=bytes.fromhex(r['wire_hex']);typ=b[5]
            if typ not in (0,6):continue
            packets[pid]=dict(frame=int.from_bytes(b[16:20],'big'),chunk=int.from_bytes(b[20:22],'big'),
                chunk_count=int.from_bytes(b[22:24],'big'),type=typ,flags=int.from_bytes(b[36:40],'big'),
                ip_bytes=int(r['ip_bytes']),arrival_us=int(r['arrival_us']),events=[],
                fec_count=int.from_bytes(b[50:52],'big') if typ==6 else 0)
            by_frame[packets[pid]['frame']].append(packets[pid])
        if pid in packets:packets[pid]['events'].append(r)
    per_frame=defaultdict(list)
    for r in events:per_frame[int(r['frame_id'])].append(r)
    episodes=[];active=None;current=0
    for e in events:
        if e['event']=='au_validated':current=int(e['frame_id'])
        if e['event']=='input_accepted' and e['idr']=='1':active=e
        if e['event']=='reference_uncertain' and active:
            previous=int(e['frame_id']);assert e['reason']=='frame_gap' and current>previous+1
            missing=list(range(previous+1,current));first=missing[0];p=by_frame[first]
            outcomes=Counter(x['event'] for packet in p for x in packet['events'] if x['event'] in ('tail_drop','trace_drop','delivered'))
            originals=[x for x in p if x['type']==0 and not x['flags']&16]
            # Admission snapshot is after successful enqueue, unchanged on drop.
            admissions=[x for packet in p for x in packet['events'] if x['event'] in ('admitted','tail_drop')]
            for a in admissions:
                if a['event']=='tail_drop':assert int(a['occupied_ip_bytes'])+int(a['ip_bytes'])>8192
            terminals=[r for r in chunks[first] if r['event'] in ('expired','expired-no-slack')]
            completed=[r for r in per_frame[first] if r['event']=='reassembled']
            missing_at_retire=terminals[-1]['missing_indices'] if terminals else None
            burst=[x for x in p if not x['flags']&16]
            delivered_data={x['chunk'] for x in originals if any(a['event']=='delivered' for a in x['events'])}
            parity=[]
            for x in p:
                if x['type']!=6:continue
                protected=set(range(x['chunk'],x['chunk']+x['fec_count']))
                parity.append(dict(start=x['chunk'],count=x['fec_count'],status=[a['event'] for a in x['events'] if a['event'] in ('tail_drop','trace_drop','delivered')],
                    missing_original_indices=sorted(protected-delivered_data)))
            generation=active['generation'];outputs=[r for r in events if r['event']=='decoded_output' and r['generation']==generation]
            episodes.append(dict(idr_frame=int(active['frame_id']),generation=int(generation),last_input_before_gap=previous,
                next_input=current,first_missing_frame=first,missing_span=missing,break_us=int(e['event_us']),
                consecutive_inputs_including_idr=previous-int(active['frame_id'])+1,actual_outputs_in_generation=len(outputs),
                first_missing_is_idr=encoded[first]['idr']=='1',packet_outcomes=dict(outcomes),
                offered=any(a['event']=='offer' for a in actions[first]),reassembled=bool(completed),
                original_tail_drop_indices=sorted({x['chunk'] for x in originals if any(a['event']=='tail_drop' for a in x['events'])}),
                never_delivered_data_indices=sorted(set(range(originals[0]['chunk_count']))-{x['chunk'] for x in p if x['type']==0 and any(a['event']=='delivered' for a in x['events'])}) if originals else [],
                expiry=terminals[-1] if terminals else None,missing_at_retire=missing_at_retire,
                original_data_packets=len(originals),initial_ip_bytes=sum(x['ip_bytes'] for x in burst),
                initial_burst_span_us=max((x['arrival_us'] for x in burst),default=0)-min((x['arrival_us'] for x in burst),default=0),
                fec_groups=parity,repair_actions=[a['event'] for a in actions[first] if a['event'].startswith('repair_')],
                repair_packets=[dict(chunk=x['chunk'],outcomes=[a['event'] for a in x['events'] if a['event'] in ('tail_drop','trace_drop','delivered')],
                    delivered_us=[origin+int(a['actual_send_us']) for a in x['events'] if a['event']=='delivered']) for x in p if x['flags']&16]))
            active=None
    assert active is None,'unclosed final reference episode: handle right censoring explicitly'
    assert all(not e['first_missing_is_idr'] and e['offered'] and not e['reassembled'] and e['packet_outcomes'].get('tail_drop',0)>0 for e in episodes)
    return dict(accepted_idrs=sum(e['event']=='input_accepted' and e['idr']=='1' for e in events),episodes=episodes,
        interpretation='All recovered reference episodes end with a missing P frame whose packets encountered tail drop. This is a within-run causal-chain diagnosis, not proof that removing tail drop alone guarantees task success.')

def policies(session):
    enc={r['frame_id']:r for r in rows(session/'encoded.csv')};chunks=rows(session/'reassembly_events.csv')
    approvals=[r for r in chunks if r['event']=='missing-ack-approved-deadline']
    variants=[('current',0)]+[('guard',n) for n in (20000,40000,60000)]+[('header_required',0)]
    results=[];details=[]
    for mode,guard in variants:
        count=Counter();blocked_frames=set();later_complete=set()
        for a in approvals:
            fid=a['frame_id'];now=int(a['event_us']);send=int(a['send_us']);assert a['indices_complete']=='1'
            known='0' not in a['missing_indices'].split(';')
            # Receiver input derives ONLY from the logged header-availability
            # snapshot and receiver deadline. Encoder capture is for scoring below.
            received_capture=int(a['recovery_deadline_us'])-190000 if known else None
            decision=decide(now_us=now,send_us=send,capture_us=received_capture,missing_chunks=int(a['missing_chunks']),mode=mode,guard_us=guard)
            actual=int(enc[fid]['capture_us'])
            if known:assert received_capture==actual
            else:assert int(a['recovery_deadline_us'])==send+190000
            if mode=='current':assert decision['allow']
            late=now>=actual+178000
            count['offers']+=1;count['unknown_header']+=not known;count['allowed']+=decision['allow'];count['remaining_late']+=decision['allow'] and late
            count['blocked']+=not decision['allow'];count['timely_but_blocked']+=not decision['allow'] and not late
            if not decision['allow']:
                blocked_frames.add(fid)
                if any(r['frame_id']==fid and r['event']=='completed' and int(r['event_us'])>now for r in chunks):later_complete.add(fid)
            details.append(dict(mode=mode,guard_us=guard,frame_id=fid,approval_us=now,capture_known=known,actual_capture_us=actual,
                actual_capture_age_us=now-actual,**decision))
        results.append(dict(mode=mode,guard_us=guard,**count,affected_frames=len(blocked_frames),affected_frames_later_completed_in_original_run=len(later_complete)))
    return results,details

def main():
    p=argparse.ArgumentParser();p.add_argument('--name',default='study_01');a=p.parse_args();assert a.name.replace('_','').isalnum()
    out=ROOT/'verification'/a.name;out.mkdir(parents=True,exist_ok=False)
    old=REPO/'artifacts/reach_order_ack_20261004/verification/small_01';previous=read(old/'report.json');expected=read(old/'final/inputs.json')
    sources={str(Path(__file__).resolve()):sha(Path(__file__)),str(REPO/'tools/reach_missing_header_policy.py'):sha(REPO/'tools/reach_missing_header_policy.py')}
    for f in sources:(out/Path(f).name).write_bytes(Path(f).read_bytes())
    manifest=dict(scope='Exploratory retrospective diagnosis and receiver-known-input policy classification; no new native trials, decoder replay, or changed packet delivery',
        live_runs_added=0,production_changed=False,variants=['current','guard20ms','guard40ms','guard60ms','header_required'],
        limitations='Classifies original approved NACK events only. Feedback and retransmissions would change under a new policy; no claim of task outcome or bytes actually saved. Not preregistered or held-out evaluation.',
        source_sha256=sources,input_sha256={str(old/'report.json'):sha(old/'report.json')})
    cases=[];tests=boundary_checks()
    names=['decode_events.csv','encoded.csv','reassembly_events.csv','action_events.csv','action_wire.csv','uplink_link.csv','uplink_link_summary.json']
    for t in previous['trials']:
        session=Path(t['session'])
        for name in names:
            path=session/name;assert sha(path)==expected[str(path)],'historical input changed';manifest['input_sha256'][str(path)]=sha(path)
        diagnosis=diagnose(session);comparison,details=policies(session)
        save(out/(t['id']+'_episodes.json'),diagnosis);save(out/(t['id']+'_policy_events.json'),details)
        cases.append(dict(id=t['id'],diagnosis=diagnosis,policies=comparison))
    report=dict(passed=True,boundary_checks=tests,new_live_trials=0,production_changed=False,cases=cases,G4_gate_passed=False,
        recommendation=dict(continuity='Compare packet pacing and limited protection of IDR descendants using sender-known backlog and causal feedback; do not merely lengthen reorder wait.',
            deadline='First compare holding missing-ACK requests until capture header is available while keeping passive retention unchanged. Fixed margins are heuristics unless capture-to-send delay has an enforced upper bound.',
            tradeoff='Header-required policy blocks useful requests too; repeated/independently protected capture metadata is a separate budgeted protocol option, not implemented.'))
    save(out/'manifest.json',manifest);save(out/'report.json',report)
    table=''
    for c in cases:
        for r in c['policies']:
            values=[c['id'],r['mode']+' '+str(r['guard_us']//1000),r['offers'],r['blocked'],r['timely_but_blocked'],r['remaining_late']]
            table+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
    page='<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E040</title><style>body{font:16px system-ui;margin:40px;background:#eef3f8;color:#19364f}td,th{padding:10px;border-bottom:1px solid #ccd}table{border-collapse:collapse;background:white}p{max-width:1000px;line-height:1.8}</style><h1>IDR後の参照断絶と仮期限</h1><p>保存済み2試行の診断。新規実通信0回・実アプリ変更なし。20 ms側2世代／80 ms側10世代すべてで、最初に欠けたP画像にキューあふれがあり、再構成できず参照が途切れました。</p><table><tr><th>条件</th><th>方式 / 余裕ms</th><th>元の要求</th><th>抑止候補</th><th>期限内だが抑止</th><th>遅すぎる要求の残存</th></tr>'+table+'</table><p>元ログの要求を分類した結果で、変更後のネットワーク再現ではありません。60 ms余裕で今回の遅い要求は残りませんが、一般的保証はありません。ヘッダ取得まで要求を保留する案は、期限内の要求も止める代償があります。</p><p>次は参照画像列のペーシングと、撮影時刻不明時の要求保留を独立の比較機能として検証。到着済み断片の保持と制御画像200 ms期限は維持します。G4 HOLD。</p><p><a href="report.json">全結果・画像ごとの根拠</a> ／ <a href="manifest.json">入力・ソース・適用範囲</a></p></html>'
    (out/'index.html').write_text(page,encoding='utf-8')
    save(out/'evidence.json',{f.name:sha(f) for f in out.iterdir() if f.is_file()})
    print(json.dumps(dict(passed=True,boundary_checks=tests,new_live_trials=0,cases=[dict(id=c['id'],episodes=len(c['diagnosis']['episodes']),policies=c['policies']) for c in cases])));return 0

if __name__=='__main__':raise SystemExit(main())
