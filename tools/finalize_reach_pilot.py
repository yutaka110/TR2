"""Seal G4-05 design/evidence and a concrete future order, including a HOLD result.

Never marks a stopped pilot complete or converts an incomplete resource window to
a saving. Does not launch G5. The failing binary is evidence, not a released cohort.
"""
import argparse
import copy
from collections import Counter
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import shutil

from generate_reach_trace import key, sample, generate, encoded
from reach_pilot_statistics import tests, exact_power, cp_lower, cp_upper

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO/'artifacts/reach_g4_pilot_20260926'

def read(path): return json.loads(path.read_text(encoding='utf-8'))
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def save(path, obj): path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')

def scenario(task, seed, mixed=False):
    scene = key(seed, 'scene')
    y = round((sample(scene,0,1000001)/1000000*2-1)*(.05 if task=='T1' else .15),6)
    yaw = round((sample(scene,1,1000001)/1000000*2-1)*math.radians(5 if task=='T1' else 10),6)
    if mixed:
        profile = {d: dict(queue_ip_bytes=8192 if d=='uplink' else 16384,
            capacities_bps=[1500000,6000000], drop_ppm=20000,
            base_delay_us=10000, jitter_us=10000) for d in ('uplink','downlink')}
        link, _ = generate(seed,60000000,100000,profile)
    else:
        link = {d: dict(queue_ip_bytes=65536,capacity=[dict(at_us=0,bps=6000000)],
            impairment=[dict(at_us=0,delay_us=10000,drop=False)]) for d in ('uplink','downlink')}
    return dict(seed=seed, initial_y_m=y, initial_yaw_rad=yaw,
        link_sha256=hashlib.sha256(encoded(link)).hexdigest(), link=link)

