"""Fixed new-version engineering validation. Task failure is retained, never retried.

18 short initial-pose checks are not G1 full-window recertification.
8 full-window trials are not the prior 60-trial pilot or a superiority experiment.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from datetime import datetime
from generate_reach_trace import key, sample, write_bundle
from verify_reach_closed_loop import read, rows, save
from verify_reach_integration import direction, integration_audit
from verify_reach_budget import budget_audit
from verify_reach_decode import decode_audit
from verify_reach_state import state_audit
from verify_reach_baseline import baseline_audit
from verify_reach_scheduler import scheduler_audit
from verify_reach_actions import action_audit

REPO=Path(__file__).resolve().parents[1]
ROOT=REPO/'artifacts/reach_pose_uncertainty_20260930'
MODEL=REPO/'artifacts/reach_g4_prediction_20260924/verification/study_02/paths.csv'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def now():return datetime.now().astimezone().isoformat()
def require(v,message):
    if not v:raise AssertionError(message)

def prepare(out):
    out.mkdir(parents=True,exist_ok=False)
    build=read(ROOT/'verification/build_01/report.json');require(build['passed'],'build failed')
    for f,h in build['source_hashes'].items():require(sha(REPO/f)==h,'build/source mismatch '+f)
    sources=dict(build['source_hashes'])
    for p in (REPO/'tools').glob('*.py'):sources[p.relative_to(REPO).as_posix()]=sha(p)
    budget=read(REPO/'config/reach_rt_g2_budget.json');save(out/'budget.json',budget)
    normal=dict(uplink=direction(),downlink=direction());save(out/'normal.json',normal)
    blocks=[]
    for i,case in enumerate(('normal_T1','normal_T2','mixed_small_queue_T2','outage_recovery_T2')):
        task='T1' if case.endswith('T1') else 'T2';seed=930100+i;scene=key(seed,'scene')
        y=round((2*sample(scene,0,1000001)/1000000-1)*(.05 if task=='T1' else .15),6)
        yaw=round((2*sample(scene,1,1000001)/1000000-1)*math.radians(5 if task=='T1' else 10),6)
        trace=None;link=normal
        if case.startswith('mixed'):
            trace=case+'_trace';profile={d:dict(queue_ip_bytes=8192 if d=='uplink' else 16384,capacities_bps=[1500000,6000000],drop_ppm=20000,base_delay_us=10000,jitter_us=10000) for d in ('uplink','downlink')}
            link,_=write_bundle(out/trace,seed=seed,horizon_us=60000000,slot_us=100000,profile=profile)
        if case.startswith('outage'):
            link=json.loads(json.dumps(normal));link['uplink']['impairment']=[dict(at_us=t,drop=drop,delay_us=10000) for t,drop in ((0,False),(20000000,True),(27000000,False))]
        save(out/(case+'.json'),link)
        blocks.append(dict(id=case,task=task,seed=seed,y=y,yaw=yaw,duration_s=60,link=case+'.json',trace=trace,modes=['joint','B1'] if i%2==0 else ['B1','joint'],scope='full_window'))
    for task in ('T1','T2'):
        for yi,y in enumerate((-.05,0,.05) if task=='T1' else (-.15,0,.15)):
            for ai,deg in enumerate((-5,0,5) if task=='T1' else (-10,0,10)):
                blocks.append(dict(id=f'initial_{task}_{yi}_{ai}',task=task,y=y,yaw=round(math.radians(deg),6),duration_s=3,link='normal.json',trace=None,modes=['B1'],scope='initial_pose_only'))
    plan=dict(created=now(),version='pixel_enclosure_v4',corner_axis_bound_px=1,yaw_bins=240,
        bound_basis='retrospective 66284 observations max 0.655 px; conditional assumption, not statistical/codec guarantee',
        expected_risk='distant marker may stop normal tasks; report utility regression, do not relax controller thresholds',
        scope='engineering validation of uncertainty, NOT G5 or G1 full-window recertification',
        source_sha256=sources,exe_sha256=sha(ROOT/'bin/Release/GE3.exe'),model_sha256=sha(MODEL),cal_sha256=sha(Path(str(MODEL)+'.cal')),
        condition_sha256={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*.json')},blocks=blocks,
        trials=26,full_window_trials=8,initial_pose_trials=18,lambda_both=1,
        failure_policy='no retry/exclusion; finish pair then stop on audit/native failure; task failures retained and continue',
        acceptance='strict position/yaw allowance audit; common pipeline audits; utility outcomes separately mandatory; G4 remains HOLD on normal task regression')
    save(out/'plan.json',plan);(out/'plan.sha256').write_text(sha(out/'plan.json'))
    (out/'GE3.frozen.exe').write_bytes((ROOT/'bin/Release/GE3.exe').read_bytes())
    print(json.dumps(dict(prepared=str(out),trials=26,plan_sha256=sha(out/'plan.json'))),flush=True)

def check(out,plan):
    require(sha(out/'plan.json')==(out/'plan.sha256').read_text(),'plan changed')
    require(sha(ROOT/'bin/Release/GE3.exe')==plan['exe_sha256'],'binary changed')
    require(sha(MODEL)==plan['model_sha256'] and sha(Path(str(MODEL)+'.cal'))==plan['cal_sha256'],'model changed')
    for base,items in ((REPO,plan['source_sha256']),(out,plan['condition_sha256'])):
        for f,h in items.items():require(sha(base/f)==h,'frozen input changed: '+f)

def corner_audit(session,task):
    truth={r['frame_id']:r for r in rows(session/'capture_evaluation.csv')}
    f=640/(2*math.tan(math.radians(35)));maximum=0;observations=accepted=0;outside=[]
    for r in rows(session/'observations.csv'):
        if float(r['min_side_px'])<20:continue
        observations+=1;accepted+=int(r['valid']);t=truth[r['frame_id']]
        x,y,a=(float(t[k]) for k in ('x_m','y_m','yaw_rad'));s,c=math.sin(a),math.cos(a);target=4 if task=='T1' else 2.8
        px=s*(target-x)+c*y;z=c*(target-x)-s*y-.1;err=0
        for i,label in enumerate(('tl','tr','br','bl')):
            mx=-.12 if i in (0,3) else .12;my=-.12 if i<2 else .12;den=z-s*mx
            err=max(err,abs(float(r[label+'_u'])-(320+f*(px+c*mx)/den)),abs(float(r[label+'_v'])-(180+f*my/den)))
        maximum=max(maximum,err)
        if err>1:outside.append(r['frame_id'])
        if r['valid']=='1':
            require(r['enclosure_valid']=='1','accepted without enclosure')
            require(float(r['enclosure_x_min'])-1e-8<=x<=float(r['enclosure_x_max'])+1e-8 and float(r['enclosure_y_min'])-1e-8<=y<=float(r['enclosure_y_max'])+1e-8 and float(r['enclosure_yaw_min'])-1e-8<=a<=float(r['enclosure_yaw_max'])+1e-8,'truth outside geometric enclosure')
    commands=rows(session/'commands.csv')
    return dict(observations=observations,accepted=accepted,max_corner_axis_error_px=maximum,outside_pixel_model=outside,
        uncertainty_stops=sum(r['reason']=='uncertainty_stop' for r in commands),moving_commands=sum(abs(float(r['v_m_s']))+abs(float(r['w_rad_s']))>0 for r in commands))

def run(out):
    plan=read(out/'plan.json');check(out,plan);path=out/'report.json';require(not path.exists(),'prior run exists')
    report=dict(started=now(),complete=False,measurement_passed=False,G4_gate_passed=False,trials=[]);save(path,report)
    for b in plan['blocks']:
        for mode in b['modes']:
            check(out,plan);tid=b['id']+'_'+mode;name=out.name+'_'+tid
            t=dict(id=tid,block=b['id'],mode=mode,scope=b['scope'],duration_s=b['duration_s'],passed=False,task_success=False);report['trials'].append(t);save(path,report)
            print('START '+tid,flush=True)
            try:
                cmd=[sys.executable,'tools/run_reach_g1.py','--name',name,'--build-name',ROOT.name,'--stage','command_udp','--task',b['task'],'--duration',str(b['duration_s']),'--baseline','G4-04' if mode=='joint' else 'B1','--baseline-lambda','1','--state-feedback','--packet-trace','--process-priority','above_normal','--precise-wait','--timeout','120','--initial-y',str(b['y']),'--initial-yaw',str(b['yaw']),'--budget-config',str(out/'budget.json')]
                cmd+=['--trace-bundle',str(out/b['trace'])] if b['trace'] else ['--link-config',str(out/b['link'])]
                if mode=='joint':cmd+=['--scheduler-variant','joint','--prediction-model',str(MODEL)]
                with (out/(tid+'.stdout')).open('wb') as stdout,(out/(tid+'.stderr')).open('wb') as stderr:
                    completed=subprocess.run(cmd,cwd=REPO,stdout=stdout,stderr=stderr)
                invocation=ROOT/'runs'/name;sessions=list((invocation/'sessions').glob('*/summary.json'));require(len(sessions)==1,'session missing')
                session=sessions[0].parent;t['session']=str(session);require(completed.returncode==0,'native/launcher failure')
                require(read(session/'config.effective.json')==read(invocation/'requested_config.json'),'effective config mismatch')
                video=read(session/'robot_video_summary.json');t['pipeline']=video['pipeline_metrics'];t['async_hardware']=video['async_hardware']
                require(video['validation_passed'] and video['captured']==video['encoded']==round(b['duration_s']*30),'camera/encode window')
                require(all(v.get('async_hardware',t['async_hardware'])==t['async_hardware'] for v in report['trials']),'backend changed')
                require(read(session/'diagnostic_journal.json')['rejected_writes']==0,'diagnostic overflow')
                t.update(budget=budget_audit(session),decode=decode_audit(session),state=state_audit(session),integration=integration_audit(session,out/tid),corner=corner_audit(session,b['task']))
                if mode=='joint':
                    t.update(scheduler=scheduler_audit(session),action=action_audit(session))
                    require(t['scheduler']['selection_p95_us']<=2000 and t['scheduler']['selection_p99_us']<=5000,'scheduler budget')
                else:t['baseline']=baseline_audit(session)
                require(not t['integration']['allowance_violations'],'pose allowance undercoverage')
                require(not t['corner']['outside_pixel_model'],'corner error exceeds conditional model')
                t['task_success']=t['integration']['motion']['outcome']=='success';t['passed']=True
            except Exception as error:t['error']=repr(error)
            save(path,report);print(json.dumps(dict(id=tid,passed=t['passed'],task_success=t['task_success'],error=t.get('error'))),flush=True)
        if any(not t['passed'] for t in report['trials'] if t['block']==b['id']):report['stop_reason']='audit failure retained; no replacement';break
    report.update(finished=now(),complete=len(report['trials'])==plan['trials'])
    report['measurement_passed']=report['complete'] and all(t['passed'] for t in report['trials'])
    save(path,report);print(json.dumps(dict(complete=report['complete'],measurement_passed=report['measurement_passed'],trials=len(report['trials']),G4_gate_passed=False)),flush=True)
    return 0 if report['measurement_passed'] else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','run']);p.add_argument('--name',required=True);a=p.parse_args()
    require(a.name.replace('_','').isalnum(),'invalid name');out=ROOT/'verification'/a.name
    if a.mode=='prepare':prepare(out)
    else:raise SystemExit(run(out))
