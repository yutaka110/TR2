"""Retain invalid/unattempted trials; never label a stopped cohort complete."""
import argparse,hashlib,html,json
from pathlib import Path
from datetime import datetime
from run_reach_temporal_study import ROOT,REPO,check
from verify_reach_closed_loop import read,save

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--study',required=True);p.add_argument('--name',required=True);a=p.parse_args()
    assert all(v.replace('_','').isalnum() for v in (a.study,a.name))
    study=ROOT/'verification'/a.study;plan=read(study/'plan.json');check(study,plan);r=read(study/'report.json');assert r.get('finished')
    out=ROOT/'verification'/a.name;out.mkdir(exist_ok=False)
    by_id={t['id']:t for t in r['trials']};records=[];valid=[t for t in r['trials'] if t['passed']];inputs={}
    for b in plan['blocks']:
        for mode in b['modes']:
            tid=b['id']+'_'+mode;t=by_id.get(tid);s=Path(t['session']) if t else None
            status='not_run' if not t else 'valid_full_window' if t['passed'] else 'invalid'
            session_summary=read(s/'summary.json') if s else {}
            record=dict(id=tid,scope=b['scope'],status=status,task_success=t['task_success'] if t and t['passed'] else None,
                reason=session_summary.get('reason') or (t.get('error') if t else 'stopped by preregistered failure policy'),
                session=str(s) if s else None,decoded=t.get('decode',{}).get('decoded') if t else None,
                temporal_counts=t.get('temporal',{}).get('counts') if t else None,temporal_passed=t.get('temporal',{}).get('passed') if t else None,
                capture_corner_max_px=t.get('corner',{}).get('max_corner_axis_error_px') if t else None,
                async_hardware=t.get('async_hardware') if t else None)
            records.append(record)
            if s:
                for q in s.iterdir():
                    if q.is_file():inputs[str(q)]=sha(q)
    assert len(records)==plan['trials']
    normal=[t for t in valid if t['scope']=='initial_pose_full_window' and t['mode']=='B1']
    outages={t['id']:t['outage'] for t in valid if 'outage' in t}
    motion=read(ROOT/'verification/moving_01/report.json')['summary']
    summary=dict(created=datetime.now().astimezone().isoformat(),planned=plan['trials'],attempted=len(r['trials']),valid_full_windows=len(valid),
        invalid=sum(x['status']=='invalid' for x in records),not_run=sum(x['status']=='not_run' for x in records),
        full_plan_complete=r['complete'],full_plan_passed=r['measurement_passed'],supported_auto_backend_audit_passed=bool(valid) and all(t['encoder']=='auto' and t['temporal']['passed'] for t in valid),
        valid_task_successes=sum(t['task_success'] for t in valid),normal_successes=sum(t['task_success'] for t in normal),normal_trials=len(normal),
        outages=outages,outage_successes=sum(t['passed'] for t in outages.values()),
        temporal_counts={k:sum(t['temporal']['counts'][k] for t in valid) for k in ('capture','generation','application','recovery_capture')},
        temporal_violations=sum(len(t['temporal']['violations'])+len(t['temporal']['lateral_violations']) for t in valid),
        maximum_capture_corner_error_px=max(t['corner']['max_corner_axis_error_px'] for t in valid),
        raw_corner_outliers=sum(len(t['corner']['raw_outside_pixel_model']) for t in valid),
        capture_allowance_violations=sum(len(t['integration']['allowance_violations']) for t in valid),
        capture_pixel_model_violations=sum(len(t['corner']['outside_pixel_model']) for t in valid),
        moving=motion,full_window_frames=len(valid)*1800,native_unit_checks=14813,
        software_diagnosis=read(ROOT/'verification/software_diagnosis_01/report.json'),
        normal_and_outage_utility_retained=len(normal)==18 and all(t['task_success'] for t in normal) and len(outages)==4 and all(t['passed'] for t in outages.values()),
        G4_status='HOLD',G4_gate_passed=False,completed_items=28,total_items=38,G4_completed=4,G4_total=5,passed_gates=4,total_gates=7,G5_started=False,
        next='Keep the fixed failed cohort; diagnose software real-time latency and reference/reacquisition under delay and small queues; recheck model applicability and run new paired pilot after common fixes',
        limitations=['conditional calibrated-map and 1px model','temporal controller counterexamples use synthetic declared observation bounds, not observed codec failures',
                    'correlated observations are not independent trials','software pose precision not evaluated; T2 not attempted','deadline rules unchanged; no replacement trials',
                    'not a complete controller safety proof or a statistical superiority claim','VS/F5 and HTML appearance not visually inspected'])
    save(out/'report.json',dict(summary=summary,trials=records))
    save(out/'task_decision.json',dict(implementation_complete=True,standard_backend_revalidation_passed=summary['supported_auto_backend_audit_passed'],
        full_plan_complete=False,full_plan_passed=False,software_validation_complete=False,G4_gate_passed=False,status='HOLD',next=summary['next']))
    for folder in (study,ROOT/'diagnosis_01',*(ROOT/'verification'/n for n in ['route_01','temporal_02','legacy_01','build_01','audit_negative_control_01','legacy_audit_01','moving_01','software_diagnosis_01'])):
        for q in folder.rglob('*'):
            if q.is_file():inputs[str(q)]=sha(q)
    save(out/'inputs.json',inputs)
    for name in [*plan['source_sha256'],str(Path(__file__).relative_to(REPO)).replace('\\','/'),'tools/summarize_reach_temporal_motion.py']:
        dest=out/'source'/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes((REPO/name).read_bytes())
    table=''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in (x['id'],x['status'],x['task_success'],(x['temporal_counts'] or {}).get('capture','—'),x['reason'] or ''))+'</tr>' for x in records)
    page=f'''<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Reach-RT 時刻別の不確かさ E035</title>
<style>body{{font:16px/1.7 system-ui,sans-serif;max-width:1250px;margin:32px auto;padding:0 20px;background:#eef3f8;color:#183149}}header,section{{padding:24px;border-radius:12px;background:white;margin-bottom:20px;overflow:auto}}header{{background:#13283f;color:white}}table{{border-collapse:collapse;font-size:13px}}th,td{{padding:8px;border-bottom:1px solid #ddd;text-align:left}}.warn{{color:#ffcd86}}a{{color:#1264a8}}</style><body>
<header><p>Reach-RT / E035 / G4-05継続</p><h1>撮影時の精度と、利用時の不確かさを分ける</h1><h2 class="warn">標準経路の監査28試行合格 ／ 全30試行の計画は未完了</h2><p>有効完走28・無効1・未実行1。G4はHOLD。失敗を別試行で置換していません。</p></header>
<section><h2>修正と確認</h2><p>画像年齢で増える向きの範囲と、指令寿命100 ms＋制動500 msの旋回を判定へ反映しました。四隅±1画素・既知マーカー配置・停止閾値は維持しています。</p><p>正常18姿勢：{summary['normal_successes']}/18成功。走行中の断・復帰：{summary['outage_successes']}/4成功。有効完走の作業成功：{summary['valid_task_successes']}/28。複合障害と100 ms遅延は両方式で未完了です。</p><p>撮影時 {summary['temporal_counts']['capture']:,}観測、指令生成時 {summary['temporal_counts']['generation']:,}件、適用直前 {summary['temporal_counts']['application']:,}件。範囲超過 {summary['temporal_violations']}件。画像・時系列データは相関しており、独立した反復実験数ではありません。</p><p>補助集計の実移動中は指令生成 {motion['moving_generation']:,}件、適用 {motion['moving_application']:,}件で超過0。最大位置差{motion['moving_position_error_max_m']*100:.3f} cmは撮影後の実移動を含み、撮影時の画素精度とは異なります。</p></section>
<section><h2>ソフトウェア経路は精度未検証</h2><p>T1は約4.2秒で時計追従上限に達して無効。撮影区間最大81.712 ms、符号化出力までの遅延は非drain出力で540.256～636.194 ms、復号画像0枚でした。後続T2は事前の停止規則により未実行。0観測を精度合格と扱いません。CPU競合と画像生成負荷の分離は未実施です。</p></section>
<section><h2>全計画の内訳</h2><p>valid_full_window＝60秒完走・監査合格、invalid＝無効、not_run＝未実行。Falseの作業成否と無効を区別します。</p><table><tr><th>条件</th><th>計測状態</th><th>作業成功</th><th>採用観測</th><th>理由</th></tr>{table}</table></section>
<section><h2>現在地・次工程</h2><p>全体28/38、G4 4/5、ゲート4/7、G5未実行。次はソフトウェア経路の実時間条件、遅延・小キュー下の復号と参照回復を切り分けます。共通修正とモデル適用範囲の確認後、新しい対応組で予備比較します。</p><a href="report.json">詳細結果</a> ／ <a href="task_decision.json">判定</a> ／ <a href="../../../../docs/Reach_RT_Temporal_Uncertainty.md">実装意図・前提・反例・検証範囲</a></section></body></html>'''
    (out/'index.html').write_text(page,encoding='utf-8')
    save(out/'evidence.json',{q.relative_to(out).as_posix():sha(q) for q in out.rglob('*') if q.is_file()})
    print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
