"""Local Windows child ownership. The OS binds the Job before user code runs."""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid


class ProcessUnknown(RuntimeError):
    """Process ownership or exit could not be verified."""


class StartFailure(OSError):
    def __init__(self, phase, error, safe_exit):
        self.phase = phase
        self.code = getattr(error, "winerror", None) or getattr(error, "errno", None)
        self.safe_exit = safe_exit
        super().__init__(f"{phase}: {self.code if self.code is not None else type(error).__name__}")


class SecurityAttributes(c.Structure):
    _fields_ = [("length", w.DWORD), ("descriptor", w.LPVOID), ("inheritable", w.BOOL)]


class StartupInfo(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
        *((name, w.DWORD) for name in ("x", "y", "xsize", "ysize", "xchars", "ychars", "fill", "flags")),
        ("show", w.WORD), ("reserve_size", w.WORD), ("reserved_bytes", w.LPVOID),
        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
    ]


class StartupInfoEx(c.Structure):
    _fields_ = [("startup", StartupInfo), ("attrs", w.LPVOID)]


class ProcessInfo(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class BasicJobLimit(c.Structure):
    _fields_ = [("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", w.DWORD),
                ("min_working_set", c.c_size_t), ("max_working_set", c.c_size_t),
                ("active_limit", w.DWORD), ("affinity", c.c_size_t),
                ("priority", w.DWORD), ("scheduling", w.DWORD)]


class ExtendedJobLimit(c.Structure):
    _fields_ = [("basic", BasicJobLimit), ("io", c.c_uint64 * 6), ("memory", c.c_size_t * 4)]


class Accounting(c.Structure):
    _fields_ = [("times", c.c_int64 * 4), ("faults", w.DWORD),
                ("total", w.DWORD), ("active", w.DWORD), ("terminated", w.DWORD)]


def kernel():
    api = c.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "CreatePipe": (w.BOOL, [c.POINTER(w.HANDLE), c.POINTER(w.HANDLE), c.POINTER(SecurityAttributes), w.DWORD]),
        "SetHandleInformation": (w.BOOL, [w.HANDLE, w.DWORD, w.DWORD]),
        "DuplicateHandle": (w.BOOL, [w.HANDLE, w.HANDLE, w.HANDLE, c.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD]),
        "GetCurrentProcess": (w.HANDLE, []),
        "GetSystemDirectoryW": (w.UINT, [w.LPWSTR, w.UINT]),
        "PeekNamedPipe": (w.BOOL, [w.HANDLE, w.LPVOID, w.DWORD, w.LPVOID, c.POINTER(w.DWORD), w.LPVOID]),
        "CreateJobObjectW": (w.HANDLE, [w.LPVOID, w.LPCWSTR]),
        "OpenJobObjectW": (w.HANDLE, [w.DWORD, w.BOOL, w.LPCWSTR]),
        "GetCurrentProcessId": (w.DWORD, []),
        "ProcessIdToSessionId": (w.BOOL, [w.DWORD, c.POINTER(w.DWORD)]),
        "SetInformationJobObject": (w.BOOL, [w.HANDLE, c.c_int, w.LPVOID, w.DWORD]),
        "QueryInformationJobObject": (w.BOOL, [w.HANDLE, c.c_int, w.LPVOID, w.DWORD, w.LPVOID]),
        "IsProcessInJob": (w.BOOL, [w.HANDLE, w.HANDLE, c.POINTER(w.BOOL)]),
        "TerminateJobObject": (w.BOOL, [w.HANDLE, w.UINT]),
        "InitializeProcThreadAttributeList": (w.BOOL, [w.LPVOID, w.DWORD, w.DWORD, c.POINTER(c.c_size_t)]),
        "UpdateProcThreadAttribute": (w.BOOL, [w.LPVOID, w.DWORD, c.c_size_t, w.LPVOID, c.c_size_t, w.LPVOID, w.LPVOID]),
        "DeleteProcThreadAttributeList": (None, [w.LPVOID]),
        "CreateProcessW": (w.BOOL, [w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL, w.DWORD, w.LPVOID,
                                  w.LPCWSTR, c.POINTER(StartupInfoEx), c.POINTER(ProcessInfo)]),
        "ResumeThread": (w.DWORD, [w.HANDLE]),
        "GetProcessTimes": (w.BOOL, [w.HANDLE, *[c.POINTER(w.FILETIME)] * 4]),
        "OpenProcess": (w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),
        "QueryFullProcessImageNameW": (w.BOOL, [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]),
        "GetExitCodeProcess": (w.BOOL, [w.HANDLE, c.POINTER(w.DWORD)]),
        "WaitForSingleObject": (w.DWORD, [w.HANDLE, w.DWORD]),
        "TerminateProcess": (w.BOOL, [w.HANDLE, w.UINT]),
        "CloseHandle": (w.BOOL, [w.HANDLE]),
    }
    for name, (result, parameters) in signatures.items():
        function = getattr(api, name)
        function.argtypes, function.restype = parameters, result
    return api


