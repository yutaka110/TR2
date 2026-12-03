"""Read-only Windows token preflight. No privilege changes or automatic relaunch."""
import ctypes
from ctypes import wintypes as w

def read_context():
    kernel=ctypes.WinDLL('kernel32',use_last_error=True);adv=ctypes.WinDLL('advapi32',use_last_error=True)
    kernel.GetCurrentProcess.restype=w.HANDLE;kernel.CloseHandle.argtypes=[w.HANDLE]
    adv.OpenProcessToken.argtypes=[w.HANDLE,w.DWORD,ctypes.POINTER(w.HANDLE)]
    adv.GetTokenInformation.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD)]
    token=w.HANDLE()
    if not adv.OpenProcessToken(kernel.GetCurrentProcess(),8,ctypes.byref(token)):raise ctypes.WinError(ctypes.get_last_error())
    try:
        result={'version':'desktop_media_v1'}
        for name,kind in [('app_container',29),('elevated',20)]:
            value=w.DWORD();size=w.DWORD()
            if not adv.GetTokenInformation(token,kind,ctypes.byref(value),4,ctypes.byref(size)):raise ctypes.WinError(ctypes.get_last_error())
            result[name]=bool(value.value)
        result['query_error']=0;result['video_supported']=not result['app_container'];return result
    finally:kernel.CloseHandle(token)

def validate_stage(stage,context):
    if stage=='foundation':return
    if context.get('query_error') or 'app_container' not in context:raise ValueError('execution context query failed; video was not started')
    if context['app_container']:
        raise ValueError('unsupported AppContainer context: run Reach-RT video from Visual Studio or an ordinary desktop user process; administrator rights are not required')
