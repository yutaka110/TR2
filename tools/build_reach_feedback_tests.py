"""Bounded E045 unit/real-UDP regression suite; isolated output."""
import argparse,json,os,subprocess
from pathlib import Path
from run_reach_temporal_study import REPO,save,sha
def main():
 p=argparse.ArgumentParser();p.add_argument('--name',required=True);p.add_argument('--build-name',default='reach_feedback_validation_20261005');a=p.parse_args();assert all(n.replace('_','').isalnum() for n in (a.name,a.build_name))
 out=REPO/'artifacts'/a.build_name/'verification'/a.name;out.mkdir(parents=True,exist_ok=False)
 vs=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
 ms=subprocess.check_output([str(vs),'-latest','-products','*','-requires','Microsoft.Component.MSBuild','-find','MSBuild/**/Bin/MSBuild.exe'],text=True).splitlines()[0]
 commands=[[ms,str(REPO/'tools/reach_sender_control_tests.vcxproj'),'/nologo','/nr:false','/p:Configuration=Release','/p:Platform=x64','/v:minimal','/p:OutDir='+str(out/'bin')+os.sep,'/p:IntDir='+str(out/'obj')+os.sep],[str(out/'bin/reach_sender_control_tests.exe'),str(out/'evidence')]]
 report=dict(passed=False,commands=[],source_sha256={str(p.relative_to(REPO)):sha(p) for folder in ('network','research','tools') for p in (REPO/folder).glob('*') if p.suffix in ('.h','.cpp','.vcxproj')})
 for i,cmd in enumerate(commands):
  with (out/f'command_{i}.txt').open('wb') as log:r=subprocess.run(cmd,cwd=REPO,env=dict(os.environ),stdout=log,stderr=subprocess.STDOUT)
  report['commands'].append(dict(command=cmd,exit_code=r.returncode))
  if r.returncode:break
 else:report['passed']=True
 save(out/'report.json',report);print(json.dumps(dict(passed=report['passed'])));return 0 if report['passed'] else 1
if __name__=='__main__':raise SystemExit(main())
