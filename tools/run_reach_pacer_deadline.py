"""E042: high-resolution pacing and final missing-request deadline admission.

Three fixed 60-second development trials; no repeated pose/pilot campaign.
"""
import argparse,html,json,shutil,statistics
from collections import Counter
from pathlib import Path
import run_reach_temporal_study as s
from finalize_reach_order_ack import audit_wire
ROOT=s.REPO/'artifacts/reach_pacer_deadline_20261004'

def prepare(out,unit):
    build=s.read(ROOT/'verification/build_01/report.json');u=ROOT/'verification'/unit/'report.json'
    s.require(build['passed'] and s.read(u)['passed'],'build/units not passed')
    sources=dict(build['source_hashes'])
    for f,h in sources.items():s.require(s.sha(s.REPO/f)==h,'native source changed '+f)
    for p in (s.REPO/'tools').glob('*'):
        if p.suffix in ('.py','.cpp','.vcxproj'):sources[p.relative_to(s.REPO).as_posix()]=s.sha(p)
    old=s.REPO/'artifacts/reach_hold_pacing_20261004/verification/factors_01';previous=s.read(old/'plan.json');out.mkdir(parents=True,exist_ok=False)
    for f,h in previous['condition_sha256'].items():
        s.require(s.sha(old/f)==h,'historical condition changed');dest=out/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(old/f,dest)
    normal=previous['blocks'][0];small=previous['blocks'][2]
    blocks=[dict(normal,id='normal_spacing',packet_spacing_rate_bps=3500000),dict(small,id='small_base'),dict(small,id='small_spacing',packet_spacing_rate_bps=3500000)]
    plan=dict(created=s.now(),blocks=blocks,trials=3,duration_s=60,
        scope='New implementation normal spacing regression plus small-queue spacing OFF/ON. Hold OFF, IDR passive ON, gap80ms, R joint lambda1, existing model and all budgets unchanged.',
        acceptance='Full core audits; every missing request has deadline metadata and post-lock/final pre-send checks; no charge for expiration; sent media respects IP spacing; high-resolution timer available with no wait failures. Task outcomes retained separately.',
        failure_policy='No retries/replacements. Core audit/native failure stops after current block; independent deadline/timing audit finalized from all retained completed trials.',
        targets='Normal spacing task completes; small spacing restores at least some actual decoded pixels and moving commands; wake lateness and cache rejection reported. Single-trial engineering targets, not statistical superiority.',
        limitations='Fixed order, one trial per cell; prior E041 is historical comparison, not paired efficacy proof. No combined hold+spacing treatment; no G5 or G4 pass claim.',
        source_sha256=sources,condition_sha256={p.relative_to(out).as_posix():s.sha(p) for p in out.rglob('*.json')},exe_sha256=s.sha(ROOT/'bin/Release/GE3.exe'),
        model_sha256=s.sha(s.MODEL),cal_sha256=s.sha(Path(str(s.MODEL)+'.cal')),unit_report=str(u),unit_sha256=s.sha(u))
    s.save(out/'plan.json',plan);(out/'plan.sha256').write_text(s.sha(out/'plan.json'));shutil.copyfile(ROOT/'bin/Release/GE3.exe',out/'GE3.frozen.exe')
    for f in sources:
        dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(s.REPO/f,dest)
    print(json.dumps(dict(prepared=str(out),trials=3)));return 0

def quant(values):
    a=sorted(values)
    return dict(n=len(a),median=statistics.median(a),p95=a[min(len(a)-1,int(len(a)*.95))],max=max(a)) if a else dict(n=0,median=None,p95=None,max=None)

