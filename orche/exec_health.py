"""Run directly *inside* a role command. OPEN_EXISTING only; never set security."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import sys


def probe(targets):
    kernel=c.WinDLL("kernel32",use_last_error=True)
    adv=c.WinDLL("advapi32",use_last_error=True)
    create=kernel.CreateFileW
    create.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,c.c_void_p,w.DWORD,w.DWORD,w.HANDLE]
    create.restype=w.HANDLE
    kernel.CloseHandle.argtypes=[w.HANDLE]
    token=w.HANDLE()
    identity={"pid":os.getpid(),"source":"command_child","restricted":None,"user_hash":None}
    if adv.OpenProcessToken(w.HANDLE(-1),8,c.byref(token)):
        try:
            identity["restricted"]=bool(adv.IsTokenRestricted(token))
            info=c.create_string_buffer(4096)
            if adv.GetTokenInformation(token,1,info,len(info),c.byref(w.DWORD())):
                sid=c.c_void_p.from_buffer(info)
                identity["user_hash"]=hashlib.sha256(c.string_at(sid,adv.GetLengthSid(sid))).hexdigest()[:16]
        finally:
            kernel.CloseHandle(token)
    checks=[]
    for label,raw,access in targets:
        path=os.path.abspath(raw)
        handle=create(path,access,7,None,3,0x02000000,None)
        code=c.get_last_error() if handle==w.HANDLE(-1).value else 0
        if not code:
            kernel.CloseHandle(handle)
        checks.append(dict(object=label,path_hash=hashlib.sha256(path.casefold().encode()).hexdigest()[:16],
                           mask=access,code=code,result={0:"granted",2:"missing",3:"missing",5:"denied",
                           32:"sharing",33:"lock"}.get(code,"unknown")))
    return identity | {"checks":checks}


if __name__=="__main__":
    root=Path(sys.argv[2])
    stage=sys.argv[1]
    wanted=[("workspace",root,2 if stage=="develop" else 1)]
    if stage in ("develop","test"):
        wanted.extend([("output",Path.cwd(),2),("temporary",os.environ["TEMP"],2)])
    if (root/".git").is_dir():
        wanted.append(("git_index_parent",root/".git",2))
    for idx,path in enumerate(sys.argv[3:9]):
        wanted.append((f"target_{idx}",path,2))
    print("AIDW_ACCESS "+json.dumps(probe(wanted),separators=(",",":")))

