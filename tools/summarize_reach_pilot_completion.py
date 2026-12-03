"""Adjudicate data completion under a declared amendment; known pose failures hold G4."""
import argparse
import csv
import hashlib
import html
import json
import math
from pathlib import Path
import statistics
from collections import Counter
from datetime import datetime
from run_reach_pilot import ROOT, REPO, CASES, check_frozen, read, save, sha
from reach_pilot_statistics import paired, cp_lower, cp_upper


def quantile(values, q):
    values = sorted(values)
    return values[math.ceil(len(values)*q)-1] if values else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pilot', required=True)
    parser.add_argument('--name', required=True)
    args = parser.parse_args()
    for name in (args.pilot, args.name):
        if not name.replace('_', '').isalnum(): raise ValueError('invalid name')
    folder = ROOT/'verification'/args.pilot
    plan, report = read(folder/'plan.json'), read(folder/'completion_report.json')
    check_frozen(folder, plan)
    assert report['plan_sha256'] == sha(folder/'plan.json')
    assert report['complete'] and len(report['trials']) == 60
    amendment=read(folder/'completion_amendment.json')
    assert amendment['prior_report_sha256']==sha(folder/'report.json')
    assert amendment['completion_tool_sha256']==sha(REPO/'tools/complete_reach_pilot.py')
    assert report['amendment_sha256']==sha(folder/'completion_amendment.json')
    assert report['trials'][:10]==read(folder/'report.json')['trials']
    expected = [(b['id'], mode) for b in plan['blocks'] for mode in b['order']]
    assert [(t['block'], t['mode']) for t in report['trials']] == expected
    assert Counter(b['case'] for b in plan['blocks']) == dict.fromkeys(CASES, 10)
    out = ROOT/'verification'/args.name
    out.mkdir(parents=True, exist_ok=False)
    inputs = {}
    def record(path):
        path = path.resolve()
        inputs[path.relative_to(REPO.resolve()).as_posix()] = sha(path)
    for path in (folder/'plan.json', folder/'report.json', folder/'completion_report.json', folder/'completion_amendment.json', REPO/'config/reach_rt_g4_pilot_design.json'):
        record(path)
    build = REPO/'artifacts'/plan['build_name']
    units = [read(build/'verification'/plan.get('build_report','build_01')/f) for f in ('command_1.txt','prediction_tests.json','scheduler_tests.json','comparison_tests.json')]
    units.append(read(build/'verification/journal_tests.json'))
    units.append(read(build/'verification/visual_tests.json'))
    units.append(read(build/'verification/command_tests.json'))
    assert all(u['passed'] for u in units)
    records, queue_wait, baseline_phases, selections = [], [], [], []
    pose_counterexamples = []
    backend = set()
    for t in report['trials']:
        assert t['passed'] or t.get('error') == "AssertionError('accepted pose exceeds stated allowance')"
        session = Path(t['session']); invocation = session.parent.parent
        launch = read(invocation/'launch.json')
        assert launch['executable_sha256'] == plan['executable_sha256']
        assert read(session/'config.effective.json') == read(invocation/'requested_config.json')
        assert t['native_summary'] == read(session/'summary.json')
        assert t['native_summary']['clock_tick_counts'] == dict(physics=6000, camera=1800, control=1200)
        violations=t['integration']['allowance_violations']
        assert t['passed'] == (not violations)
        if violations:
            with (session/'observations.csv').open(newline='') as f: observations={int(o['frame_id']):o for o in csv.DictReader(f)}
            with (session/'capture_evaluation.csv').open(newline='') as f: truths={int(o['frame_id']):o for o in csv.DictReader(f)}
            for fid in violations:
                o=observations[fid];truth=truths[fid]
                error=math.hypot(float(o['x_m'])-float(truth['x_m']),float(o['y_m'])-float(truth['y_m']))
                pose_counterexamples.append(dict(trial=t['id'],case=t['case'],mode=t['mode'],frame_id=fid,
                    capture_us=o['capture_us'],received_us=o['received_us'],position_error_m=error,
                    declared_position_allowance_m=o['position_error_m'],reprojection_rms_px=o['reprojection_rms_px'],min_side_px=o['min_side_px'],
                    estimated_x_m=o['x_m'],estimated_y_m=o['y_m'],estimated_yaw_rad=o['yaw_rad'],
                    evaluation_x_m=truth['x_m'],evaluation_y_m=truth['y_m'],evaluation_yaw_rad=truth['yaw_rad'],
                    scope='offline evaluator only; not estimator/controller input'))
        journal = read(session/'diagnostic_journal.json')
        assert journal['deferred'] and journal['rejected_writes'] == 0
        video = read(session/'robot_video_summary.json')
        assert video['validation_passed'] and video['captured'] == video['encoded'] == 1800
        backend.add(video['async_hardware'])
        motion = t['integration']['motion']; terminal = motion['terminal']
        success = motion['outcome'] == 'success' and t['passed']; assert success == t['success']
        penalty = terminal['simulation_s'] if success else 60.
        row = dict(id=t['id'], case=t['case'], block=t['block'], mode=t['mode'],
            success=success, outcome=motion['outcome'], penalty_time_s=penalty,
            gate_audit_passed=t['passed'], pose_allowance_violation_frames=len(violations), method_failure_reason=t.get('error',''),
            full_window_ip_bytes=t['budget']['summary']['attempted_ip_bytes'],
            max_capture_queue=video['pipeline_metrics']['max_capture_queue'],
            max_queue_wait_us=video['pipeline_metrics']['max_queue_wait_us'],
            diagnostic_bytes=journal['bytes'], session=str(session))
        records.append(row)
        with (session/'encoder_timing.csv').open(newline='') as f:
            timings = list(csv.DictReader(f))
            assert len(timings) == 1800
            queue_wait.extend(int(r['queue_wait_us']) for r in timings)
        if t['mode'] == 'B1':
            with (session/'baseline_timing.csv').open(newline='') as f:
                phases = list(csv.DictReader(f)); assert len(phases) == 1800
                baseline_phases.extend(phases)
        else:
            assert t['scheduler']['selection_p95_us'] <= 2000 and t['scheduler']['selection_p99_us'] <= 5000
            with (session/'scheduler.csv').open(newline='') as f:
                selections.extend(int(r['selection_us']) for r in csv.DictReader(f))
        for p in session.iterdir():
            if p.is_file(): record(p)
        for f in ('launch.json','source_hashes.json','requested_config.json','stdout.txt','stderr.txt'):
            record(invocation/f)
    assert len(backend) == 1
    aggregates = []
    for case in CASES:
        rows = [r for r in records if r['case'] == case]
        pairs = [{r['mode']: r for r in rows if r['block'] == b['id']} for b in plan['blocks'] if b['case'] == case]
        assert len(pairs) == 10 and all(set(p) == {'joint','B1'} for p in pairs)
        counts = Counter(('1' if p['joint']['success'] else '0')+('1' if p['B1']['success'] else '0') for p in pairs)
        methods = {}
        for mode in ('joint','B1'):
            rs = [r for r in rows if r['mode'] == mode]; k = sum(r['success'] for r in rs)
            methods[mode] = dict(successes=k, raw_task_successes=sum(r['outcome']=='success' for r in rs), n=10, method_failures=sum(not r['gate_audit_passed'] for r in rs), success_ci95=[cp_lower(k,10,.025),cp_upper(k,10,.025)],
                mean_penalty_time_s=statistics.mean(r['penalty_time_s'] for r in rs),
                mean_full_window_ip_bytes=statistics.mean(r['full_window_ip_bytes'] for r in rs))
        aggregates.append(dict(case=case, paired_counts={k: counts[k] for k in ('11','10','01','00')},
            methods=methods, paired_descriptive=paired(counts['10'],counts['01'],10),
            mean_paired_penalty_time_difference_s=statistics.mean(p['joint']['penalty_time_s']-p['B1']['penalty_time_s'] for p in pairs)))
    decision = dict(task='G4-05', status='HOLD', passed=False, pilot_complete=True, data_completion_passed=True, design_fixed=True,
        G4_gate_passed=False, completed_items=28, total_items=38, G4_completed=4, G4_total=5,
        passed_gates=4, total_gates=7, trials=60, pairs_per_condition=10, conditions=3,
        confirmation_executed=False, released_for_G5_execution=False, superiority_validated=False,
        next='Correct single-marker pose uncertainty under compression/reacquisition using a new preregistered version; G5 remains blocked',
        scope='60 full-window trials completed; pose allowance failures retained as method failures with success 0/time60; no gate release or efficacy claim',
        method_failure_trials=sum(not r['gate_audit_passed'] for r in records),
        reason='Known and repeated pose uncertainty undercoverage; causal two-image agreement is insufficient; no exclusion, replacement or threshold relaxation')
    result = dict(created=datetime.now().astimezone().isoformat(), decision=decision,
        plan_sha256=sha(folder/'plan.json'), executable_sha256=plan['executable_sha256'],
        native_full_windows=60, pose_counterexample_observations=len(pose_counterexamples),
        native_checks=sum(u['checks'] for u in units), async_hardware=backend.pop(),
        cases=aggregates, trials=records,
        pipeline=dict(frames=len(queue_wait), max_capture_queue=max(r['max_capture_queue'] for r in records),
            queue_wait_p95_us=quantile(queue_wait,.95),queue_wait_p99_us=quantile(queue_wait,.99),queue_wait_max_us=max(queue_wait),
            baseline_stage_max_us={k:max(int(r[k]) for r in baseline_phases) for k in ('ping_us','bandwidth_us','pacing_stats_us','set_rate_us','lock_wait_us','plan_us')},
            scheduler_selection_p95_us=quantile(selections,.95),scheduler_selection_p99_us=quantile(selections,.99),scheduler_selection_max_us=max(selections)),
        historical_failures='pilot_01/02/03 retained; diagnosis/smoke excluded; pilot_03 pose allowance violation prompted common causal reacquisition guard; original stall trigger remains unproven',
        limitations=['10 pairs are exploratory; no superiority claim','fixed PC and geometry; synthetic networks','diagnostic buffering bounds retained bytes, not a hard OS scheduling guarantee','G5 is not launched'])
    save(out/'report.json', result); save(out/'task_decision.json', decision); save(out/'inputs.json', inputs)
    with (out/'trials.csv').open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    if pose_counterexamples:
        with (out/'pose_counterexamples.csv').open('w',encoding='utf-8',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(pose_counterexamples[0]));writer.writeheader();writer.writerows(pose_counterexamples)
    cards=''.join('<tr><td>'+html.escape(c['case'])+'</td>'+''.join(f'<td>{c["methods"][m]["successes"]}/10</td><td>{c["methods"][m]["mean_penalty_time_s"]:.2f} s</td>' for m in ('joint','B1'))+'</tr>' for c in aggregates)
    trial_rows=''.join(f'<tr><td>{html.escape(r["id"])}</td><td>{html.escape(r["outcome"] if r["gate_audit_passed"] else '誤差余裕違反 / '+r["outcome"])}</td><td>{r["penalty_time_s"]:.2f}</td><td>{r["full_window_ip_bytes"]:,}</td><td>{r["max_queue_wait_us"]/1000:.2f}</td></tr>' for r in records)
    page=f'''<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT G4-05 予備実験</title><style>
body{{font:16px/1.7 system-ui,sans-serif;background:#eff3f8;color:#16304a;margin:40px auto;max-width:1100px;padding:0 24px}}header,section{{background:white;padding:24px 32px;margin:20px 0;border-radius:12px}}header{{background:#142840;color:white}}h1{{margin:0}}table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{padding:10px;text-align:left;border-bottom:1px solid #dce4ee}}.ok{{color:#69dfb8}}a{{color:#1460aa}}small{{color:#536a80}}</style>
<header><p>Reach-RT / G4-05</p><h1>予備実験 60 / 60 完了</h1><h2>計測完了 / G4判定 HOLD — 3条件 × 10対応組</h2><p>認識誤差余裕の違反 {decision["method_failure_trials"]} 試行を保持。合格にはしません。全体28/38・G4 4/5・研究ゲート4/7。</p></header>
<section><h2>作業結果を残した比較</h2><p>各試行60秒。未完了・誤差余裕違反には60秒の罰則時間を適用。成功例だけの平均ではありません。目標到達があっても誤差余裕違反の試行は成功に数えず、詳細JSONには実際の到達数も残します。10組の予備結果であり、優位性は認定していません。</p><table><tr><th>条件</th><th>R 監査込み成功</th><th>R 平均罰則時間</th><th>B1 監査込み成功</th><th>B1 平均罰則時間</th></tr>{cards}</table></section>
<section><h2>撮影から符号化までの滞留</h2><p>108,000画像。最大キュー {result['pipeline']['max_capture_queue']} / 8枚。入力待ち p99 {result['pipeline']['queue_wait_p99_us']/1000:.2f} ms、最大 {result['pipeline']['queue_wait_max_us']/1000:.2f} ms。</p><p>同期保存を計測経路から分離し、映像の再取得を2画像で確認。ログ欠落0、パケット・予算・復号・制御・実動作を独立照合。認識誤差余裕の違反は別途失敗として保持しました。旧障害の引き金は未確定で、OSの硬い時間保証はありません。</p><a href="report.json">詳細・区間・処理時間</a> / <a href="trials.csv">全試行CSV</a> / <a href="pose_counterexamples.csv">認識誤差の反例CSV</a> / <a href="task_decision.json">終了判定</a></section>
<section><h2>全60試行</h2><table><tr><th>試行</th><th>結果</th><th>罰則時間 s</th><th>IP bytes</th><th>最大入力待ち ms</th></tr>{trial_rows}</table></section></html>'''
    (out/'index.html').write_text(page,encoding='utf-8')
    for file in ('tools/summarize_reach_pilot_completion.py','tools/complete_reach_pilot.py','tools/run_reach_pilot.py','network/DiagnosticJournal.h'):
        p=out/'source'/file;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes((REPO/file).read_bytes())
    save(out/'evidence.json', dict(files={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()}))
    print(json.dumps(dict(decision=decision,cases=aggregates,pipeline=result['pipeline'])))

if __name__ == '__main__': main()