def audit(session,rate):
    cfg=s.read(session/'config.effective.json');model=s.read(session/'sender_pacing_model.json');stats=s.read(session/'pacer_summary.json')
    s.require(cfg['sender_pacing']['packet_spacing_rate_bps']==rate==model['packet_spacing_rate_bps'] and model['version']=='packet_spacing_v2','pacer setting/version')
    if rate:s.require(stats['high_resolution_timer_available'] and stats['wait_failures']==0,'precise timer unavailable/failure')
    s.require(s.read(session/'receiver_recovery_model.json')['missing_ack_admission_gate'],'deadline hook missing')
    wire=audit_wire(session)
    traffic=s.rows(session/'ip_budget.csv');admission=s.rows(session/'deadline_admission.csv');origin=s.read(session/'ip_budget_summary.json')['origin_us']
    bykey={};violations=[];returned_late=[]
    for a in admission:
        key=(a['direction'],a['frame_id'],a['packet_sequence']);s.require(key not in bykey,'duplicate deadline journal');bykey[key]=a
        if a['status'] in ('admission_expired','pre_send_expired'):
            at=int(a['check_us'] if a['status']=='admission_expired' else a['pre_send_us']);s.require(at>=int(a['deadline_us']),'premature expiration')
        else:
            if int(a['check_us'])>=int(a['deadline_us']):violations.append(a)
            if a['status']=='sent' and int(a['pre_send_us'])>=int(a['deadline_us']):violations.append(a)
            if a['status']=='sent' and int(a['return_us'])>=int(a['deadline_us']):returned_late.append(a)
    offers=set()
    for r in traffic:
        b=bytes.fromhex(r['wire_hex'])
        if b[:4]!=b'RNVP':continue
        key=(r['direction'],str(int.from_bytes(b[16:20],'big')),str(int.from_bytes(b[8:12],'big')));offers.add(key)
        if r['kind']=='nack':
            s.require(key in bykey,'missing request bypassed deadline admission');a=bykey[key]
            s.require(a['status']==r['status'] and int(a['check_us'])==origin+int(r['event_us']),'deadline/budget event mismatch')
    for key,a in bykey.items():
        if a['status'] in ('admission_expired','pre_send_expired'):s.require(key not in offers,'expired packet entered budget ledger')
    media=[r for r in traffic if r['direction']=='uplink' and r['status']=='sent' and r['kind'] in ('video_idr','video_delta','fec','retransmission')]
    gaps=[];spacing=[]
    for a,b in zip(media,media[1:]):
        gap=int(b['event_us'])-int(a['event_us']);gaps.append(gap);need=(int(a['ip_bytes'])*8000000+rate-1)//rate if rate else 0
        if rate and gap<need:spacing.append(dict(previous=a['event_id'],current=b['event_id'],gap_us=gap,required_us=need))
    s.require(len(media)>1,'vacuous spacing audit')
    timing=s.rows(session/'pacer_timing.csv');waits=[r for r in timing if r['event']=='precise_wait'];dispatch=[r for r in timing if r['event']=='dispatch']
    if rate:s.require(waits and not any(r['event']=='fallback_wait' for r in timing),'missing precise wait evidence/fallback')
    ages=[int(r['event_us'])-int(r['enqueue_us']) for r in dispatch]
    de=s.rows(session/'decode_events.csv');aw=s.rows(session/'action_wire.csv');link=s.rows(session/'uplink_link.csv')
    return dict(passed=wire['passed'] and not violations and not spacing,wire=wire,pacer=stats,
        deadline_violations=violations,deadline_status_counts=dict(Counter(r['status'] for r in admission)),
        missing_request_admission_counts=dict(Counter(r['status'] for r in admission if r['kind']=='nack')),
        send_return_after_deadline=returned_late,spacing_violations=spacing,spacing_rate_bps=rate,media_sent_packets=len(media),
        media_sent_kinds=dict(Counter(r['kind'] for r in media)),media_sent_gap_us=quant(gaps),
        wake_lateness_us=quant([max(0,int(r['event_us'])-int(r['due_us'])) for r in waits]),queue_residence_us=quant(ages),
        decode_events=dict(Counter(r['event'] for r in de)),action_wire_status=dict(Counter(r['status'] for r in aw)),uplink_events=dict(Counter(r['event'] for r in link)))

def finalize(out):
    plan=s.read(out/'plan.json');s.check(out,plan);r=s.read(out/'report.json');dest=out/'final';dest.mkdir(exist_ok=False);result=[]
    for t in r['trials']:
        b=next(b for b in plan['blocks'] if b['id']==t['block']);a=dict(id=t['id'],core_passed=t['passed'],task_success=t['task_success'],moving_commands=t.get('corner',{}).get('moving_commands'),session=t.get('session'),passed=False)
        try:a.update(audit(Path(t['session']),b['packet_spacing_rate_bps']))
        except Exception as e:a['error']=repr(e)
        result.append(a)
    targets=len(result)==3 and result[0]['task_success'] and result[-1].get('decode_events',{}).get('decoded_output',0)>0 and (result[-1].get('moving_commands') or 0)>0
    decision=dict(analysis_complete=True,complete=r['complete'],all_acceptance_passed=r['measurement_passed'] and all(t['passed'] for t in result),engineering_targets_met=targets,
        G4_gate_passed=False,default_promoted=False,results=result,limitations=plan['limitations'])
    s.save(dest/'decision.json',decision)
    body='<h1>Reach-RT E042｜送信待機と要求締切</h1><p>各60秒・限定3試行。G4 HOLD、既定設定への昇格なし。</p><table><tr><th>条件</th><th>復号</th><th>認識</th><th>移動指令</th><th>キュー損失</th><th>作業成功</th><th>監査</th></tr>'
    for t in result:
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in (t['id'],t.get('decode_events',{}).get('decoded_output',0),t.get('decode_events',{}).get('recognition_accepted',0),t['moving_commands'],t.get('uplink_events',{}).get('tail_drop',0),t['task_success'],t['passed']))+'</tr>'
    body+='</table><pre>'+html.escape(json.dumps(decision,ensure_ascii=False,indent=2))+'</pre>'
    (dest/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E042</title><style>body{font:16px system-ui;background:#eef3f8;color:#18304a;padding:32px}table{border-collapse:collapse;background:white}td,th{padding:12px;border:1px solid #b8c8d9}pre{white-space:pre-wrap;background:white;padding:20px}</style>'+body+'</html>',encoding='utf-8')
    inputs={str(out/f):s.sha(out/f) for f in ('plan.json','report.json')}
    for t in result:
        if t['session']:
            for p in Path(t['session']).iterdir():
                if p.is_file():inputs[str(p)]=s.sha(p)
    s.save(dest/'evidence.json',dict(inputs=inputs,outputs={p.name:s.sha(p) for p in dest.iterdir() if p.is_file()}))
    print(json.dumps(dict(all_acceptance_passed=decision['all_acceptance_passed'],engineering_targets_met=targets,results=[{k:t.get(k) for k in ('id','passed','task_success','error')} for t in result])))
    return 0 if decision['all_acceptance_passed'] else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','run','finalize']);p.add_argument('--name',required=True);p.add_argument('--unit-name',default='units_02');a=p.parse_args()
    s.require(a.name.replace('_','').isalnum() and a.unit_name.replace('_','').isalnum(),'invalid name');s.ROOT=ROOT;out=ROOT/'verification'/a.name
    raise SystemExit(prepare(out,a.unit_name) if a.mode=='prepare' else s.run(out) if a.mode=='run' else finalize(out))
