"""Complete E041 negative-result analysis without changing frozen code or rerunning trials.

The first finalizer stopped the pacing-cell detail audit on a real cutoff overrun.
Keep that failed report; report spacing and deadline checks independently here.
"""
import html,json,statistics,shutil
from collections import Counter
from pathlib import Path
import run_reach_hold_pacing as phase
from finalize_reach_order_ack import audit_wire
s=phase.study

def main():
    s.ROOT=phase.ROOT;out=phase.ROOT/'verification/factors_01';plan=s.read(out/'plan.json');s.check(out,plan)
    old=s.read(out/'final/decision.json');report=s.read(out/'report.json');dest=out/'final_analysis';dest.mkdir(exist_ok=False)
    result=[]
    for t in report['trials']:
        session=Path(t['session']);b=next(b for b in plan['blocks'] if b['id']==t['block']);rate=b['packet_spacing_rate_bps']
        d=next(x for x in old['results'] if x['id']==t['id']).copy();d.pop('error',None)
        cfg=s.read(session/'config.effective.json');model=s.read(session/'sender_pacing_model.json')
        s.require(cfg['sender_pacing']['packet_spacing_rate_bps']==rate==model['packet_spacing_rate_bps'],'spacing configuration')
        wire=audit_wire(session)
        traffic=s.rows(session/'ip_budget.csv');media=[r for r in traffic if r['direction']=='uplink' and r['kind'] in ('video_idr','video_delta','fec','retransmission')]
        gaps=[];within=[];violations=[]
        for a,z in zip(media,media[1:]):
            gap=int(z['event_us'])-int(a['event_us']);gaps.append(gap)
            if bytes.fromhex(a['wire_hex'])[16:20]==bytes.fromhex(z['wire_hex'])[16:20]:within.append(gap)
            target=(int(a['ip_bytes'])*8000000+rate-1)//rate if rate else 0
            if rate and gap<target:violations.append(dict(previous=a['event_id'],current=z['event_id'],gap_us=gap,required_us=target))
        s.require(len(media)>1,'vacuous spacing measurement')
        de=s.rows(session/'decode_events.csv');link=s.rows(session/'uplink_link.csv');aw=s.rows(session/'action_wire.csv')
        chunks=s.rows(session/'reassembly_events.csv');held=[r for r in chunks if r['event'] in ('missing-request-held-capture-unknown','missing-ack-held-capture-unknown')]
        ids={r['frame_id'] for r in held};completed={r['frame_id'] for r in de if r['event']=='reassembled'}
        d.update(passed=t['passed'] and wire['passed'] and not violations,core_measurement_passed=t['passed'],wire=wire,
            hold=b['require_capture_for_missing_ack'],held_events=len(held),held_frames=len(ids),held_frames_later_reassembled=len(ids&completed),
            held_frames_later_approved=len(ids&{r['frame_id'] for r in chunks if r['event']=='missing-ack-approved-deadline'}),
            spacing_rate_bps=rate,spacing_lower_bound_passed=not violations,spacing_violations=violations,media_offers=len(media),
            min_media_offer_gap_us=min(gaps),median_media_offer_gap_us=statistics.median(gaps),median_within_frame_offer_gap_us=statistics.median(within) if within else None,
            sub_1ms_gaps=sum(g<1000 for g in gaps),media_offer_kinds=dict(Counter(r['kind'] for r in media)),
            media_sent_ip_bytes=sum(int(r['ip_bytes']) for r in media if r['status']=='sent'),uplink_events=dict(Counter(r['event'] for r in link)),
            decode_events=dict(Counter(r['event'] for r in de)),decode_rejection_reasons=dict(Counter(r['reason'] for r in de if r['event']=='input_rejected')),
            action_wire_status=dict(Counter(r['status'] for r in aw)),moving_commands=t['corner']['moving_commands'])
        result.append(d)
    decision=dict(analysis_complete=True,native_runs=5,additional_native_runs=0,core_measurement_passed=report['measurement_passed'],
        all_acceptance_passed=all(t['passed'] for t in result),G4_gate_passed=False,default_promoted=False,results=result,
        negative_findings=['Pacing reduced tail drops to zero but decoded pixels and movement to zero.',
            'Frame 315 missing ACK was approved with 12016us slack, then offered 23us later with 11993us slack: 7us below the required 12000us reserve. No tolerance added.',
            'Configured full-packet interval ceil(1272*8e6/3500000)=2908us; observed media offer median 16037us. Precise cause of wait latency needs direct worker instrumentation; do not attribute all gap to Windows timer from aggregate logs alone.'],
        next='Instrument/refine pacer wait precision and queue residence; enforce missing-request slack at budget admission. Keep separate settings, then only targeted reruns after changes.',
        limitations=plan['limitations'],audit_supplement='Original final/decision.json retained. This supplement completes pacing measurements despite failed independent wire-cutoff acceptance; no threshold changes or trial replacement.')
    s.save(dest/'decision.json',decision);shutil.copyfile(Path(__file__),dest/Path(__file__).name)
    body='<h1>Reach-RT E041｜要求保留と送信間隔</h1><p><b>限定5試行完了・G4 HOLD</b>。基本計測5/5、追加締切監査4/5。新設定は既定OFF。</p><p>要求保留は断片を残して機能。送信間隔のみONはキュー損失0でも復号0枚に悪化し、既定採用しません。各条件1回の探索比較です。</p><table><tr><th>条件</th><th>保留画像</th><th>実復号</th><th>認識採用</th><th>移動指令</th><th>キュー損失</th><th>作業成功</th><th>追加監査</th></tr>'
    for d in result:
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in (d['id'],d['held_frames'],d['decode_events'].get('decoded_output',0),d['decode_events'].get('recognition_accepted',0),d['moving_commands'],d['uplink_events'].get('tail_drop',0),d['task_success'],'PASS' if d['passed'] else 'FAIL'))+'</tr>'
    body+='</table><h2>次工程</h2><p>送信待機の精度・滞留を計測し、要求送信直前の期限再検査を改善します。30試行や全姿勢の一括再実験は行っていません。</p><h2>証拠と限界</h2><pre>'+html.escape(json.dumps(decision,ensure_ascii=False,indent=2))+'</pre>'
    (dest/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E041</title><style>body{font:16px system-ui;background:#eef3f8;color:#18304a;padding:32px}table{border-collapse:collapse;background:white}td,th{padding:12px;border:1px solid #b8c8d9}pre{white-space:pre-wrap;background:white;padding:20px}</style>'+body+'</html>',encoding='utf-8')
    inputs={str(out/f):s.sha(out/f) for f in ('plan.json','report.json','final/decision.json')}
    for t in result:
        for p in Path(t['session']).iterdir():
            if p.is_file():inputs[str(p)]=s.sha(p)
    s.save(dest/'evidence.json',dict(inputs=inputs,outputs={p.name:s.sha(p) for p in dest.iterdir() if p.is_file()}))
    print(json.dumps(dict(analysis_complete=True,all_acceptance_passed=decision['all_acceptance_passed'],
        results=[{k:t[k] for k in ('id','passed','held_frames','held_frames_later_reassembled','moving_commands','median_media_offer_gap_us','median_within_frame_offer_gap_us','action_wire_status')} for t in result])))
    return 0
if __name__=='__main__':raise SystemExit(main())
