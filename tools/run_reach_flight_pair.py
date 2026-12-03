"""E053 sealed OFF/ON pair, two 60 s trials, no retry or replacement."""
import argparse,copy,html,json,shutil,subprocess,sys
from collections import Counter
from pathlib import Path
import run_reach_temporal_study as s
import reach_runtime_bundle as runtime
from run_reach_early_pair import extra
from verify_reach_flight_metadata import audit as lifetime_audit
from verify_reach_temporal import audit as temporal_audit
from verify_reach_passive import audit as passive_audit
from diagnose_reach_reference_chain import diagnose, boundary_checks

ROOT=s.REPO/'artifacts/reach_flight_pair_20261005'
PREVIOUS=s.REPO/'artifacts/reach_flight_metadata_20261005'

def prepare(out):
    out.mkdir(parents=True,exist_ok=False)
    build=s.read(PREVIOUS/'verification/build_02/report.json');smoke=PREVIOUS/'verification/smoke_01'
    parent=s.read(smoke/'plan.json');s.require(build['passed'] and s.read(smoke/'report.json')['passed'],'parent verification failed')
    s.require(s.sha(smoke/'plan.json')==(smoke/'plan.sha256').read_text().strip(),'parent plan changed')
    for f,h in s.read(smoke/'evidence_sha256.json').items():s.require(s.sha(s.REPO/f)==h,'parent evidence changed: '+f)
    for f,h in build['source_hashes'].items():s.require(s.sha(s.REPO/f)==h,'C++ source changed: '+f)
    exe=PREVIOUS/'bin/Release/GE3.exe';s.require(s.sha(exe)==build['executable_sha256']==parent['exe_sha256'],'parent executable changed')
    runtime.verify(exe.parent,parent['runtime'],load=True)
    binary=ROOT/'bin/Release/GE3.exe';binary.parent.mkdir(parents=True,exist_ok=False);shutil.copyfile(exe,binary)
    dll=runtime.stage(exe.parent,binary.parent)
    command=list(parent['command'])
    def arg(flag):return Path(command[command.index(flag)+1])
    for flag,name in [('--link-config','link.json'),('--budget-config','budget.json'),('--prediction-model','paths.csv')]:
        source=arg(flag);shutil.copyfile(source,out/name)
        if flag=='--prediction-model':shutil.copyfile(Path(str(source)+'.cal'),out/'paths.csv.cal')
    expected=s.read(smoke/'expected.json');expected['duration_s']=60
    trials=[]
    for enabled in (False,True):
        label='on' if enabled else 'off';cfg=copy.deepcopy(expected);cfg['sender_lifetime']['retain_inflight']=enabled;s.save(out/(label+'.requested.json'),cfg)
        cmd=list(command)
        for flag,value in [('--build-name',ROOT.name),('--name',out.name+'_'+label),('--duration','60'),('--timeout','120'),
            ('--retain-inflight',label),('--link-config',str(out/'link.json')),('--budget-config',str(out/'budget.json')),('--prediction-model',str(out/'paths.csv'))]:
            cmd[cmd.index(flag)+1]=value
        trials.append(dict(id=label,command=cmd,expected=label+'.requested.json'))
    off=s.read(out/'off.requested.json');on=s.read(out/'on.requested.json');off['sender_lifetime']['retain_inflight']=True;s.require(off==on,'more than one factor differs')
    sources=dict(build['source_hashes']);sources.update({str(f.relative_to(s.REPO)):s.sha(f) for f in (s.REPO/'tools').glob('*reach*.py')})
    for f in sources:
        target=out/'source'/f;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(s.REPO/f,target)
    shutil.copyfile(binary,out/'GE3.frozen.exe');runtime.stage(binary.parent,out/'runtime')
    plan=dict(version='E053-flight-pair-v1',created=s.now(),duration_s=60,trials=trials,order=['off','on'],
        scope='One fixed-order engineering comparison; not a statistical efficacy claim or G5 cohort.',
        stop_rule='Stop after any launch, provenance, clock, budget, decode, state, pose, scheduler or lifetime audit failure. Task failure and negative performance are retained valid outcomes. No retries.',
        metrics=['original metadata_unavailable packets/frames','retained original sends and releases','reassembly','actual decode','non-immediate-IDR reference breaks and recovery wait','task outcome and completion time','all attempted IP bytes'],
        mechanism_exposure='OFF original metadata_unavailable > 0 AND ON retained original sent > 0; otherwise effect unevaluated',
        windows='[0,60s) for event counts; all records separately including shutdown drain; whole-run attempted IP includes all classes and both directions',
        validity='1800 captures and encodes; same encoder backend; all existing audits; scheduler p95 <= 2ms and p99 <= 5ms; no pose undercoverage',
        limits='No counterfactual mapping between equal frame IDs across live trials; OS timing and encoded sizes may differ. Default remains OFF and G4 HOLD.',
        boundary_checks=boundary_checks(),exe_sha256=s.sha(binary),runtime=dll,source_sha256=sources,
        parent_plan_sha256=s.sha(smoke/'plan.json'),conditions={f.name:s.sha(f) for f in out.iterdir() if f.is_file() and f.name!='GE3.frozen.exe'})
    s.save(out/'plan.json',plan);(out/'plan.sha256').write_text(s.sha(out/'plan.json'));verify(out)
    print(json.dumps(dict(prepared=str(out),trials=2,duration_s=60,cpp_changed=False)),flush=True)

