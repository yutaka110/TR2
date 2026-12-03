"""Keep measurement validity, task utility and research-gate decisions separate."""
import argparse
import csv
import hashlib
import html
import json
import math
from pathlib import Path
from datetime import datetime
from run_reach_temporal_study import ROOT, REPO, check

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def save(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def rows(p):
    with p.open() as f:return list(csv.DictReader(f))
def quantile(v,q):return sorted(v)[min(len(v)-1,math.ceil(q*len(v))-1)] if v else None

def main():
    a=argparse.ArgumentParser();a.add_argument('--study',required=True);a.add_argument('--name',required=True);a=a.parse_args()
    assert all(v.replace('_','').isalnum() for v in (a.study,a.name))
    study=ROOT/'verification'/a.study;r=read(study/'report.json');plan=read(study/'plan.json');check(study,plan)
    out=ROOT/'verification'/a.name;out.mkdir(parents=True,exist_ok=False)
    records=[];inputs={};recognition=[];wait=[];outages={}
    for t in r['trials']:
        s=Path(t['session']);c=t.get('corner',{});i=t.get('integration',{});m=i.get('motion',{})
        w=rows(s/'world.csv')[-1];observations=rows(s/'observations.csv')
        recognition.extend(int(x['recognition_us']) for x in rows(s/'decode_timing.csv'))
        wait.extend(int(x['queue_wait_us']) for x in rows(s/'encoder_timing.csv'))
        if 'outage' in t:outages[t['id']]=t['outage']
        records.append(dict(id=t['id'],scope=t['scope'],mode=t['mode'],audit_passed=t['passed'],task_success=w['success']=='1',
            terminal_s=m.get('terminal',{}).get('simulation_s'),accepted=sum(o['valid']=='1' for o in observations),
            moving_commands=c.get('moving_commands'),allowance_violations=len(i['allowance_violations']) if 'allowance_violations' in i else None,
            pixel_model_violations=len(c['outside_pixel_model']) if 'outside_pixel_model' in c else None,
            raw_pixel_outliers=len(c['raw_outside_pixel_model']) if 'raw_outside_pixel_model' in c else None,
            maximum_corner_error_px=c.get('max_corner_axis_error_px'),maximum_position_error_m=i.get('max_position_error_m'),
            maximum_yaw_error_rad=i.get('max_yaw_error_rad'),collision=w['collision']=='1',out_of_bounds=w['out_of_bounds']=='1',
            max_capture_queue=t['pipeline']['max_capture_queue'],session=str(s),error=t.get('error')))
        for p in s.iterdir():
            if p.is_file():inputs[str(p)]=sha(p)
        for n in ('launch.json','source_hashes.json','requested_config.json'):
            p=s.parent.parent/n
            if p.exists():inputs[str(p)]=sha(p)
    normal=[v for v in records if v['scope']=='initial_pose_full_window' and v['mode']=='B1']
    recovered=len(normal)==18 and all(v['task_success'] and v['audit_passed'] for v in normal) and len(outages)==4 and all(v['passed'] for v in outages.values())
    summary=dict(created=datetime.now().astimezone().isoformat(),planned=plan['trials'],executed=len(records),complete=r['complete'],
        measurement_passed=r['measurement_passed'],task_successes=sum(v['task_success'] for v in records),
        normal_initial_poses=len(normal),normal_initial_successes=sum(v['task_success'] for v in normal),functional_recovery_passed=recovered,
        moving_outage_passed=sum(v['passed'] for v in outages.values()),moving_outage_trials=len(outages),outages=outages,
        accepted_observations=sum(v['accepted'] for v in records),allowance_violations=sum(v['allowance_violations'] or 0 for v in records),
        pixel_model_violations=sum(v['pixel_model_violations'] or 0 for v in records),raw_pixel_outliers=sum(v['raw_pixel_outliers'] or 0 for v in records),
        all_corner_audits_available=all(v['pixel_model_violations'] is not None for v in records),
        maximum_corner_error_px=max((v['maximum_corner_error_px'] or 0 for v in records),default=None),
        maximum_position_error_m=max((v['maximum_position_error_m'] or 0 for v in records),default=None),
        maximum_yaw_error_rad=max((v['maximum_yaw_error_rad'] or 0 for v in records),default=None),
        frames=len(wait),max_capture_queue=max((v['max_capture_queue'] for v in records),default=None),
        recognition_us=dict(p95=quantile(recognition,.95),p99=quantile(recognition,.99),maximum=max(recognition,default=None)),
        encoder_wait_us=dict(p99=quantile(wait,.99),maximum=max(wait,default=None)),
        native_unit_checks=9652+2794+145+179+282+681+684+37+233+126,
        temporal_coverage_passed=all(t.get('temporal',{}).get('passed',False) for t in r['trials']),
        temporal_counts={k:sum(t.get('temporal',{}).get('counts',{}).get(k,0) for t in r['trials']) for k in ('capture','generation','application','recovery_capture')},
        temporal_maxima={k:{metric:max((t.get('temporal',{}).get('maxima',{}).get(k,{}).get(metric,0) for t in r['trials']),default=0) for metric in ('position_m','yaw_rad','position_ratio','yaw_ratio')} for k in ('capture','generation','application','recovery_capture')},
        G4_status='HOLD',G4_gate_passed=False,completed_items=28,total_items=38,G4_completed=4,G4_total=5,passed_gates=4,total_gates=7,G5_started=False,
        limitations=['new calibrated virtual scene, not old-scene recertification','conditional 1px model, not H.264 or physical guarantee',
            'single trials per initial pose; not a success-rate claim','no new collision shapes for marker fixtures',
            'prediction calibration does not automatically transfer to this scene','GUI/F5 and HTML visual layout not inspected'],
        next='Freeze new common geometry; validate prediction applicability and repeat 10 paired pilot runs per condition before deciding G4; keep old failures separate')
    save(out/'report.json',dict(summary=summary,trials=records))
    save(out/'task_decision.json',dict(task='G4-05 continuation / temporal uncertainty undercoverage',implementation_complete=True,
        engineering_validation_complete=r['complete'],functional_recovery_passed=recovered,G4_gate_passed=False,status='HOLD',next=summary['next']))
    with (out/'trials.csv').open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    for folder in (study,ROOT/'verification/route_01',ROOT/'verification/legacy_01',ROOT/'verification/temporal_02',ROOT/'verification'/plan['build_report']):
        for p in folder.rglob('*'):
            if p.is_file():inputs[str(p)]=sha(p)
    save(out/'inputs.json',inputs)
    for f in plan['source_sha256']:
        dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes((REPO/f).read_bytes())
    table=''.join('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in (v['id'],'PASS' if v['audit_passed'] else 'FAIL',
        '完了' if v['task_success'] else '未完了',v['terminal_s'],v['accepted'],v['allowance_violations'],v['pixel_model_violations']))+'</tr>' for v in records)
    outage_table=''.join('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in (name,v['passed'],v['stop_deadline_s'],v['first_returned_reason'],v['motion_resumed_s']))+'</tr>' for name,v in outages.items())
    page=f'''<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Reach-RT 時間経過を含む推定誤差</title>
<style>body{{font:16px/1.7 system-ui,sans-serif;color:#183149;background:#eef3f8;max-width:1200px;margin:32px auto;padding:0 20px}}header,section{{padding:24px;background:white;border-radius:12px;margin-bottom:22px;overflow-x:auto}}header{{background:#13283f;color:white}}h1{{margin:0}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{text-align:left;padding:9px;border-bottom:1px solid #dce3ec}}a{{color:#1264a8}}.metrics{{display:flex;gap:24px;flex-wrap:wrap}}.metric{{padding:18px;background:#edf5fa;border-radius:8px}}strong{{font-size:24px}}</style><body>
<header><p>Reach-RT / G4-05継続 / E035</p><h1>撮影時・指令生成時・適用時の誤差を分けて確認</h1><p>機能回復判定：{'合格（今回の既知マップ条件）' if recovered else '未達'} ／ 研究ゲートG4：HOLD</p></header>
<section><div class="metrics"><div class="metric">正常18姿勢<br><strong>{summary['normal_initial_successes']}/18</strong></div><div class="metric">走行中の断・復帰<br><strong>{summary['moving_outage_passed']}/4</strong></div><div class="metric">全試行の作業完了<br><strong>{summary['task_successes']}/{len(records)}</strong></div><div class="metric">採用観測の余裕超過<br><strong>{summary['allowance_violations']}</strong></div></div><p>全監査利用可能：{summary['all_corner_audits_available']} ／ 計測監査：{summary['measurement_passed']}。単発の工学検証であり、成功確率やRの優位性を認定する結果ではありません。</p></section>
<section><h2>何を実装したか</h2><p>前版の既知18マーカー配置と四隅±1画素の仮定を維持。画像の撮影から経過した時間に応じて位置・向きの範囲を広げ、指令待ち100 msと制動500 msに取り得る向きも壁余裕へ反映します。小さい再投影残差や一致した2画像だけで誤差余裕を縮めません。</p><p>実行時の入力は受信画像と公開固定マップ。正確な初期位置や、指令を積算した仮の走行距離は与えません。通信断後は画像を再取得・確認してから再開します。</p><p>仮想パネルの物理的な取付け・衝突形状は未評価。1画素は条件付きの開発仮定で、実機・圧縮画像全般の保証ではありません。除外・拒否を含む生の四隅の1画素超過は{summary['raw_pixel_outliers']}件で、ログを保持しています。</p></section>
<section><h2>時刻別の精度監査</h2><p>監査結果：{summary["temporal_coverage_passed"]}。撮影時 {summary["temporal_counts"]["capture"]:,}観測、指令生成時 {summary["temporal_counts"]["generation"]:,}件、指令適用前 {summary["temporal_counts"]["application"]:,}件。復帰後500 msの採用観測 {summary["temporal_counts"]["recovery_capture"]:,}件を別集計しています。</p><p>旧計算では壁余裕4.50 cmに対し、モデル内で実行可能な運動で1.01 cmしか残らない反例を確認。修正後はこの条件で前進を止めます。</p></section><section><h2>5～12秒の通信断</h2><table><tr><th>条件</th><th>監査</th><th>停止期限 s</th><th>最初の復帰観測</th><th>再走行 s</th></tr>{outage_table}</table></section>
<section><h2>60秒窓の全試行</h2><table><tr><th>条件・方式</th><th>監査</th><th>作業</th><th>完了 s</th><th>採用観測</th><th>余裕超過</th><th>画素仮定超過</th></tr>{table}</table></section>
<section><h2>現在地と次工程</h2><p>全体28/38、G4 4/5、ゲート4/7、G5未実行。新しい共通配置で予測モデルの適用範囲を確認し、各条件10対応組の予備比較を行ってG4の終了を判定します。旧シーンの失敗や成績と合算しません。</p><a href="report.json">詳細結果</a> ／ <a href="trials.csv">全試行CSV</a> ／ <a href="task_decision.json">判定</a> ／ <a href="../../../../docs/Reach_RT_Temporal_Uncertainty.md">実装意図・構造・条件・失敗履歴</a></section></body></html>'''
    (out/'index.html').write_text(page,encoding='utf-8')
    save(out/'evidence.json',{p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()})
    print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