def order(methods, repeat):
    # Adjacent replicates have reversed method order; scenario draws differ.
    offset=(repeat//2)%len(methods); result=methods[offset:]+methods[:offset]
    return result if repeat%2==0 else list(reversed(result))

def future_blocks(design):
    blocks=[]; primary=design['repetition_rule']['primary_pairs']; normal=design['repetition_rule']['normal_pairs_per_condition']
    for rep in range(max(primary,normal)):
        for k in range(3):
            ci=(rep+k)%3
            if rep >= (primary if ci==2 else normal): continue
            case=('normal_T1','normal_T2','mixed_small_queue_T2')[ci]; task='T1' if ci==0 else 'T2'
            methods=['joint','B1']
            if rep<50: methods+=['B3']
            if rep<50 and ci==0: methods+=['common','decode','task','scalar']
            if rep<50 and ci==1: methods+=['common']
            if rep<10: methods+=['B0','B2']
            s=scenario(task,505000+ci*10000+rep,ci==2); link=s.pop('link')
            blocks.append(dict(id=f'main_{case}_{rep:04d}',group='main',case=case,task=task,
                duration_s=60,budget_multiplier=1,repeat=rep,methods=order(methods,rep),**s))
    for task_i,task in enumerate(('T1','T2')):
        for rep in range(30):
            s=scenario(task,605000+task_i*10000+rep);s.pop('link')
            # Repeat resource budgets in reverse order on odd scenario blocks.
            levels=[.25,.5,.75,1.] if rep%2==0 else [1.,.75,.5,.25]
            for level in levels:
                blocks.append(dict(id=f'resource_{task}_{rep:02d}_{level}',group='resource',case='normal_'+task,
                    task=task,duration_s=60,budget_multiplier=level,repeat=rep,methods=order(['joint','B1'],rep),**s))
    for ci,case in enumerate(design['stress_diagnostics']['conditions']):
        for rep in range(10):
            s=scenario('T2',705000+ci*10000+rep); link=s.pop('link')
            if ci==0:
                link['uplink']['capacity']=[dict(at_us=0,bps=200000)];link['uplink']['queue_ip_bytes']=6000
            if ci==2:
                link['downlink']['impairment']=[dict(at_us=0,delay_us=10000,drop=False),dict(at_us=2500000,delay_us=0,drop=True)]
            s['link_sha256']=hashlib.sha256(encoded(link)).hexdigest()
            blocks.append(dict(id=f'diagnostic_{case}_{rep:02d}',group='diagnostic',case=case,task='T2',
                duration_s=8,budget_multiplier=1,repeat=rep,methods=order(['joint','common'],rep),**s))
    base_budget=read(REPO/design['fixed_runtime']['ip_budget_file'])
    for block in blocks:
        budget=copy.deepcopy(base_budget)
        for direction in ('total','uplink','downlink'):
            for field in ('rate_bps','max_ip_bytes'):
                budget[direction][field]=round(budget[direction][field]*block['budget_multiplier'])
        if block['case']=='pacer_100kbps':
            budget['total']['rate_bps']=budget['uplink']['rate_bps']=100000
        block['ip_budget']=budget
        block['diagnostics']=['--scheduler-diagnostic','timeout'] if block['case']=='synthetic_compute_cutoff' else []
    return blocks

def main():
    p=argparse.ArgumentParser();p.add_argument('--name',default='decision_01');a=p.parse_args()
    if not a.name.replace('_','').isalnum():raise ValueError('invalid output name')
    out=ROOT/'verification'/a.name;out.mkdir(parents=True,exist_ok=False)
    inputs={}
    def record(path):
        inputs[path.relative_to(REPO).as_posix()]=sha(path);return path
    design_folder=ROOT/'verification/design_02'
    lock=read(record(design_folder/'lock.json'))
    for f,h in lock['files'].items():
        assert sha(record(REPO/f))==h, 'changed design/statistics source'
    design=read(record(REPO/'config/reach_rt_g4_pilot_design.json'))
    record(REPO/design['fixed_runtime']['ip_budget_file'])
    record(REPO/'config/reach_rt_g1_command.json')
    record(REPO/'tools/generate_reach_trace.py')
    # Verify frozen historical snapshot, not current sources changed since G4-04.
    old=REPO/'artifacts/reach_g4_comparison_20260925/verification/final_01'
    historical=read(record(old/'evidence.json'))['files']
    for f,h in historical.items(): assert sha(record(old/f))==h, 'historical evidence changed'
    build=read(record(ROOT/'verification/build_01/report.json'));assert build['passed']
    assert sha(record(ROOT/'bin/Release/GE3.exe'))==build['executable_sha256']
    unit_files=['command_1.txt','prediction_tests.json','scheduler_tests.json','comparison_tests.json']
    units=[read(record(ROOT/'verification/build_01'/f)) for f in unit_files]
    assert all(u['passed'] for u in units)
    pilots=[]; sample_full_bytes=[]
    for pilot_name in ('pilot_01','pilot_02'):
        folder=ROOT/'verification'/pilot_name;plan=read(record(folder/'plan.json'));report=read(record(folder/'report.json'))
        assert report['plan_sha256']==sha(folder/'plan.json')==(folder/'plan.sha256').read_text().strip()
        model=REPO/'artifacts/reach_g4_prediction_20260924/verification/study_02/paths.csv'
        assert sha(record(model))==plan['model_sha256']
        assert sha(record(Path(str(model)+'.cal')))==plan['calibration_sha256']
        for f,h in plan['condition_sha256'].items(): assert sha(record(folder/f))==h
        for t in report['trials']:
            s=Path(t['session']);assert s.resolve().is_relative_to(ROOT.resolve());inv=s.parent.parent
            launch=read(record(inv/'launch.json'));assert launch['executable_sha256']==plan['executable_sha256']==build['executable_sha256']
            record(inv/'requested_config.json');record(inv/'source_hashes.json')
            for file in s.iterdir():
                if file.is_file():record(file)
            if t['passed']:sample_full_bytes.append(sum(f.stat().st_size for f in s.iterdir() if f.is_file()))
        pilots.append(dict(name=pilot_name,complete=report['complete'],passed=report['passed'],
            stopped_reason=report.get('stopped_reason'),trials=[{k:t.get(k) for k in ('id','case','mode','passed','success','disposition','error','session')} for t in report['trials']]))
    stats=tests();stats['native_unit_checks']=sum(u['checks'] for u in units)
    stats['power_sensitivity']=[dict(discordance=q,n=1000,delta=.1,alpha=.05/3,power=exact_power(1000,q)) for q in (.1,.25,.5,.75,1.)]
    stats['normal_loss_upper_n400']=[dict(losses=k,upper=cp_upper(k,400,.05/3)) for k in (0,1,2,3)]
    stats['all_success_lower95']=[dict(n=n,lower=cp_lower(n,n)) for n in (10,30,100,400)]
    save(out/'statistical_checks.json',stats)
    blocks=future_blocks(design)
    assert len({b['id'] for b in blocks})==len(blocks)
    main_blocks=[b for b in blocks if b['group']=='main']
    assert Counter(b['case'] for b in main_blocks)=={'normal_T1':400,'normal_T2':400,'mixed_small_queue_T2':1000}
    assert len({b['seed'] for b in main_blocks})==1800
    assert all(len(b['methods'])==len(set(b['methods'])) for b in blocks)
    trial_count=sum(len(b['methods']) for b in blocks);native_seconds=sum(b['duration_s']*len(b['methods']) for b in blocks)
    assert trial_count==4620 and native_seconds==273040
    # Numbers are a prospective protocol; a binary/host release is deliberately held.
    future=dict(design=design,created=datetime.now().astimezone().isoformat(),released_for_execution=False,
        release_blockers=['pilot_02 capture queue overflow; 10 pairs/condition not completed',
            'G5-01 must bind repaired and reverified exe/source/model/host/backend plus order/trace manifest',
            'verify sufficient local/archive storage before long runs'],blocks=blocks)
    save(out/'confirmation_plan.json',future)
    free=shutil.disk_usage(REPO).free
    # Conservative reservation estimate: every trial at max observed full trial size,
    # then 50% margin. Includes generated session logs, excludes source snapshots and audits.
    reserve=math.ceil(max(sample_full_bytes,default=0)*trial_count*1.5)
    feasibility=dict(trials=trial_count,full_60s_trials=4540,diagnostic_8s_trials=80,
        native_seconds=native_seconds,native_hours_lower_bound=native_seconds/3600,
        startup_drain_audit_time_extra=True,observed_full_session_bytes=sample_full_bytes,
        reservation_bytes=reserve,reservation_rule='max observed full-session bytes times all trials times1.5; planning estimate, excludes source snapshots/audit joins',
        free_bytes_at_check=free,storage_ready=free>=reserve,
        execution_ready=False,warning='do not weaken N after looking at confirmation results; scope/budget changes require pre-confirmation amended lock')
    save(out/'feasibility.json',feasibility)
    decision=dict(task='G4-05',design_fixed=True,pilot_complete=False,passed=False,
        status='HOLD',G4_gate_passed=False,completed_items=28,total_items=38,
        G4_completed=4,G4_total=5,passed_gates=4,total_gates=7,
        reason='pilot_02 B1 capture queue overflow; preserve failure, no post-hoc replacement; repeated pilot prerequisite unmet',
        primary_pairs=1000,normal_pairs_each=400,confirmation_executed=False,
        priority_next='diagnose capture-to-encoder backlog, repair common pipeline if proven, new binary/version and preregistered 10-pair-per-condition pilot',
        after_gate='G5-01 PILOT-LOCK packaging and execution preflight',superiority_validated=False)
    save(out/'task_decision.json',decision);save(out/'pilot_attempts.json',pilots)
    # Keep the finalizer itself and the documentation as versioned evidence.
    for f in ('tools/finalize_reach_pilot.py','tools/run_reach_pilot.py','tools/reach_pilot_statistics.py',
              'config/reach_rt_g4_pilot_design.json','docs/Reach_RT_G4_Pilot_Decision.md'):
        src=record(REPO/f);dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(src.read_bytes())
    save(out/'inputs.json',inputs)
    evidence={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()}
    save(out/'evidence.json',dict(files=evidence))
    print(json.dumps(dict(status='HOLD',plan_fixed=True,pilot_complete=False,future_trials=trial_count,native_hours=native_seconds/3600,storage_ready=free>=reserve)))

if __name__=='__main__':main()
