"""Stage and validate local shader runtime DLLs without starting GE3."""
import ctypes,json,os,shutil
from pathlib import Path
from hashlib import sha256

FILES=('dxcompiler.dll','dxil.dll')
def digest(p):return sha256(p.read_bytes()).hexdigest()
def verify(directory,manifest,load=False):
    for name,h in manifest['sha256'].items():
        p=directory/name
        if not p.is_file() or digest(p)!=h:raise RuntimeError('runtime missing or changed: '+str(p))
    handles=[]
    if load:
        # Search the explicit DLL's directory and Windows default directories;
        # no GE3 entry point, session, UDP transmission or robot is executed.
        for name in FILES:handles.append(ctypes.WinDLL(str((directory/name).resolve()),winmode=0x1100))
    return {'passed':True,'dlls':list(FILES),'dll_load_checked':load,'GE3_started':False}

def stage(source,target):
    for name in FILES:
        if not (source/name).is_file():raise RuntimeError('source runtime absent: '+name)
    manifest={'version':'reach-local-runtime-v1','source':str(source.resolve()),'sha256':{name:digest(source/name) for name in FILES}}
    target.mkdir(parents=True,exist_ok=True)
    for name in FILES:
        if (target/name).exists():
            if digest(target/name)!=manifest['sha256'][name]:raise RuntimeError('refuse overwrite of differing runtime: '+name)
        else:shutil.copyfile(source/name,target/name)
    verify(target,manifest,load=True)
    return manifest
