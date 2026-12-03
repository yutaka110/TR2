"""E049 execute exactly the E048 frozen pair; retain failures/non-exposure."""
import argparse,html,json,shutil
from collections import Counter
from pathlib import Path
import prepare_reach_floor_diagnostic as d
import run_reach_temporal_study as s
from run_reach_pacer_deadline import audit as pacing_audit
from run_reach_combined import hold_audit
from verify_reach_sender_control import audit as control_audit
from diagnose_reach_sender_response import intervals,stats
import reach_runtime_bundle as runtime

ROOT=s.REPO/'artifacts/reach_early_pair_20261005'
FROZEN=d.ROOT/'verification/frozen_01'

def prepare(out):
    parent=d.verify(FROZEN);s.require(not out.exists(),'prior output exists')
    s.require(d.read(FROZEN/'checks/report.json')['passed'],'fixed-input check failed')
    out.mkdir(parents=True)
    plan=dict(parent);plan.update(execution_stage='E049',execution_created=s.now(),parent_plan=str(FROZEN/'plan.json'),parent_sha256=s.sha(FROZEN/'plan.json'),status='sealed_for_live_pair')
    plan['source_sha256']=dict(parent['source_sha256']);plan['source_sha256']['tools/run_reach_early_pair.py']=s.sha(Path(__file__))
    plan['source_sha256']['tools/reach_runtime_bundle.py']=s.sha(s.REPO/'tools/reach_runtime_bundle.py')
    for f in parent['condition_sha256']:shutil.copyfile(FROZEN/f,out/f)
    for f in plan['source_sha256']:
        p=out/'source'/f;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(s.REPO/f,p)
    binary=ROOT/'bin/Release/GE3.exe';binary.parent.mkdir(parents=True,exist_ok=True)
    if binary.exists():s.require(s.sha(binary)==parent['exe_sha256'],'existing binary mismatch')
    else:shutil.copyfile(FROZEN/'GE3.frozen.exe',binary)
    plan['runtime']=runtime.stage(s.REPO/'artifacts/reach_floor_recheck_20261005/bin/Release',binary.parent)
    for name in runtime.FILES:
        target=out/'runtime'/name;target.parent.mkdir(exist_ok=True);shutil.copyfile(binary.parent/name,target)
    shutil.copyfile(binary,out/'GE3.frozen.exe');s.save(out/'plan.json',plan);(out/'plan.sha256').write_text(s.sha(out/'plan.json'))
    verify(out);print(json.dumps(dict(prepared=str(out),trials=2,parent_unchanged=True)))

def verify(out):
    parent=d.verify(FROZEN);plan=s.read(out/'plan.json');s.check(out,plan)
    s.require(s.sha(FROZEN/'plan.json')==plan['parent_sha256'],'parent changed')
    s.require(plan['blocks']==parent['blocks'] and plan['condition_sha256']==parent['condition_sha256'],'conditions changed')
    s.require(s.sha(out/'GE3.frozen.exe')==plan['exe_sha256'],'frozen executable changed')
    for f,h in plan['source_sha256'].items():s.require(s.sha(out/'source'/f)==h,'source snapshot changed')
    s.require('runtime' in plan,'pre-runtime failure record is not runnable')
    runtime.verify(ROOT/'bin/Release',plan['runtime'])
    runtime.verify(out/'runtime',plan['runtime'])
    return plan

def extra(session):
    a=pacing_audit(session,3500000);s.require(a['passed'],'pacing audit failed')
    s.require(not a['wire']['offers_at_or_after_capture_cutoff'],'late capture-based request')
    a['hold']=hold_audit(session,True);a['sender_control']=control_audit(session)
    return a

def run(out):
    plan=verify(out);runtime.verify(ROOT/'bin/Release',plan['runtime'],load=True);original=s.corner_audit
    # The existing runner stops after an invalid block. Include extra checks at
    # this pre-acceptance hook so the second run cannot follow a failed audit.
    def combined(session,task):
        result=original(session,task);cfg=s.read(session/'config.effective.json')
        name='early_recheck' if cfg['sender_recovery']['floor_recheck'] else 'early_coupled'
        s.require(cfg==s.read(out/(name+'.requested.json')),'requested/effective differs from preregistration')
        s.save(out/(name+'.extra.json'),extra(session));return result
    s.corner_audit=combined
    try:return s.run(out)
    finally:s.corner_audit=original

