"""E045: limited sequential engineering comparison, four 60-second trials."""
import argparse,html,json,shutil
from pathlib import Path
import run_reach_temporal_study as s
from run_reach_pacer_deadline import audit as pacing_audit
from run_reach_combined import hold_audit
from diagnose_reach_reference_chain import diagnose,boundary_checks
from verify_reach_sender_control import audit as control_audit
ROOT=s.REPO/'artifacts/reach_feedback_validation_20261005'

def prepare(out):
    build=s.read(ROOT/'verification/build_02/report.json');unit=ROOT/'verification/units_01/report.json'
    s.require(build['passed'] and s.read(unit)['passed'],'build/units failed')
    sources=dict(build['source_hashes'])
    for f,h in sources.items():s.require(s.sha(s.REPO/f)==h,'build/source mismatch '+f)
    for p in (s.REPO/'tools').glob('*'):
        if p.suffix in ('.py','.cpp','.vcxproj'):sources[p.relative_to(s.REPO).as_posix()]=s.sha(p)
    old=s.REPO/'artifacts/reach_pacer_deadline_20261004/verification/combined_01';previous=s.read(old/'plan.json')
    out.mkdir(parents=True,exist_ok=False)
    for f,h in previous['condition_sha256'].items():
        s.require(s.sha(old/f)==h,'condition changed');p=out/f;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(old/f,p)
    normal=previous['blocks'][0];small=previous['blocks'][2]
    blocks=[dict(normal,id='normal_refined',sender_congestion=True,idr_transition_guard=True,validate_feedback=True,conditional_transition=True),
            dict(small,id='small_legacy',sender_congestion=True,idr_transition_guard=True,validate_feedback=False,conditional_transition=False),
            dict(small,id='small_validated',sender_congestion=True,idr_transition_guard=True,validate_feedback=True,conditional_transition=False),
            dict(small,id='small_refined',sender_congestion=True,idr_transition_guard=True,validate_feedback=True,conditional_transition=True)]
    plan=dict(created=s.now(),blocks=blocks,trials=4,duration_s=60,
        scope='E045 same new binary; normal refined regression plus small legacy, verified feedback, verified feedback+conditional transition. Hold ON, passive ON, gap80ms, same budget/model/trace seed930340. All cells congestion ON and FIFO transition ON; refinements isolated sequentially. Receiver stream and exact delta encoding corrections common to all cells.',
        acceptance='All existing core audits, exact successful-send history and atom replay, conditional partial-prefix deadline admission, bounded and causal sender feedback control, source target applied by codec API, IP completion-based intervals, authorized old-generation prefix strictly within 40ms and before first new IDR send. Task outcomes separate.',
        targets='Normal combined task success; small combined retains actual decoding and movement. Improvements and regressions reported without statistical superiority.',
        failure_policy='No retry/replacement; core/native failure stops after current block. Retain failures and finalize all completed trials.',
        limitations='Fixed order, one trial/cell; short engineering checks, not full factorial or G5. Lower source rate changes image quality. Missing feedback may mean reordering/reverse loss, not capacity. No hardware real-time guarantee. G4 HOLD.',
        source_sha256=sources,condition_sha256={p.relative_to(out).as_posix():s.sha(p) for p in out.rglob('*.json')},
        exe_sha256=s.sha(ROOT/'bin/Release/GE3.exe'),model_sha256=s.sha(s.MODEL),cal_sha256=s.sha(Path(str(s.MODEL)+'.cal')),
        unit_report=str(unit),unit_sha256=s.sha(unit),analysis_boundary_checks=boundary_checks())
    s.save(out/'plan.json',plan);(out/'plan.sha256').write_text(s.sha(out/'plan.json'));shutil.copyfile(ROOT/'bin/Release/GE3.exe',out/'GE3.frozen.exe')
    for f in sources:
        p=out/'source'/f;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(s.REPO/f,p)
    print(json.dumps(dict(prepared=str(out),trials=4)));return 0

