"""Interpret fixed-input structural replay without promoting it to live evidence."""
import csv,json,hashlib,html,shutil
from pathlib import Path
from study_reach_reference import ROOT,REPO,sha,save
def rows(p):
    with p.open() as f:return list(csv.DictReader(f))
def main():
    base=ROOT/'verification/replay_01';plan=json.loads((base/'plan.json').read_text());report=json.loads((base/'report.json').read_text())
    assert report['passed'] and len(report['runs'])==16 and report['units']['passed']
    assert sha(base/'plan.json')==(base/'plan.sha256').read_text()
    for name,want in plan['source_hashes'].items():assert sha(REPO/name)==want,name
    for name,want in plan['input_hashes'].items():assert sha(Path(name))==want,name
    out=ROOT/'verification/final_01';out.mkdir(exist_ok=False)
    actual=[];inputs=dict(plan['input_hashes'])
    for case in plan['cases']:
        s=Path(case['session']);encoded=rows(s/'encoded.csv');events=rows(s/'decode_events.csv');ids={x['frame_id'] for x in encoded if x['idr']=='1'}
        value=dict(case=case['id'],encoded_idr=len(ids),completed_idr=sum(x['event']=='reassembled' and x['frame_id'] in ids for x in events),accepted_idr=sum(x['event']=='input_accepted' and x['frame_id'] in ids for x in events))
        for name in ('encoded.csv','decode_events.csv','baseline_decisions.csv'):
            if (s/name).exists():inputs[str(s/name)]=sha(s/name)
        if (s/'baseline_decisions.csv').exists():value['idr_local_defer']=sum(x['frame_id'] in ids and x['defer']=='1' for x in rows(s/'baseline_decisions.csv'))
        value['completed_idr_overtaken']=[dict(frame=x['frame_id'],witness=x['reason'],age_us=int(x['event_us'])-int(next(e['capture_us'] for e in encoded if e['frame_id']==x['frame_id']))) for x in events if x['frame_id'] in ids and x['event']=='completed_rejected']
        actual.append(value)
    witnesses=[]
    for run in report['runs']:
        es=rows(base/(run['case']+'_'+run['variant']+'.csv'));root=None;chains=[]
        for e in es:
            if e['event']!='release':continue
            if e['idr']=='1' and e['chain_eligible']=='1':
                root=dict(frame=int(e['frame_id']),age_us=int(e['time_us'])-int(e['capture_us']),fresh_descendants=[]) if e['timely']=='0' else None
                if root:chains.append(root)
            if e['chain_eligible']=='0' or e['stale_reference']=='0':root=None
            if root and e['idr']=='0' and e['timely']=='1':root['fresh_descendants'].append(int(e['frame_id']))
        assert sum(len(x['fresh_descendants']) for x in chains)==run['fresh_after_stale_idr']
        if chains:witnesses.append(dict(case=run['case'],variant=run['variant'],chains=chains))
    decision=dict(investigation_complete=True,default_promoted=False,new_live_trials=0,native_checks=report['units']['checks'],fixed_input_replays=16,
        stale_reference_mechanism_observed=bool(witnesses),actual_decoder_validation=False,task_success_validation=False,
        G4_status='HOLD',completed_items=28,total_items=38,G4_completed=4,G4_total=5,G5_started=False,
        next='Inspect/send a decodable IDR and contiguous followers under common budget; validate chosen deadline/order variants with actual decoder in limited conditions before default promotion',
        limitations=['native reassembly/FEC/CRC and jitter, structural reference eligibility only','fixed delivered datagrams; feedback and future transmissions do not react','relay dispatch time, 1ms recovery timer and fixed NACK timings differ from live receiver','no inference of pixel validity, recognition accuracy, task success or statistical superiority'])
    save(out/'report.json',dict(decision=decision,actual=actual,runs=report['runs'],stale_reference_witnesses=witnesses))
    save(out/'task_decision.json',decision)
    for p in base.rglob('*'):
        if p.is_file():inputs[str(p)]=sha(p)
    save(out/'inputs.json',inputs);shutil.copyfile(__file__,out/Path(__file__).name)
    table=''
    for r in report['runs']:
        vals=[r['case'],r['variant'],r['completed_idr'],r['overtaken'],r['timely_chain_eligible'],r['fresh_after_stale_idr']]
        table+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in vals)+'</tr>'
    page='''<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Reach-RT E037 参照回復期限の分離</title><style>body{font:16px/1.7 system-ui;max-width:1250px;margin:32px auto;padding:20px;background:#eef3f8;color:#183149}header,section{padding:24px;background:white;margin:20px 0;border-radius:12px;overflow:auto}header{background:#13283f;color:white}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left}table{border-collapse:collapse}a{color:#1764a5}</style><header><p>Reach-RT / E037 / G4-05継続</p><h1>古いIDRの参照価値と、制御画像の鮮度を分ける</h1><p>新規の実通信試行0回。保存済み4条件を2×2で再生。既定設定は変更していません。</p></header>
<section><h2>結論</h2><p>小キューRでは期限延長だけは無変化。順序待ち20→80 msで、期限内の連続参照候補が1→89枚。小キューB1は全候補で1枚のままで、元の送信判断がIDR 116枚中90枚を見送っていました。</p><p>遅延条件は期限延長で改善する候補があり、Rの300 ms／80 msでは撮影後212.811 ms・216.302 msのIDRから、200 ms以内の後続候補30枚がつながりました。古いIDR自体を制御へ採用する必要はありません。</p><p><strong>表の値は実デコーダの復号枚数ではありません。</strong>到着済みパケットでCRC整合したAUと、連続参照を満たす候補の件数です。ピクセル・認識・作業成功は未検証。遅延Rの300 ms条件で待ちを80 msにすると期限内候補が1,689→1,687枚に減る悪化も保持しています。</p></section>
<section><h2>固定入力の全16比較</h2><table><tr><th>条件</th><th>IDR期限／待ち</th><th>完成IDR</th><th>先行取り出しで破棄</th><th>期限内の連続参照候補</th><th>古いIDRに続く新しい候補</th></tr>'''+table+'''</table><p>通常画像の再構成190 ms、制御採用200 ms、バッファ32枚。新しいACKや再送を発生させず、元の到着列を全比較で固定。実行時の通信・作業への影響は別途確認が必要です。</p></section>
<section><h2>現在地・次工程</h2><p>境界テスト24件合格。G4はHOLD、28/38項目、G4 4/5、G5未実行。次は選んだ少数条件で実デコーダ出力・認識・作業への接続を確認し、B1のIDR見送りと後続画像の配分を別に調べます。</p><a href="report.json">全結果</a> ／ <a href="task_decision.json">判定</a> ／ <a href="../../../../docs/Reach_RT_Reference_Deadline.md">実装意図・前提・限界</a></section></html>'''
    (out/'index.html').write_text(page,encoding='utf-8');save(out/'evidence.json',{p.name:sha(p) for p in out.iterdir() if p.is_file()})
    print(json.dumps(dict(decision=decision,witnesses=witnesses)));return 0
if __name__=='__main__':raise SystemExit(main())
