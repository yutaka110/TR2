"""E060 bounded live pipeline tests and isolated Release build; no research trials."""
import os,subprocess,json,argparse
from pathlib import Path
from diagnose_reach_common_runtime import REPO,sha,save
ROOT=REPO/"artifacts/reach_live_pipeline_20261021"
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--name',default='build_02');args=parser.parse_args();assert args.name.replace('_','').isalnum()
    out=ROOT/'verification'/args.name;out.mkdir(parents=True,exist_ok=False)
    vs=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
    ms=subprocess.check_output([str(vs),'-latest','-products','*','-requires','Microsoft.Component.MSBuild','-find','MSBuild/**/Bin/MSBuild.exe'],text=True).splitlines()[0]
    commands=[[ms,str(REPO/'tools/reach_live_pipeline_tests.vcxproj'),'/nologo','/nr:false','/p:Configuration=Release','/p:Platform=x64','/v:minimal','/p:OutDir='+str(out/'bin')+os.sep,'/p:IntDir='+str(out/'obj')+os.sep],
              [str(out/'bin/reach_live_pipeline_tests.exe'),str(out/"preview")],
              [ms,str(REPO/'TR2.sln'),'/nologo','/m:1','/nr:false','/t:Build','/p:Configuration=Release','/p:Platform=x64','/p:ReachG0Root='+str(ROOT),'/p:ForceImportBeforeCppTargets='+str(REPO/'tools/reach_g0_paths.props'),'/verbosity:minimal']]
    report=dict(passed=False,commands=[])
    for i,cmd in enumerate(commands):
        with (out/f'command_{i}.txt').open('wb') as log:r=subprocess.run(cmd,cwd=REPO,stdout=log,stderr=subprocess.STDOUT)
        report['commands'].append(dict(command=cmd,exit_code=r.returncode))
        if r.returncode:break
    else:
        report.update(passed=True,executable_sha256=sha(ROOT/'bin/Release/GE3.exe'),source_hashes={str(p.relative_to(REPO)):sha(p) for folder in ('research','network') for p in (REPO/folder).glob('*') if p.suffix in ('.cpp','.h')})
    save(out/'report.json',report);print(json.dumps(dict(passed=report['passed'])));return 0 if report['passed'] else 1
if __name__=='__main__':raise SystemExit(main())