def finalize(out):
    plan=s.read(out/'plan.json');s.check(out,plan);report=s.read(out/'report.json');dest=out/'final';dest.mkdir(exist_ok=False);results=[]
    for t in report['trials']:
        a=dict(id=t['id'],core_passed=t['passed'],task_success=t['task_success'],moving_commands=t.get('corner',{}).get('moving_commands'),session=t.get('session'),passed=False)
        try:
            session=Path(t['session']);a.update(pacing_audit(session,3500000));a['hold']=hold_audit(session,True)
            s.require(not a['wire']['offers_at_or_after_capture_cutoff'],'late capture-based request')
            a['sender_control']=control_audit(session)
            d=diagnose(session);s.save(dest/(t['id']+'_episodes.json'),d);a['continuity']={k:v for k,v in d.items() if k!='episodes'}
            a['encoded_bytes']=sum(int(e['bytes']) for e in s.rows(session/'encoded.csv'))
            a['ip_bytes']=s.read(session/'ip_budget_summary.json')['attempted_ip_bytes']
        except Exception as error:a.update(passed=False,error=repr(error))
        results.append(a)
    targets=len(results)==4 and results[0]['task_success'] and results[-1].get('decode_events',{}).get('decoded_output',0)>0 and (results[-1].get('moving_commands') or 0)>0
    decision=dict(analysis_complete=True,complete=report['complete'],all_acceptance_passed=report['measurement_passed'] and all(a['passed'] for a in results),engineering_targets_met=targets,
        G4_gate_passed=False,default_promoted=False,results=results,limitations=plan['limitations'])
    s.save(dest/'decision.json',decision)
    labels={'normal_refined_joint_on':'正常・今回の両改良','small_legacy_joint_on':'小キュー・従来制御','small_validated_joint_on':'小キュー・通知検証のみ追加','small_refined_joint_on':'小キュー・通知検証＋限定保護'}
    body='<h1>Reach-RT E045｜実送信による通知検証とIDR保護の限定</h1><p>各60秒・限定4試行。同じ新実行ファイルと通信予算・障害トレース。要求保留ON。G4 HOLD、既定設定変更なし。</p><table><tr><th>条件</th><th>復号</th><th>認識</th><th>移動指令</th><th>キュー損失</th><th>符号化byte</th><th>作業成功</th><th>監査</th></tr>'
    for a in results:
        values=[labels[a['id']],a.get('decode_events',{}).get('decoded_output',0),a.get('decode_events',{}).get('recognition_accepted',0),a['moving_commands'],a.get('uplink_events',{}).get('tail_drop',0),a.get('encoded_bytes'),a['task_success'],a['passed']]
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
    body+='</table><p>各1回・固定順序。保護OFFとの比較は含まず、優位性を確定しません。送信速度と符号化量を連動させ、圧縮品質の悪化も含めて評価します。</p>'
    for a in results:
        name=a['id']+'_episodes.json'
        if (dest/name).exists():body+='<p><a href="'+name+'">'+html.escape(labels[a['id']])+'：参照列の証拠</a></p>'
    body+='<pre>'+html.escape(json.dumps(decision,ensure_ascii=False,indent=2))+'</pre>'
    (dest/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E045</title><style>body{font:16px system-ui;background:#eef3f8;color:#18304a;padding:32px}table{border-collapse:collapse;background:white}td,th{padding:10px;border:1px solid #b8c8d9}pre{white-space:pre-wrap;background:white;padding:20px}</style>'+body+'</html>',encoding='utf-8')
    inputs={str(out/f):s.sha(out/f) for f in ('plan.json','report.json')}
    for a in results:
        if a['session']:
            for p in Path(a['session']).iterdir():
                if p.is_file():inputs[str(p)]=s.sha(p)
    s.save(dest/'evidence.json',dict(inputs=inputs,outputs={p.name:s.sha(p) for p in dest.iterdir() if p.is_file()}))
    print(json.dumps(dict(all_acceptance_passed=decision['all_acceptance_passed'],targets=targets,results=[{k:a.get(k) for k in ('id','passed','task_success','error','sender_control')} for a in results])))
    return 0 if decision['all_acceptance_passed'] else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','run','finalize']);p.add_argument('--name',required=True);a=p.parse_args()
    s.require(a.name.replace('_','').isalnum(),'invalid name');s.ROOT=ROOT;out=ROOT/'verification'/a.name
    raise SystemExit(prepare(out) if a.mode=='prepare' else s.run(out) if a.mode=='run' else finalize(out))
