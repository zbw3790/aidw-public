"""Windows common-item folder dialog, isolated from the serving threads."""
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import subprocess
import sys
from uuid import UUID

TITLE = "AIDW · 选择工程目录"
CANCELLED = 0x800704C7


def method(pointer, index, *types):
    table = c.cast(pointer, c.POINTER(c.POINTER(c.c_void_p))).contents
    return c.WINFUNCTYPE(c.c_long, c.c_void_p, *types)(table[index])


def check(result):
    if result < 0:
        raise OSError(f"Windows 文件夹对话框 (0x{result & 0xffffffff:08X})")


def pick(initial=None):
    class UserObjectFlags(c.Structure):
        _fields_ = [("inherit", w.BOOL), ("reserved", w.BOOL), ("flags", w.DWORD)]

    user = c.WinDLL("user32", use_last_error=True)
    user.GetProcessWindowStation.restype = w.HANDLE
    user.GetUserObjectInformationW.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]
    visible, length = UserObjectFlags(), w.DWORD()
    if not user.GetUserObjectInformationW(user.GetProcessWindowStation(), 1, c.byref(visible),
                                         c.sizeof(visible), c.byref(length)) or not visible.flags & 1:
        raise OSError("当前没有可交互的 Windows 桌面。")
    ole = c.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = [c.c_void_p, w.DWORD]
    ole.CoInitializeEx.restype = c.c_long
    check(ole.CoInitializeEx(None, 2 | 4))
    dialog, item, path = c.c_void_p(), c.c_void_p(), c.c_void_p()
    try:
        clsid = (c.c_byte * 16).from_buffer_copy(UUID("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7").bytes_le)
        interface = (c.c_byte * 16).from_buffer_copy(UUID("D57C7288-D4AD-4768-BE02-9D969532D960").bytes_le)
        ole.CoCreateInstance.argtypes = [c.c_void_p, c.c_void_p, w.DWORD, c.c_void_p, c.POINTER(c.c_void_p)]
        ole.CoCreateInstance.restype = c.c_long
        check(ole.CoCreateInstance(clsid, None, 1, interface, c.byref(dialog)))
        flags = w.DWORD()
        check(method(dialog, 10, c.POINTER(w.DWORD))(dialog, c.byref(flags)))
        check(method(dialog, 9, w.DWORD)(dialog, flags.value | 0x20 | 0x40 | 0x800 | 0x02000000))  # folder, filesystem, existing path, no recent-list entry
        check(method(dialog, 17, w.LPCWSTR)(dialog, TITLE))
        if initial:
            base = c.c_void_p()
            shell = c.WinDLL("shell32")
            item_type = (c.c_byte * 16).from_buffer_copy(UUID("43826D1E-E718-42EE-BC55-A1E261C37BFE").bytes_le)
            shell.SHCreateItemFromParsingName.argtypes = [w.LPCWSTR, c.c_void_p, c.c_void_p, c.POINTER(c.c_void_p)]
            shell.SHCreateItemFromParsingName.restype = c.c_long
            if shell.SHCreateItemFromParsingName(initial, None, item_type, c.byref(base)) >= 0 and base:
                try:
                    method(dialog, 12, c.c_void_p)(dialog, base)
                finally:
                    method(base, 2)(base)
        selected = method(dialog, 3, w.HWND)(dialog, None)
        if selected & 0xffffffff == CANCELLED:
            return None
        check(selected)
        check(method(dialog, 20, c.POINTER(c.c_void_p))(dialog, c.byref(item)))
        check(method(item, 5, w.DWORD, c.POINTER(c.c_void_p))(item, 0x80058000, c.byref(path)))
        return c.wstring_at(path)
    finally:
        if path:
            ole.CoTaskMemFree.argtypes = [c.c_void_p]
            ole.CoTaskMemFree(path)
        if item:
            method(item, 2)(item)
        if dialog:
            method(dialog, 2)(dialog)
        ole.CoUninitialize()


def select(stop, initial=None):
    if sys.platform != "win32":
        raise OSError("当前平台没有 Windows 原生选择窗口，请直接输入路径。")
    command = [sys._base_executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--pick"]
    if initial:
        command.append(str(initial))
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
        try:
            c.windll.user32.AllowSetForegroundWindow(process.pid)
            while not stop():
                try:
                    data, _ = process.communicate(timeout=.2)
                except subprocess.TimeoutExpired:
                    continue
                if process.returncode != 0:
                    raise OSError("Windows 文件夹选择窗口没有正常返回，请直接输入路径。")
                result = json.loads(data)
                if result.get("error"):
                    raise OSError(result["error"] + " 请直接输入路径。")
                return result.get("path")
            return None
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


if __name__ == "__main__" and sys.argv[1:2] == ["--pick"]:
    try:
        print(json.dumps({"path": pick(sys.argv[2] if len(sys.argv) == 3 else None)}, ensure_ascii=True))
    except OSError as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True))
