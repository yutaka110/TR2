"""E039: deadline path boundaries, fixed small-queue replay, two actual decoder trials."""
import argparse,html,json,os,shutil,subprocess
from pathlib import Path
import run_reach_temporal_study as study
ROOT=study.REPO/'artifacts/reach_order_ack_20261004'

def units(out):
    out.mkdir(parents=True,exist_ok=False)
    vs=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
    ms=subprocess.check_output([str(vs),'-latest','-products','*','-requires','Microsoft.Component.MSBuild','-find','MSBuild/**/Bin/MSBuild.exe'],text=True).splitlines()[0]
    report=dict(passed=False,commands=[],replay=[],sources={})
    names=['tools/test_reach_g1.cpp','tools/test_reach_reference.cpp','tools/test_reach_order_ack.cpp','tools/test_reach_recovery.cpp','tools/replay_reach_reference.cpp','tools/run_reach_order_ack.py']
    names += ['tools/'+n+'.vcxproj' for n in ('reach_g1_tests','reach_reference_tests','reach_order_ack_tests','reach_reference_replay')]
    for folder in ('network','research'):names += [p.relative_to(study.REPO).as_posix() for p in (study.REPO/folder).glob('*') if p.suffix in ('.h','.cpp')]
    report['sources']={f:study.sha(study.REPO/f) for f in names}
    for f in names:
        dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(study.REPO/f,dest)
    try:
        for project in ('reach_g1_tests','reach_reference_tests','reach_order_ack_tests','reach_reference_replay'):
            cmd=[ms,str(study.REPO/f'tools/{project}.vcxproj'),'/nologo','/nr:false','/p:Configuration=Release','/p:Platform=x64','/v:minimal','/p:OutDir='+str(out/'bin')+os.sep,'/p:IntDir='+str(out/project)+os.sep]
            with (out/(project+'_build.txt')).open('wb') as log:r=subprocess.run(cmd,cwd=study.REPO,env=dict(os.environ),stdout=log,stderr=subprocess.STDOUT)
            report['commands'].append(dict(command=cmd,exit_code=r.returncode));study.require(r.returncode==0,'build '+project)
            if project.endswith('_tests'):
                args=[str(study.REPO/'config/reach_rt_g1_foundation.json'),str(out/'sessions')] if project=='reach_g1_tests' else []
                r=subprocess.run([str(out/'bin'/f'{project}.exe'),*args],cwd=study.REPO,capture_output=True)
                (out/(project+'.txt')).write_bytes(r.stdout+r.stderr);study.require(r.returncode==0,'test '+project)
        old=study.REPO/'artifacts/reach_reference_deadline_20261003/verification/replay_01'
        replayplan=study.read(old/'plan.json');cases=[c for c in replayplan['cases'] if c['id'].startswith('mixed_')];study.require(len(cases)==2,'replay cases')
        report['replay_scope']='Identical delivered bytes/times, passive ON, 190ms window, 8-frame buffer, 20/80ms gap. Native reassembly and structural chain only; no new feedback, real decoder or task.'
        report['input_sha256']={}
        for c in cases:
            src=old/c['replay_input'];study.require(study.sha(src)==c['sha256'],'historical replay changed');dest=out/src.name;shutil.copyfile(src,dest);report['input_sha256'][dest.name]=study.sha(dest)
            for gap in (20000,80000):
                events=out/(c['id']+'_'+str(gap)+'.csv')
                cmd=[str(out/'bin/reach_reference_replay.exe'),str(dest),str(events),'190000',str(gap),'passive','8']
                r=subprocess.run(cmd,capture_output=True);(out/(events.stem+'.stderr')).write_bytes(r.stderr);study.require(r.returncode==0,'replay failed')
                item=dict(case=c['id'],gap_wait_us=gap,**json.loads(r.stdout));study.require(item['packets']==c['packets'],'packet count');report['replay'].append(item)
        for f,h in report['sources'].items():study.require(study.sha(study.REPO/f)==h,'unit sources changed')
        report['passed']=True
    except Exception as e:report['error']=repr(e)
    study.save(out/'report.json',report);study.save(out/'evidence.json',{p.relative_to(out).as_posix():study.sha(p) for p in out.rglob('*') if p.is_file() and p.name!='evidence.json'})
    print(json.dumps({k:v for k,v in report.items() if k not in ('sources','commands')}));return 0 if report['passed'] else 1