def verify(out):
    plan=s.read(out/'plan.json');s.require(s.sha(out/'plan.json')==(out/'plan.sha256').read_text().strip(),'plan changed')
    for f in (ROOT/'bin/Release/GE3.exe',out/'GE3.frozen.exe'):s.require(s.sha(f)==plan['exe_sha256'],'binary changed')
    for f,h in plan['conditions'].items():s.require(s.sha(out/f)==h,'condition changed')
    for f,h in plan['source_sha256'].items():
        s.require(s.sha(s.REPO/f)==s.sha(out/'source'/f)==h,'source changed: '+f)
    for p in (ROOT/'bin/Release',out/'runtime'):runtime.verify(p,plan['runtime'])
    return plan

def measure(session,trial,out):
    origin=s.read(session/'ip_budget_summary.json')['origin_us'];end=origin+60000000
    wire=s.rows(session/'action_wire.csv');decode=s.rows(session/'decode_events.csv');budget=s.rows(session/'ip_budget.csv')
    original=[w for w in wire if w['status']=='metadata_unavailable' and w['kind']!='retransmission' and origin<=int(w['event_us'])<end]
    chain=diagnose(session);s.save(out/(trial['id']+'.reference.json'),chain)
    breaks=[e for e in chain['episodes'] if e['end']=='reference_broken' and origin<=e['end_us']<end and not e.get('gap_directly_to_accepted_idr',False)]
    wait=[e['recovery_wait_us']/1000 for e in breaks if e['recovery_wait_us'] is not None]
    motion=trial['integration']['motion'];terminal=motion['terminal'];ip=Counter()
    for row in budget:ip[row['kind']]+=int(row['attempted_ip_bytes'])
    s.require(sum(ip.values())==s.read(session/'ip_budget_summary.json')['attempted_ip_bytes'],'IP partition mismatch')
    return dict(outcome=motion['outcome'],completion_s=terminal['simulation_s'] if motion['outcome']=='success' else None,
        original_metadata_rejected_packets=len(original),original_metadata_rejected_frames=len({w['frame_id'] for w in original}),
        rejected_detail=[dict(frame=int(w['frame_id']),chunk=int(w['chunk_index']),kind=w['kind'],at_s=(int(w['event_us'])-origin)/1e6) for w in original],
        wire_status_whole=dict(Counter(w['status'] for w in wire)),
        decode_0_60=dict(Counter(e['event'] for e in decode if origin<=int(e['event_us'])<end)),
        decode_all=dict(Counter(e['event'] for e in decode)),non_immediate_idr_breaks=len(breaks),
        recovery_wait_max_ms=max(wait) if wait else None,recovery_wait_mean_ms=sum(wait)/len(wait) if wait else None,
        recovery_right_censored=sum(e['recovery_wait_us'] is None for e in breaks),
        breaks_before_task=sum(e['end_us']<int(terminal['applied_us']) for e in breaks) if terminal else None,
        first_missing_frames=[e.get('first_missing_frame') for e in breaks],ip_by_kind=dict(ip),attempted_ip_bytes=sum(ip.values()),
        lifetime=trial.get('lifetime'))

