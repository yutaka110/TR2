"""Fixed new-version engineering validation. Task failure is retained, never retried.

18 normal initial poses use full 60-second windows with the new public landmark map.
All previous geometries and failed attempts remain separate; this is not superiority evidence.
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
ROOT=REPO/'artifacts/reach_pose_time_20261003'
MODEL=REPO/'artifacts/reach_g4_prediction_20260924/verification/study_02/paths.csv'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def now():return datetime.now().astimezone().isoformat()
def require(v,message):
    if not v:raise AssertionError(message)

def prepare(out,phase,build_report):
    out.mkdir(parents=True,exist_ok=False)
    build=read(ROOT/'verification'/build_report/'report.json');require(build['passed'],'build failed')
    for f,h in build['source_hashes'].items():require(sha(REPO/f)==h,'build/source mismatch '+f)
    sources=dict(build['source_hashes'])
    for p in (REPO/'tools').glob('*.py'):sources[p.relative_to(REPO).as_posix()]=sha(p)
    budget=read(REPO/'config/reach_rt_g2_budget.json');save(out/'budget.json',budget)
    normal=dict(uplink=direction(),downlink=direction());save(out/'normal.json',normal)
    blocks=[]
    if phase=='smoke':
        for task,y,yaw in (('T1',0,0),('T2',-.15,round(-math.pi/18,6))):
            blocks.append(dict(id='smoke_'+task,task=task,y=y,yaw=yaw,duration_s=60,link='normal.json',trace=None,modes=['B1'],scope='development_smoke'))
    else:
        for task in ('T1','T2'):
            for yi,y in enumerate((-.05,0,.05) if task=='T1' else (-.15,0,.15)):
                for ai,deg in enumerate((-5,0,5) if task=='T1' else (-10,0,10)):
                    modes=(['joint','B1'] if task=='T1' else ['B1','joint']) if yi==ai==1 else ['B1']
                    blocks.append(dict(id=f'normal_{task}_{yi}_{ai}',task=task,y=y,yaw=round(math.radians(deg),6),duration_s=60,link='normal.json',trace=None,modes=modes,scope='initial_pose_full_window'))
        for task in ('T1','T2'):
            link=json.loads(json.dumps(normal));link['uplink']['impairment']=[dict(at_us=t,drop=drop,delay_us=10000) for t,drop in ((0,False),(5000000,True),(12000000,False))]
            name='outage_'+task;save(out/(name+'.json'),link)
            blocks.append(dict(id=name,task=task,y=0,yaw=0,duration_s=60,link=name+'.json',trace=None,modes=['B1','joint'] if task=='T1' else ['joint','B1'],scope='moving_outage_recovery'))
        name='mixed_T2';profile={d:dict(queue_ip_bytes=8192 if d=='uplink' else 16384,capacities_bps=[1500000,6000000],drop_ppm=20000,base_delay_us=10000,jitter_us=10000) for d in ('uplink','downlink')}
        link,_=write_bundle(out/(name+'_trace'),seed=930340,horizon_us=60000000,slot_us=100000,profile=profile);save(out/(name+'.json'),link)
        blocks.append(dict(id=name,task='T2',y=0,yaw=0,duration_s=60,link=name+'.json',trace=name+'_trace',modes=['joint','B1'],scope='stress_diagnostic'))
    if phase!='smoke':
        save(out/'delayed.json',dict(uplink=direction(delay=100000),downlink=direction()))
        blocks.append(dict(id='delayed_T2',task='T2',y=-.15,yaw=round(-math.pi/18,6),duration_s=60,link='delayed.json',trace=None,modes=['B1','joint'],scope='aged_compressed_images'))
        for task,y,deg in [('T1',.05,5),('T2',-.15,-10)]:
            blocks.append(dict(id='software_'+task,task=task,y=y,yaw=round(math.radians(deg),6),duration_s=60,link='normal.json',trace=None,modes=['B1'],scope='software_codec',encoder='software'))
    plan=dict(created=now(),phase=phase,version='route_landmarks_v3',corner_axis_bound_px=1,yaw_bins=1200,edge_max_residual_px=.5,joint_max_residual_px=.5,
        geometry_change='18 fixed identifiable visual landmarks along and beyond route, alternating heights .35/.55 m; calibrated virtual surfaces, collision model unchanged',
        state_inputs='received pixels and public map only; no exact initial pose, command-derived odometry, or truth input',
        scope='time-qualified uncertainty regression; unchanged calibrated scene; NOT G5 or efficacy claim',controller='fixed_observe_approach_align_hold_v3_time_enclosure',source_sha256=sources,exe_sha256=sha(ROOT/'bin/Release/GE3.exe'),model_sha256=sha(MODEL),cal_sha256=sha(Path(str(MODEL)+'.cal')),
        condition_sha256={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*.json')},blocks=blocks,trials=sum(len(b['modes']) for b in blocks),duration_s=60,build_report=build_report,lambda_both=1,
        failure_policy='no retry/exclusion; finish pair then stop on audit/native failure; task outcomes retained; stress success not required for measurement validity',
        acceptance='strict capture, command-generation and application-time pose coverage audit; complete 18 normal B1 poses; movement before outage, bounded stop and resumed movement; task completion separate; G4 held pending new 10-pair pilot')
    save(out/'plan.json',plan);(out/'plan.sha256').write_text(sha(out/'plan.json'));(out/'GE3.frozen.exe').write_bytes((ROOT/'bin/Release/GE3.exe').read_bytes())
    print(json.dumps(dict(prepared=str(out),trials=plan['trials'],plan_sha256=sha(out/'plan.json'))),flush=True)

def check(out,plan):
    require(sha(out/'plan.json')==(out/'plan.sha256').read_text(),'plan changed')
    require(sha(ROOT/'bin/Release/GE3.exe')==plan['exe_sha256'],'binary changed')
    require(sha(MODEL)==plan['model_sha256'] and sha(Path(str(MODEL)+'.cal'))==plan['cal_sha256'],'model changed')
    for base,items in ((REPO,plan['source_sha256']),(out,plan['condition_sha256'])):
        for f,h in items.items():require(sha(base/f)==h,'frozen input changed: '+f)

def corner_audit(session,task):
    truth={r['frame_id']:r for r in rows(session/'capture_evaluation.csv')};observations={r['frame_id']:r for r in rows(session/'observations.csv')}
    model=read(session/'visual_model.json');layout=model['active_marker_layout'];require(layout==read(session/'world_model.json')['active_marker_layout'],'camera/receiver map mismatch')
    require(layout['version']=='route_landmarks_v3' and len(layout['markers'])==18 and model['route_edge_max_residual_px']==model['route_joint_max_residual_px']==.5,'layout/quality mismatch')
    markers={str(m['id']):m for m in layout['markers']};f=640/(2*math.tan(math.radians(35)));maximum=0;raw_maximum=0;outside=[];raw_outside=[];detected=0
    for d in rows(session/'landmark_observations.csv'):
        detected+=1;r=observations[d['frame_id']];t=truth[d['frame_id']];m=markers[d['landmark_id']]
        require(d['capture_us']==r['capture_us'],'landmark provenance')
        x,y,a=(float(t[k]) for k in ('x_m','y_m','yaw_rad'));s,c=math.sin(a),math.cos(a);err=0
        for i,label in enumerate(('tl','tr','br','bl')):
            dx=m['x']-x;dy=m['y']+(m['side']/2 if i in (0,3) else -m['side']/2)-y;dz=m['z']+(m['side']/2 if i<2 else -m['side']/2)-.35;z=c*dx+s*dy-.1
            err=max(err,abs(float(d[label+'_u'])-(320+f*(s*dx-c*dy)/z)),abs(float(d[label+'_v'])-(180-f*dz/z)))
        raw_maximum=max(raw_maximum,err)
        if err>1:raw_outside.append(dict(frame=d['frame_id'],id=d['landmark_id'],error=err,observation_valid=r['valid'],used_in_geometry=d.get('used_in_geometry','1')))
        if r['valid']=='1' and d.get('used_in_geometry','1')=='1':
            maximum=max(maximum,err)
            if err>1:outside.append(dict(frame=d['frame_id'],id=d['landmark_id'],error=err))
    accepted=0
    for r in observations.values():
        if r['valid']!='1':continue
        accepted+=1;t=truth[r['frame_id']];x,y,a=(float(t[k]) for k in ('x_m','y_m','yaw_rad'))
        require(r['enclosure_valid']=='1','accepted without enclosure')
        require(float(r['enclosure_x_min'])-1e-8<=x<=float(r['enclosure_x_max'])+1e-8 and float(r['enclosure_y_min'])-1e-8<=y<=float(r['enclosure_y_max'])+1e-8 and float(r['enclosure_yaw_min'])-1e-8<=a<=float(r['enclosure_yaw_max'])+1e-8,'truth outside geometric enclosure')
    commands=rows(session/'commands.csv')
    return dict(observations=len(observations),landmark_detections=detected,accepted=accepted,max_corner_axis_error_px=maximum,raw_max_corner_axis_error_px=raw_maximum,outside_pixel_model=outside,raw_outside_pixel_model=raw_outside,
        uncertainty_stops=sum(r['reason']=='uncertainty_stop' for r in commands),moving_commands=sum(abs(float(r['v_m_s']))+abs(float(r['w_rad_s']))>0 for r in commands))

def run(out):
    plan=read(out/'plan.json');check(out,plan);path=out/'report.json';require(not path.exists(),'prior run exists')
    report=dict(started=now(),complete=False,measurement_passed=False,G4_gate_passed=False,trials=[]);save(path,report)
    for b in plan['blocks']:
        for mode,passive in ((m,p) for m in b['modes'] for p in b.get('receiver_variants',[None])):
            check(out,plan);tid=b['id']+'_'+mode+('' if passive is None else '_'+passive);name=out.name+'_'+tid
            t=dict(id=tid,block=b['id'],mode=mode,scope=b['scope'],encoder=b.get('encoder','auto'),duration_s=b['duration_s'],passed=False,task_success=False);report['trials'].append(t);save(path,report)
            if passive is not None:t['idr_passive_completion']=passive=='on'
            print('START '+tid,flush=True)
            try:
                cmd=[sys.executable,'tools/run_reach_g1.py','--name',name,'--build-name',ROOT.name,'--stage','command_udp','--task',b['task'],'--duration',str(b['duration_s']),'--baseline','G4-04' if mode=='joint' else 'B1','--baseline-lambda','1','--state-feedback','--packet-trace','--process-priority','above_normal','--precise-wait','--timeout','120','--initial-y',str(b['y']),'--initial-yaw',str(b['yaw']),'--budget-config',str(out/'budget.json')]
                cmd+=['--encoder',b.get('encoder','auto')]
                if passive is not None:cmd+=['--idr-passive-completion',passive]
                if 'decode_gap_wait_us' in b:cmd+=['--decode-gap-wait-us',str(b['decode_gap_wait_us'])]
                if 'require_capture_for_missing_ack' in b:cmd+=['--require-capture-for-missing-ack','on' if b['require_capture_for_missing_ack'] else 'off']
                if 'packet_spacing_rate_bps' in b:cmd+=['--packet-spacing-rate-bps',str(b['packet_spacing_rate_bps'])]
                if 'sender_congestion' in b:cmd+=['--sender-congestion','on' if b['sender_congestion'] else 'off']
                if 'idr_transition_guard' in b:cmd+=['--idr-transition-guard','on' if b['idr_transition_guard'] else 'off']
                for key in ('validate_feedback','conditional_transition','floor_recheck'):
                    if key in b:cmd+=['--'+key.replace('_','-'),'on' if b[key] else 'off']
                cmd+=['--trace-bundle',str(out/b['trace'])] if b['trace'] else ['--link-config',str(out/b['link'])]
                if mode=='joint':cmd+=['--scheduler-variant','joint','--prediction-model',str(MODEL)]
                with (out/(tid+'.stdout')).open('wb') as stdout,(out/(tid+'.stderr')).open('wb') as stderr:
                    completed=subprocess.run(cmd,cwd=REPO,stdout=stdout,stderr=stderr)
                invocation=ROOT/'runs'/name;sessions=list((invocation/'sessions').glob('*/summary.json'));require(len(sessions)==1,'session missing')
                session=sessions[0].parent;t['session']=str(session);require(completed.returncode==0,'native/launcher failure')
                require(read(session/'config.effective.json')==read(invocation/'requested_config.json'),'effective config mismatch')
                video=read(session/'robot_video_summary.json');t['pipeline']=video['pipeline_metrics'];t['async_hardware']=video['async_hardware']
                require(video['validation_passed'] and video['captured']==video['encoded']==round(b['duration_s']*30),'camera/encode window')
                require(all(v.get('async_hardware',t['async_hardware'])==t['async_hardware'] for v in report['trials'] if v['encoder']==t['encoder']),'backend changed within declared encoder cohort')
                require(read(session/'diagnostic_journal.json')['rejected_writes']==0,'diagnostic overflow')
                t['task_success']=rows(session/'world.csv')[-1]['success']=='1'
                t['budget']=budget_audit(session);t['decode']=decode_audit(session);t['state']=state_audit(session)
                t['integration']=integration_audit(session,out/tid);t['corner']=corner_audit(session,b['task'])
                from verify_reach_temporal import audit as temporal_audit
                t['temporal']=temporal_audit(session)
                require(t['temporal']['passed'],'time-qualified pose undercoverage')
                if b['scope']=='moving_outage_recovery':
                    from verify_reach_route_outage import audit
                    t['outage']=audit(session)
                    require(t['outage']['passed'],'moving outage recovery failed')
                if mode=='joint':
                    t.update(scheduler=scheduler_audit(session),action=action_audit(session))
                    require(t['scheduler']['selection_p95_us']<=2000 and t['scheduler']['selection_p99_us']<=5000,'scheduler budget')
                else:t['baseline']=baseline_audit(session)
                require(not t['integration']['allowance_violations'],'pose allowance undercoverage')
                require(not t['corner']['outside_pixel_model'],'corner error exceeds conditional model')
                if passive is not None:
                    from verify_reach_passive import audit as passive_audit
                    t['passive']=passive_audit(session,passive=='on',b.get('decode_gap_wait_us'),b.get('require_capture_for_missing_ack'))
                t['task_success']=t['integration']['motion']['outcome']=='success';t['passed']=True
            except Exception as error:t['error']=repr(error)
            save(path,report);print(json.dumps(dict(id=tid,passed=t['passed'],task_success=t['task_success'],error=t.get('error'))),flush=True)
        if any(not t['passed'] for t in report['trials'] if t['block']==b['id']):report['stop_reason']='audit failure retained; no replacement';break
    report.update(finished=now(),complete=len(report['trials'])==plan['trials'])
    report['measurement_passed']=report['complete'] and all(t['passed'] for t in report['trials'])
    save(path,report);print(json.dumps(dict(complete=report['complete'],measurement_passed=report['measurement_passed'],trials=len(report['trials']),G4_gate_passed=False)),flush=True)
    return 0 if report['measurement_passed'] else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','run']);p.add_argument('--name',required=True);p.add_argument('--phase',choices=['smoke','matrix'],default='smoke');p.add_argument('--build-report',default='build_01');a=p.parse_args()
    require(a.name.replace('_','').isalnum(),'invalid name');out=ROOT/'verification'/a.name
    if a.mode=='prepare':prepare(out,a.phase,a.build_report)
    else:raise SystemExit(run(out))