def prepare(out,unit_name):
    old=study.REPO/'artifacts/reach_recovery_20261003/verification/targeted_02'
    build=study.read(ROOT/'verification/build_01/report.json');u=ROOT/'verification'/unit_name;unit=study.read(u/'report.json')
    study.require(build['passed'] and unit['passed'],'build/units failed')
    sources=dict(build['source_hashes']);sources.update(unit['sources'])
    for f,h in sources.items():study.require(study.sha(study.REPO/f)==h,'source changed '+f)
    for f in (study.REPO/'tools').glob('*.py'):sources[f.relative_to(study.REPO).as_posix()]=study.sha(f)
    previous=study.read(old/'plan.json');out.mkdir(parents=True,exist_ok=False)
    for f in ('budget.json','mixed_T2.json','mixed_T2_trace/link.json','mixed_T2_trace/manifest.json'):
        study.require(study.sha(old/f)==previous['condition_sha256'][f],'condition changed '+f)
        dest=out/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(old/f,dest)
    base=next(b for b in previous['blocks'] if b['id']=='mixed_T2')
    blocks=[dict(base,id='mixed_gap'+str(gap//1000),modes=['joint'],receiver_variants=['on'],decode_gap_wait_us=gap) for gap in (20000,80000)]
    plan=dict(created=study.now(),blocks=blocks,trials=2,duration_s=60,
        scope='R/joint actual decoder engineering comparison in small queues; passive ON, unified missing-ACK deadline gate in both; only gap wait changes',
        acceptance='full causal/budget/pose/decode audits; missing ACK cutoff checked; task failures retained, no required task success and no superiority claim',
        failure_policy='stop after failed block, no retry or replacement; preserve all outcomes',
        excluded='normal/delay reruns, 18 poses, 30 trials, B1 live efficacy; existing unit and saved replay cover relevant boundaries',
        limitations='one run per gap, fixed order 20 then 80; native timing and feedback vary; no default promotion',
        source_sha256=sources,condition_sha256={p.relative_to(out).as_posix():study.sha(p) for p in out.rglob('*.json')},
        exe_sha256=study.sha(ROOT/'bin/Release/GE3.exe'),model_sha256=previous['model_sha256'],cal_sha256=previous['cal_sha256'],
        unit_report=unit_name,unit_report_sha256=study.sha(u/'report.json'))
    study.save(out/'plan.json',plan);(out/'plan.sha256').write_text(study.sha(out/'plan.json'));shutil.copyfile(ROOT/'bin/Release/GE3.exe',out/'GE3.frozen.exe')
    for f in sources:
        dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(study.REPO/f,dest)
    print(json.dumps(dict(prepared=str(out),trials=2)));return 0

def audit_wire(session):
    # Gate callbacks and all offered RNVP missing ACKs, including LastChunk.
    chunks=study.rows(session/'reassembly_events.csv');encoded={r['frame_id']:r for r in study.rows(session/'encoded.csv')}
    guards=[r for r in chunks if r['event']=='missing-ack-suppressed-deadline']
    for r in guards:study.require(int(r['recovery_deadline_us'])-int(r['event_us'])<=12000,'early suppression')
    approvals={};used=set()
    for r in chunks:
        if r['event']=='missing-ack-approved-deadline':
            study.require(int(r['recovery_deadline_us'])-int(r['event_us'])>12000,'late approval')
            approvals.setdefault(r['frame_id'],[]).append(r)
    offers=[];late=[];dispatch_crossed=[]
    for r in study.rows(session/'ip_budget.csv'):
        if r['kind']!='nack':continue
        b=bytes.fromhex(r['wire_hex']);fid=str(int.from_bytes(b[16:20],'big'));e=encoded[fid]
        candidates=[a for a in approvals.get(fid,[]) if int(a['event_us'])<=int(r['event_us']) and (fid,a['event_us']) not in used]
        study.require(bool(candidates),'wire missing ACK bypassed shared approval')
        a=candidates[-1];used.add((fid,a['event_us']))
        if int(r['event_us'])>=int(a['recovery_deadline_us'])-12000:dispatch_crossed.append(dict(frame_id=fid,approval_us=a['event_us'],offered_us=r['event_us'],deadline_us=a['recovery_deadline_us']))
        age=int(r['event_us'])-int(e['capture_us']);offers.append(age)
        if age>=178000:late.append(dict(frame_id=fid,capture_age_us=age,status=r['status']))
    # Missing chunk zero permits send-time upper bound. Report separately rather
    # than claiming all capture-relative ages satisfy a bound unknown at receiver.
    return dict(gate_suppressions=len(guards),wire_nack_offers=len(offers),approved_wire_offers=len(used),dispatch_crossed_cutoff=dispatch_crossed,max_capture_age_us=max(offers,default=0),
        offers_at_or_after_capture_cutoff=late,scope='capture age is offline evidence; receiver may lack chunk zero and use send-time bound')

def finalize(out):
    plan=study.read(out/'plan.json');study.check(out,plan);report=study.read(out/'report.json');unit=study.read(ROOT/'verification'/plan['unit_report']/'report.json')
    dest=out/'final';dest.mkdir(exist_ok=False);result=[];inputs={str(out/'plan.json'):study.sha(out/'plan.json'),str(out/'report.json'):study.sha(out/'report.json')}
    for t in report['trials']:
        s=Path(t['session']);gap=study.read(s/'receiver_recovery_model.json')['decode_gap_wait_us'];events=study.rows(s/'decode_events.csv');enc={r['frame_id']:r for r in study.rows(s/'encoded.csv')}
        rejected=[r for r in events if r['event']=='completed_rejected'];idr_rejected=[r for r in rejected if enc[r['frame_id']]['idr']=='1']
        stale=[r for r in events if r['event']=='decoded_output' and r['display_timely']=='0']
        row=dict(id=t['id'],gap_wait_us=gap,measurement_passed=t['passed'],task_success=t['task_success'],error=t.get('error'),
            decoded=t.get('decode',{}).get('decoded'),recognized=t.get('decode',{}).get('recognized'),
            overtaken_completed=len(rejected),overtaken_idrs=len(idr_rejected),stale_outputs=len(stale),wire=audit_wire(s))
        result.append(row)
        for f in s.iterdir():
            if f.is_file():inputs[str(f)]=study.sha(f)
    decision=dict(measurement_passed=report['measurement_passed'],complete=report['complete'],new_task_trials=len(report['trials']),
        synthetic_udp_cases=2,replay=unit['replay'],live=result,G4_gate_passed=False,default_gap_wait_us=20000,default_passive=False,
        conclusion='Engineering checks only; native task success and decoder recovery must be read separately. Fixed delivered replay is structural, not actual decode.',
        next='Use measured overtaking/IDR availability to select a targeted change; no automatic broad repetitions.')
    study.save(dest/'decision.json',decision);study.save(dest/'inputs.json',inputs)
    rows=''.join('<tr>'+''.join('<td>'+html.escape(str(r[k]))+'</td>' for k in ('gap_wait_us','measurement_passed','task_success','decoded','recognized','overtaken_idrs','stale_outputs'))+'</tr>' for r in result)
    page='<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E039</title><style>body{font:16px system-ui;margin:40px;background:#eef3f8;color:#16354e}table{background:white;border-collapse:collapse}td,th{padding:14px;border-bottom:1px solid #ccd}p{max-width:1100px;line-height:1.8}</style><h1>小キューの順序と欠落ACK締切</h1><p>最終断片ACKと周期NACKを共通の送信前検査へ接続。撮影基準190 ms、残り12 msで欠落通知を抑止。完成ACKは維持。以下はR/joint・到着継続待ちON・各60秒の実デコーダ比較です。</p><table><tr><th>順序待ち µs</th><th>計測</th><th>作業成功</th><th>実復号</th><th>認識採用</th><th>追越しで破棄したIDR</th><th>期限後出力</th></tr>'+rows+'</table><p>各設定1回。固定保存列の再生結果は構造的候補であり、実復号や作業成功と合算しません。既定20 ms・到着継続待ちOFF、G4 HOLDを維持。</p><p><a href="decision.json">判定・再生比較</a> ／ <a href="../report.json">全監査</a> ／ <a href="../plan.json">固定計画</a></p></html>'
    (dest/'index.html').write_text(page,encoding='utf-8');study.save(dest/'evidence.json',{p.name:study.sha(p) for p in dest.iterdir() if p.is_file()})
    print(json.dumps(decision));return 0 if report['measurement_passed'] else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['units','prepare','run','finalize']);p.add_argument('--name',default='small_01');p.add_argument('--unit-report',default='units_01');a=p.parse_args()
    for n in (a.name,a.unit_report):study.require(n.replace('_','').isalnum(),'unsafe name')
    study.ROOT=ROOT;out=ROOT/'verification'/a.name
    raise SystemExit(units(ROOT/'verification'/a.unit_report) if a.mode=='units' else prepare(out,a.unit_report) if a.mode=='prepare' else study.run(out) if a.mode=='run' else finalize(out))
