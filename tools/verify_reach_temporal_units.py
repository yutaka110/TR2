"""Isolated native route tests. Preserve every attempt and its exact sources."""
import argparse,hashlib,json,os,subprocess
from pathlib import Path

def main():
    p=argparse.ArgumentParser();p.add_argument('--name',required=True);p.add_argument('--drive',action='store_true');p.add_argument('--temporal',action='store_true');a=p.parse_args()
    assert a.name.replace('_','').isalnum();repo=Path(__file__).resolve().parents[1];out=repo/'artifacts/reach_pose_time_20261003/verification'/a.name;out.mkdir(parents=True,exist_ok=False)
    vs=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
    ms=subprocess.check_output([str(vs),'-latest','-products','*','-requires','Microsoft.Component.MSBuild','-find','MSBuild/**/Bin/MSBuild.exe'],text=True).splitlines()[0]
    sources=['tools/reach_temporal_tests.cpp','tools/reach_temporal_tests.vcxproj','research/ReachVisualControl.cpp','research/ReachVisualControl.h','research/ReachRobotWorld.cpp','research/ReachRobotWorld.h','research/ReachLandmarks.h','tools/reach_route_tests.cpp','tools/reach_route_tests.vcxproj']
    hashes={}
    for n in sources:
        dest=out/'source'/n;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes((repo/n).read_bytes());hashes[n]=hashlib.sha256(dest.read_bytes()).hexdigest()
    (out/'sources.json').write_text(json.dumps(hashes,indent=2))
    project='reach_temporal_tests' if a.temporal else 'reach_route_tests'
    cmd=[ms,str(repo/('tools/'+project+'.vcxproj')),'/nologo','/nr:false','/p:Configuration=Release','/p:Platform=x64','/v:minimal','/p:OutDir='+str(out/'bin')+os.sep,'/p:IntDir='+str(out/'obj')+os.sep]
    b=subprocess.run(cmd,env=dict(os.environ),capture_output=True);(out/'build.txt').write_bytes(b.stdout+b.stderr)
    if b.returncode:print((b.stdout+b.stderr).decode(errors='replace'));return b.returncode
    exe=out/('bin/'+project+'.exe');cmd=[str(exe),'--expect-fixed'] if a.temporal else [str(exe),str(out/'calibration.csv')]
    if a.drive and not a.temporal:cmd.append(str(out/'drive.csv'))
    t=subprocess.run(cmd,capture_output=True);(out/'test.txt').write_bytes(t.stdout+t.stderr)
    report=dict(passed=t.returncode==0,executable_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),output=(t.stdout+t.stderr).decode(errors='replace'))
    (out/'report.json').write_text(json.dumps(report,indent=2));print(report['output']);return t.returncode

if __name__=='__main__':raise SystemExit(main())
