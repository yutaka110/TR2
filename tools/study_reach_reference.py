"""Bounded 2x2 native receiver replay; no new live trials and no simulated feedback."""
import argparse,csv,hashlib,json,os,shutil,subprocess
from pathlib import Path
from datetime import datetime
REPO=Path(__file__).resolve().parents[1]
ROOT=REPO/'artifacts/reach_reference_deadline_20261003'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,x):p.write_text(json.dumps(x,indent=2),encoding='utf-8')
def main():
    p=argparse.ArgumentParser();p.add_argument('--name',required=True);p.add_argument('--phase',choices=['factor','passive'],default='factor');a=p.parse_args();assert a.name.replace('_','').isalnum()
    out=ROOT/'verification'/a.name;out.mkdir(parents=True,exist_ok=False)
    previous=json.loads((REPO/'artifacts/reach_recovery_20261003/verification/targeted_02/report.json').read_text())
    trials=[t for t in previous['trials'] if t['id'].startswith(('mixed_','delayed_'))];assert len(trials)==4
    inputs={};cases=[]
    for t in trials:
        s=Path(t['session']);raw=s/'uplink_link.csv';summary=s/'uplink_link_summary.json';origin=json.loads(summary.read_text())['origin_us']
        inputs[str(raw)]=sha(raw);inputs[str(summary)]=sha(summary)
        payloads={};delivered=[]
        with raw.open() as f:
            for row in csv.DictReader(f):
                if row['wire_hex']:payloads[row['packet_id']]=row['wire_hex']
                if row['event']=='delivered':
                    wire=payloads[row['packet_id']];b=bytes.fromhex(wire)
                    if b[:4]==b'RNVP' and b[5] in (0,6) and b[40]==3:delivered.append((origin+int(row['actual_send_us']),wire))
        delivered.sort(key=lambda x:x[0])
        path=out/(t['id']+'.tsv');path.write_text(''.join(f'{time}\t{wire}\n' for time,wire in delivered),encoding='ascii')
        cases.append(dict(id=t['id'],session=str(s),packets=len(delivered),replay_input=path.name,sha256=sha(path)))
    names=['network/FrameReassembler.cpp','network/FrameReassembler.h','network/JitterBuffer.cpp','network/JitterBuffer.h','network/PacketProtocol.h','network/NetworkStats.cpp','network/NetworkStats.h','network/DiagnosticJournal.h','research/ReachVisualControl.cpp','research/ReachVisualControl.h','research/ReachRobotWorld.cpp','research/ReachRobotWorld.h','research/ReachLandmarks.h','research/ReachRobotVideo.cpp','tools/test_reach_recovery.cpp','tools/test_reach_reference.cpp','tools/replay_reach_reference.cpp','tools/reach_reference_tests.vcxproj','tools/reach_reference_replay.vcxproj','tools/study_reach_reference.py']
    sources={n:sha(REPO/n) for n in names}
    for n in sources:
        dest=out/'source'/n;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(REPO/n,dest)
    variants=[dict(id=f'idr{w//1000}_gap{g//1000}',idr_window_us=w,gap_wait_us=g) for w in (190000,300000) for g in (20000,80000)]
    if a.phase=='passive':variants=[dict(id='idr190_gap20',idr_window_us=190000,gap_wait_us=20000),dict(id='idr190_passive_gap20',idr_window_us=190000,gap_wait_us=20000,passive=True)]
    plan=dict(created=datetime.now().astimezone().isoformat(),cases=cases,variants=variants,source_hashes=sources,input_hashes=inputs,
        scope='fixed delivered bytes and actual relay dispatch times; native reassembly/FEC/CRC and jitter; structural contiguous reference model; NOT actual decoder output or live task',
        clocks='1ms recovery timer plus each packet; fixed 25ms NACK initial / 20ms interval / 12ms minimum slack / 2 NACKs',
        feedback='no new ACK/NACK or retransmissions; original delivered retransmissions retained identically',
        control_deadline_us=200000,delta_reassembly_us=190000,buffer_frames=32,
        rationale='300ms bounds reference experiment to 200ms control horizon plus three 30Hz periods; 80ms waiting probes overtaking of fragmented IDR; neither is optimized',
        acceptance='native unit checks, frozen identical inputs, full 16-case factor table, explicit no-effect and worsening; no automatic live default promotion')
    save(out/'plan.json',plan);(out/'plan.sha256').write_text(sha(out/'plan.json'))
    vs=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
    ms=subprocess.check_output([str(vs),'-latest','-products','*','-requires','Microsoft.Component.MSBuild','-find','MSBuild/**/Bin/MSBuild.exe'],text=True).splitlines()[0]
    report=dict(passed=False,runs=[]);save(out/'report.json',report)
    try:
        for project in ('reach_reference_tests','reach_reference_replay'):
            cmd=[ms,str(REPO/f'tools/{project}.vcxproj'),'/nologo','/nr:false','/p:Configuration=Release','/p:Platform=x64','/v:minimal','/p:OutDir='+str(out/'bin')+os.sep,'/p:IntDir='+str(out/project)+os.sep]
            with (out/(project+'_build.txt')).open('wb') as f:subprocess.run(cmd,env=dict(os.environ),stdout=f,stderr=subprocess.STDOUT,check=True)
        result=subprocess.run([str(out/'bin/reach_reference_tests.exe')],capture_output=True);(out/'units.txt').write_bytes(result.stdout+result.stderr);assert result.returncode==0,result.stderr.decode(errors='replace')
        report['units']=json.loads(result.stdout.decode().splitlines()[-1])
        for case in cases:
            for v in variants:
                for n,h in sources.items():assert sha(REPO/n)==h,n
                assert sha(out/case['replay_input'])==case['sha256']
                event=out/(case['id']+'_'+v['id']+'.csv')
                result=subprocess.run([str(out/'bin/reach_reference_replay.exe'),str(out/case['replay_input']),str(event),str(v['idr_window_us']),str(v['gap_wait_us']),*(['passive'] if v.get('passive') else [])],capture_output=True)
                (out/(event.stem+'.stderr')).write_bytes(result.stderr);assert result.returncode==0,result.stderr.decode(errors='replace')
                value=json.loads(result.stdout);assert value['packets']==case['packets']
                report['runs'].append(dict(case=case['id'],variant=v['id'],**value));save(out/'report.json',report)
                print(json.dumps(report['runs'][-1]),flush=True)
        report['passed']=True
    except Exception as e:report['error']=repr(e);raise
    finally:
        save(out/'report.json',report)
        save(out/'evidence.json',{str(p.relative_to(out)):sha(p) for p in out.rglob('*') if p.is_file() and p.name!='evidence.json'})
    return 0
if __name__=='__main__':raise SystemExit(main())
