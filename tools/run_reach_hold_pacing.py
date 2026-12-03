"""E041 independent request holding and IP packet spacing, five fixed live trials."""
import argparse,html,json,os,shutil,subprocess
from collections import Counter
from pathlib import Path
import run_reach_temporal_study as study
from finalize_reach_order_ack import audit_wire
ROOT=study.REPO/'artifacts/reach_hold_pacing_20261004'

def units(out):
    out.mkdir(parents=True,exist_ok=False)
    vs=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
    ms=subprocess.check_output([str(vs),'-latest','-products','*','-requires','Microsoft.Component.MSBuild','-find','MSBuild/**/Bin/MSBuild.exe'],text=True).splitlines()[0]
    report=dict(passed=False,commands=[])
    for name in ('reach_g1_tests','reach_hold_pacing_tests'):
        cmd=[ms,str(study.REPO/'tools'/f'{name}.vcxproj'),'/nologo','/nr:false','/p:Configuration=Release','/p:Platform=x64','/v:minimal','/p:OutDir='+str(out/'bin')+os.sep,'/p:IntDir='+str(out/name)+os.sep]
        with (out/(name+'_build.txt')).open('wb') as log:r=subprocess.run(cmd,env=dict(os.environ),stdout=log,stderr=subprocess.STDOUT)
        report['commands'].append(dict(command=cmd,exit_code=r.returncode))
        if r.returncode:break
        args=[str(study.REPO/'config/reach_rt_g1_foundation.json'),str(out/'sessions')] if name=='reach_g1_tests' else []
        r=subprocess.run([str(out/'bin'/f'{name}.exe'),*args],env=dict(os.environ),capture_output=True)
        (out/(name+'.txt')).write_bytes(r.stdout+r.stderr);report['commands'].append(dict(test=name,exit_code=r.returncode))
        print(name,r.returncode,r.stdout.decode(errors='replace'),r.stderr.decode(errors='replace'),flush=True)
        if r.returncode:break
    else:report['passed']=True
    study.save(out/'report.json',report);return 0 if report['passed'] else 1

def prepare(out,unit):
    build=study.read(ROOT/'verification/build_01/report.json');u=ROOT/'verification'/unit/'report.json'
    study.require(build['passed'] and study.read(u)['passed'],'build/units failed')
    sources=dict(build['source_hashes'])
    for f,h in sources.items():study.require(study.sha(study.REPO/f)==h,'build source changed '+f)
    for p in (study.REPO/'tools').glob('*'):
        if p.suffix in ('.py','.cpp','.vcxproj'):sources[p.relative_to(study.REPO).as_posix()]=study.sha(p)
    old=study.REPO/'artifacts/reach_order_ack_20261004/verification/small_01';previous=study.read(old/'plan.json')
    out.mkdir(parents=True,exist_ok=False)
    for f,h in previous['condition_sha256'].items():
        study.require(study.sha(old/f)==h,'condition changed');dest=out/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(old/f,dest)
    study.save(out/'normal.json',dict(uplink=study.direction(),downlink=study.direction()))
    base=previous['blocks'][1];blocks=[]
    for name,normal,hold,rate in [('normal_base',True,False,0),('normal_hold',True,True,0),('small_base',False,False,0),('small_hold',False,True,0),('small_spacing',False,False,3500000)]:
        b=dict(base,id=name,require_capture_for_missing_ack=hold,packet_spacing_rate_bps=rate)
        if normal:b.update(link='normal.json',trace=None,scope='request_hold_normal_regression')
        blocks.append(b)
    plan=dict(created=study.now(),blocks=blocks,trials=5,duration_s=60,
        scope='One-factor comparisons: hold OFF/ON normal and small queues; spacing OFF/3.5Mbps small queues with hold OFF. No combined treatment.',
        fixed='R joint lambda1, IDR passive ON, gap80ms, capture recovery190ms, image200ms, common IP budget, same trace seed930340. 3.5Mbps declared sender budget rate, not link capacity oracle.',
        acceptance='Native/budget/causal/pose audits pass, held unknown-capture missing requests never reach wire, complete ACKs/retention unchanged; spacing includes FEC/repair IPv4 overhead. Task failures retained.',
        failure_policy='finish current block then stop on audit/native failure; no replacement/retry',
        limitations='one trial per cell, fixed order, native timing and closed-loop traffic vary; no superiority or G4 pass claim; no 18-pose/30-run campaign',
        source_sha256=sources,condition_sha256={p.relative_to(out).as_posix():study.sha(p) for p in out.rglob('*.json')},
        exe_sha256=study.sha(ROOT/'bin/Release/GE3.exe'),model_sha256=study.sha(study.MODEL),cal_sha256=study.sha(Path(str(study.MODEL)+'.cal')),
        unit_report=str(u),unit_sha256=study.sha(u))
    study.save(out/'plan.json',plan);(out/'plan.sha256').write_text(study.sha(out/'plan.json'));shutil.copyfile(ROOT/'bin/Release/GE3.exe',out/'GE3.frozen.exe')
    for f in sources:
        dest=out/'source'/f;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(study.REPO/f,dest)
    print(json.dumps(dict(prepared=str(out),trials=5)));return 0

