"""E038: four frozen live receiver comparisons, actual MF decoder, no retries."""
import argparse
import html
import json
import os
from pathlib import Path
import shutil
import subprocess
import run_reach_temporal_study as study

ROOT=study.REPO/'artifacts/reach_passive_live_20261004'


def units(name):
    out=ROOT/'verification'/name;out.mkdir(parents=True,exist_ok=False)
    vs=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
    ms=subprocess.check_output([str(vs),'-latest','-products','*','-requires','Microsoft.Component.MSBuild','-find','MSBuild/**/Bin/MSBuild.exe'],text=True).splitlines()[0]
    result=dict(passed=False,commands=[])
    for name in ('g1','reference'):
        args=[str(study.REPO/'config/reach_rt_g1_foundation.json'),str(out/'sessions')] if name=='g1' else []
        commands=[[ms,str(study.REPO/f'tools/reach_{name}_tests.vcxproj'),'/nologo','/nr:false','/p:Configuration=Release','/p:Platform=x64','/v:minimal','/p:OutDir='+str(out/name/'bin')+os.sep,'/p:IntDir='+str(out/name/'obj')+os.sep],
                  [str(out/name/f'bin/reach_{name}_tests.exe'),*args]]
        for i,cmd in enumerate(commands):
            with (out/f'{name}_{i}.txt').open('wb') as log:
                r=subprocess.run(cmd,cwd=study.REPO,env=dict(os.environ),stdout=log,stderr=subprocess.STDOUT)
            result['commands'].append(dict(command=cmd,exit_code=r.returncode))
            if r.returncode:study.save(out/'report.json',result);return 1
    result['passed']=True
    result['source_sha256']={f:study.sha(study.REPO/f) for f in ('tools/test_reach_g1.cpp','tools/test_reach_reference.cpp','tools/test_reach_recovery.cpp','tools/reach_g1_tests.vcxproj','tools/reach_reference_tests.vcxproj')}
    study.save(out/'report.json',result);print(json.dumps(result));return 0


def prepare(out,unit_name):
    previous=study.REPO/'artifacts/reach_recovery_20261003/verification/targeted_02'
    old=study.read(previous/'plan.json');build=study.read(ROOT/'verification/build_01/report.json');unit_path=ROOT/'verification'/unit_name/'report.json';unit=study.read(unit_path)
    study.require(build['passed'] and unit['passed'],'build/unit failure')
    sources=dict(build['source_hashes']);sources.update(unit['source_sha256'])
    for f,h in sources.items():study.require(study.sha(study.REPO/f)==h,'build/source mismatch '+f)
    for f in (study.REPO/'tools').glob('*.py'):sources[f.relative_to(study.REPO).as_posix()]=study.sha(f)
    out.mkdir(parents=True,exist_ok=False)
    for f in ('budget.json','normal.json','delayed.json'):
        study.require(study.sha(previous/f)==old['condition_sha256'][f],'historical condition changed')
        shutil.copyfile(previous/f,out/f)
    blocks=[]
    for b in old['blocks']:
        if b['id'] not in ('normal_T2_1_1','delayed_T2'):continue
        b=dict(b,modes=['joint'],receiver_variants=['off','on'] if b['id'].startswith('normal') else ['on','off'],scope='explicit_receiver_comparison')
        blocks.append(b)
    plan=dict(created=study.now(),blocks=blocks,trials=4,duration_s=60,
        scope='actual Media Foundation H264 decoder, received-image controller and UDP robot; one OFF/ON pair per condition; engineering validation only',
        hypothesis='holding in-flight IDR fragments after NACK cutoff can recover actual decoded/usable images without relaxing freshness',
        fixed=dict(sender='G4-04 joint',baseline_lambda=1,encoder='auto',capture_window_us=190000,image_deadline_us=200000,gap_wait_us=20000,idr_reference_window_us=0),
        acceptance='all causal/budget/pose coverage audits; normal task success; delayed wait->actual decode witnesses required to establish activation, task result reported separately',
        failure_policy='finish current OFF/ON pair then stop on native/audit failure; keep failures, no replacement',
        limitations='single paired run per condition, hardware wall-clock and endogenous sender feedback vary; no statistical benefit claim or default promotion; no small-queue test',
        source_sha256=sources,condition_sha256={f:study.sha(out/f) for f in ('budget.json','normal.json','delayed.json')},
        exe_sha256=study.sha(ROOT/'bin/Release/GE3.exe'),model_sha256=old['model_sha256'],cal_sha256=old['cal_sha256'],
        prior_plan_sha256=study.sha(previous/'plan.json'),build_report_sha256=study.sha(ROOT/'verification/build_01/report.json'),unit_report_sha256=study.sha(unit_path))
    study.save(out/'plan.json',plan);(out/'plan.sha256').write_text(study.sha(out/'plan.json'))
    shutil.copyfile(ROOT/'bin/Release/GE3.exe',out/'GE3.frozen.exe')
    for f in sources:
        dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(study.REPO/f,dest)
    print(json.dumps(dict(prepared=str(out),trials=4)));return 0


