"""Local managed resources bound to the existing Run and Worker lifecycle."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
from threading import Lock, Event, Thread
from time import monotonic, sleep, time
from uuid import uuid4

from .journal import RunError, lock, project_key
from .resource_tree import erase, inventory
from .resource_lifecycle import ResourceLifecycle
from .settings import read_json, write_json
from .storage_measure import measure, reparse
from .workspace_inputs import (ADAPTERS, StorageBlocked, cache_identity, copy_inputs, fingerprint,
                               identity, input_profile, local_directory, overlap, relative)

MIB = 1024 * 1024
DEFAULT = {"root": "", "auto_reclaim": False, "minimum_mib": 512, "cache_slots": 2}
ID = re.compile(r"[a-f0-9]{32}")


def remove_tree(path):
    erase(path, inventory(path, delete=True))


class WorkspaceManager(ResourceLifecycle):
    valid_id = staticmethod(ID.fullmatch)

    def __init__(self, journal):
        self.journal = journal
        self.index = journal.root / "work-resources-v1.json"
        self.config = journal.root / "work-settings-v1.json"
        self.root_name = "aidw-work-" + project_key(journal.root)[:12]
        self.scan_guard = Lock()
        self.scan_stop = Event()
        self.scan_record = journal.root / "work-scan-v1.json"
        try:
            self.last_scan = read_json(self.scan_record, {})
        except (OSError, ValueError):
            self.last_scan = {}
        self.scan_state = self.last_scan or {"status": "idle"}
        self.scanner = None
        self.reclaim_dir = journal.root / "work-reclaim"
        self.reclaim_guard = Lock()
        self.reclaim_signal = Event()
        self.reclaim_stop = Event()
        self.reclaimer = None
        self.pressure = None

    def settings(self):
        return DEFAULT | read_json(self.config, {})

    def save_settings(self, data, projects):
        if (not isinstance(data, dict) or not {"root", "auto_reclaim", "minimum_mib"} <= data.keys() or set(data) - DEFAULT.keys() or type(data["auto_reclaim"]) is not bool
                or not isinstance(data["root"], str) or type(data["minimum_mib"]) is not int
                or not 0 <= data["minimum_mib"] <= 65536 or type(data.get("cache_slots", 2)) is not int
                or not 1 <= data.get("cache_slots", 2) <= 16):
            raise StorageBlocked("配置无效。最低可用空间须在 0–65536 MiB。")
        root = ""
        if data["root"]:
            base = local_directory(data["root"])
            target = base / self.root_name
            if overlap(target, self.journal.root) or any(overlap(target, Path(p)) for p in projects):
                raise StorageBlocked("工作数据须与元数据及已登记工程分开。")
            with self.rows():
                if not target.exists():
                    target.mkdir()
                    (target / "objects").mkdir()
                    write_json(target / "owner.json", {"owner": project_key(self.journal.root),
                                                       "identity": identity(target)})
                self.check_root(str(target))
            root = str(base)
        settings = DEFAULT | data | {"root": root}
        with self.rows():
            write_json(self.config, settings)
        self.request_sweep()
        return settings

    def check_root(self, root):
        path = local_directory(root)
        marker = path / "owner.json"
        try:
            if (path.name != self.root_name or reparse(marker.lstat()) or marker.stat().st_size > 4096
                    or read_json(marker, {}) != {"owner": project_key(self.journal.root), "identity": identity(path)}):
                raise StorageBlocked("工作数据根未绑定此账本。")
            identity(path / "objects")
        except OSError as error:
            raise StorageBlocked("工作数据根无法核验。") from error
        return path

    @contextmanager
    def rows(self, *, write=False):
        self.journal.root.mkdir(parents=True, exist_ok=True)
        with lock(self.journal.root / "work-resources.lock", wait=True):
            rows = read_json(self.index, {})
            yield rows
            if write:
                write_json(self.index, rows)

    def binding(self, project):
        config = self.settings()
        if not config["root"]:
            return None
        root = self.check_root(Path(config["root"]) / self.root_name)
        if overlap(root, project):
            raise StorageBlocked("工程路径与工作数据根重叠。")
        profile = input_profile(project)
        return {"root": str(root), "identity": identity(root), "profile": profile}

    def conflicts(self, project):
        config = self.settings()
        roots = {Path(row["root"]) for row in read_json(self.index, {}).values()}
        if config["root"]:
            roots.add(Path(config["root"]) / self.root_name)
        return any(overlap(root, project) for root in roots)

    def root_for(self, state):
        binding = state["work_binding"]
        root = self.check_root(binding["root"])
        if identity(root) != binding["identity"] or overlap(root, Path(state["project"])):
            raise StorageBlocked("原 Run 的工作数据根身份发生变化。")
        return root

    def resource_location(self, row):
        root = self.check_root(row["root"])
        ident = row["id"]
        if identity(root) != row["root_identity"] or not isinstance(ident, str) or not ID.fullmatch(ident):
            raise StorageBlocked("资源绑定无效。")
        return root / "objects" / ident

    def object_path(self, row):
        path = self.resource_location(row)
        if identity(path) != row["identity"]:
            raise StorageBlocked("已登记资源的目录身份已改变。")
        return path

    def request_sweep(self, *, volume=None):
        if not self.settings()["auto_reclaim"] or self.reclaim_stop.is_set():
            return
        with self.reclaim_guard:
            self.reclaim_dir.mkdir(parents=True, exist_ok=True)
            if volume is not None:
                self.pressure = volume
            if self.reclaimer is None or not self.reclaimer.is_alive():
                self.reclaimer = Thread(target=self.maintain, name="aidw-reclaim", daemon=True)
                self.reclaimer.start()
        self.reclaim_signal.set()

    def maintain(self):
        while not self.reclaim_stop.is_set():
            self.reclaim_signal.wait(3)
            self.reclaim_signal.clear()
            if self.reclaim_stop.is_set():
                break
            with self.reclaim_guard:
                volume, self.pressure = self.pressure, None
            try:
                self.sweep(pressure=volume is not None, volume=volume)
            except (OSError, ValueError):
                # A competing index writer or unavailable volume waits for the next cycle.
                continue

    def stop_maintenance(self):
        self.reclaim_stop.set()
        self.scan_stop.set()
        self.reclaim_signal.set()
        if self.reclaimer:
            self.reclaimer.join(3)

    def verify_seed(self, seed):
        origin = local_directory(seed["path"])
        if (identity(origin) != seed["identity"]
                or copy_inputs(origin, origin, {"exclude": []}, copies=False, ignore_git=False)["sha256"] != seed["sha256"]):
            raise StorageBlocked("缓存再生种子缺失或内容变化，保留原缓存。")
        return origin

    def prepare_base(self, state, project, name, turn):
        origin = local_directory(str(project / relative(name)))
        if not origin.is_relative_to(project):
            raise StorageBlocked("基础资源必须属于当前输入工程。")
        contents = copy_inputs(origin, origin, {"exclude": []}, copies=False)
        info = {"sha256": contents["sha256"], "path": name, "role": "test"}
        key = fingerprint([state["work_binding"]["root"], str(project), info])
        row = self.checkout(state, "base", key, turn, info)
        try:
            if row.get("payload_identity"):
                payload = self.payload(row)
                actual = copy_inputs(payload, payload, {"exclude": []}, copies=False)
            else:
                payload = self.object_path(row) / "payload"
                actual = copy_inputs(origin, payload, {"exclude": []})
            if actual["sha256"] != contents["sha256"]:
                raise StorageBlocked("基础环境内容不匹配，禁止作为当前候选输入。")
            return self.update(row["id"], state="IN_USE", payload_identity=identity(payload), inputs=actual,
                               reuse=row["reuse"] + int(bool(row.get("payload_identity"))))
        except (OSError, ValueError):
            self.update(row["id"], state="HELD", guard="ownership", note="基础环境未能核验。")
            raise

    def payload(self, row):
        payload = self.object_path(row) / "payload"
        if row.get("payload_identity") != identity(payload):
            raise StorageBlocked("工作资源内容目录身份已改变。")
        return payload

    def allocate(self, state, kind, key, turn, facts=None):
        root = self.root_for(state)
        ident = uuid4().hex
        with self.rows(write=True) as rows:
            path = root / "objects" / ident
            path.mkdir()
            row = {"id": ident, "root": str(root), "root_identity": identity(root), "identity": identity(path),
                   "kind": kind, "key": key, "project": state["project"], "workspace": state["workspace"],
                   "run": state["id"], "turn": turn, "state": "PREPARING", "used_at": time(),
                   "reuse": 0, "release": 0, "retained": False, "facts": facts,
                   "rebuild": {"source": state["workspace"], "profile": state["work_binding"]["profile"]}}
            rows[ident] = row
        return row

    def update(self, ident, **changes):
        with self.rows(write=True) as rows:
            rows[ident].update(changes)
            return rows[ident].copy()

    def read(self, ident):
        return read_json(self.index, {}).get(ident)

    def volumes(self, roots):
        result = {}
        for root in roots:
            volume = Path(root).anchor
            if not volume or volume in result:
                continue
            try:
                usage = shutil.disk_usage(volume)
                result[volume] = {"free": usage.free, "total": usage.total}
            except OSError:
                result[volume] = {"free": None, "total": None}
        return result

    def admission(self, state, *, estimate=False):
        root = self.root_for(state)
        limit = self.settings()["minimum_mib"] * MIB
        need = state["work_binding"]["profile"]["estimate_mib"] * MIB if estimate else 0
        system = os.environ.get("SystemRoot", str(self.journal.root))

        def missing_space():
            for volume, result in self.volumes([root, self.journal.root, system]).items():
                free = result["free"]
                required = limit + (need if volume == root.anchor else 0)
                if free is None or free < required:
                    return volume, free, required
            return None

        blocked = missing_space()
        if blocked and self.settings()["auto_reclaim"]:
            self.request_sweep(volume=blocked[0])
            if blocked[1] is not None:
                deadline = monotonic() + 1
                while blocked and monotonic() < deadline:
                    sleep(.05)
                    blocked = missing_space()
        if blocked:
            volume, free, required = blocked
            raise StorageBlocked(f"存储待恢复。卷 {volume} 可用 {free if free is not None else '未知'} 字节，"
                                 f"计划保留与预计需要 {required} 字节。没有足够可安全释放的资源。")

    def project_copy(self, state, project):
        self.admission(state, estimate=True)
        row = self.allocate(state, "workspace", state["id"], None)
        payload = self.object_path(row) / "payload"
        try:
            inputs = copy_inputs(project, payload, state["work_binding"]["profile"])
            self.update(row["id"], state="PINNED", payload_identity=identity(payload), inputs=inputs,
                        workspace=str(payload))
        except (OSError, ValueError):
            self.update(row["id"], state="HELD", note="副本未完成，未登记为可执行。")
            raise
        return row["id"], payload, inputs

    def trusted_workspace(self, state):
        self.root_for(state)
        row = self.read(state.get("workspace_resource"))
        if (not row or row["kind"] != "workspace" or row["run"] != state["id"]
                or row["project"] != state["project"] or row["state"] != "PINNED"):
            raise StorageBlocked("隔离副本不属于此 Run。")
        return self.payload(row)

    def reusable(self, row, state):
        if row["run"] == state["id"]:
            return not state.get("pending")
        try:
            previous = self.journal.read(row["run"])
            from .delivery import Deliveries
            return (previous["status"] == "COMPLETED" and not previous.get("pending")
                    and Deliveries(self.journal, None, None).status(previous)["status"] == "ready")
        except (OSError, ValueError):
            return False

    def checkout(self, state, kind, key, turn, facts=None, *, reuse=True):
        if reuse:
            with self.rows(write=True) as rows:
                for row in rows.values():
                    if (row["kind"] == kind and row["key"] == key and row["state"] == "AVAILABLE"
                            and not row["retained"] and not row.get("release_intent") and not row.get("slot_intent")
                            and row.get("reset_after", 0) <= time()
                            and self.reusable(row, state)):
                        try:
                            self.payload(row)
                        except (StorageBlocked, OSError):
                            row.update(state="HELD", note="可复用目录身份不符。")
                            continue
                        row.update(state="PREPARING", run=state["id"], turn=turn, used_at=time())
                        return row.copy()
        return self.allocate(state, kind, key, turn, facts)

    @staticmethod
    def check_test_entry(state):
        if (state.get("work_binding") or {}).get("slot"):
            raise StorageBlocked("此 Run 绑定旧共享槽，请用原版本完成该 Run，保留已有记录。")
        if os.path.lexists(Path(state["project"]) / ".aidw-test-slot.json"):
            raise StorageBlocked("测试入口声明使用旧共享槽。迁移入口后撤下该声明，再运行测试。")

    def prepare(self, state, stage, turn):
        if stage == "test":
            self.check_test_entry(state)
        self.request_sweep()
        profile = state["work_binding"]["profile"]
        project = Path(state["workspace"])
        self.admission(state, estimate=True)
        cache_facts = cache_identity(profile, project, stage)
        scope = [state["work_binding"]["root"], state["project"], str(project), stage, cache_facts]
        roles = {}
        try:
            if cache_facts:
                cache = self.checkout(state, "cache", fingerprint(scope), turn, cache_facts)
                roles["cache"] = cache["id"]
                payload = self.object_path(cache) / "payload"
                if not cache.get("payload_identity"):
                    if seed := cache_facts.get("seed"):
                        origin = self.verify_seed(seed)
                        if copy_inputs(origin, payload, {"exclude": []}, ignore_git=False)["sha256"] != seed["sha256"]:
                            raise StorageBlocked("缓存种子复制期间内容变化。")
                    else:
                        payload.mkdir()
                self.update(cache["id"], state="IN_USE", payload_identity=identity(payload),
                            reuse=cache["reuse"] + int(bool(cache.get("payload_identity"))))
            if stage == "test":
                mode = profile["test"]
                base_path = profile.get("base")
                if mode == "base":
                    base = self.prepare_base(state, project, base_path, turn)
                    roles["base"] = base["id"]
                key = fingerprint([scope, profile])
                test = self.checkout(state, "test", key, turn, reuse=mode in {"reuse", "base"})
                roles["main"] = test["id"]
                if test.get("payload_identity"):
                    try:
                        previous = self.payload(test)
                        self.check_evidence(test)
                        remove_tree(previous)
                    except (OSError, ValueError) as error:
                        attempts = test.get("reset_failures", 0) + 1
                        delayed = isinstance(error, PermissionError) and attempts < 3
                        self.update(test["id"], state="AVAILABLE" if delayed else "HELD",
                                    guard=None if delayed else "ownership",
                                    reset_failures=attempts, reset_after=time() + 6 if delayed else 0,
                                    note=(f"重置时短期不可访问（Windows {getattr(error, 'winerror', None)}），稍后复查。"
                                          if delayed else f"旧实例无法安全重置（{type(error).__name__}）。"))
                        test = self.allocate(state, "test", key, turn)
                        roles["main"] = test["id"]
                payload = self.object_path(test) / "payload"
                if mode == "manual":
                    payload.mkdir()
                    inputs = {"policy": "worker_selected"}
                else:
                    exclusions = list(profile["exclude"])
                    if base_path:
                        exclusions.append({"path": base_path, "reason": "只读基础环境单独租用"})
                    if seed_path := (profile.get("cache") or {}).get("seed"):
                        exclusions.append({"path": seed_path, "reason": "原生缓存种子单独使用"})
                    inputs = copy_inputs(project, payload, profile | {"exclude": exclusions})
                self.update(test["id"], state="IN_USE", payload_identity=identity(payload), inputs=inputs,
                            reuse=test["reuse"] + int(bool(test.get("payload_identity"))), reset_failures=0,
                            reset_after=0,
                            candidate={"turn": turn, "inputs": inputs.get("sha256"),
                                       "revision": state.get("plan_revision", 0)}, mode=mode)
            temp = self.allocate(state, "temp", state["id"], turn)
            roles["temp" if stage == "test" else "main"] = temp["id"]
            directory = self.object_path(temp) / "payload"
            directory.mkdir()
            self.update(temp["id"], state="IN_USE", payload_identity=identity(directory))
        except (OSError, ValueError):
            for ident in roles.values():
                self.update(ident, state="HELD", guard="preparation_interrupted", note="准备未完成，保留现场。")
            raise
        return roles

    def worker_paths(self, state, stage, roles=None):
        if stage not in {"develop", "test"} or not state.get("work_binding"):
            return None
        roles = roles if roles is not None else (state.get("work_roles") or {}).get(stage)
        if not roles:
            return None
        self.root_for(state)
        rows = read_json(self.index, {})
        main = rows.get(roles["main"])
        kind = "test" if stage == "test" else "temp"
        if (not main or main["kind"] != kind or main["run"] != state["id"]
                or main["workspace"] != state["workspace"] or main["state"] in {"RELEASED", "RELEASING"}):
            return None
        payload = self.payload(main)
        cwd = payload if stage == "test" else Path(state["workspace"])
        temporary = payload
        if stage == "test":
            disposable = rows.get(roles.get("temp"))
            if disposable is None and "temp" not in roles:
                # Read back a previously bound candidate of the same format.
                temporary = payload / ".aidw-temp"
                identity(temporary)
            elif (not disposable or disposable["kind"] != "temp" or disposable["run"] != state["id"]
                  or disposable["turn"] != main["turn"]):
                raise StorageBlocked("Tester 临时区与测试实例的尝试不匹配。")
            elif disposable["state"] in {"RELEASED", "RELEASING"}:
                return None
            else:
                temporary = self.payload(disposable)
        writable = [temporary] if temporary != cwd else []
        env = {"AIDW_TEST_ROOT": str(payload)} if stage == "test" else {}
        base = rows.get(roles.get("base"))
        if base:
            if (base["kind"] != "base" or base["run"] != state["id"] or base["turn"] != main["turn"]
                    or base["state"] in {"RELEASED", "RELEASING"}):
                raise StorageBlocked("只读基础环境与当前测试租用不匹配。")
            env["AIDW_TEST_BASE"] = str(self.payload(base))
        cache = rows.get(roles.get("cache"))
        if cache:
            if (cache["kind"] != "cache" or cache["state"] in {"RELEASED", "RELEASING"}
                    or cache["run"] != state["id"] or cache["facts"]["role"] != stage
                    or cache["workspace"] != state["workspace"]):
                raise StorageBlocked("依赖缓存不属于此工种。")
            cache_path = self.payload(cache)
            env[ADAPTERS[cache["facts"]["tool"]]] = str(cache_path)
            if cache["facts"]["tool"] == "nuget":
                env.update(DOTNET_CLI_HOME=str(temporary), DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1",
                           DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1")
            if cache["facts"]["tool"] == "gradle" and cache["facts"].get("jvm_perf_data") is False:
                existing = os.environ.get("JAVA_TOOL_OPTIONS", "")
                env["JAVA_TOOL_OPTIONS"] = (existing + " -XX:-UsePerfData").strip()
            writable.append(cache_path)
        return cwd, temporary, tuple(writable), env

    def worker_facts(self, roles):
        rows = read_json(self.index, {})
        return {name: {key: rows[ident].get(key) for key in ("id", "kind", "inputs", "candidate", "facts", "reuse")}
                for name, ident in roles.items()}

    def retain(self, ident, value):
        if type(value) is not bool:
            raise StorageBlocked("资源保留参数无效。")
        with self.rows(write=True) as rows:
            if not isinstance(ident, str) or ident not in rows or rows[ident]["state"] in {"RELEASED", "RELEASING"}:
                raise StorageBlocked("资源未登记或已释放。")
            if not value and rows[ident].get("slot_intent"):
                raise StorageBlocked("该现场有持久交接凭据，不能通过普通取消固定操作解除保护。")
            rows[ident]["retained"] = value
        self.request_sweep()

    def scan(self):
        with self.scan_guard:
            if self.scanner and self.scanner.is_alive():
                return self.scan_state
            self.scan_stop.clear()
            self.scan_state = {"status": "running", "at": time()}
            self.scanner = Thread(target=self._scan, name="aidw-storage-scan", daemon=True)
            self.scanner.start()
            return self.scan_state

    def _scan(self):
        measurements, seen = {}, set()
        try:
            rows = [row for row in read_json(self.index, {}).values() if row["state"] != "RELEASED"]
            for row in rows[-150:]:
                if self.scan_stop.is_set():
                    break
                try:
                    values = measure(self.object_path(row), max_entries=5000, seconds=0.6,
                                     stop=self.scan_stop.is_set, seen=seen)
                except (OSError, ValueError):
                    values = {"complete": False, "at": time(), "skipped": 1}
                prior = self.last_scan.get("measurements", {}).get(row["id"], {})
                if prior.get("complete") and values["complete"]:
                    values["growth"] = values["allocated_lower_bound"] - prior["allocated_lower_bound"]
                measurements[row["id"]] = values
            self.scan_state = {"status": "cancelled" if self.scan_stop.is_set() else "finished",
                               "at": time(), "measurements": measurements,
                               "sampled": len(measurements), "total": len(rows)}
            if self.scan_state["status"] == "finished":
                self.last_scan = self.scan_state
                write_json(self.scan_record, self.scan_state)
        except (OSError, ValueError):
            self.scan_state = {"status": "error", "at": time(), "measurements": measurements}

    def overview(self):
        rows = list(read_json(self.index, {}).values())
        settings = self.settings()
        roots = [self.journal.root, settings["root"], os.environ.get("SystemRoot", ""),
                 *(row["root"] for row in rows if row["state"] != "RELEASED")]
        return {"settings": settings, "metadata_root": str(self.journal.root), "volumes": self.volumes(roots),
                "legacy": "历史工作目录和外部工程输出按原位置保留。本页统计登记资源。",
                "resources": [{key: row.get(key) for key in ("id", "root", "kind", "project", "run", "turn",
                      "state", "used_at", "note", "retained", "reuse", "release", "evidence", "measured",
                      "volume_free_delta", "guard", "retry_at", "retry_count", "resolution","slot_status","slot_receipt")}
                      for row in rows[-250:]], "scan": self.scan_state}
