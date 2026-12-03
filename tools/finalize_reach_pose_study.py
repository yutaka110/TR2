"""Summarize uncertainty coverage AND utility, keeping native failures immutable."""
import argparse
import csv
import hashlib
import html
import json
import math
from pathlib import Path
from datetime import datetime
from run_reach_pose_study import ROOT,REPO,check

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()
def save(p,value):p.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--study',required=True);parser.add_argument('--name',required=True);args=parser.parse_args()
    for v in (args.study,args.name):assert v.replace('_','').isalnum()
    study=ROOT/'verification'/args.study;r=read(study/'report.json');plan=read(study/'plan.json');check(study,plan)
    assert r['complete'] and len(r['trials'])==plan['trials']
    out=ROOT/'verification'/args.name;out.mkdir(parents=True,exist_ok=False)
    full=[t for t in r['trials'] if t['scope']=='full_window'];short=[t for t in r['trials'] if t['scope']=='initial_pose_only']
    records=[];hashes={};recognition_times=[];queue_wait=[];outage={}
    for t in r['trials']:
        s=Path(t['session']);c=t.get('corner',{});integration=t.get('integration',{})
        with (s/'observations.csv').open() as stream:observations=list(csv.DictReader(stream))
        if t['block']=='outage_recovery_T2':
            origin=read(s/'ip_budget_summary.json')['origin_us'];last_before=None;first_after=None
            for o in observations:
                rel=int(o['capture_us'])-origin
                if rel<20000000:last_before=o
                if rel>=27000000 and first_after is None:first_after=o
            outage[t['mode']]=dict(last_before_frame=last_before['frame_id'] if last_before else None,first_after_frame=first_after['frame_id'] if first_after else None,
                first_after_reason=first_after['reason'] if first_after else None,
                observation_gap_s=(int(first_after['capture_us'])-int(last_before['capture_us']))/1e6 if last_before and first_after else None)
        with (s/'decode_timing.csv').open() as stream:recognition_times.extend(int(v['recognition_us']) for v in csv.DictReader(stream))
        with (s/'encoder_timing.csv').open() as stream:queue_wait.extend(int(v['queue_wait_us']) for v in csv.DictReader(stream))
        records.append(dict(id=t['id'],scope=t['scope'],duration_s=t['duration_s'],audit_passed=t['passed'],task_success=t['task_success'],
            outcome=integration.get('motion',{}).get('outcome'),accepted=c.get('accepted',0),uncertainty_stops=c.get('uncertainty_stops',0),moving_commands=c.get('moving_commands',0),
            allowance_violations=len(integration.get('allowance_violations',[])),outside_pixel_model=len(c.get('outside_pixel_model',[])),
            max_corner_error_px=c.get('max_corner_axis_error_px'),max_queue=t['pipeline']['max_capture_queue'],max_queue_wait_us=t['pipeline']['max_queue_wait_us'],session=str(s)))
        for p in s.iterdir():
            if p.is_file():hashes[str(p)]=sha(p)
        for n in ('launch.json','source_hashes.json','requested_config.json'):
            p=s.parent.parent/n
            if p.exists():hashes[str(p)]=sha(p)
    replay=read(ROOT/'verification/replay_02/report.json');units=read(ROOT/'verification/visual_01/report.json')
    assert units['passed'] and replay['passed']
    # Count distinct unit cases once; replay runs the same envelope tests again.
    unit_checks=145+179+282+681+684+37+233+126+replay['native_test']['checks']
    def quantile(values,q):return sorted(values)[min(len(values)-1,math.ceil(q*len(values))-1)]
    summary=dict(created=datetime.now().astimezone().isoformat(),measurement_passed=r['measurement_passed'],uncertainty_validation_passed=all(t['passed'] for t in r['trials']),
        G4_gate_passed=False,G4_status='HOLD',full_trials=len(full),short_initial_pose_checks=len(short),full_task_successes=sum(t['task_success'] for t in full),
        native_unit_checks=unit_checks,accepted_observations=sum(v['accepted'] for v in records),allowance_violations=sum(v['allowance_violations'] for v in records),
        pixel_model_violations=sum(v['outside_pixel_model'] for v in records),maximum_corner_error_px=max(v['max_corner_error_px'] for v in records),
        moving_commands=sum(v['moving_commands'] for v in records),uncertainty_stops=sum(v['uncertainty_stops'] for v in records),
        recognition_us=dict(p95=quantile(recognition_times,.95),p99=quantile(recognition_times,.99),maximum=max(recognition_times)),
        encoder_wait_us=dict(p99=quantile(queue_wait,.99),maximum=max(queue_wait)),frames=len(queue_wait),max_capture_queue=max(v['max_queue'] for v in records),
        outage_recovery=outage,replay=replay,completed_items=28,total_items=38,G4_completed=4,G4_total=5,passed_gates=4,total_gates=7,G5_started=False,
        limitations=['1px corner model is conditional and development-chosen, not codec/physical guarantee','interval relaxation can be conservative','historical replay is measured corners only','18 short checks are not G1 recertification','8 full trials do not replace or pool with the old 60-trial cohort','all-stationary runs validate reacquisition but not recovery during motion','normal task utility regression prevents G4 release'],
        next='Improve pose observability or tighten validated uncertainty without relaxing control criteria; freeze any geometry/common-base change and repeat paired validation')
    save(out/'report.json',dict(summary=summary,trials=records))
    save(out/'task_decision.json',dict(task='G4-05 continuation / pose uncertainty',implementation_complete=True,engineering_validation_complete=True,G4_gate_passed=False,status='HOLD',reason='Conditional uncertainty undercoverage addressed in measured cases; normal task utility regressed',next=summary['next']))
    with (out/'trials.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    for p in (study/'plan.json',study/'report.json',ROOT/'verification/replay_02/report.json',ROOT/'verification/visual_01/report.json',ROOT/'verification/build_01/report.json'):
        hashes[str(p)]=sha(p)
    for folder in ('diagnosis_01','verification/envelope_01','verification/replay_02','verification/geometry_examples_01'):
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and p.suffix in ('.csv','.json','.txt','.exe','.cpp','.h'):hashes[str(p)]=sha(p)
    save(out/'inputs.json',hashes)
    tables=''
    for scope,title in [('full_window','60秒の実通信・作業結果'),('initial_pose_only','18初期姿勢の3秒確認（作業成功の再認定ではありません）')]:
        tr=''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in (v['id'],'合格' if v['audit_passed'] else '不合格',v['outcome'],v['accepted'],v['allowance_violations'],v['uncertainty_stops'],v['moving_commands']))+'</tr>' for v in records if v['scope']==scope)
        tables+=f'<section><h2>{title}</h2><table><thead><tr><th>条件・方式</th><th>監査</th><th>作業結果</th><th>採用画像</th><th>余裕超過</th><th>不確かさ停止</th><th>非ゼロ指令</th></tr></thead><tbody>{tr}</tbody></table></section>'
    page=f'''<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Reach-RT 位置推定の不確かさ</title>
<style>body{{font:16px/1.7 system-ui,sans-serif;color:#183149;background:#eef3f8;max-width:1200px;margin:32px auto;padding:0 20px}}header,section{{padding:24px;background:white;border-radius:12px;margin-bottom:22px;overflow-x:auto}}header{{background:#13283f;color:white}}h1{{margin:0}}.warn{{color:#ffd08b}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{text-align:left;padding:9px;border-bottom:1px solid #dce3ec}}a{{color:#1264a8}}header a{{color:#9cd5ff}}</style></head><body>
<header><p>Reach-RT / G4-05 継続</p><h1>位置推定の不確かさを、画像の誤差範囲から計算</h1><h2 class="warn">実装・再検証完了 ／ G4はHOLD</h2><p>余裕超過 {summary['allowance_violations']}件。60秒試行の作業成功 {summary['full_task_successes']}/{len(full)}。通常作業が成立しないため合格にしません。</p></header>
<section><h2>何を変えたか</h2><p>小さな再投影残差だけから精度を判断せず、四隅の±1画素と矛盾しない位置・向きの範囲を求めます。同じ偏りを持つ2画像が一致しても余裕を縮めません。既存の停止閾値0.25 m・0.3 radを維持しました。</p><p>1画素は既知データの最大0.655画素を基に置いた条件付きの仮定で、圧縮や実機が常に満たす保証ではありません。</p></section>
<section><h2>精度と作業成立を分けた結果</h2><p>保存四隅 {replay['inputs']:,}観測の再生では、以前の余裕超過 {replay['old_accepted_violations']}件に対し新しい超過は0件。しかし {replay['enclosures_exceeding_controller_thresholds']:,}観測で範囲が停止閾値を超えました。点推定を正解へ補正した結果ではありません。</p><p>新規実通信は60秒×8試行と3秒×18初期姿勢。採用画像 {summary['accepted_observations']:,}件、非ゼロ指令 {summary['moving_commands']:,}件。遠い単一マーカーから動けない費用を残しています。</p><p>単体検査 {unit_checks:,}件合格。認識処理p99 {summary['recognition_us']['p99']/1000:.3f} ms、撮影キュー最大 {summary['max_capture_queue']}枚、入力待ち最大 {summary['encoder_wait_us']['maximum']/1000:.3f} ms。OSの時間保証ではありません。</p></section>
{tables}<section><h2>次工程</h2><p>画像から位置・向きを識別できる情報を増やす、または根拠を持って範囲を狭める設計を検証します。複数ランドマーク等の配置変更は新しい共通条件として固定し、両方式を再比較します。全体28/38、G4 4/5、ゲート4/7、G5未実行。</p><a href="report.json">詳細JSON</a> ／ <a href="trials.csv">全試行CSV</a> ／ <a href="task_decision.json">終了判定</a> ／ <a href="../../../../docs/Reach_RT_Pose_Uncertainty.md">実装意図・構造・限界</a></section></body></html>'''
    (out/'index.html').write_text(page,encoding='utf-8')
    for n in ('research/ReachVisualControl.cpp','research/ReachVisualControl.h','research/ReachRobotVideo.cpp','tools/run_reach_pose_study.py','tools/reach_pose_envelope_probe.cpp','tools/finalize_reach_pose_study.py'):
        target=out/'source'/n;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((REPO/n).read_bytes())
    save(out/'evidence.json',{p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()})
    print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
