"""Keep the original factor study and the passive-arrival follow-up separate."""
import json,html,shutil
from pathlib import Path
from study_reach_reference import ROOT,REPO,sha,save
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def main():
    base=ROOT/'verification';factor=read(base/'replay_01/report.json');follow=read(base/'passive_02/report.json');first=read(base/'passive_01/report.json')
    assert factor['passed'] and follow['passed'] and len(factor['runs'])==16 and len(follow['runs'])==8
    assert follow['runs']==first['runs'],'late-NACK guard affected fixed-arrival outcomes; inspect before summarizing'
    fp=read(base/'passive_02/plan.json')
    for n,h in fp['source_hashes'].items():assert sha(REPO/n)==h,n
    for folder in ('replay_01','passive_01','passive_02'):
        plan=read(base/folder/'plan.json');assert sha(base/folder/'plan.json')==(base/folder/'plan.sha256').read_text()
        for c in plan['cases']:assert sha(base/folder/c['replay_input'])==c['sha256']
    original=read(base/'final_01/report.json');assert sha(base/'final_01/report.json')==read(base/'final_01/evidence.json')['report.json']
    compare=[]
    for case in fp['cases']:
        name=case['id'];fs={r['variant']:r for r in factor['runs'] if r['case']==name};ps={r['variant']:r for r in follow['runs'] if r['case']==name}
        assert fs['idr190_gap20']==ps['idr190_gap20'],'baseline changed across experiment versions'
        compare.append(dict(case=name,baseline=fs['idr190_gap20']['timely_chain_eligible'],long_reference=fs['idr300_gap20']['timely_chain_eligible'],long_wait=fs['idr190_gap80']['timely_chain_eligible'],both=fs['idr300_gap80']['timely_chain_eligible'],passive_idr=ps['idr190_passive_gap20']['timely_chain_eligible']))
    decision=dict(investigation_complete=True,default_promoted=False,new_live_trials=0,native_checks=follow['units']['checks'],
        factor_evaluations=16,passive_evaluations=8,guard_confirmation_evaluations=8,total_replay_executions=32,distinct_case_policy_combinations=20,
        recommended_next='validate passive IDR completion at unchanged 190ms bound with actual decoder; test order wait separately; inspect B1 IDR deferral and contiguous followers',
        reasons='separate NACK cutoff, reference retention and control adoption; 300ms alone is not a general small-queue solution',
        actual_decoder_validation=False,task_success_validation=False,G4_status='HOLD',completed_items=28,total_items=38,G4_completed=4,G4_total=5,G5_started=False)
    # 4 cases x (four factorial variants + one passive variant) = 20 unique pairs.
    assert decision['distinct_case_policy_combinations']==len({(r['case'],r['variant']) for r in factor['runs']+follow['runs']})
    out=base/'final_02';out.mkdir(exist_ok=False)
    save(out/'report.json',dict(decision=decision,comparison=compare,actual=original['actual'],stale_reference_witnesses=original['stale_reference_witnesses'],factor_runs=factor['runs'],passive_runs=follow['runs']))
    save(out/'task_decision.json',decision)
    inputs={}
    for folder in ('replay_01','passive_01','passive_02','final_01'):
        for p in (base/folder).rglob('*'):
            if p.is_file():inputs[str(p)]=sha(p)
    save(out/'inputs.json',inputs);shutil.copyfile(__file__,out/Path(__file__).name)
    table=''.join('<tr>'+''.join('<td>'+html.escape(str(r[k]))+'</td>' for k in ('case','baseline','long_reference','long_wait','both','passive_idr'))+'</tr>' for r in compare)
    page='''<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Reach-RT E037 期限を三つに分ける</title><style>body{font:16px/1.7 system-ui;max-width:1250px;margin:32px auto;padding:20px;background:#eef3f8;color:#183149}header,section{padding:24px;background:white;margin:20px 0;border-radius:12px;overflow:auto}header{background:#13283f;color:white}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left}table{border-collapse:collapse}a{color:#1764a5}</style><header><p>Reach-RT / E037 / G4-05継続</p><h1>再送の締切・参照の保持・制御への採用を分ける</h1><p>新規実通信0回。既定設定は維持。保存4条件の20種類を比較し、対照・ガード確認を含め計32再生。</p></header>
<section><h2>今回の結論</h2><p>190 msの保持期限を変えず、再送用の余白が尽きても到着中の断片を待つ試作が、遅延条件の候補数を増やしました。最初に検証する候補です。小キューRは順序待ちの影響が大きく、B1はIDR 116枚中90枚を送信判断で見送っていました。</p><p><strong>下表は復号出力数ではなく、期限内の連続参照候補数です。</strong>実画素・位置認識・作業成功は未検証。到着列を固定しているため、変更に応じた新しいACKや再送は発生させていません。</p><table><tr><th>条件</th><th>現行190/20</th><th>IDR300/待ち20</th><th>IDR190/待ち80</th><th>IDR300/待ち80</th><th>190/20・到着継続待ち</th></tr>'''+table+'''</table></section>
<section><h2>古いIDRの参照価値と悪化</h2><p>300/80の遅延Rでは、取り出し時に212.811 ms・216.302 msとなったIDRから、200 ms以内の後続候補30枚がつながりました。ただしIDRの再構成自体は179.785 ms・185.579 msで完成しており、待ち時間が鮮度を失わせています。300/20より期限内候補が2枚減るため、長く待つほどよいとはいえません。</p><p>古いIDRは参照用に扱えても、その画像を制御には採用しません。単体28検査で現行動作・期限切れ画像の拒否・到着待ちの上限・締切後のNACK抑止を確認しました。</p></section>
<section><h2>現在地・次工程</h2><p>検討と試作は完了。G4はHOLD、28/38項目、G4 4/5、G5未実行。次は期限を緩めない到着継続待ちを実デコーダへ接続して少数条件で確認し、順序待ちと送信側のIDR配分を別に検証します。</p><a href="report.json">全結果</a> ／ <a href="task_decision.json">判定</a> ／ <a href="../../../../docs/Reach_RT_Reference_Deadline.md">意図・構造・限界</a></section></html>'''
    (out/'index.html').write_text(page,encoding='utf-8');save(out/'evidence.json',{p.name:sha(p) for p in out.iterdir() if p.is_file()})
    print(json.dumps(dict(decision=decision,comparison=compare)))
if __name__=='__main__':main()