def run(out):
    plan=verify(out);runtime.verify(ROOT/'bin/Release',plan['runtime'],load=True)
    s.require(not (out/'report.json').exists(),'prior run retained; no retry')
    report=dict(started=s.now(),complete=False,passed=False,trials=[]);s.save(out/'report.json',report)
    for spec in plan['trials']:
        trial=dict(id=spec['id'],passed=False);report['trials'].append(trial);s.save(out/'report.json',report)
        print('START '+spec['id'],flush=True)
        try:
            verify(out)
            with (out/(spec['id']+'.launch.txt')).open('wb') as log:proc=subprocess.run(spec['command'],cwd=s.REPO,stdout=log,stderr=subprocess.STDOUT)
            trial['exit_code']=proc.returncode;invocation=ROOT/'runs'/(out.name+'_'+spec['id']);launch=s.read(invocation/'launch.json')
            s.require(proc.returncode==0 and not launch['timed_out'],'native launch failed')
            s.require(launch['executable_sha256']==plan['exe_sha256'],'launched binary mismatch')
            sessions=list((invocation/'sessions').glob('*/summary.json'));s.require(len(sessions)==1,'session count');session=sessions[0].parent;trial['session']=str(session)
            s.require(s.read(session/'config.effective.json')==s.read(out/spec['expected'])==s.read(invocation/'requested_config.json'),'effective condition drift')
            video=s.read(session/'robot_video_summary.json');trial['async_hardware']=video['async_hardware']
            s.require(video['validation_passed'] and video['captured']==video['encoded']==1800,'capture/encode window')
            s.require(all(t.get('async_hardware')==trial['async_hardware'] for t in report['trials']),'encoder backend changed')
            s.require(s.read(session/'diagnostic_journal.json')['rejected_writes']==0,'log overflow')
            trial.update(budget=s.budget_audit(session),decode=s.decode_audit(session),state=s.state_audit(session),
                integration=s.integration_audit(session,out/spec['id']),corner=s.corner_audit(session,'T2'),temporal=temporal_audit(session),
                scheduler=s.scheduler_audit(session),action=s.action_audit(session),passive=passive_audit(session,True,80000,True),extra=extra(session))
            s.require(trial['temporal']['passed'] and not trial['integration']['allowance_violations'] and not trial['corner']['outside_pixel_model'],'pose/temporal undercoverage')
            s.require(trial['scheduler']['selection_p95_us']<=2000 and trial['scheduler']['selection_p99_us']<=5000,'scheduler budget')
            if spec['id']=='on':trial['lifetime']=lifetime_audit(session)
            else:s.require(not (session/'flight_metadata.csv').exists(),'retention log exists with OFF')
            trial['metrics']=measure(session,trial,out);verify(out);trial['passed']=True
        except Exception as error:trial['error']=repr(error)
        s.save(out/'report.json',report);print(json.dumps(dict(id=trial['id'],passed=trial['passed'],error=trial.get('error'),metrics=trial.get('metrics'))),flush=True)
        if not trial['passed']:report['stop_reason']='Invalid trial retained; next trial not run; no retry';break
    report.update(finished=s.now(),complete=len(report['trials'])==2,passed=len(report['trials'])==2 and all(t['passed'] for t in report['trials']))
    s.save(out/'report.json',report);finalize(out,report)
    return 0 if report['passed'] else 1

