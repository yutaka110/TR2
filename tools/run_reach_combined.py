"""E043: fixed improved pacer, capture-header request holding, reference continuity."""
import argparse, html, json, shutil
from pathlib import Path
from collections import Counter, defaultdict
import run_reach_temporal_study as s
from run_reach_pacer_deadline import ROOT, audit, quant
from diagnose_reach_reference_chain import diagnose, boundary_checks


def prepare(out):
    build=s.read(ROOT/'verification/build_01/report.json')
    unit=ROOT/'verification/units_02/report.json'
    s.require(build['passed'] and s.read(unit)['passed'], 'prior build/units failed')
    sources=dict(build['source_hashes'])
    for f,h in sources.items(): s.require(s.sha(s.REPO/f)==h, 'native source changed '+f)
    prior=ROOT/'verification/targeted_01'; old=s.read(prior/'plan.json')
    s.require(s.sha(ROOT/'bin/Release/GE3.exe')==old['exe_sha256'], 'binary changed')
    tests=boundary_checks()
    for p in (s.REPO/'tools').glob('*'):
        if p.suffix in ('.py','.cpp','.vcxproj'): sources[p.relative_to(s.REPO).as_posix()]=s.sha(p)
    out.mkdir(parents=True,exist_ok=False)
    for f,h in old['condition_sha256'].items():
        s.require(s.sha(prior/f)==h, 'historical condition changed')
        dest=out/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(prior/f,dest)
    normal=old['blocks'][0];small=old['blocks'][2]
    blocks=[dict(normal,id='normal_hold',require_capture_for_missing_ack=True),
            dict(small,id='small_no_hold',require_capture_for_missing_ack=False),
            dict(small,id='small_hold',require_capture_for_missing_ack=True)]
    plan=dict(created=s.now(),blocks=blocks,trials=3,duration_s=60,analysis_boundary_checks=tests,
        scope='Normal combined regression plus fresh small-queue hold OFF/ON pair. Improved pacer fixed 3.5 Mbps; passive IDR ON, gap80ms, joint lambda1, same trace/codec/model/budgets.',
        acceptance='Existing core/causality/pose/IP/deadline/spacing audits. Hold ON approvals require received capture header and actual capture deadline; no late capture-based software NACK offers. Every accepted IDR accounted for. Task success separate.',
        targets='Normal combined run completes task; small hold ON retains actual decoded images and moving commands. Report adverse effects and all failures.',
        failure_policy='No retries or replacement. Core/native failure stops after current block; finalize all retained trials.',
        limitations='One trial per cell, fixed order; not statistical efficacy, not a complete 2x2 interaction experiment. Normal OFF is historical only. OS return timing is separate from pre-send software checks. G4 HOLD, no defaults promoted.',
        source_sha256=sources,condition_sha256={p.relative_to(out).as_posix():s.sha(p) for p in out.rglob('*.json')},
        exe_sha256=s.sha(ROOT/'bin/Release/GE3.exe'),model_sha256=s.sha(s.MODEL),cal_sha256=s.sha(Path(str(s.MODEL)+'.cal')),
        reused_unit_report=str(unit),reused_unit_sha256=s.sha(unit))
    s.save(out/'plan.json',plan);(out/'plan.sha256').write_text(s.sha(out/'plan.json'))
    shutil.copyfile(ROOT/'bin/Release/GE3.exe',out/'GE3.frozen.exe')
    for f in sources:
        dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(s.REPO/f,dest)
    print(json.dumps(dict(prepared=str(out),trials=3,boundary_checks=tests)))
    return 0


def hold_audit(session,enabled):
    enc={r['frame_id']:r for r in s.rows(session/'encoded.csv')}
    re=s.rows(session/'reassembly_events.csv');per=defaultdict(list)
    for r in re: per[r['frame_id']].append(r)
    held=[r for r in re if r['event'] in ('missing-request-held-capture-unknown','missing-ack-held-capture-unknown')]
    approvals=[r for r in re if r['event']=='missing-ack-approved-deadline']
    unknown=0
    for r in approvals:
        s.require(r['indices_complete']=='1','incomplete approval snapshot')
        known='0' not in r['missing_indices'].split(';')
        unknown+=not known
        if known: s.require(int(r['recovery_deadline_us'])==int(enc[r['frame_id']]['capture_us'])+190000,'capture deadline mismatch')
        if enabled: s.require(known,'hold policy approved without header')
    if not enabled: s.require(not held,'held requests with policy off')
    for r in held:
        s.require(r['indices_complete']=='1' and '0' in r['missing_indices'].split(';'),'hold with known header')
    first={}
    for r in held: first.setdefault(r['frame_id'],int(r['event_us']))
    return dict(enabled=enabled,approvals=len(approvals),unknown_header_approvals=unknown,held_events=len(held),held_frames=len(first),
        held_frames_still_timely_at_first_hold=sum(t<int(enc[f]['capture_us'])+178000 for f,t in first.items()),
        held_frames_later_completed=sum(any(r['event']=='completed' and int(r['event_us'])>t for r in per[f]) for f,t in first.items()),
        held_frames_later_approved=sum(any(r['event']=='missing-ack-approved-deadline' and int(r['event_us'])>t for r in per[f]) for f,t in first.items()),
        caveat='Hold counts are observed events, not counterfactual saved bytes or proof of policy-caused losses.')