def checked(result):
    if not result:
        raise c.WinError(c.get_last_error())
    return result


def console_broker():
    buffer = c.create_unicode_buffer(32768)
    length = kernel().GetSystemDirectoryW(buffer, len(buffer))
    if 0 < length < len(buffer):
        return Path(buffer.value) / "conhost.exe"
    return None


def session_id(api):
    number = w.DWORD()
    checked(api.ProcessIdToSessionId(api.GetCurrentProcessId(), c.byref(number)))
    return number.value


def active_processes(api, job):
    value = Accounting()
    checked(api.QueryInformationJobObject(job, 1, c.byref(value), c.sizeof(value), None))
    return int(value.active)


def quiescent(identity):
    name = identity.get("job", "")
    if not re.fullmatch(r"Local\\AIDW-Orchestrator-[a-f0-9]{32}", name):
        return False
    api = kernel()
    try:
        if identity.get("session") != session_id(api):
            return False
        job = api.OpenJobObjectW(0x0004, False, name)  # JOB_OBJECT_QUERY
        if not job:
            return c.get_last_error() == 2
        try:
            return active_processes(api, job) == 0
        finally:
            api.CloseHandle(job)
    except OSError:
        return False


def environment_block(env):
    values = {}
    for key, value in env.items():
        folded = key.upper()
        if not key or "=" in key or "\0" in key or "\0" in value or folded in values:
            raise ValueError("子进程环境变量不合规")
        values[folded] = f"{key}={value}"
    # create_unicode_buffer appends a final NUL in addition to the one supplied here.
    return c.create_unicode_buffer("\0".join(values[k] for k in sorted(values)) + "\0")