def metrics(session,t):
    budget=s.read(session/'ip_budget_summary.json');origin=budget['origin_us']
    motion=t['integration']['motion'];terminal=motion['terminal'];end=int(terminal['applied_us']) if terminal else origin+60000000
    success=motion['outcome']=='success';cs=s.rows(session/'sender_control.csv');clock=s.rows(session/'sender_recovery.csv')
    changes=[(int(c['event_us']),int(c['after_bps'])) for c in cs]
    floor=[int(c['event_us'])-origin for c in cs if int(c['after_bps'])==1000000]
    preserved=[int(c['event_us'])-origin for c in clock if c['preserved_review']=='1']
    recovered=[int(c['event_us'])-origin for c in cs if int(c['before_bps'])==1000000 and int(c['after_bps'])>1000000]
    ips=s.rows(session/'ip_budget.csv');sent=set()
    for c in ips:
        wire=bytes.fromhex(c['wire_hex'])
        if c['direction']=='uplink' and c['status']=='sent' and wire[:4]==b'RNVP' and wire[5] in (0,6):sent.add(int.from_bytes(wire[8:12],'big'))
    pacer=s.rows(session/'pacer_timing.csv');sched=s.rows(session/'scheduler.csv');link=s.rows(session/'uplink_link.csv')
    windows={}
    for name,lo,hi in [('early_0_6',0,6000000),('recovery_2_6',2000000,6000000),('full_0_60',0,60000000)]:
        wait=[(int(c['event_us'])-int(c['enqueue_us']))/1000 for c in pacer if c['event']=='dispatch' and int(c['packet_sequence']) in sent and lo<=int(c['event_us'])-origin<hi]
        queue=[int(c['queued_bytes'])*8000/int(c['rate_bps']) for c in sched if lo<=int(c['snapshot_us'])-origin<hi]
        windows[name]=dict(dispatch_wait_ms=stats(wait),local_queue_ms=stats(queue),
            attempted_ip_bytes=sum(int(c['attempted_ip_bytes']) for c in ips if lo<=int(c['event_us'])<hi),
            uplink_tail_drops=sum(c['event']=='tail_drop' for c in link if lo<=int(c['event_us'])<hi),
            floor_s=sum(b-a for a,b,v in intervals(changes,origin+lo,origin+hi,3500000) if v==1000000)/1e6)
    commands=[c for c in s.rows(session/'commands.csv') if int(c['generated_us'])<end]
    status=d.classify(audit_ok=t['passed'],completion_us=end-origin if success else None,terminal_us=end-origin,
        preserved_us=preserved,recovered_us=recovered,floor_reached_us=min(floor) if floor else None)
    early_updates=[dict(relative_us=int(c['event_us'])-origin,**c) for c in cs if int(c['event_us'])<origin+6000000]
    return dict(outcome=motion['outcome'],completion_s=terminal['simulation_s'] if success else None,terminal=terminal,
        terminal_relative_us=end-origin,right_censored_at_s=60 if motion['outcome']=='timeout' else None,
        floor_first_us=min(floor) if floor else None,preserved_us=preserved,recovered_us=recovered,
        preterminal_preserved=sum(t<end-origin for t in preserved),preterminal_floor_s=sum(b-a for a,b,v in intervals(changes,origin,end,3500000) if v==1000000)/1e6,
        exposure=status,windows=windows,early_updates=early_updates,
        preterminal_image_expired=sum(c['reason']=='observation_expired' for c in commands),preterminal_pose_reacquiring=sum(c['reason']=='pose_reacquiring' for c in commands),
        source_bytes=sum(int(c['bytes']) for c in s.rows(session/'encoded.csv')),full_attempted_ip_bytes=budget['attempted_ip_bytes'])