def finalize(out):
    plan=s.read(out/'plan.json');r=s.read(out/'report.json')
    # A post-run analysis correction never changes the frozen execution plan.
    # Only this orchestration file may differ, with both versions retained.
    key=Path(__file__).relative_to(s.REPO).as_posix()
    if s.sha(Path(__file__)) != plan['source_sha256'][key]:
        amendment=s.read(out/'analysis_revision.json');verified=s.read(out/'execution_verified.json')
        s.require(r['complete'] and verified['execution_source_hashes_matched'] and
                  verified['plan_sha256']==s.sha(out/'plan.json') and
                  verified['report_sha256']==s.sha(out/'report.json'), 'execution evidence changed')
        s.require(amendment['path']==key and amendment['old_sha256']==plan['source_sha256'][key] and
                  amendment['new_sha256']==s.sha(Path(__file__)) and
                  s.sha(out/'source'/key)==amendment['old_sha256'], 'unrecorded analysis change')
        plan=dict(plan,source_sha256=dict(plan['source_sha256']))
        plan['source_sha256'][key]=amendment['new_sha256']
    s.check(out,plan)
    dest=out/'final';dest.mkdir(exist_ok=False);results=[]
    for t in r['trials']:
        b=next(b for b in plan['blocks'] if b['id']==t['block'])
        a=dict(id=t['id'],session=t.get('session'),core_passed=t['passed'],task_success=t['task_success'],
               moving_commands=t.get('corner',{}).get('moving_commands'),passed=False)
        try:
            session=Path(t['session']);a.update(audit(session,b['packet_spacing_rate_bps']))
            a['hold']=hold_audit(session,b['require_capture_for_missing_ack'])
            if a['hold']['enabled']: s.require(not a['wire']['offers_at_or_after_capture_cutoff'],'hold ON late actual-capture offer')
            d=diagnose(session);s.save(dest/(t['id']+'_episodes.json'),d)
            a['continuity']={k:v for k,v in d.items() if k!='episodes'}
            a['continuity']['accepted_frames_per_idr']=quant([e['accepted_count'] for e in d['episodes']])
        except Exception as e: a.update(passed=False,error=repr(e))
        results.append(a)
    targets=len(results)==3 and results[0]['task_success'] and results[-1].get('decode_events',{}).get('decoded_output',0)>0 and (results[-1]['moving_commands'] or 0)>0
    decision=dict(analysis_complete=True,complete=r['complete'],all_acceptance_passed=r['measurement_passed'] and all(t['passed'] for t in results),
        engineering_targets_met=targets,G4_gate_passed=False,default_promoted=False,results=results,limitations=plan['limitations'])
    s.save(dest/'decision.json',decision)
    body='<h1>Reach-RT E043｜改良pacer＋要求保留・参照断絶</h1><p>各60秒・3試行。pacerは3.5 Mbps固定。G4 HOLD。正常の要求保留OFFは今回の比較に含めません。</p><table><tr><th>条件</th><th>復号</th><th>認識</th><th>移動指令</th><th>キュー損失</th><th>撮影基準の遅い要求</th><th>作業成功</th><th>監査</th></tr>'
    for t in results:
        values=(t['id'],t.get('decode_events',{}).get('decoded_output',0),t.get('decode_events',{}).get('recognition_accepted',0),t['moving_commands'],t.get('uplink_events',{}).get('tail_drop'),len(t.get('wire',{}).get('offers_at_or_after_capture_cutoff',[])),t['task_success'],t['passed'])
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
    body+='</table><p>固定順序・各1回。方式の統計的優位性は未判定。ソフトウェア最終期限検査とOS送信時刻の保証は別です。下記にOS返却時刻の期限超過も保持します。</p>'
    for t in results:
        name=t['id']+'_episodes.json'
        if (dest/name).exists():body+='<p><a href="'+name+'">'+html.escape(t['id'])+'：全IDR世代と最初の欠落画像の証拠</a></p>'
    body+='<pre>'+html.escape(json.dumps(decision,ensure_ascii=False,indent=2))+'</pre>'
    (dest/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E043</title><style>body{font:16px system-ui;background:#eef3f8;color:#18304a;padding:32px}table{border-collapse:collapse;background:white}td,th{padding:10px;border:1px solid #b8c8d9}pre{white-space:pre-wrap;background:white;padding:20px}</style>'+body+'</html>',encoding='utf-8')
    inputs={str(out/f):s.sha(out/f) for f in ('plan.json','report.json')}
    inputs[str(Path(__file__))]=s.sha(Path(__file__))
    for name in ('analysis_revision.json','execution_verified.json'):
        if (out/name).exists(): inputs[str(out/name)]=s.sha(out/name)
    for t in results:
        if t['session']:
            for p in Path(t['session']).iterdir():
                if p.is_file():inputs[str(p)]=s.sha(p)
    s.save(dest/'evidence.json',dict(inputs=inputs,outputs={p.name:s.sha(p) for p in dest.iterdir() if p.is_file()}))
    print(json.dumps(dict(all_acceptance_passed=decision['all_acceptance_passed'],engineering_targets_met=targets,results=[{k:t.get(k) for k in ('id','passed','task_success','error','hold','continuity')} for t in results])))
    return 0 if decision['all_acceptance_passed'] else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','run','finalize']);p.add_argument('--name',required=True);a=p.parse_args()
    s.require(a.name.replace('_','').isalnum(),'invalid name');s.ROOT=ROOT;out=ROOT/'verification'/a.name
    raise SystemExit(prepare(out) if a.mode=='prepare' else s.run(out) if a.mode=='run' else finalize(out))
