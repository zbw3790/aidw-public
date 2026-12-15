"""Bounded, volume-aware disk observations."""
import ctypes
from functools import lru_cache
import os
from pathlib import Path
import stat
from time import monotonic, time


def reparse(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


@lru_cache(maxsize=1)
def windows_file_info():
    from ctypes import wintypes

    class FileStandardInfo(ctypes.Structure):
        _fields_ = [("allocation", ctypes.c_int64), ("end_of_file", ctypes.c_int64),
                    ("links", wintypes.DWORD), ("delete_pending", ctypes.c_ubyte), ("directory", ctypes.c_ubyte)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    query = kernel.GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    query.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    return create, query, kernel.CloseHandle, FileStandardInfo


def allocated(path, info):
    if os.name != "nt":
        return info.st_blocks * 512 if hasattr(info, "st_blocks") else None
    create, query, close, record = windows_file_info()
    handle = create(str(path), 0x80, 7, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        return None
    data = record()
    try:
        return data.allocation if query(handle, 1, ctypes.byref(data), ctypes.sizeof(data)) else None
    finally:
        close(handle)


def measure(root, *, max_entries=25_000, seconds=2, stop=lambda: False, seen=None, require_identity=False):
    seen = set() if seen is None else seen
    at, deadline = time(), monotonic() + seconds
    logical = physical = count = skipped = 0
    complete = True
    pending = [Path(root)]
    while pending:
        path = pending.pop()
        if count >= max_entries or monotonic() >= deadline or stop():
            complete = False
            break
        try:
            info = path.lstat()
            count += 1
            if reparse(info):
                skipped += 1
            elif stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as entries:
                    for entry in entries:
                        if len(pending) + count >= max_entries or monotonic() >= deadline or stop():
                            complete = False
                            break
                        pending.append(Path(entry.path))
            elif stat.S_ISREG(info.st_mode):
                logical += info.st_size
                key = (info.st_dev, info.st_ino)
                if require_identity and not info.st_ino:
                    skipped += 1
                    continue
                if key not in seen or not info.st_ino:
                    size = allocated(path, info)
                    if size is None:
                        skipped += 1
                    else:
                        physical += size
                        if info.st_ino:
                            seen.add(key)
        except OSError:
            skipped += 1
    return {"logical": logical, "allocated_lower_bound": physical, "entries": count, "skipped": skipped,
            "complete": complete and skipped == 0, "at": at}