def finalize(out):
    verify(out);report=s.read(out/'report.json');dest=out/'final';dest.mkdir(exist_ok=False);results=[]
    for t in report['trials']:
        a=dict(id=t['id'],core_passed=t['passed'],passed=False,task_success=t['task_success'],session=t.get('session'),core_error=t.get('error'))
        try:
            session=Path(t['session']);a['additional']=extra(session)
            if t['passed']:a['metrics']=metrics(session,t)
            a['passed']=bool(t['passed'] and a['additional']['passed'])
        except Exception as error:a['error']=repr(error)
        results.append(a)
    valid=len(results)==2 and all(a['passed'] for a in results)
    exposed=valid and all(a['metrics']['floor_first_us'] is not None and a['metrics']['floor_first_us']<2000000 for a in results) and results[1]['metrics']['exposure']=='mechanism_exercised'
    decision=dict(complete=report['complete'],all_acceptance_passed=valid,mechanism_exercised=exposed,task_effect_demonstrated=False,G4_gate_passed=False,default_promoted=False,
        results=results,interpretation='One fixed-order pair. Non-exposure is an unevaluated mechanism effect, not proof of no benefit. No retries, replacements or statistical superiority claim.')
    s.save(dest/'decision.json',decision)
    body='<h1>Reach-RT E049｜固定した早期混雑・回復の一組比較</h1><p>各60秒一回、従来時計→時刻分離。条件・実行ファイルはE048の封印を維持。G4 HOLD・既定OFF。</p>'
    body+='<p><strong>計測監査：'+str(valid)+' ／ 作業中の機構評価条件：'+str(exposed)+' ／ 作業性能への効果：未実証</strong></p>'
    body+='<table><tr><th>条件</th><th>作業結果</th><th>完了 秒</th><th>下限到達 秒</th><th>時刻保持 全60秒</th><th>実復号 全60秒</th><th>0–6秒 待ちp95 ms</th><th>全IP byte</th></tr>'
    for label,a in zip(['従来時計','時刻分離'],results):
        m=a.get('metrics',{});values=[label,m.get('outcome','計測不正'),m.get('completion_s'),None if m.get('floor_first_us') is None else m['floor_first_us']/1e6,len(m.get('preserved_us',[])),a.get('additional',{}).get('decode_events',{}).get('decoded_output'),m.get('windows',{}).get('early_0_6',{}).get('dispatch_wait_ms',{}).get('p95'),m.get('full_attempted_ip_bytes')]
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
    body+='</table><p>早期下限未到達・時刻保持未発動・回復なしは、作業成功と別に評価します。回線容量の制限は送信側キュー滞留を保証しません。差があっても各一回の観測です。</p><p><a href="decision.json">判定と全指標</a> · <a href="../plan.json">固定計画</a></p><pre>'+html.escape(json.dumps(decision,ensure_ascii=False,indent=2))+'</pre>'
    (dest/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E049</title><style>body{font:16px/1.7 system-ui;background:#f2f6fa;color:#18344a;padding:32px}table{border-collapse:collapse;background:white}td,th{padding:10px;border:1px solid #bbcedd}pre{white-space:pre-wrap;background:white;padding:20px}</style>'+body+'</html>',encoding='utf-8')
    inputs={str(out/f):s.sha(out/f) for f in ['plan.json','plan.sha256','report.json']}
    for a in results:
        if a['session']:
            for p in Path(a['session']).iterdir():
                if p.is_file():inputs[str(p)]=s.sha(p)
    s.save(dest/'evidence.json',dict(inputs=inputs,outputs={p.name:s.sha(p) for p in dest.iterdir() if p.is_file()}))
    print(json.dumps(dict(complete=decision['complete'],audit_passed=valid,mechanism_exercised=exposed,results=[dict(id=a['id'],passed=a['passed'],error=a.get('error'),metrics=a.get('metrics')) for a in results])))
    return 0 if valid else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','run','finalize']);p.add_argument('--name',required=True);args=p.parse_args()
    s.require(args.name.replace('_','').isalnum(),'invalid name');s.ROOT=ROOT;out=ROOT/'verification'/args.name
    raise SystemExit(prepare(out) if args.mode=='prepare' else run(out) if args.mode=='run' else finalize(out))
