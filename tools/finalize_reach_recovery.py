"""Summarize the targeted cohort; retain failure and separate task/measurement."""
import argparse,collections,hashlib,html,json,shutil
from pathlib import Path
from verify_reach_closed_loop import read,rows,save
import run_reach_temporal_study as study

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def metrics(session):
    events=rows(session/'decode_events.csv');chunks=rows(session/'reassembly_events.csv');obs=rows(session/'observations.csv');world=rows(session/'world.csv')
    completed=next((float(x['simulation_s']) for x in world if x['success']=='1'),None)
    return dict(reassembled=sum(x['event']=='completed' for x in chunks),decoded=sum(x['event']=='decoded_output' for x in events),
        accepted=sum(x['valid']=='1' for x in obs),reacquiring=sum(x['reason']=='pose_reacquiring' for x in obs),
        expired=sum(x['outcome']=='expired' for x in chunks),overtaken=sum(x['event']=='completed_rejected' for x in events),
        frame_gap_resets=sum(x['event']=='reference_uncertain' and x['reason']=='frame_gap' for x in events),
        tail_drop=sum(x['event']=='tail_drop' for x in rows(session/'uplink_link.csv')),task_success=completed is not None,completed_s=completed,
        final_x_m=float(world[-1]['x_m']),moving_ticks=sum(abs(float(x['v_m_s']))+abs(float(x['w_rad_s']))>1e-6 for x in world),
        observation_reasons=dict(collections.Counter(x['reason'] for x in obs)))

def receiver_audit(session):
    model=read(session/'receiver_recovery_model.json')
    assert model['capture_window_us']==190000 and model['image_deadline_us']==200000 and model['decode_gap_wait_us']==20000
    assert model['keyframe_deadline_rescue'] is False
    encoded={x['frame_id']:x for x in rows(session/'encoded.csv')};checks=0
    for x in rows(session/'reassembly_events.csv'):
        assert x['event']!='keyframe-small-missing-deadline-rescue'
        deadline=int(x['recovery_deadline_us'])
        if not deadline:continue
        send=int(x['send_us']);capture=int(encoded[x['frame_id']]['capture_us'])
        assert deadline in (send+190000,capture+190000),(x['event'],deadline,send,capture)
        if x['outcome']=='expired' and x['indices_complete']=='1' and '0' not in x['missing_indices'].split(';'):
            assert deadline==capture+190000,'received capture header not applied before retirement'
        checks+=1
    return dict(passed=True,deadline_snapshots=checks)

def main():
    p=argparse.ArgumentParser();p.add_argument('--study',default='targeted_02');p.add_argument('--name',default='final_01');a=p.parse_args()
    assert all(n.replace('_','').isalnum() for n in (a.study,a.name))
    study.ROOT=study.REPO/'artifacts/reach_recovery_20261003';base=study.ROOT/'verification'/a.study
    plan=read(base/'plan.json');study.check(base,plan);r=read(base/'report.json');assert r.get('finished')
    out=study.ROOT/'verification'/a.name;out.mkdir(exist_ok=False)
    old=read(study.REPO/'artifacts/reach_pose_time_20261003/verification/matrix_01/report.json');previous={x['id']:x for x in old['trials']}
    cases=[];inputs={}
    for t in r['trials']:
        s=Path(t['session']);c=dict(id=t['id'],measurement_passed=t['passed'],error=t.get('error'),session=str(s),before=metrics(Path(previous[t['id']]['session'])),after=metrics(s))
        if t['passed']:
            c['receiver_audit']=receiver_audit(s);c['temporal']=t['temporal']['counts'];c['temporal_passed']=t['temporal']['passed'];c['capture_violations']=len(t['integration']['allowance_violations'])
        cases.append(c)
        for d in (s,Path(previous[t['id']]['session'])):
            for q in d.iterdir():
                if q.is_file():inputs[str(q)]=digest(q)
    summary=dict(planned=6,attempted=len(cases),complete=r['complete'],measurement_passed=r['measurement_passed'],
        native_checks=701,task_successes=sum(c['after']['task_success'] for c in cases),normal_regression_passed=all(c['measurement_passed'] and c['after']['task_success'] for c in cases if c['id'].startswith('normal')),
        G4_status='HOLD',completed_items=28,total_items=38,G4_completed=4,G4_total=5,G5_started=False,
        scope='one trial per condition/mode, old logs reused; exploratory before/after, not causal isolation or statistical efficacy',
        plan_sha256=digest(base/'plan.json'),limitations=['conditional calibrated geometry and 1px uncertainty premise','normal T1/18 poses/software excluded','F5 and HTML visual inspection not performed','two common receiver changes evaluated together'])
    save(out/'report.json',dict(summary=summary,cases=cases))
    for d in (base,study.ROOT/'diagnosis_01',study.ROOT/'verification/units_07',study.ROOT/'verification/build_02'):
        for q in d.rglob('*'):
            if q.is_file():inputs[str(q)]=digest(q)
    save(out/'inputs.json',inputs)
    shutil.copyfile(Path(__file__),out/Path(__file__).name)
    headings=['条件','復号 前→後','位置採用 前→後','期限切れ 前→後','作業成功 前→後','監査']
    table=''
    for c in cases:
        b,n=c['before'],c['after'];values=[c['id'],f"{b['decoded']} → {n['decoded']}",f"{b['accepted']} → {n['accepted']}",f"{b['expired']} → {n['expired']}",f"{b['task_success']} → {n['task_success']}",c['measurement_passed']]
        table+='<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in values)+'</tr>'
    page='''<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Reach-RT E036</title><style>body{font:16px/1.7 system-ui;max-width:1200px;margin:32px auto;padding:20px;background:#eef3f8;color:#183149}section,header{padding:24px;background:white;margin-bottom:20px;border-radius:12px;overflow:auto}header{background:#13283f;color:white}td,th{padding:10px;border-bottom:1px solid #ddd;text-align:left}table{border-collapse:collapse}a{color:#1764a5}</style><header><p>Reach-RT / G4-05継続 / E036</p><h1>画像を失っていた段階を修正する</h1><p>撮影時刻に基づく再構成期限・欠落箇所だけの順序待ち。代表6試行に限定。</p></header>'''
    page+=f"<section><h2>結果</h2><p>計画完了：{summary['complete']} ／ 全計測監査：{summary['measurement_passed']} ／ 作業成功：{summary['task_successes']}/{len(cases)}。G4はHOLD。</p><table><tr>"+''.join('<th>'+x+'</th>' for x in headings)+'</tr>'+table+'</table><p>各条件1回の探索的比較。前回と今回の実行時刻・符号化出力は同一ではなく、統計的優位性や修正ごとの寄与は未判定です。</p></section>'
    page+='''<section><h2>条件と現在地</h2><p>制御の画像期限200 ms・2画像での再取得・誤差範囲・共通IP予算を維持。回復窓190 ms、欠落箇所の順序待ち最大20 ms。全体28/38、G4 4/5、G5未実行。</p><a href="report.json">全結果</a> ／ <a href="../../../../docs/Reach_RT_Recovery_Improvement.md">意図・構造・限界・次工程</a></section></html>'''
    (out/'index.html').write_text(page,encoding='utf-8')
    save(out/'evidence.json',{p.name:digest(p) for p in out.iterdir() if p.is_file()})
    print(json.dumps(dict(summary=summary,cases=[dict(id=c['id'],before=c['before'],after=c['after']) for c in cases])));return 0

if __name__=='__main__':raise SystemExit(main())