class OwnedProcess:
    """Only handles returned directly from our successful CreateProcess are acted on."""

    def __init__(self, api, process, job, streams, identity):
        self.api, self.process, self.job = api, process, job
        self.stdin, self.stdout, self.stderr = streams
        self.identity = identity

    @classmethod
    def start(cls, executable, args, cwd, before_resume, *, env=None, input_file=None):
        if os.name != "nt":
            raise OSError("本机 Windows Job 支持不可用")
        import msvcrt

        exe = str(Path(shutil.which(executable) or executable).resolve(strict=True))
        if Path(exe).suffix.lower() != ".exe":
            raise OSError("只启动实际 Windows 可执行文件")
        api = kernel()
        proc = ProcessInfo()
        streams = []
        raw_fds = set()
        job = None
        attributes = None
        started = False
        phase = "CreateJobObjectW"
        try:
            job_name = "Local\\AIDW-Orchestrator-" + uuid.uuid4().hex
            c.set_last_error(0)
            job = checked(api.CreateJobObjectW(None, job_name))
            if c.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: no shared ownership.
                raise OSError("进程 Job 名称已占用")
            policy = ExtendedJobLimit()
            policy.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            phase = "SetInformationJobObject"
            checked(api.SetInformationJobObject(job, 9, c.byref(policy), c.sizeof(policy)))

            child_handles = []
            security = SecurityAttributes(c.sizeof(SecurityAttributes), None, True)
            for name in ("stdin", "stdout", "stderr"):
                is_input = name == "stdin"
                if is_input and input_file is not None:
                    phase = "DuplicateHandle.stdin"
                    child = w.HANDLE()
                    owner = api.GetCurrentProcess()
                    checked(api.DuplicateHandle(owner, msvcrt.get_osfhandle(input_file.fileno()), owner,
                                                c.byref(child), 0, True, 2))
                    child_handles.append(child.value)
                    raw_fds.add(child.value)
                    streams.append(None)
                    continue
                read_handle, write_handle = w.HANDLE(), w.HANDLE()
                phase = f"CreatePipe.{name}"
                checked(api.CreatePipe(c.byref(read_handle), c.byref(write_handle), c.byref(security), 65536))
                raw_fds.update((read_handle.value, write_handle.value))
                child, parent = (read_handle.value, write_handle.value) if is_input else (write_handle.value, read_handle.value)
                phase = f"SetHandleInformation.{name}"
                checked(api.SetHandleInformation(parent, 1, 0))
                phase = f"open_osfhandle.{name}"
                fd = msvcrt.open_osfhandle(parent, (os.O_WRONLY if is_input else os.O_RDONLY) | os.O_BINARY)
                raw_fds.remove(parent)
                try:
                    streams.append(os.fdopen(fd, "wb" if is_input else "rb", buffering=65536))
                except BaseException:
                    os.close(fd)
                    raise
                child_handles.append(child)

            size = c.c_size_t()
            phase = "InitializeProcThreadAttributeList"
            api.InitializeProcThreadAttributeList(None, 2, 0, c.byref(size))
            storage = c.create_string_buffer(size.value)
            checked(api.InitializeProcThreadAttributeList(storage, 2, 0, c.byref(size)))
            attributes = storage
            handles = (w.HANDLE * len(child_handles))(*child_handles)
            jobs = (w.HANDLE * 1)(job)
            phase = "UpdateProcThreadAttribute.handles"
            checked(api.UpdateProcThreadAttribute(attributes, 0, 0x20002, handles, c.sizeof(handles), None, None))
            phase = "UpdateProcThreadAttribute.job"
            checked(api.UpdateProcThreadAttribute(attributes, 0, 0x2000D, jobs, c.sizeof(jobs), None, None))
            startup = StartupInfoEx()
            startup.startup.size = c.sizeof(StartupInfoEx)
            startup.startup.flags = 0x100  # STARTF_USESTDHANDLES
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = child_handles
            startup.attrs = c.cast(attributes, w.LPVOID)
            command = c.create_unicode_buffer(subprocess.list2cmdline([exe, *args]))
            flags = 0x80000 | 0x08000000 | 0x4  # EXTENDED_STARTUPINFO, NO_WINDOW, SUSPENDED
            phase = "environment_block"
            block = environment_block(env) if env is not None else None
            if block is not None:
                flags |= 0x400  # CREATE_UNICODE_ENVIRONMENT
            phase = "CreateProcessW"
            checked(api.CreateProcessW(exe, command, None, None, True, flags, block, str(cwd),
                                       c.byref(startup), c.byref(proc)))
            for handle in child_handles:
                api.CloseHandle(handle)
                raw_fds.remove(handle)
            assigned = w.BOOL()
            phase = "IsProcessInJob"
            checked(api.IsProcessInJob(proc.process, job, c.byref(assigned)))
            if not assigned.value:
                raise ProcessUnknown("创建结果未证明已绑定 Job")
            times = [w.FILETIME() for _ in range(4)]
            phase = "GetProcessTimes"
            checked(api.GetProcessTimes(proc.process, *[c.byref(item) for item in times]))
            created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            phase = "ProcessIdToSessionId"
            identity = {"pid": proc.pid, "primary_thread_id": proc.tid, "created_filetime": created,
                        "job": job_name, "control": "job_at_creation_suspended", "executable": exe,
                        "cwd": str(cwd), "session": session_id(api)}
            phase = "journal.before_resume"
            before_resume(identity)
            phase = "ResumeThread"
            outcome = api.ResumeThread(proc.thread)
            if outcome == 0xffffffff:
                raise c.WinError(c.get_last_error())
            if outcome != 1:
                raise ProcessUnknown("无法确认主线程按预登记状态启动")
            started = True
            return cls(api, proc.process, job, streams, identity)
        except BaseException as exc:
            safe = True
            if proc.process:
                if job:
                    api.TerminateJobObject(job, 1)
                api.TerminateProcess(proc.process, 1)
                try:
                    safe = api.WaitForSingleObject(proc.process, 5000) == 0 and active_processes(api, job) == 0
                except OSError:
                    safe = False
            if isinstance(exc, (OSError, ValueError, ProcessUnknown)):
                raise StartFailure(phase, exc, safe) from exc
            if not safe:
                raise ProcessUnknown("初始化失败后无法确认受管子进程退出") from exc
            raise
        finally:
            if attributes is not None:
                api.DeleteProcThreadAttributeList(attributes)
            for handle in raw_fds:
                api.CloseHandle(handle)
            if proc.thread:
                api.CloseHandle(proc.thread)
            # In the success case the returned owner takes over the streams and handles.
            if not started:
                for stream in streams:
                    if stream is not None:
                        stream.close()
                if proc.process:
                    api.CloseHandle(proc.process)
                if job:
                    api.CloseHandle(job)

    def active(self):
        return active_processes(self.api, self.job)

    def output(self, stream):
        """None means EOF. Empty bytes mean the pipe still has a writer and no queued data."""
        import msvcrt

        available = w.DWORD()
        handle = msvcrt.get_osfhandle(stream.fileno())
        if not self.api.PeekNamedPipe(handle, None, 0, None, c.byref(available), None):
            error = c.get_last_error()
            if error in (109, 232, 233):
                return None
            raise c.WinError(error)
        if not available.value:
            return b""
        return os.read(stream.fileno(), min(available.value, 65536)) or None

    def job_pids(self):
        class ProcessList(c.Structure):
            _fields_ = [("assigned", w.DWORD), ("count", w.DWORD), ("items", c.c_size_t * 256)]

        result = ProcessList()
        checked(self.api.QueryInformationJobObject(self.job, 3, c.byref(result), c.sizeof(result), None))
        if result.assigned != result.count:
            raise ProcessUnknown("无法读取完整 Job 进程列表")
        return set(result.items[:result.count])

    def only_brokers(self, allowed, diagnostic=None):
        diagnostic = {} if diagnostic is None else diagnostic
        members = diagnostic["members"] = []
        try:
            pids = self.job_pids()
            diagnostic["count"] = len(pids)
            if not pids or len(pids) > 16:
                diagnostic["identification"] = "empty_or_large_list"
                return False
            for pid in sorted(pids):
                member = {"pid": pid}
                members.append(member)
                handle = checked(self.api.OpenProcess(0x1000, False, pid))
                try:
                    belongs = w.BOOL()
                    checked(self.api.IsProcessInJob(handle, self.job, c.byref(belongs)))
                    name = c.create_unicode_buffer(32768)
                    size = w.DWORD(len(name))
                    checked(self.api.QueryFullProcessImageNameW(handle, 0, name, c.byref(size)))
                    member["image"] = Path(name.value).name
                    if not belongs.value or Path(name.value) not in allowed:
                        diagnostic["identification"] = "unrecognized_image" if belongs.value else "membership_changed"
                        return False
                finally:
                    self.api.CloseHandle(handle)
            verified = pids == self.job_pids()
            diagnostic["identification"] = "known_brokers" if verified else "membership_changed"
            return verified
        except (OSError, ProcessUnknown) as error:
            diagnostic["identification"] = "query_failed"
            if code := getattr(error, "winerror", None):
                diagnostic["system_code"] = code
            return False

    def poll(self):
        status = self.api.WaitForSingleObject(self.process, 0)
        if status == 258:
            return None
        if status != 0:
            raise c.WinError(c.get_last_error())
        code = w.DWORD()
        checked(self.api.GetExitCodeProcess(self.process, c.byref(code)))
        return int(code.value)

    def terminate(self):
        checked(self.api.TerminateJobObject(self.job, 1))

    def close(self):
        self.api.CloseHandle(self.process)
        self.api.CloseHandle(self.job)
        for stream in (self.stdin, self.stdout, self.stderr):
            if stream is not None:
                stream.close()

