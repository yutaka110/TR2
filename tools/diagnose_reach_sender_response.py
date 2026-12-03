"""E046: saved-log sender/decoder/task timing analysis. No native execution.

Exploratory associations, not a counterfactual simulation or efficacy trial.
The 10 s common active window, own completion window and full 60 s window
are reported separately. Queue samples are not queue residence durations.
"""
import argparse,bisect,collections,csv,hashlib,html,json,math
from pathlib import Path
REPO=Path(__file__).resolve().parents[1]
SOURCE=REPO/'artifacts/reach_feedback_validation_20261005/verification/targeted_01'
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def save(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def require(v,message):
    if not v:raise AssertionError(message)
def rows(p):
    with p.open(encoding='utf-8',newline='') as f:return list(csv.DictReader(f))
def stats(values):
    a=sorted(values)
    return dict(n=len(a),median=a[(len(a)-1)//2],p95=a[math.ceil(.95*len(a))-1],maximum=a[-1]) if a else dict(n=0,median=None,p95=None,maximum=None)
def intervals(changes,start,end,initial):
    value=initial;at=start;out=[]
    for when,new in sorted(changes):
        if when<start:value=new;continue
        if when>=end:break
        if when>at:out.append((at,when,value))
        at=when;value=new
    if at<end:out.append((at,end,value))
    return out
def weighted(parts):
    length=sum(b-a for a,b,_ in parts)
    return sum((b-a)*v for a,b,v in parts)/length if length else None
def longest_constant(parts,target):
    spans=[]
    for a,b,v in parts:
        if v==target:
            if spans and spans[-1][1]==a:spans[-1]=(spans[-1][0],b)
            else:spans.append((a,b))
    return max(spans,key=lambda x:x[1]-x[0],default=None)
def boundary_checks():
    require(intervals([(2,20),(5,30)],0,5,10)==[(0,2,10),(2,5,20)],'half-open end')
    require(intervals([(2,20),(5,30)],3,6,10)==[(3,5,20),(5,6,30)],'carry-in rate')
    require(weighted([(0,2,10),(2,5,20)])==16,'duration weighting')
    require(longest_constant([(0,2,1),(2,3,1),(3,4,2),(4,5,1)],1)==(0,3),'merge floor spans')
    require(stats([])['median'] is None and stats([1,2,3])['p95']==3,'empty/quantiles')
    require(bisect.bisect_left([10,20],10)==0 and bisect.bisect_left([10,20],21)==2,'same-tick admission/censor')
    return 6

def analyze_trial(t):
    d=Path(t['session']);cfg=read(d/'config.effective.json');origin=read(d/'ip_budget_summary.json')['origin_us']
    require(origin==read(d/'uplink_link_summary.json')['origin_us']==read(d/'downlink_link_summary.json')['origin_us'],'relative clock mismatch')
    end=int(t['integration']['motion']['terminal']['applied_us']);terminal_tick=int(t['integration']['motion']['terminal']['tick'])
    names=['sender_control','scheduler','commands','world','udp_applied_commands','encoded','action_candidates','action_wire','pacer_timing','decode_events','observations','ip_budget','uplink_link']
    data={n:rows(d/(n+'.csv')) for n in names}
    controls=data['sender_control'];ctimes=[int(e['event_us']) for e in controls]
    require(ctimes==sorted(ctimes),'controller chronology')
    changes=[(int(e['event_us']),int(e['after_bps'])) for e in controls]
    offers=[e for e in data['action_candidates'] if e['selected']=='1' and e['kind'] in ('FRESH','PROTECT','REPAIR')]
    encoded={int(e['frame_id']):e for e in data['encoded']}
    idr_offers=[int(e['event_us']) for e in offers if e['kind']!='REPAIR' and encoded[int(e['frame_id'])]['idr']=='1']
    successful=set()
    for e in data['ip_budget']:
        if e['direction']=='uplink' and e['status']=='sent':
            b=bytes.fromhex(e['wire_hex'])
            if b[:4]==b'RNVP' and b[5] in (0,6):successful.add(int.from_bytes(b[8:12],'big'))
    dispatch=[e for e in data['pacer_timing'] if e['event']=='dispatch' and int(e['packet_sequence']) in successful]
    # Reconstruct when a sample first enters the 200 ms controller. This is not
    # necessarily when the rate falls: backlog and threshold rules also apply.
    evidence=rows(d/'feedback_evidence.csv') if (d/'feedback_evidence.csv').exists() else []
    waits=[];pending_reports={}
    for e in evidence:
        if e['reason']=='pending_missing':pending_reports[(int(e['stream_id']),int(e['sequence']))]=e
        if e['reason'] not in ('missing_after_wait','reordered_received'):continue
        now=int(e['event_us']);pending=int(e['pending_us']);sent=int(e['sent_us'])
        require(sent<=pending<=now,'future history/pending report')
        first=pending_reports[(int(e['stream_id']),int(e['sequence']))]
        require(int(first['event_us'])==pending,'missing notification join mismatch')
        ci=bisect.bisect_left(ctimes,now);c=controls[ci] if ci<len(controls) else None
        earliest=bisect.bisect_left(ctimes,pending)
        waits.append(dict(sequence=int(e['sequence']),sent_s=(sent-origin)/1e6,report_s=(pending-origin)/1e6,classified_s=(now-origin)/1e6,
            same_notification_batch=e['reason']=='reordered_received' and first['feedback_id']==e['feedback_id'],
            control_opportunity_shift_ms=(int(c['event_us'])-ctimes[earliest])/1000 if c else None,
            outcome=e['reason'],send_to_report_ms=(pending-sent)/1000,classification_wait_ms=(now-pending)/1000,
            first_control_s=(int(c['event_us'])-origin)/1e6 if c else None,
            report_to_control_ms=(int(c['event_us'])-pending)/1000 if c else None,
            classification_to_control_ms=(int(c['event_us'])-now)/1000 if c else None,
            first_control_reason=c['reason'] if c else 'right_censored',rate_decreased=bool(c and int(c['after_bps'])<int(c['before_bps']))))
    def timing_stats(until):
        selected=[w for w in waits if w['classified_s']<until]
        return {reason:dict(count=len(es),send_to_report_ms=stats([e['send_to_report_ms'] for e in es]),
            classification_wait_ms=stats([e['classification_wait_ms'] for e in es]),
            report_to_control_ms=stats([e['report_to_control_ms'] for e in es if e['report_to_control_ms'] is not None]),
            classification_to_control_ms=stats([e['classification_to_control_ms'] for e in es if e['classification_to_control_ms'] is not None]),
            same_notification_batch=sum(e['same_notification_batch'] for e in es),
            control_opportunity_shift_ms=stats([e['control_opportunity_shift_ms'] for e in es if e['control_opportunity_shift_ms'] is not None]),
            pushed_past_an_observed_control_update=sum((e['control_opportunity_shift_ms'] or 0)>0 for e in es),
            first_control_reasons=dict(collections.Counter(e['first_control_reason'] for e in es)),
            at_a_rate_decreasing_update=sum(e['rate_decreased'] for e in es),
            caution='multiple packet samples may share one control update; timing opportunity uses fixed observed update times only, not altered-rate network/task simulation')
            for reason in ('missing_after_wait','reordered_received') for es in [[w for w in selected if w['outcome']==reason]]}
    # Exact control-code witnesses: at the rate floor, a decrease branch can
    # reset lastIncrease even without changing rate. No alternative network
    # outcomes are synthesized from these saved observations.
    last_reset=origin;last_actual_change=origin;floor_resets=[];cooldown_only=[]
    for c in controls:
        now=int(c['event_us']);before=int(c['before_bps']);after=int(c['after_bps'])
        if now>=end:break
        if c['reason'] in ('local_backlog','reported_loss','feedback_silence','cautious_increase'):
            last_reset=now
        if before!=after:last_actual_change=now
        if before==after==1000000 and c['reason'] in ('local_backlog','reported_loss','feedback_silence'):
            floor_resets.append(dict(at_s=(now-origin)/1e6,reason=c['reason'],queue_ms=int(c['queue_us'])/1000,missing=int(c['missing'])))
        fresh=int(c['last_sample_us'])>0 and now-int(c['last_sample_us'])<500000
        if before==1000000 and c['reason']=='hold' and int(c['samples'])>=8 and int(c['missing'])*50<int(c['samples']) and int(c['queue_us'])<20000 and fresh and now-last_actual_change>=1000000 and now-last_reset<1000000:
            cooldown_only.append(dict(at_s=(now-origin)/1e6,queue_ms=int(c['queue_us'])/1000,since_last_reset_ms=(now-last_reset)/1000,since_actual_rate_change_ms=(now-last_actual_change)/1000))
    def window(a,b):
        lo=origin+round(a*1e6);hi=origin+round(b*1e6);duration=b-a
        filt=lambda name,key:[e for e in data[name] if lo<=int(e[key])<hi]
        ctrl=filt('sender_control','event_us');scheduler=filt('scheduler','snapshot_us');cmd=filt('commands','generated_us')
        pcs=[e for e in dispatch if lo<=int(e['event_us'])<hi];enc=filt('encoded','encoder_output_us')
        chosen=[e for e in offers if lo<=int(e['event_us'])<hi];wire=filt('action_wire','event_us');dec=filt('decode_events','event_us')
        occupied=[e for e in data['uplink_link'] if round(a*1e6)<=int(e['event_us'])<round(b*1e6)]
        age=[(int(e['event_us'])-int(e['capture_us']))/1000 for e in dec if e['event']=='decoded_output']
        pressure=[e for e in ctrl if int(e['queue_us'])>=60000]
        near_idr=lambda c:any(0<=int(c['event_us'])-ts<100000 for ts in idr_offers)
        parts=intervals(changes,lo,hi,3500000)
        command_changes=[(int(e['generated_us']),e['reason']) for e in data['commands']]
        command_parts=intervals(command_changes,lo,hi,'before_first_command');durations=collections.Counter()
        for start,stop,reason in command_parts:durations[reason]+=(stop-start)/1e6
        return dict(start_s=a,end_s=b,duration_s=duration,time_weighted_pacing_mbps=weighted(parts)/1e6,
            at_floor_s=sum(y-x for x,y,v in parts if v==1000000)/1e6,
            controller_reasons=dict(collections.Counter(e['reason'] for e in ctrl)),controller_queue_ms=stats([int(e['queue_us'])/1000 for e in ctrl]),
            scheduler_queue_delay_estimate_ms=stats([int(e['queued_bytes'])*8000/int(e['rate_bps']) for e in scheduler]),
            successful_dispatch_wait_ms=stats([(int(e['event_us'])-int(e['enqueue_us']))/1000 for e in pcs]),
            command_counts=dict(collections.Counter(e['reason'] for e in cmd)),command_reason_held_s=dict(durations),
            encoded_mbps=sum(int(e['bytes']) for e in enc)*8/duration/1e6,
            offered_ip_mbps=sum(int(e['ip_bytes']) for e in chosen)*8/duration/1e6,
            sent_media_ip_mbps=sum(int(e['ip_bytes']) for e in wire if e['status']=='sent')*8/duration/1e6,
            encoded_frames=len(enc),idr_frames=sum(e['idr']=='1' for e in enc),
            offered_kinds=dict(collections.Counter(e['kind']+':'+e['group'] for e in chosen)),
            wire_status=dict(collections.Counter(e['status'] for e in wire)),
            link_events=dict(collections.Counter(e['event'] for e in occupied)),
            decode_events=dict(collections.Counter(e['event'] for e in dec)),decoded_age_ms=stats(age),
            pressure_updates=len(pressure),pressure_with_idr_offer_in_previous_100ms=sum(near_idr(e) for e in pressure),
            all_updates=len(ctrl),all_updates_with_idr_offer_in_previous_100ms=sum(near_idr(e) for e in ctrl))
    own_seconds=(end-origin)/1e6
    windows=dict(common_active_0_10=window(0,10),before_task_complete=window(0,own_seconds),full_60=window(0,60))
    floor=longest_constant(intervals(changes,origin,end,3500000),1000000)
    floor_window=window((floor[0]-origin)/1e6,(floor[1]-origin)/1e6) if floor else None
    if floor_window:
        # Fixed recorded inputs only, not a replay of altered rate control.
        floor_window['rate_floor_reset_witnesses']=[e for e in floor_resets if floor_window['start_s']<=e['at_s']<floor_window['end_s']]
        floor_window['cooldown_only_witnesses']=[e for e in cooldown_only if floor_window['start_s']<=e['at_s']<floor_window['end_s']]
    # Progress is evaluated from world truth only in this offline report.
    world=data['world'][:terminal_tick];applied={int(e['physics_tick']):e for e in data['udp_applied_commands']}
    require(len(world)==terminal_tick,'world completion prefix')
    physics_reason=collections.Counter()
    for w in world:physics_reason[applied[int(w['physics_tick'])]['reason']]+=1
    command_by_sequence={int(c['sequence']):c for c in data['commands']}
    stopped=collections.Counter()
    for w in world:
        if abs(float(w['v_m_s']))+abs(float(w['w_rad_s']))<1e-8:
            ac=applied[int(w['physics_tick'])];c=command_by_sequence.get(int(ac['sequence']))
            stopped[c['reason'] if c and ac['live']=='1' else ac['reason']]+=.01
    milestones={str(x):next((float(w['simulation_s']) for w in world if float(w['x_m'])>=x),None) for x in (.5,1.,1.5,1.8)}
    timeline=[]
    # Inspectable 100 ms bins, aligned with the external trace, from 0 to 20 s.
    bins=[dict(start_s=i/10,end_s=(i+1)/10,queue_ms=[],wait_ms=[],decoded=0,expired=0,reacquiring=0,missing_finalized=0,reordered=0,rate_changes=[],tail_drop=0,trace_drop=0) for i in range(200)]
    for e in data['scheduler']:
        i=(int(e['snapshot_us'])-origin)//100000
        if 0<=i<200:bins[i]['queue_ms'].append(int(e['queued_bytes'])*8000/int(e['rate_bps']))
    for e in dispatch:
        i=(int(e['event_us'])-origin)//100000
        if 0<=i<200:bins[i]['wait_ms'].append((int(e['event_us'])-int(e['enqueue_us']))/1000)
    for e in data['decode_events']:
        i=(int(e['event_us'])-origin)//100000
        if 0<=i<200 and e['event']=='decoded_output':bins[i]['decoded']+=1
    for e in data['commands']:
        i=(int(e['generated_us'])-origin)//100000
        if 0<=i<200:
            if e['reason']=='observation_expired':bins[i]['expired']+=1
            if e['reason']=='pose_reacquiring':bins[i]['reacquiring']+=1
    for e in data['uplink_link']:
        i=int(e['event_us'])//100000
        if 0<=i<200 and e['event'] in ('tail_drop','trace_drop'):bins[i][e['event']]+=1
    for e in controls:
        i=(int(e['event_us'])-origin)//100000
        if 0<=i<200 and e['before_bps']!=e['after_bps']:bins[i]['rate_changes'].append(dict(at_s=(int(e['event_us'])-origin)/1e6,after_mbps=int(e['after_bps'])/1e6,reason=e['reason']))
    for e in waits:
        i=int(e['classified_s']*10)
        if 0<=i<200:bins[i]['missing_finalized' if e['outcome']=='missing_after_wait' else 'reordered']+=1
    capacity=[(origin+e['at_us'],e['bps']) for e in cfg['link_model']['uplink']['capacity']]
    for b in bins:
        lo=origin+round(b['start_s']*1e6);hi=origin+round(b['end_s']*1e6)
        b['pacing_mbps']=weighted(intervals(changes,lo,hi,3500000))/1e6
        b['capacity_mbps']=weighted(intervals(capacity,lo,hi,capacity[0][1]))/1e6
        b['queue_ms']=stats(b['queue_ms']);b['wait_ms']=stats(b['wait_ms']);b['after_completion']=b['start_s']>=own_seconds
        timeline.append(b)
    require(sum(b['decoded'] for b in bins)==sum(e['event']=='decoded_output' and origin<=int(e['event_us'])<origin+20000000 for e in data['decode_events']),'timeline event conservation')
    return dict(id=t['id'],session=str(d),origin_us=origin,completion_simulation_s=t['integration']['motion']['terminal']['simulation_s'],completion_wall_s=own_seconds,
        windows=windows,longest_floor_window=floor_window,waits_before_completion=timing_stats(own_seconds),waits_full_60=timing_stats(60),
        floor_resets_before_completion=floor_resets,cooldown_only_witnesses=cooldown_only,milestone_simulation_s=milestones,
        physical_stopped_s_by_command_reason=dict(stopped),applied_status_s={k:v*.01 for k,v in physics_reason.items()},
        method='Actual rate is time-weighted; queue is a sampled delay estimate; dispatch wait is successful packets only. Commands held until next command, physical stop evaluated at 100 Hz. No causal-effect claim.'),timeline,waits

def render(out,results,timelines):
    labels=['正常・両改良','小キュー・従来','小キュー・通知検証','小キュー・通知検証＋限定保護']
    body='<h1>Reach-RT E046｜保存ログによる送信制御の応答診断</h1><p>新規実通信 0 回。E045の同じ4試行を再解析。G4 HOLD／既定設定・C++の変更なし。</p><p>「送信者のキュー」と「回線モデルのキュー」を区別。共通の稼働中0〜10秒、各作業完了まで、全60秒を別に集計します。</p>'
    body+='<table><tr><th>条件</th><th>作業完了</th><th>0〜10秒 平均送信速度</th><th>同 送信待ちp95</th><th>完了前 下限滞在</th><th>完了前 画像期限切れ指令</th></tr>'
    for label,r in zip(labels,results):
        c=r['windows']['common_active_0_10'];w=r['windows']['before_task_complete']
        values=[label,f"{r['completion_simulation_s']:.2f}秒",f"{c['time_weighted_pacing_mbps']:.3f} Mbps",f"{c['successful_dispatch_wait_ms']['p95']:.1f} ms",f"{w['at_floor_s']:.2f}秒",w['command_counts'].get('observation_expired',0)]
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
    body+='</table><p>各1試行の探索解析です。通知待ちをなくした場合の作業時間は算出できません。画像内容・符号化量・候補選択・到着時刻も方式間で変わるため、時間差を単一の変更へ帰属させません。</p><h2>診断の要点</h2><p>通知検証のみの条件では、4.020〜12.700秒の8.680秒間、下限1 Mbpsを継続。下限のまま滞留判定で増速待ちの時計を14回更新し、空きキュー・低損失でも待ち時間条件が残る11更新を確認しました。単に連続した回線過負荷とは言えず、この区間の平均候補IP量は0.883 Mbps、回線キューあふれは0件でした。</p><p>0〜10秒の実送信待ちp95は従来73.4→通知検証104.1 ms。画像期限切れ指令は8→47件。同時に0.5→1.0 mの移動が2.06→4.70秒となりました。時間的な対応であり、5.60秒の完了差をすべて説明する因果推定ではありません。</p><p>受信訂正19件・27件はすべて同一通知バッチ内で、待機時間0 msでした。今回の訂正に40 msが必要だったとは言えません。一方、未訂正欠落の分類待ちは中央値50.3/52.1 ms。固定の制御周期まで含む通知到着からの時間は中央値85.5/113.0 msでした。</p><p>次は「同一バッチ内の訂正」と「別バッチを待つ猶予」を分離し、速度下限でも増速待ちを繰り返し更新する規則を小規模な比較設定で検討します。待ちの撤廃や無条件増速を今回の解析だけで採用しません。</p>'
    for label,r,timeline in zip(labels,results,timelines):
        body+='<h2>'+label+'</h2>'
        f=r['longest_floor_window']
        if f:body+=f"<p>最長の1 Mbps区間：{f['start_s']:.3f}〜{f['end_s']:.3f}秒。{len(f['rate_floor_reset_witnesses'])}回、下限のまま減速側の判定で増速待ちを更新。平均候補IP量 {f['offered_ip_mbps']:.3f} Mbps、実メディア送信 {f['sent_media_ip_mbps']:.3f} Mbps。</p>"
        body+='<details><summary>0〜20秒の100 ms時系列（完了後は灰色）</summary><table><tr><th>秒</th><th>容量/送信 Mbps</th><th>推定キュー ms 最大</th><th>実待ち ms 最大</th><th>復号</th><th>画像期限切れ/再取得</th><th>損失確定/受信訂正</th><th>回線キュー/トレース損失</th><th>速度更新理由</th></tr>'
        for b in timeline:
            values=[f"{b['start_s']:.1f}",f"{b['capacity_mbps']:.1f} / {b['pacing_mbps']:.3f}",round(b['queue_ms']['maximum'] or 0,1),round(b['wait_ms']['maximum'] or 0,1),b['decoded'],f"{b['expired']}/{b['reacquiring']}",f"{b['missing_finalized']}/{b['reordered']}",f"{b['tail_drop']}/{b['trace_drop']}",'; '.join(e['reason'] for e in b['rate_changes'])]
            body+='<tr'+(' class="after"' if b['after_completion'] else '')+'>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
        body+='</table></details><p><a href="'+r['id']+'.json">全集計・時刻付き根拠</a></p>'
    body+='<p><a href="summary.json">全体JSON</a> · <a href="plan.json">解析範囲・注意点</a> · <a href="evidence.json">入力ハッシュ</a></p>'
    (out/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Reach-RT E046</title><style>body{font:15px/1.7 system-ui;background:#eef3f8;color:#18304a;margin:32px}table{border-collapse:collapse;background:white}td,th{padding:8px;border:1px solid #b8c8d9}tr.after{color:#777;background:#eee}details{overflow:auto}h1{font-size:26px}a{color:#1263ac}</style>'+body+'</html>',encoding='utf-8')

def main():
    p=argparse.ArgumentParser();p.add_argument('--name',required=True);a=p.parse_args();require(a.name.replace('_','').isalnum(),'unsafe name')
    out=REPO/'artifacts/reach_sender_response_20261005/verification'/a.name;out.mkdir(parents=True,exist_ok=False)
    manifest=read(SOURCE/'final/evidence.json');verified=0
    for n,h in manifest['inputs'].items():require(sha(Path(n))==h,'source evidence changed '+n);verified+=1
    for n,h in manifest['outputs'].items():require(sha(SOURCE/'final'/n)==h,'source result changed '+n);verified+=1
    report=read(SOURCE/'report.json');require(report['measurement_passed'] and len(report['trials'])==4,'source run incomplete')
    code_snapshot=out/'diagnose_reach_sender_response.py';code_snapshot.write_bytes(Path(__file__).read_bytes())
    frozen_plan=read(SOURCE/'plan.json');code_inputs={}
    for name in ('research/ReachSenderControl.h','research/ReachVisualControl.cpp'):
        path=SOURCE/'source'/name;require(sha(path)==frozen_plan['source_sha256'][name],'frozen implementation changed');code_inputs[str(path)]=sha(path)
    save(out/'plan.json',dict(version='E046-v3',source=str(SOURCE),native_runs=0,analysis_type='exploratory saved-log association',
        clock='relative link/IP timestamps use budget origin, absolute sender/decode/command clocks subtract same origin; physics milestones use simulation seconds',
        windows=['common active 0-10 s','own completion prefix','whole 0-60 s (post-completion included)','longest pre-completion rate-floor interval'],
        bin_us=100000,queue_metric='sampled queued UDP payload bytes * 8 / configured pacing bps; not queue residence',
        response_metric='Missing receipt -> classification -> first controller sample (may not decrease rate)',
        exclusions='No causal estimates, no statistical significance, no mixing post-completion data into task-delay attribution; no new transport or source changes. v2 added same-batch joins; v3 restricts same-batch to received notifications (expiry is a local timer event, even when the latest feedback ID is unchanged). Preliminary analyses retained; no additional live trials.',
        boundary_checks=boundary_checks(),verified_source_files=verified,script_sha256=sha(Path(__file__))))
    results=[];timelines=[]
    for t in report['trials']:
        r,timeline,waits=analyze_trial(t);save(out/(r['id']+'.json'),r);save(out/(r['id']+'_timeline.json'),timeline);save(out/(r['id']+'_waits.json'),waits)
        results.append(r);timelines.append(timeline)
    save(out/'summary.json',dict(analysis_complete=True,native_runs=0,G4_gate_passed=False,results=results))
    render(out,results,timelines)
    inputs=dict(manifest['inputs']);inputs.update({str(SOURCE/'final'/n):h for n,h in manifest['outputs'].items()});inputs[str(SOURCE/'final/evidence.json')]=sha(SOURCE/'final/evidence.json');inputs[str(code_snapshot)]=sha(code_snapshot);inputs.update(code_inputs)
    save(out/'evidence.json',dict(inputs=inputs,outputs={p.name:sha(p) for p in out.iterdir() if p.is_file()}))
    print(json.dumps(dict(passed=True,output=str(out),native_runs=0,source_files_verified=verified)))
if __name__=='__main__':main()