def finalize(out,report):
    valid=report['passed'];results=[dict(id=t['id'],passed=t['passed'],error=t.get('error'),metrics=t.get('metrics')) for t in report['trials']]
    decision=dict(pair_completed=report['complete'],measurement_passed=valid,results=results,mechanism_exposed=False,
        statistical_superiority=False,G4_gate_passed=False,default_promoted=False,native_trials=len(results))
    if valid:
        a,b=[t['metrics'] for t in report['trials']]
        decision['mechanism_exposed']=a['original_metadata_rejected_packets']>0 and b['lifetime']['counts'].get('use:sent',0)>0
        keys=['original_metadata_rejected_packets','original_metadata_rejected_frames','non_immediate_idr_breaks','attempted_ip_bytes']
        decision['on_minus_off']={k:b[k]-a[k] for k in keys}
        decision['on_minus_off']['decoded_0_60']=b['decode_0_60'].get('decoded_output',0)-a['decode_0_60'].get('decoded_output',0)
        decision['on_minus_off']['completion_s']=b['completion_s']-a['completion_s'] if a['completion_s'] is not None and b['completion_s'] is not None else None
    s.save(out/'decision.json',decision)
    body='<h1>Reach-RT E053｜管理情報保持 OFF / ON</h1><p>各60秒一回、OFF→ON。変更因子は管理情報保持のみ。G4 HOLD・既定OFF。固定順序の一組の観測であり、統計的優位性は未評価。</p>'
    body+='<p>計測監査：'+str(valid)+' ／ 機構の発動：'+str(decision['mechanism_exposed'])+'</p>'
    body+='<table><tr><th>設定</th><th>作業</th><th>完了 秒</th><th>元断片の台帳なし拒否</th><th>実復号 0–60秒</th><th>継続した参照断絶</th><th>全IP bytes</th></tr>'
    for r in results:
        m=r.get('metrics') or {};vals=[r['id'],m.get('outcome',r['error']),m.get('completion_s'),m.get('original_metadata_rejected_packets'),m.get('decode_0_60',{}).get('decoded_output'),m.get('non_immediate_idr_breaks'),m.get('attempted_ip_bytes')]
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in vals)+'</tr>'
    body+='</table><p>参照断絶は直後のIDR受理で回復したものを除く。全IP費用は終了処理を含む両方向・全種類の送信試行量。OSの時刻や符号化サイズまで同じとは限りません。</p><p><a href="plan.json">事前計画</a> · <a href="decision.json">判定と指標</a> · <a href="report.json">監査詳細</a></p>'
    (out/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E053</title><style>body{font:16px/1.7 system-ui;margin:36px;background:#f3f7fb;color:#16354b}table{border-collapse:collapse;background:white}th,td{padding:12px;border:1px solid #bbcedd}</style>'+body+'</html>',encoding='utf-8')
    inputs={str(p):s.sha(p) for t in report['trials'] if t.get('session') for p in Path(t['session']).iterdir() if p.is_file()}
    s.save(out/'evidence.json',dict(inputs=inputs,outputs={str(p.relative_to(out)):s.sha(p) for p in out.rglob('*') if p.is_file() and 'source' not in p.relative_to(out).parts and p.name!='evidence.json'}))
    print(json.dumps({k:v for k,v in decision.items() if k!='results'}),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','run']);p.add_argument('--name',default='paired_01');a=p.parse_args()
    s.require(a.name.replace('_','').isalnum(),'unsafe name');out=ROOT/'verification'/a.name
    raise SystemExit(prepare(out) if a.mode=='prepare' else run(out))
