"""Local run state and single-writer ownership."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
from threading import local
from time import time, sleep
from uuid import uuid4


class RunError(ValueError):
    pass


@contextmanager
def lock(path, *, wait=False):
    import msvcrt

    with path.open("a+b") as stream:
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RunError("项目或运行已有命令在处理，稍后可读回状态。") from error
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def project_key(path):
    return sha256(os.path.normcase(str(path)).encode()).hexdigest()


def ignore_git(directory, names):
    for name in names:
        if name.casefold() == ".git":
            continue
        path = Path(directory, name)
        flags = getattr(path.lstat(), "st_file_attributes", 0)
        if path.is_symlink() or flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise RunError(f"独立副本中发现重解析路径 {path}")
    return [name for name in names if name.casefold() == ".git"]


class Journal:
    def __init__(self, root):
        from .telemetry import Telemetry

        self.root = Path(root).resolve()
        self.clocks = {}
        self._ownership = local()
        self.events = Telemetry(self.root)

    @property
    def workspaces(self):
        from .workspaces import WorkspaceManager

        manager = getattr(self, "_workspaces", None)
        if manager is None:
            manager = self._workspaces = WorkspaceManager(self)
        return manager

    def location(self, ident):
        if not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
            raise RunError("运行编号无效。")
        return self.root / "runs" / ident

    @contextmanager
    def project(self, path, *, wait=False):
        locks = self.root / "locks"
        locks.mkdir(parents=True, exist_ok=True)
        with lock(locks / (project_key(path) + ".lock"), wait=wait):
            held = getattr(self._ownership, "projects", ())
            self._ownership.projects = held + (project_key(path),)
            try:
                yield
            finally:
                self._ownership.projects = held

    def new(self, project, task, options, isolated, ident=None, *, plan=False, adaptive=False, metadata=None):
        ident = ident or uuid4().hex
        folder = self.location(ident)
        target = project
        binding = self.workspaces.binding(project)
        if folder.exists():
            raise RunError("该编号的运行目录已存在。")
        from . import stage_storage
        initial = stage_storage.sample(self, {"id": ident, "project": str(project), "work_binding": binding})
        resource = None
        inputs = None
        if isolated and binding:
            resource, target, inputs = self.workspaces.project_copy(
                {"id": ident, "project": str(project), "workspace": str(project), "work_binding": binding}, project)
        elif isolated:
            target = folder / "workspace"
            shutil.copytree(project, target, ignore=ignore_git)
        folder.mkdir(parents=True, exist_ok=isolated and not binding)
        state = {"format": 1, "id": ident, "project": str(project), "workspace": str(target),
                 "isolated": isolated, "task": task, "options": options, "status": "PAUSED", "stage": "plan",
                 "turns": 0, "repairs": 0, "failures": 0, "note": "", "pending": None,
                 "results": {}, "history": [], "created_at": time(), "active_time": {"seconds": 0, "partial": False}}
        state["storage_start"] = initial
        if metadata:
            state.update(metadata)
        if binding:
            state["work_binding"] = binding
        if resource:
            state.update(workspace_resource=resource, workspace_inputs=inputs)
        if adaptive:
            from .steps import fresh
            state.update(format=2, progress=fresh())
        if plan:
            (folder / "PLAN.md").write_bytes(task.encode("utf-8"))
            state["plan_document"] = "PLAN.md"
        self.save(state)
        self.events.emit("journal", "run.created", state=state, data={"isolated": isolated, "options": options})
        return state

    def read(self, ident):
        path = self.location(ident) / "run.json"
        for attempt in range(3):
            try:
                with path.open(encoding="utf-8") as stream:
                    state = json.load(stream)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                # Windows can briefly reject opening a file during atomic replacement.
                sleep(.03)
        if (state.get("format") not in {1, 2} or state.get("id") != ident
                or (state["format"] == 2) != isinstance(state.get("progress"), dict)):
            raise RunError("运行记录与当前版本或编号不符。")
        return state

    def runs(self, project, *, strict=False):
        summaries = []
        for path in (self.root / "runs").glob("*/run.json"):
            try:
                state = self.read(path.parent.name)
                if Path(state["project"]) == project:
                    state.setdefault("created_at", path.stat().st_mtime)
                    summaries.append(state)
            except (OSError, ValueError, KeyError) as error:
                if strict:
                    raise RunError("有运行记录无法核验，暂不能确认工程写入归属。") from error
                continue
        return sorted(summaries, key=lambda state: state["created_at"], reverse=True)

    def request_stop(self, state):
        if state["status"] == "RUNNING" and state.get("session"):
            self.stop_marker(state).touch()
            return True
        return False

    def request_pause(self, state):
        if state["status"] == "RUNNING" and state.get("session"):
            self.stop_marker(state, "pause").touch()
            return True
        return False

    @contextmanager
    def handoff(self, ident):
        with lock(self.location(ident) / "handoff.lock", wait=True):
            prior = getattr(self._ownership, "run", None)
            self._ownership.run = ident
            try:
                yield
            finally:
                self._ownership.run = prior

    def owns_boundary(self, state):
        return (getattr(self._ownership, "run", None)==state["id"] and
                project_key(state["project"]) in getattr(self._ownership, "projects", ()))

    def stop_marker(self, state, kind="stop"):
        session = state["session"]
        if not re.fullmatch(r"[a-f0-9]{32}", session):
            raise RunError("运行会话编号无效。")
        return self.location(state["id"]) / (kind + "-" + session)

    @contextmanager
    def timing(self, state):
        from .active_time import ActiveClock

        ident = state["id"]
        clock = ActiveClock(self.location(ident), state)
        self.clocks[ident] = clock
        try:
            yield clock
        finally:
            clock.close()
            self.clocks.pop(ident, None)

    def actual_time(self, state):
        from .active_time import durable

        clock = self.clocks.get(state["id"])
        if state["status"] == "RUNNING" and clock and clock.session == state.get("session"):
            return clock.current()
        return durable(state, self.location(state["id"])) | {"live": False}

    def save(self, state):
        if state["status"]=="PAUSED" and state.get("session"):
            pauses=state.setdefault("pause_events",[])
            if not pauses or pauses[-1]["session"]!=state["session"]:
                pauses.append(dict(session=state["session"],at=state.get("updated_at"),turn=state["turns"],
                                   source=state.get("pause_source","planner")))
        clock = self.clocks.get(state["id"])
        if clock and state["status"] != "RUNNING":
            state["active_time"] = clock.settle()
        directory = self.location(state["id"])
        temporary = directory / "run.pending"
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        for delay in (.03, .06, .12, .24, None):
            try:
                os.replace(temporary, directory / "run.json")
                break
            except PermissionError:
                if delay is None:
                    raise
                sleep(delay)
