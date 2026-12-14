"""Windows-only primitives for a registered, cooperative, local slot."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as wt
import hashlib
from functools import lru_cache
import os
from pathlib import Path
import stat
from time import monotonic

from .storage_measure import reparse
from .resource_tree import windows_handles
from .workspace_inputs import identity, fingerprint


class Refused(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def require(ok, message, reason="identity"):
    if not ok:
        raise Refused(reason, message)


def present(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def plain(path):
    st = path.lstat()
    require(not reparse(st) and st.st_ino and stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
            "文件身份、链接或重解析点不安全。")
    return st


def key(path):
    st = plain(path)
    return [st.st_dev, st.st_ino]


class FileID(c.Structure):
    _fields_ = [("volume", c.c_uint64), ("id", c.c_ubyte * 16)]


@lru_cache(maxsize=1)
def handles():
    return windows_handles()


@contextmanager
def opened(path, *, folder=False, rename=False, share=0, expected=None):
    """Do not follow final reparse points. Confirm the actual opened object."""
    require(os.name == "nt", "仅支持已绑定的本地 Windows 目录。")
    before = expected or (identity(path) if folder else key(path))
    create, close, invalid, error, last = handles()
    handle = create(str(path), (0x80 if folder else 0x80000000) | (0x10000 if rename else 0),
                    share, None, 3, 0x02200000, None)
    if handle == invalid:
        raise error(last())
    try:
        obj = FileID()
        if not c.windll.kernel32.GetFileInformationByHandleEx(wt.HANDLE(handle), 18, c.byref(obj), c.sizeof(obj)):
            raise c.WinError()
        require(before == [obj.volume, int.from_bytes(obj.id, 'little')], "句柄与登记身份不一致。")
        yield handle
    finally:
        close(handle)


def pin(stack, path):
    """Pin every ancestor against replacement while operator-controlled paths are used."""
    for directory in (*reversed(path.parents), path):
        if directory.parent != directory:
            stack.enter_context(opened(directory, folder=True, share=3))
    require(path.resolve(strict=True) == path, "目录实际路径不符。")


def move(handle, destination):
    """Rename the very directory opened for DELETE, no replace, no cross-volume copy."""
    class Rename(c.Structure):
        _fields_ = [("flags", wt.DWORD), ("parent", wt.HANDLE), ("size", wt.DWORD),
                    ("name", wt.WCHAR * (len(str(destination)) * 2 + 2))]
    info = Rename()
    info.name = str(destination)
    info.size = len(str(destination).encode("utf-16-le"))
    if not c.windll.kernel32.SetFileInformationByHandle(wt.HANDLE(handle), 3, c.byref(info), c.sizeof(info)):
        raise c.WinError()


class Budget:
    def __init__(self, cancelled):
        self.cancelled = cancelled
        self.start = monotonic()
        self.entries = self.read = self.scans = 0

    def check(self):
        require(not self.cancelled(), "收到暂停或停止请求，保留当前状态。", "cancelled")
        require(self.entries <= 50000 and self.read <= 1024**3 and monotonic()-self.start <= 45,
                "本轮交接核验达到上限，原件受保护。", "limit")

    def stats(self):
        return dict(entries=self.entries, read_bytes=self.read, tree_scans=self.scans,
                    copied_tree_bytes=0, seconds=round(monotonic()-self.start, 4))

    def read_handle(self,h,length):
        digest = hashlib.sha256()
        size=wt.DWORD()
        buf=c.create_string_buffer(min(length+1,1024*1024))
        while True:
            if not c.windll.kernel32.ReadFile(wt.HANDLE(h),buf,len(buf),c.byref(size),None):
                raise c.WinError()
            if not size.value:
                break
            self.read += size.value
            self.check()
            digest.update(buf.raw[:size.value])
        return digest.hexdigest()

    def checksum(self, path, before=None):
        before = before or plain(path)
        with opened(path,expected=[before.st_dev,before.st_ino]) as h:
            digest = self.read_handle(h,before.st_size)
        after = plain(path)
        require(all(getattr(before, k) == getattr(after, k)
                    for k in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")),
                "核验期间文件发生变化。", "evidence")
        return digest

    def snapshot(self, source, temp, extra, *, previous=None):
        """Hash once; revalidate IDs, lengths, write times and references after rename."""
        self.scans += 1
        catalog, hashes = {}, {}
        def visit(path, name, depth):
            self.entries += 1
            self.check()
            st = path.lstat()
            require(depth < 96 and not reparse(st) and st.st_ino, "目录深度或重解析点不安全。")
            require(path.name.casefold() != ".aidw-reference" and
                    not (name.startswith("work") and path.name.casefold() == ".aidw-retain"),
                    "工作树仍有活动引用或就地保留要求。", "referenced")
            stamp = [st.st_dev, st.st_ino]
            if stat.S_ISDIR(st.st_mode):
                catalog[name] = stamp
                with opened(path, folder=True, share=3 if not depth else 0):
                    with os.scandir(path) as children:
                        for entry in children:
                            visit(Path(entry.path), name+"/"+entry.name, depth+1)
            else:
                require(stat.S_ISREG(st.st_mode) and st.st_nlink==1,"文件类型或链接不安全。")
                catalog[name] = stamp + [st.st_size, st.st_mtime_ns]
                if previous:
                    with opened(path,expected=stamp):
                        pass
                else:
                    hashes[name] = self.checksum(path,st)
        visit(source, "work", 0)
        visit(temp, "temp", 0)
        for item in extra:
            visit(item, "extra/"+item.name, 0)
        if previous:
            require(previous["catalog"] == fingerprint(catalog), "更名后树身份或内容元数据改变。", "evidence")
            return previous
        return dict(catalog=fingerprint(catalog), contents=fingerprint(hashes), files=len(hashes),
                    entries=len(catalog), logical_bytes=sum(x[2] for x in catalog.values() if len(x)==4))