def audit_factors(session,hold,rate):
    config=study.read(session/'config.effective.json')
    study.require(config['sender_pacing']['packet_spacing_rate_bps']==rate,'sender configuration')
    study.require(study.read(session/'sender_pacing_model.json')['packet_spacing_rate_bps']==rate,'sender model')
    ev=study.rows(session/'reassembly_events.csv');enc={r['frame_id']:r for r in study.rows(session/'encoded.csv')}
    held=[r for r in ev if r['event'] in ('missing-request-held-capture-unknown','missing-ack-held-capture-unknown')]
    approved=[r for r in ev if r['event']=='missing-ack-approved-deadline']
    if not hold:study.require(not held,'OFF held requests')
    if hold:
        for r in approved:
            study.require(int(r['recovery_deadline_us'])==int(enc[r['frame_id']]['capture_us'])+190000,'hold ON used provisional capture')
            study.require(r['indices_complete']=='1' and 0 not in [int(i) for i in r['missing_indices'].split(';') if i],'hold ON requested without chunk zero')
    wire=audit_wire(session);study.require(wire['passed'],'wire deadline/clock audit')
    traffic=study.rows(session/'ip_budget.csv');media=[r for r in traffic if r['direction']=='uplink' and r['kind'] in ('video_idr','video_delta','fec','retransmission')]
    intervals=[];violations=[]
    for prev,cur in zip(media,media[1:]):
        gap=int(cur['event_us'])-int(prev['event_us']);intervals.append(gap)
        required=(int(prev['ip_bytes'])*8000000+rate-1)//rate if rate else 0
        if rate and gap<required:violations.append(dict(previous=prev['event_id'],current=cur['event_id'],gap_us=gap,required_us=required))
    study.require(not violations,'IP media spacing bypassed')
    study.require(len(media)>1,'vacuous spacing audit')
    link=study.rows(session/'uplink_link.csv');decode=study.rows(session/'decode_events.csv')
    counts=Counter(r['event'] for r in link);decoded=Counter(r['event'] for r in decode)
    heldids={r['frame_id'] for r in held};completed={r['frame_id'] for r in decode if r['event']=='reassembled'}
    return dict(passed=True,hold=hold,spacing_rate_bps=rate,held_events=len(held),held_frames=len(heldids),held_frames_later_reassembled=len(heldids&completed),
        held_frames_later_approved=len(heldids&{r['frame_id'] for r in approved}),wire=wire,
        media_offers=len(media),media_offer_kinds=dict(Counter(r['kind'] for r in media)),media_sent_ip_bytes=sum(int(r['ip_bytes']) for r in media if r['status']=='sent'),
        min_media_offer_gap_us=min(intervals),sub_1ms_gaps=sum(x<1000 for x in intervals),spacing_violations=violations,
        uplink_events=dict(counts),decode_events=dict(decoded))

def finalize(out):
    plan=study.read(out/'plan.json');study.check(out,plan);report=study.read(out/'report.json');dest=out/'final';dest.mkdir(exist_ok=False)
    results=[]
    for t in report['trials']:
        b=next(b for b in plan['blocks'] if b['id']==t['block']);s=Path(t['session'])
        result=dict(id=t['id'],measurement_passed=t['passed'],task_success=t['task_success'],moving_commands=t.get('corner',{}).get('moving_commands'),session=str(s))
        try:result.update(audit_factors(s,b['require_capture_for_missing_ack'],b['packet_spacing_rate_bps']))
        except Exception as e:result.update(passed=False,error=repr(e))
        results.append(result)
    decision=dict(complete=report['complete'],measurement_passed=report['measurement_passed'] and all(t['passed'] for t in results),G4_gate_passed=False,
        scope=plan['scope'],limitations=plan['limitations'],results=results)
    study.save(dest/'decision.json',decision)
    body='<h1>Reach-RT E041: 要求保留と送信間隔</h1><p>各60秒・1試行。効果の一般化とG4合格は未判定。</p><table><tr><th>条件</th><th>保留フレーム</th><th>復号画像</th><th>認識採用</th><th>移動指令</th><th>作業成功</th><th>1ms未満の送信間隔</th></tr>'
    for t in results:
        body+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in (t['id'],t.get('held_frames'),t.get('decode_events',{}).get('decoded_output',0),t.get('decode_events',{}).get('recognition_accepted',0),t['moving_commands'],t['task_success'],t.get('sub_1ms_gaps')))+'</tr>'
    body+='</table><h2>詳細・監査結果</h2><pre>'+html.escape(json.dumps(decision,ensure_ascii=False,indent=2))+'</pre>'
    (dest/'index.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>Reach-RT E041</title><style>body{font:16px system-ui;background:#eef3f8;color:#18304a;padding:32px}table{border-collapse:collapse;background:white}td,th{padding:12px;border:1px solid #b8c8d9}pre{white-space:pre-wrap;background:white;padding:20px}</style>'+body+'</html>',encoding='utf-8')
    inputs={str(out/f):study.sha(out/f) for f in ('plan.json','report.json')}
    for t in results:
        for p in Path(t['session']).iterdir():
            if p.is_file():inputs[str(p)]=study.sha(p)
    study.save(dest/'evidence.json',dict(inputs=inputs,outputs={p.name:study.sha(p) for p in dest.iterdir() if p.is_file()}))
    print(json.dumps(dict(complete=decision['complete'],measurement_passed=decision['measurement_passed'],results=[{k:v for k,v in t.items() if k in ('id','passed','error','task_success')} for t in results])))
    return 0 if decision['measurement_passed'] else 1

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['units','prepare','run','finalize']);p.add_argument('--name',required=True);p.add_argument('--unit-name',default='units_02');a=p.parse_args()
    study.require(a.name.replace('_','').isalnum() and a.unit_name.replace('_','').isalnum(),'invalid name');out=ROOT/'verification'/a.name;study.ROOT=ROOT
    raise SystemExit(units(out) if a.mode=='units' else prepare(out,a.unit_name) if a.mode=='prepare' else study.run(out) if a.mode=='run' else finalize(out))
