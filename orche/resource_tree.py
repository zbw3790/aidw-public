"""Complete, interruptible inventory and fingerprint-bound removal of owned resources."""
from collections import Counter
from functools import lru_cache
import os
from pathlib import Path
import stat
from time import sleep

from .storage_measure import reparse
from .workspace_inputs import StorageBlocked


class TreeCancelled(ValueError):
    pass


@lru_cache(maxsize=1)
def windows_handles():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    return create, kernel.CloseHandle, ctypes.c_void_p(-1).value, ctypes.WinError, ctypes.get_last_error


def inspect_handle(path, *, delete=False):
    if os.name != "nt":
        return
    create, close, invalid, win_error, last_error = windows_handles()
    access = 0x80000000 | (0x10000 if delete else 0)
    handle = create(str(path), access, 0, None, 3, 0x02200000, None)
    if handle == invalid:
        error = win_error(last_error())
        error.filename = str(path)
        raise error
    close(handle)


def facts(path):
    info = path.lstat()
    if reparse(info) or not info.st_ino:
        raise StorageBlocked("资源中存在重解析点或未知文件身份。")
    if stat.S_ISDIR(info.st_mode):
        return ["d", info.st_dev, info.st_ino]
    if not stat.S_ISREG(info.st_mode):
        raise StorageBlocked("资源中存在特殊文件。")
    return ["f", info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink]


def inventory(path, *, stop=lambda: False, delete=False, limit=None):
    """No mutation during validation. Yield regularly without holding the index lock."""
    entries = {}
    links = Counter()

    def visit(item, relative):
        if stop():
            raise TreeCancelled("目录核验已停止。")
        if limit is not None and len(entries) >= limit:
            raise StorageBlocked("材料超出自动归档范围。")
        row = facts(item)
        inspect_handle(item, delete=delete)
        entries[relative] = row
        if len(entries) % 256 == 0:
            sleep(0)
        if row[0] == "d":
            with os.scandir(item) as children:
                for child in children:
                    name = child.name if relative == "." else relative + "/" + child.name
                    visit(Path(child.path), name)
        elif row[-1] != 1:
            links[tuple(row[1:3])] += 1
    visit(path, ".")
    if any(row[0] == "f" and row[-1] != 1 and links[tuple(row[1:3])] != row[-1] for row in entries.values()):
        raise StorageBlocked("存在受管目录外的硬链接。")
    return entries


def compatible_remaining(original, remaining):
    if any(name not in original or original[name][:-1] != row[:-1] or
           row[0] == "d" and original[name] != row or
           row[0] == "f" and row[-1] > original[name][-1] for name, row in remaining.items()):
        raise StorageBlocked("释放对象在核验后增加条目或更改了身份。")


def erase(path, entries, *, stop=lambda: False, verify_root=lambda: None):
    """Remove only the complete checked tree. Recheck every path just before use."""
    links = Counter(tuple(row[1:3]) for row in entries.values() if row[0] == "f")
    order = sorted(entries, key=lambda name: (name != ".", name.count("/")), reverse=True)
    for index, name in enumerate(order):
        if stop():
            raise TreeCancelled("安全停止，释放意图保留。")
        if index % 256 == 0:
            verify_root()
            sleep(0)
        if facts(path) != entries["."]:
            raise StorageBlocked("删除前发现资源根身份变化。")
        item = path if name == "." else path.joinpath(*name.split("/"))
        if item != path:
            for parent in item.parents:
                if parent == path:
                    break
                relative = parent.relative_to(path).as_posix()
                if facts(parent) != entries[relative]:
                    raise StorageBlocked("删除前发现父目录身份变化。")
        row = entries[name]
        if row[0] == "f":
            key = tuple(row[1:3])
            expected = row[:-1] + [links[key]]
        else:
            expected = row
        if facts(item) != expected:
            raise StorageBlocked("删除前发现条目身份或链接数量变化。")
        inspect_handle(item, delete=True)
        if row[0] == "d":
            item.rmdir()
        else:
            try:
                item.unlink()
            except PermissionError:
                info = item.lstat()
                if reparse(info) or not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY:
                    raise
                # The complete inventory verified all links of this generated file.
                os.chmod(item, stat.S_IWRITE)
                item.unlink()
            links[key] -= 1