def finalize(out):
    plan=study.read(out/'plan.json');study.check(out,plan);report=study.read(out/'report.json')
    final=out/'final';final.mkdir(exist_ok=False)
    table=[];inputs={str(out/'plan.json'):study.sha(out/'plan.json'),str(out/'report.json'):study.sha(out/'report.json')}
    for block in plan['blocks']:
        pair=[t for t in report['trials'] if t['block']==block['id']]
        if len(pair)==2 and all('session' in t for t in pair):
            configs=[study.read(Path(t['session'])/'config.effective.json') for t in pair]
            for config in configs:config.pop('receiver_recovery')
            study.require(configs[0]==configs[1],'OFF/ON confounded by different condition configs')
    for t in report['trials']:
        session=Path(t['session'])
        for p in session.iterdir():
            if p.is_file():inputs[str(p)]=study.sha(p)
        if t.get('passed'):
            from verify_reach_passive import audit
            study.require(audit(session,t['idr_passive_completion'])==t['passive'],'passive evidence changed')
        d=t.get('decode',{});w=t.get('passive',{});motion=t.get('integration',{}).get('motion',{})
        terminal=motion.get('terminal') or {}
        row=dict(id=t['id'],audit_passed=t['passed'],task_success=t['task_success'],task_s=terminal.get('simulation_s'),
            decoded=d.get('decoded'),recognized=d.get('recognized'),waited=w.get('waited_idrs'),
            waited_decoded=w.get('decoded'),waited_recognized=w.get('recognized'),recognized_descendants=w.get('recognized_descendants'),
            applied_motion_ticks=w.get('applied_motion_ticks'),error=t.get('error'))
        table.append(row)
    active=[t for t in report['trials'] if t['block']=='delayed_T2' and t.get('idr_passive_completion')]
    activation=bool(active and active[0].get('passive',{}).get('decoded',0)>0)
    normal=all(t['passed'] and t['task_success'] for t in report['trials'] if t['block'].startswith('normal'))
    decision=dict(measurement_passed=report['measurement_passed'],live_connection_verified=report['measurement_passed'] and activation and normal,
        actual_delayed_wait_to_decode_observed=activation,default_promoted=False,G4_gate_passed=False,
        completed_trials=len(report['trials']),planned_trials=4,results=table,
        limit='One pair per condition. This verifies integration and activation, not population superiority. Small queues untested.',
        next='Keep default OFF. Review delayed recovery benefits and any freshness/order losses before a separately scoped pilot; do not automatically run 30 trials.')
    study.save(final/'decision.json',decision);study.save(final/'inputs.json',inputs)
    header=['条件 / 設定','計測','作業成功 / 秒','実復号','認識採用','待機IDR','待機→実復号','待機→認識','後続の認識','実動作tick']
    body=''
    for r in table:
        values=[r['id'],'PASS' if r['audit_passed'] else 'FAIL',str(r['task_success'])+' / '+str(r['task_s']),r['decoded'],r['recognized'],r['waited'],r['waited_decoded'],r['waited_recognized'],r['recognized_descendants'],r['applied_motion_ticks']]
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
    page='<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E038 到着継続待ち・実デコーダ比較</title><style>body{font:16px system-ui;margin:40px;background:#eef3f8;color:#18334d}table{background:white;border-collapse:collapse;width:100%}td,th{padding:12px;border-bottom:1px solid #ccd7e3;text-align:left}p{max-width:1000px;line-height:1.8}code{background:white}</style><h1>到着継続待ち → 実デコーダ</h1><p>正常・遅延 各1組、計4試行。各60秒。R/joint、同じ通信予算・回線設定で受信側設定のみOFF/ONを変更。復元190 ms・画像採用200 ms・並べ替え20 msを維持。</p><p>実接続確認: <b>'+str(decision['live_connection_verified'])+'</b> ／ 既定OFFを維持 ／ G4 HOLD</p><table><tr>'+''.join('<th>'+v+'</th>' for v in header)+'</tr>'+body+'</table><p>実動作tickは、待機したIDRまたはその実復号世代の画像を根拠とする移動指令が有効だった物理更新数です。作業短縮の因果効果や統計的優位性を示すものではありません。</p><p>遅延条件は上り100 ms・下り10 ms。正常条件は双方向10 ms。容量6 Mbps・キュー64 KiB。OS・符号化時間とフィードバックの変動を含むため、同一パケット列の比較ではありません。</p><p><a href="decision.json">判定JSON</a> ／ <a href="../report.json">全監査結果</a> ／ <a href="../plan.json">実行前に固定した計画</a></p></html>'
    (final/'index.html').write_text(page,encoding='utf-8')
    study.save(final/'evidence.json',{p.name:study.sha(p) for p in final.iterdir() if p.is_file()})
    print(json.dumps(decision));return 0 if decision['live_connection_verified'] else 1


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['units','prepare','run','finalize']);p.add_argument('--name',default='paired_01');p.add_argument('--unit-report',default='units_02');a=p.parse_args()
    for name in (a.name,a.unit_report):study.require(name.replace('_','').isalnum(),'unsafe name')
    study.ROOT=ROOT;out=ROOT/'verification'/a.name
    raise SystemExit(units(a.unit_report) if a.mode=='units' else prepare(out,a.unit_report) if a.mode=='prepare' else study.run(out) if a.mode=='run' else finalize(out))
