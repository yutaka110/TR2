"""Complete remaining frozen pilot blocks under an explicit data-completion amendment.
Pose allowance violations stay method failures and hold G4. No retry, exclusion,
retuning, threshold change, executable change, block change or result replacement.
Any other implementation/measurement failure still stops after the pair.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from run_reach_pilot import (ROOT, REPO, MODEL, read, save, sha, stamp, require, check_frozen,
    budget_audit, decode_audit, state_audit, integration_audit, scheduler_audit, action_audit, baseline_audit)

def run(out):
    plan = read(out/'plan.json'); check_frozen(out, plan)
    report_path = out/'completion_report.json'
    require(not report_path.exists(), 'existing attempt: do not overwrite or silently retry')
    original = read(out/'report.json')
    require(not original['complete'] and len(original['trials']) % 2 == 0, 'resume only after complete stopped pairs')
    require(all('finished' in t for t in original['trials']), 'unfinished prior trial')
    require(all(t['passed'] or t.get('error') == "AssertionError('accepted pose exceeds stated allowance')" for t in original['trials']), 'unresolved failure outside amendment')
    amendment = read(out/'completion_amendment.json')
    require(amendment['prior_report_sha256'] == sha(out/'report.json'), 'prior report changed')
    require(amendment['plan_sha256'] == sha(out/'plan.json'), 'plan changed')
    report = json.loads(json.dumps(original))
    report.update(complete=False, passed=False, continued_at=stamp(), amendment_sha256=sha(out/'completion_amendment.json'),
        G4_status='HOLD: known pose uncertainty undercoverage', prior_report_sha256=sha(out/'report.json'))
    report.pop('finished', None);report.pop('stopped_reason', None)
    completed_blocks = len(original['trials'])//2
    require([(t['block'],t['mode']) for t in original['trials']] == [(b['id'],m) for b in plan['blocks'][:completed_blocks] for m in b['order']], 'completed prefix differs from fixed order')
    save(report_path, report)
    for block in plan['blocks'][completed_blocks:]:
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
        if any(not t['passed'] and t.get('error') != "AssertionError('accepted pose exceeds stated allowance')" for t in report['trials'] if t['block'] == block['id']):
            report['stopped_reason'] = 'failure outside pose-completion amendment: retain pair and stop'; break
    report['finished'] = stamp(); report['complete'] = len(report['trials']) == plan['trials']
    report['passed'] = report['complete'] and all(t['passed'] for t in report['trials'])
    save(report_path, report)
    print(json.dumps(dict(passed=report['passed'], complete=report['complete'], trials=len(report['trials']))), flush=True)
    return 0 if report['passed'] else 1

if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--name',required=True);args=parser.parse_args()
    require(args.name.replace('_','').isalnum(),'invalid name')
    sys.exit(run(ROOT/'verification'/args.name))
