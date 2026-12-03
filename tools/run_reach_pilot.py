"""G4-05 preregistered paired pilot. All attempts retained; no automatic retries.

Prepare fixes conditions and order before launching. A software/measurement failure
is counted as a method failure, completes its pair, then stops this development gate.
Successful task outcomes are independently reconstructed from received UDP commands.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from datetime import datetime

from generate_reach_trace import key, sample, write_bundle
from verify_reach_closed_loop import read, save
from verify_reach_command import require
from verify_reach_integration import direction, integration_audit
from verify_reach_budget import budget_audit
from verify_reach_decode import decode_audit
from verify_reach_state import state_audit
from verify_reach_baseline import baseline_audit
from verify_reach_scheduler import scheduler_audit
from verify_reach_actions import action_audit

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO/'artifacts/reach_g4_pilot_20260926'
MODEL = REPO/'artifacts/reach_g4_prediction_20260924/verification/study_02/paths.csv'
CASES = ('normal_T1', 'normal_T2', 'mixed_small_queue_T2')

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def stamp():
    return datetime.now().astimezone().isoformat()

def prepare(out, build_root, build_report):
    out.mkdir(parents=True, exist_ok=False)
    build = read(build_root/'verification'/build_report/'report.json')
    require(build['passed'], 'build failed')
    for f, h in build['source_hashes'].items():
        require(sha(REPO/f) == h, 'source changed since build: '+f)
    hashes = dict(build['source_hashes'])
    for folder in ('application', 'engine', 'tools'):
        for p in (REPO/folder).rglob('*'):
            if p.is_file() and p.suffix in ('.cpp', '.h', '.py', '.props', '.vcxproj'):
                hashes[p.relative_to(REPO).as_posix()] = sha(p)
    hashes['GE3.vcxproj'] = sha(REPO/'GE3.vcxproj')
    budget = read(REPO/'config/reach_rt_g2_budget.json')
    save(out/'budget.json', budget)
    blocks = []
    # Separate seed range from development and the held-out confirmation range.
    for repeat in range(10):
        for offset in range(3):
            ci = (repeat+offset) % 3
            case = CASES[ci]; task = 'T1' if ci == 0 else 'T2'
            seed = 405000+ci*100+repeat
            scene = key(seed, 'scene')
            # EffectiveJson currently serializes six decimal places. Generate
            # representable inputs before executing, not a tolerance after seeing data.
            y = round((sample(scene, 0, 1000001)/1000000*2-1)*(.05 if task == 'T1' else .15), 6)
            yaw = round((sample(scene, 1, 1000001)/1000000*2-1)*math.radians(5 if task == 'T1' else 10), 6)
            bid = f'{case}_{repeat:02d}'
            link_file = out/(bid+'_link.json')
            if ci == 2:
                profile = {d: dict(queue_ip_bytes=8192 if d == 'uplink' else 16384,
                    capacities_bps=[1500000, 6000000], drop_ppm=20000,
                    base_delay_us=10000, jitter_us=10000) for d in ('uplink', 'downlink')}
                link, meta = write_bundle(out/(bid+'_trace'), seed=seed, horizon_us=60000000,
                    slot_us=100000, profile=profile)
            else:
                link = dict(uplink=direction(), downlink=direction())
            save(link_file, link)
            blocks.append(dict(id=bid, case=case, repeat=repeat, seed=seed, task=task,
                initial_y_m=y, initial_yaw_rad=yaw, duration_s=60,
                order=['joint', 'B1'] if (repeat+ci) % 2 == 0 else ['B1', 'joint'],
                link_file=link_file.name, trace_bundle=bid+'_trace' if ci == 2 else None))
    conditions = {p.relative_to(out).as_posix(): sha(p) for p in out.rglob('*.json')}
    plan = dict(schema_version=1, created=stamp(), stage='G4-05 repeat pilot; not G5',
        blocks=blocks, blocks_per_case=10, trials=60, duration_s=60,
        methods={'joint': {'baseline': 'G4-04', 'lambda': 1.0}, 'B1': {'baseline': 'B1', 'lambda': 1.0}},
        initial_pose_sampling='SHA256 scene stream; uniform rectangle within G1 ranges rounded to six decimal places before running; distinct roots; normal trace itself deterministic',
        order='case rotation by replicate; 5 AB and 5 BA pairs per case',
        resources='same 60s IP budgets and full trace in each pair; state-feedback charged in both',
        no_retuning=True, calibration_used_for_selection=False, encoder='auto',
        amendment='v4 common diagnostic journals and causal two-image reacquisition after visual outage; fixed pose error allowances, controller, scheduler, lambda, trace and budget retained; pilot_01/02/03 failures preserved; no outcome-driven tuning',
        execution='Release/headless/above_normal/precise_wait; serial, no debugger/heavy parallel work',
        failure_policy='retain all; no automatic retry; native/measurement failure counts as method failure, complete pair then hold G4 gate; unknown cause is not external',
        external_policy='no automatic exclusions; proof and amendment needed, repeat every method in block, retain originals',
        time_budget_minutes_lower_bound=60, source_sha256=hashes,
        build_name=build_root.name, build_report=build_report, executable_sha256=sha(build_root/'bin/Release/GE3.exe'), model_sha256=sha(MODEL),
        calibration_sha256=sha(Path(str(MODEL)+'.cal')),
        condition_sha256=conditions,
        source_result='G4-04 tuning: joint=1, B1=1; old 20s outcomes not pooled with these 60s outcomes')
    save(out/'plan.json', plan)
    (out/'GE3.frozen.exe').write_bytes((build_root/'bin/Release/GE3.exe').read_bytes())
    (out/'plan.sha256').write_text(sha(out/'plan.json')+'\n', encoding='utf-8')
    print(json.dumps(dict(prepared=str(out), trials=60, plan_sha256=sha(out/'plan.json'))), flush=True)

def check_frozen(out, plan):
    require(sha(out/'plan.json') == (out/'plan.sha256').read_text().strip(), 'plan hash mismatch')
    require(sha(REPO/'artifacts'/plan.get('build_name', ROOT.name)/'bin/Release/GE3.exe') == plan['executable_sha256'], 'exe changed')
    require(sha(MODEL) == plan['model_sha256'] and sha(Path(str(MODEL)+'.cal')) == plan['calibration_sha256'], 'model changed')
    for base, entries in ((REPO, plan['source_sha256']), (out, plan['condition_sha256'])):
        for f, h in entries.items():
            require(sha(base/f) == h, 'frozen file changed: '+f)

def run(out):
    plan = read(out/'plan.json'); check_frozen(out, plan)
    report_path = out/'report.json'
    require(not report_path.exists(), 'existing attempt: do not overwrite or silently retry')
    report = dict(complete=False, passed=False, plan_sha256=sha(out/'plan.json'), trials=[], started=stamp())
    save(report_path, report)
    for block in plan['blocks']:
        for mode in block['order']:
            check_frozen(out, plan)
            tid = block['id']+'_'+mode
            t = dict(id=tid, block=block['id'], case=block['case'], mode=mode, started=stamp(),
                     passed=False, success=False, disposition='pending')
            report['trials'].append(t); save(report_path, report)
            print('START '+tid, flush=True)
            try:
                cmd = [sys.executable, 'tools/run_reach_g1.py', '--name', out.name+'_'+tid,
                    '--build-name', plan.get('build_name', ROOT.name), '--stage', 'command_udp', '--task', block['task'],
                    '--duration', '60', '--baseline', plan['methods'][mode]['baseline'],
                    '--baseline-lambda', '1', '--state-feedback', '--packet-trace',
                    '--process-priority', 'above_normal', '--precise-wait', '--timeout', '120',
                    '--initial-y', str(block['initial_y_m']), '--initial-yaw', str(block['initial_yaw_rad']),
                    '--budget-config', str(out/'budget.json')]
                cmd += ['--trace-bundle', str(out/block['trace_bundle'])] if block['trace_bundle'] else ['--link-config', str(out/block['link_file'])]
                if mode == 'joint': cmd += ['--scheduler-variant', 'joint', '--prediction-model', str(MODEL)]
                with (out/(tid+'.stdout')).open('wb') as stdout, (out/(tid+'.stderr')).open('wb') as stderr:
                    result = subprocess.run(cmd, cwd=REPO, stdout=stdout, stderr=stderr)
                invocation = REPO/'artifacts'/plan.get('build_name', ROOT.name)/'runs'/(out.name+'_'+tid)
                sessions = list((invocation/'sessions').glob('*/summary.json'))
                require(len(sessions) == 1, 'missing or ambiguous session')
                session = sessions[0].parent; t['session'] = str(session)
                t['native_summary'] = read(sessions[0]); t['exit_code'] = result.returncode
                t['pipeline'] = read(session/'robot_video_summary.json')['pipeline_metrics']
                t['async_hardware'] = read(session/'robot_video_summary.json')['async_hardware']
                require(all(x.get('async_hardware', t['async_hardware']) == t['async_hardware'] for x in report['trials']), 'codec backend changed within cohort')
                t['diagnostics'] = read(session/'diagnostic_journal.json')
                require(t['diagnostics']['rejected_writes'] == 0, 'diagnostic overflow')
                require(result.returncode == 0, 'native or launcher failure')
                cfg = read(session/'config.effective.json')
                require(cfg == read(invocation/'requested_config.json'), 'requested/effective mismatch')
                require(cfg['duration_s'] == 60 and cfg['ip_budget'] == read(out/'budget.json') and cfg['link_model'] == read(out/block['link_file']), 'resource/window mismatch')
                t.update(budget=budget_audit(session), decode=decode_audit(session), state=state_audit(session),
                    integration=integration_audit(session, out/tid))
                if mode == 'joint':
                    t.update(scheduler=scheduler_audit(session), action=action_audit(session))
                    require(t['scheduler']['selection_p95_us'] <= 2000 and t['scheduler']['selection_p99_us'] <= 5000, 'scheduler percentile targets failed')
                else: t['baseline'] = baseline_audit(session)
                require(not t['integration']['allowance_violations'], 'accepted pose exceeds stated allowance')
                t['success'] = t['integration']['motion']['outcome'] == 'success'
                t['disposition'] = 'valid_task_success' if t['success'] else 'valid_task_failure'
                t['passed'] = True
            except Exception as exc:
                t['error'] = repr(exc); t['disposition'] = 'method_or_measurement_failure_not_excluded'
            t['finished'] = stamp(); save(report_path, report)
            print(json.dumps({k: t[k] for k in ('id', 'passed', 'success', 'disposition')}), flush=True)
        if any(not t['passed'] for t in report['trials'] if t['block'] == block['id']):
            report['stopped_reason'] = 'implementation/measurement failure: retain pair; gate held, no replacement'; break
    report['finished'] = stamp(); report['complete'] = len(report['trials']) == plan['trials']
    report['passed'] = report['complete'] and all(t['passed'] for t in report['trials'])
    save(report_path, report)
    print(json.dumps(dict(passed=report['passed'], complete=report['complete'], trials=len(report['trials']))), flush=True)
    return 0 if report['passed'] else 1

if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('mode', choices=('prepare', 'run'))
    parser.add_argument('--name', default='pilot_01'); parser.add_argument('--build-name',default=ROOT.name); parser.add_argument('--build-report',default='build_01'); args = parser.parse_args()
    require(args.build_name.replace('_', '').isalnum() and args.build_report.replace('_', '').isalnum(), 'invalid build name')
    require(args.name.replace('_', '').isalnum(), 'invalid output name')
    output = ROOT/'verification'/args.name
    if args.mode == 'prepare': prepare(output, REPO/'artifacts'/args.build_name, args.build_report)
    else: sys.exit(run(output))
