"""Current Windows-user DPAPI protection for an app's own AICC auth state."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile

class Blob(ctypes.Structure):_fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]

def transform(raw,protect):
    if os.name!='nt':raise ValueError('U+ 사이트 인증 상태 보관은 Windows 서버 계정에서 지원합니다.')
    crypt=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    buffer=(ctypes.c_ubyte*len(raw)).from_buffer_copy(raw);source=Blob(len(raw),buffer);target=Blob()
    fn=crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)];fn.restype=wintypes.BOOL
    # CRYPTPROTECT_UI_FORBIDDEN; no LOCAL_MACHINE flag: bound to this Windows user.
    if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)):raise ctypes.WinError(ctypes.get_last_error())
    try:return ctypes.string_at(target.data,target.size)
    finally:kernel.LocalFree(target.data)

def save(path,state):
    raw=json.dumps(state,ensure_ascii=False).encode('utf-8')
    if len(raw)>4*1024**2:raise ValueError('U+ 사이트 인증 상태가 너무 큽니다.')
    protected=transform(raw,True);path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,suffix='.tmp',delete=False) as stream:
            temp=Path(stream.name);stream.write(protected);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        if temp is not None:temp.unlink(missing_ok=True)

def load(path):
    path=Path(path)
    if not path.exists():return None
    if path.stat().st_size>5*1024**2:raise ValueError('U+ 사이트 인증 상태 파일 크기를 확인하세요.')
    return json.loads(transform(path.read_bytes(),False))
