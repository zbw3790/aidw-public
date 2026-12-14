"""Use the same run and project operations from CLI and the local workbench."""
from collections import deque
from contextlib import contextmanager
import json
from pathlib import Path
from threading import Lock
from time import monotonic

from .catalog import CatalogError, list_models
from .attachments import Attachments, references
from .client import ClientResolver
from .delivery import Deliveries
from .discussion import Discussions
from .journal import Journal, RunError, project_key
from . import network, recovery, signals
from .knowledge import Knowledge, history_material
from .native import NativeCodex
from .plans import check_text
from .runtime import build
from .settings import DEFAULTS, ROLE_NAMES, turn_limit, read_json, role_options, validate, write_json
from .stage_packages import sources as stage_sources
from .usage import breakdown, discussion_rows, run_rows
from .workflow import ROLES, drive, sync_skills, work_root
from .skills import Skills


def ignore(_):
    pass


class Service:
    def __init__(self, root, executable=None, worker_factory=NativeCodex, catalog_reader=list_models):
        self.journal = Journal(root)
        self.executable = executable
        self.worker_factory = worker_factory
        self.clients = ClientResolver(executable)
        self.catalog_reader = catalog_reader
        self.catalog_cache = {}
        self.catalog_lock = Lock()
        self.active_workers = 0
        self.settings_path = self.journal.root / "settings-v2.json"
        self.legacy_settings_path = self.journal.root / "settings.json"
        self.discussions = Discussions(self)
        self.knowledge = Knowledge(self.journal)
        self.attachments = Attachments(self.journal)
        self.deliveries = Deliveries(self.journal, self.knowledge, self.attachments)
        self.skills = Skills(self.journal)

    def cli(self):
        with self.catalog_lock:
            return self.clients.select().path

    def project_path(self, value):
        if not isinstance(value, (str, Path)) or not str(value).strip():
            raise RunError("请选择一个已有工程目录。")
        project = Path(value).expanduser().resolve(strict=True)
        if (not project.is_dir() or self.journal.root.is_relative_to(project)
                or project.is_relative_to(self.journal.root) or self.journal.workspaces.conflicts(project)):
            raise RunError("请选择与协调器运行数据目录分开的工程目录。")
        return project

    def settings(self):
        current = read_json(self.settings_path, None)
        if current is None and self.settings_path.exists():
            raise RunError("无法读取日常设置，请检查 settings-v2.json。")
        if current is not None:
            return current | {"options": validate(current["options"], allow_incomplete=True)}
        if not self.legacy_settings_path.exists():
            return {"options": DEFAULTS.copy(), "projects": []}
        with self.journal.project(self.legacy_settings_path, wait=True):
            return self._read_settings()

    def _read_settings(self):
        current = read_json(self.settings_path, None)
        if current is not None:
            return current
        legacy = read_json(self.legacy_settings_path, None)
        if legacy is None:
            if self.legacy_settings_path.exists():
                raise RunError("旧设置内容无效。")
            return {"options": DEFAULTS.copy(), "projects": []}
        options = validate(legacy["presets"][legacy["active"]], allow_incomplete=True)
        # Before r03 there was no separate discussion selection.
        if "discussion" not in options and options.get("roles"):
            options["discussion"] = options["roles"]["Planner"] | {"enabled": True}
        current = {"options": options, "projects": legacy["projects"]}
        write_json(self.settings_path, current)
        return current

    def save_settings(self, options):
        options = validate(options, allow_incomplete=True)
        if not {"roles", "discussion"} <= options.keys():
            raise RunError("请提供六个角色的设置。")
        with self.journal.project(self.legacy_settings_path, wait=True):
            settings = self._read_settings()
            settings["options"] = options
            write_json(self.settings_path, settings)
            self.journal.events.emit("service", "settings.saved", data={"options": options})
            return settings

    def register(self, path):
        project = self.project_path(path)
        if any(Path(path) == project for path in self.settings()["projects"]):
            return project
        with self.journal.project(project), self.journal.project(self.legacy_settings_path, wait=True):
            settings = self._read_settings()
            settings["projects"] = [str(project), *(item for item in settings["projects"] if Path(item) != project)]
            write_json(self.settings_path, settings)
            self.journal.events.emit("service", "project.registered", state={"project": str(project)})
        return project

    def registration(self, value):
        if not isinstance(value, str) or not value.strip():
            raise RunError("请选择已登记的工程。")
        # Match the original absolute key even if the directory moved or is inaccessible.
        requested = Path(value)
        for item in self.settings()["projects"]:
            path = Path(item)
            if path == requested and path.is_absolute():
                return path
        raise RunError("该工程不在已登记列表中。")

    def remove_project(self, project):
        with self.journal.project(project):
            self.require_settled(project)
            with self.journal.project(self.legacy_settings_path, wait=True):
                settings = self._read_settings()
                settings["projects"] = [item for item in settings["projects"] if Path(item) != project]
                write_json(self.settings_path, settings)
            self.journal.events.emit("service", "project.removed", state={"project": str(project)})
            return settings["projects"]

    def require_settled(self, project):
        for state in self.journal.runs(project, strict=True):
            if state["status"] != "COMPLETED" or state.get("pending"):
                raise RunError(f"工程还有未结运行 {state['id'][:8]}（{state['status']}）。请在开发记录中打开原运行。")

    def previous_stage(self, project, chosen=None):
        if chosen == "":
            return None, None
        if chosen is None:
            state = next((row for row in self.journal.runs(project) if row["status"] == "COMPLETED"
                          and not row.get("pending")), None)
        else:
            state = self.journal.read(chosen)
            if Path(state["project"]) != project or state["status"] != "COMPLETED" or state.get("pending"):
                raise RunError("前序必须是同一工程已完成的运行。")
        if not state:
            return None, None
        status = self.deliveries.status(state)
        readable = False
        try:
            with self.deliveries.open(state) as stream:
                readable = stream is not None
        except (OSError, ValueError):
            pass
        final = state.get("results", {}).get("accept") or {}
        folder = self.journal.location(state["id"])
        reference = {"id": state["id"], "source": "explicit" if chosen else "latest_completed",
                     "status": "COMPLETED", "external_acceptance": "unverified",
                     "isolated": state["isolated"], "workspace": state["workspace"],
                     "source_workspace": state["project"],
                     "ledger": str(folder / "run.json"),
                     "plan": str(folder / "PLAN.md") if state.get("plan_document") else None,
                     "plan_update_index": str(folder / "plan-updates") if state.get("plan_updates") else None,
                     "delivery": {"path": str(folder / "delivery" / "stage-delivery.zip"),
                                  "status": status["status"], "readable": readable},
                     "summary": str(final.get("summary") or state.get("note") or "")[:1600]}
        previous = state["options"]
        roles = validate(previous,allow_incomplete=True).get("roles")
        if roles is None and previous.get("model"):
            roles = {role: {key: role_options(previous, role)[key]
                            for key in ("model", "effort", "enabled", "timeout")} for role in ROLE_NAMES}
        return reference, {"roles": roles}

    def project(self, value):
        project = self.project_path(value)
        runs = self.journal.runs(project)[:100]
        return {"path": str(project), "name": project.name, "context": project_context(project),
                "discussions": self.discussions.listing(project),
                "runs": [{"id": run["id"], "task": run["task"].splitlines()[0][:160],
                          "status": run["status"], "created_at": run["created_at"]} for run in runs]}

    def project_usage(self, project):
        runs, calls = [], []
        for run in self.journal.runs(project):
            rows = run_rows(run)
            runs.append({"id": run["id"], **breakdown(rows)})
            calls.extend(rows)
        discussions = []
        for item in self.discussions.listing(project):
            discussions.extend(discussion_rows(self.discussions.read(project, item["id"])))
        return {"backend": breakdown(calls), "discussion": breakdown(discussions), "runs": runs}

    def start(self, path, task, options, isolated=False, *, ident=None, plan=False, notify=ignore, started=ignore,
              should_stop=lambda: False, preceding=None, discussion=None, require_registration=False):
        project = self.project_path(path)
        check_text(task, "PLAN.md" if plan else "任务")
        if isinstance(options, dict) and "turns" not in options:
            options = options | {"turns": self.settings()["options"]["turns"]}
        options = validate(options)
        options.pop("discussion", None)
        if type(isolated) is not bool or type(plan) is not bool:
            raise RunError("运行选项无效。")
        def existing():
            if not ident or not (self.journal.location(ident) / "run.json").exists():
                return None
            state = self.journal.read(ident)
            if (Path(state["project"]) != project or state["task"] != task or state["isolated"] != isolated
                    or bool(state.get("plan_document")) != plan
                    or (preceding == "" and state.get("preceding_stage"))
                    or (preceding not in (None, "") and (state.get("preceding_stage") or {}).get("id") != preceding)
                    or state.get("source_discussion") != discussion):
                raise RunError("此提交编号已经用于其他任务。")
            started(state)
            return state

        if state := existing():
            return state
        with self.journal.project(project):
            if state := existing():
                return state
            if require_registration:
                self.registration(str(project))
            self.require_settled(project)
            previous, _ = self.previous_stage(project, preceding)
            if discussion:
                self.discussions.read(project, discussion)
            with self.prepare_worker(project, options.get("roles")) as worker:
                materials = self.attachments.bind(project, references(task))
                origins = stage_sources(self.attachments, project, materials)
                metadata = {}
                if preceding == "" or previous:
                    metadata["preceding_stage"] = previous
                if discussion:
                    metadata["source_discussion"] = discussion
                if materials:
                    metadata["attachment_materials"] = materials
                if origins:
                    metadata["stage_sources"] = origins
                state = self.journal.new(project, task, options, isolated, ident, plan=plan, adaptive=True, metadata=metadata)
                workspace = Path(state["workspace"])
                context = {"工程根目录": str(project), "本次实际工作区": str(workspace), "隔离副本": isolated,
                           "当前工程知识": self.knowledge.material(workspace),
                           "同工程近期讨论（历史材料）": self.discussions.context(project),
                           "历史运行与证据（核对当前工程后按需复用）": history_material(self.journal, project, state["id"])}
                if isolated:
                    parent = self.knowledge.material(project)
                    context["源工程有效知识（工作副本结果不会回写）"] = {
                        key: parent[key] for key in ("项目知识增量", "用户项目笔记", "其余知识原件", "知识读取问题")}
                state["project_context"] = context
                return self.drive_stage(state, worker, notify, started, should_stop)

    def resume(self, ident, update, *, notify=ignore, started=ignore, should_stop=lambda: False):
        project = work_root(self.journal, self.journal.read(ident))
        with self.journal.project(project):
            state = self.journal.read(ident)
            work_root(self.journal, state)
            if state["status"] == "COMPLETED":
                started(state)
                return state
            prior_options = state["options"]
            changed = update(prior_options.copy())
            if isinstance(changed, dict) and "turns" not in changed:
                changed = changed | {"turns": turn_limit(prior_options)}
            options = validate(changed, turns=signals.spent(state), repairs=state["repairs"])
            if "network" in prior_options:
                options["network"] = prior_options["network"]
            state["options"] = options
            state["options"].pop("discussion", None)
            with self.prepare_worker(project, options.get("roles") if options!=prior_options or self.executable else None, run=state) as worker:
                fault = recovery.active_fault(state)
                client = self.worker_client(worker)
                related = state.get("pause_source") in {"execution", "planner", "repeated_environment"}
                if fault and related and not state.get("pending") and not should_stop() and not recovery.resolution(
                        fault, recovery.expected_scope(self.journal, state, fault["role"], client)):
                    probe = self.verify_fault(state, fault, worker, should_stop)
                    if probe["status"] != "verified":
                        if (fault["category"] in recovery.NETWORK and not fault.get("planner_recheck")
                                and fault["repeat"] < 2 and "progress" in state and not should_stop()):
                            fault["planner_recheck"] = True
                            self.store_fault(state, fault)
                            state.update(stage="plan", note="具体故障未验证，交 Planner 核对现有成果与可行替代路径。")
                        else:
                            state["note"] = "同角色复验尚未确认恢复。请在系统诊断查看原故障及复验，然后继续原 Run。"
                            self.journal.save(state)
                            self.archive_pause(state)
                            started(state)
                            return state
                state = self.drive_stage(state, worker, notify, started, should_stop)
            started(state)
            return state

    def drive_stage(self, state, worker, notify, started, should_stop):
        client=getattr(worker,"client",None)
        if client and hasattr(client,"identity"):
            client.check()
            new=client.identity()
            if state.get("cli_binding")!=new:
                state.setdefault("cli_events",[]).append(dict(before_turn=state["turns"]+1,client=new,
                    reason="explicit" if self.clients.explicit else "verified_resume" if state["turns"] else "initial"))
                state["cli_binding"]=new
        state["stage_delivery"] = True
        state = drive(self.journal, state, worker, notify, started, should_stop,
                      network_context=lambda: self.network_context(Path(state["project"]), state,
                                                                  client=self.worker_client(worker)),
                      fault_probe=lambda fault, stop: self.verify_fault(state, fault, worker, stop))
        if state["status"] == "COMPLETED":
            try:
                # drive has released its short handoff lock. The project lock
                # still covers this capture and the preceding knowledge sync.
                delivery = self.deliveries.generate(state, historical=False)
                self.journal.events.emit("delivery", "stage.delivered", state=state, data=delivery)
                if state.get("work_binding"):
                    self.journal.workspaces.request_sweep()
            except (OSError, ValueError) as error:
                # Even an unavailable delivery directory never changes the
                # committed engineering verdict. Its endpoint can retry later.
                self.journal.events.emit("delivery", "stage.delivery_failed", state=state, level="WARNING",
                                         data={"error": str(error)})
        elif state["status"] == "PAUSED":
            self.archive_pause(state)
        return state

    def archive_pause(self, state):
        if state.get("pause_source") in {"stop", "checkpoint", "turn_budget"}:
            return
        if not state.get("recovery") and state.get("pause_source") not in {
                "execution", "unverified_exit", "proposal_exhausted", "acceptance_cleanup", "repeated_environment"}:
            return
        try:
            self.journal.events.archive(state, automatic=True, system=build(), recovery=self.recovery_context(state))
        except (OSError, ValueError) as error:
            self.journal.events.emit("diagnostics", "bundle.failed", state=state, level="ERROR",
                                     data={"error": str(error)})

    def worker_client(self, worker):
        return getattr(worker, "client", None) or self.clients.selected

    def recovery_context(self, state, client=None):
        return recovery.context(state, self.journal, client or self.clients.selected) if state else None

    def verify_fault(self, state, fault, worker, stop):
        client = self.worker_client(worker)
        scope = recovery.expected_scope(self.journal, state, fault["role"], client)
        target = fault.get("target")
        if fault.get("endpoint_required", fault["category"] in recovery.NETWORK) and not target:
            result = {"status": "target_unconfirmed"}
        else:
            try:
                result = self.check_network(state["project"], state["id"], None, fault["role"], None, stop,
                                            target=target, target_method=fault.get("target_method"), recovery_scope=True)
            except (OSError, ValueError) as error:
                result = {"status": "probe_unavailable", "error": type(error).__name__}
        return self.record_probe(state, fault, result, scope)

    @staticmethod
    def store_fault(state, fault):
        state["recovery"]["faults"][f'{fault["role"]}.{fault["category"]}'] = fault
        state["recovery"]["current"] = fault

    def record_probe(self, state, fault, result, scope):
        probe = recovery.set_probe(fault, result, scope)
        if recovery.resolution(fault,scope):
            for b in state.get("blocks",{}).values():
                if b["event"] and b["event"]==fault.get("event") and b["stage"]==fault["role"]:
                    b["resolved_at"]=probe["at"]
        self.store_fault(state, fault)
        self.journal.save(state)
        self.journal.events.emit("recovery", "fault.rechecked", state=state,
            level="INFO" if probe["status"] == "verified" else "WARNING", data={"fault": fault["id"], "probe": probe})
        return probe

    def check_and_record(self, project, ident, stage, extra, stop):
        root, state, _ = self.network_scope(project, ident)
        with self.journal.project(root):
            if state:
                state = self.journal.read(state["id"])
            with self.catalog_lock:
                client = self.clients.select()
            scope = recovery.expected_scope(self.journal, state, stage, client) if state else None
            result = self.check_network(root, ident, None, stage, extra, stop)
            if state and state["status"] == "PAUSED" and not state.get("pending"):
                fault = recovery.active_fault(state)
                if fault and stage == network.role_stage(fault["role"]) and recovery.probe_covers_fault(fault, result):
                    self.record_probe(state, fault, result, scope)
            return result

    def attach_recovery(self, project, ident, fault_id, role, report):
        project, state, _ = self.network_scope(project, ident)
        if state is None:
            raise RunError("恢复证据必须关联原 Run。")
        check_text(report, "恢复报告", 4000)
        with self.journal.project(project):
            state = self.journal.read(ident)
            if state["status"] != "PAUSED" or state.get("pending"):
                raise RunError("恢复证据只能登记在没有待结算回合的暂停 Run。")
            fault = recovery.active_fault(state)
            if not fault or fault_id != fault["id"] or role != fault["role"]:
                raise RunError("恢复证据与该 Run 的当前故障或角色不符。")
            from time import time
            from .telemetry import scrub

            fault["report"] = {"source": "external_report", "at": time(), "text": scrub(report, 4000),
                               "verification": "unverified"}
            state["recovery"]["faults"][f'{role}.{fault["category"]}'] = fault
            self.journal.save(state)
            self.journal.events.emit("recovery", "report.attached", state=state,
                                     data={"fault": fault_id, "role": role, **fault["report"]}, origin="external")
            return fault

    def network_scope(self, project, ident):
        project = self.project_path(project)
        state = self.stage_delivery(project, ident) if ident else None
        if state:
            work_root(self.journal, state)
        workspace = Path(state["workspace"]) if state else project
        return project, state, workspace

    def skill_view(self, path, run, skill=None):
        project = self.registration(path)
        _, state, workspace = self.network_scope(project, run)
        if skill:
            return self.skills.detail(workspace, skill)
        return self.skills.list(workspace, isolated=bool(state and state["isolated"]))

    def skill_change(self, data):
        project = self.registration(data.get("path"))
        _, state, workspace = self.network_scope(project, data.get("id"))
        if data.get("action") == "resync":
            if not state or state["status"] == "RUNNING" or state.get("pending"):
                raise RunError("请在没有在途工种的原运行检查点补存。")
            with self.journal.project(project):
                current = self.journal.read(state["id"])
                if current["status"] == "RUNNING" or current.get("pending"):
                    raise RunError("原运行已进入执行，暂不补存。")
                sync_skills(self.journal, current)
                if current.get("skills_issue"):
                    raise RunError(current["skills_issue"])
        else:
            self.skills.change(workspace, data.get("skill"), data.get("etag"), data.get("action"),
                               data.get("body"), isolated=bool(state and state["isolated"]))
        return self.skills.list(workspace, isolated=bool(state and state["isolated"]))

    def network_record(self, project, state, choice, stage):
        ident = state["id"] if state else "project"
        return self.journal.root / "network-checks" / project_key(project) / f"{ident}.{choice}.{stage}.json"

    def network_context(self, project, state, choice=None, *, client=None):
        choice = "default"
        rows = {}
        for stage in network.ROLES:
            try:
                result = read_json(self.network_record(project, state, choice, stage), None)
            except (OSError, ValueError):
                result = None
            if isinstance(result, dict):
                rows[stage] = result
        actual = {}
        if state:
            history = state.get("history", [])
            if state.get("pending"):
                history = [*history, state["pending"]]
            for obs in reversed(state.get("observations",[])):
                if proof := obs.get("model",{}).get("network"):
                    actual["observer"]={**proof,"observation":obs["id"]}
                    break
            for row in reversed(history):
                proof = (row.get("model") or {}).get("network")
                if isinstance(proof, dict):
                    actual.setdefault(row["stage"], {**proof, "turn": row["turn"]})
        return {"requested": choice, "last_checks": rows, "actual_roles": actual,
                "read_only_roles": ["Planner", "Reviewer", "Discussion", "Observer"],
                "historical_request": state["options"].get("network") if state else None,
                "recovery": self.recovery_context(state, client)}

    def check_network(self, project, ident, choice, stage, extra, stop, *, target=None, target_method=None, recovery_scope=False):
        stage = network.role_stage(stage)
        if stage not in network.ROLES:
            raise RunError("请选择六个有效角色之一。")
        project, state, workspace = self.network_scope(project, ident)
        choice = "default"
        urls = ([target] if target else [*network.DEFAULT_URLS, extra] if extra else network.DEFAULT_URLS)
        network.validate_urls(urls)
        directory = self.journal.location(ident) if ident else None
        managed = self.journal.workspaces.worker_paths(state, stage) if state else None
        if recovery_scope and state and state.get("work_binding") and stage in network.WRITE_STAGES and managed is None:
            raise RunError("尚无可核验的原工种工作资源，不能用旧路径进行恢复复验。")
        role_workspace = directory / "test-work" if directory and stage == "test" else workspace
        reference = self.journal.root / "network-checks" / project_key(project)
        reference.mkdir(parents=True, exist_ok=True)
        with self.catalog_lock:
            client = self.clients.select()
            client.check()
            self.active_workers += 1
        try:
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(prefix="network-", dir=reference) as probe:
                fixture = Path(probe)
                if managed is not None:
                    role_workspace, env, roots = network.role_environment(stage, workspace, directory, managed=managed)
                    scope = "所选 Run 实际绑定的工种环境"
                elif recovery_scope and directory:
                    role_workspace, env, roots = network.role_environment(stage, workspace, directory, create=True)
                    scope = "所选 Run 的实际角色工作目录"
                elif stage == "test" and (directory is None or not role_workspace.is_dir()):
                    role_workspace, env, roots = network.role_environment(stage, workspace, fixture, create=True)
                    scope = "隔离 Tester 目录，工程信任与运行中的 Tester 可能不同"
                else:
                    owner = directory if directory and stage == "test" else (
                        directory if directory and (directory / "developer-temp").is_dir() else fixture)
                    role_workspace, env, roots = network.role_environment(stage, workspace, owner,
                        create=owner == fixture)
                    scope = ("所选 Run 的实际工作目录" if state else "所选工程目录")
                    if stage == "develop" and owner == fixture:
                        scope += "，临时目录为诊断专用"
                canary = fixture / "restricted-check.tmp" if stage in network.WRITE_STAGES else None
                result = network.check(client.path, client.version, stage, role_workspace, choice, env, stop,
                                       urls=urls, extra_roots=roots, scope=scope, negative_file=canary, run=ident or None,
                                       required_method=target_method)
                client.check()
        finally:
            with self.catalog_lock:
                self.active_workers -= 1
        write_json(self.network_record(project, state, choice, stage), result)
        self.journal.events.emit("network", "native.probe", state=(state or {"project": str(project)}),
                                 data=result, level="INFO" if result.get("status") == "observed" else "WARNING")
        return result

    def stage_delivery(self, project, ident):
        project = self.project_path(project)
        state = self.journal.read(ident)
        if Path(state["project"]) != project:
            raise RunError("阶段交付属于另一个项目。")
        return state

    def stop(self, ident):
        return self.journal.request_stop(self.journal.read(ident))

    def pause(self, ident):
        return self.journal.request_pause(self.journal.read(ident))

    def status(self, ident):
        state = self.journal.read(ident)
        # A process crash can leave RUNNING on disk. A free project lock means resume is possible.
        if state["status"] == "RUNNING":
            try:
                with self.journal.project(Path(state["project"])):
                    state = self.journal.read(ident)
                    if state["status"] == "RUNNING":
                        state["recoverable_checkpoint"] = True
            except RunError:
                pass
            if state.get("session"):
                state["pause_requested"] = self.journal.stop_marker(state, "pause").exists()
        return state

    def catalog(self, path=None, *, refresh=True):
        project = self.project_path(path) if path else Path.cwd()
        with self.catalog_lock:
            previous = self.clients.selected
            client = self.clients.select(refresh=refresh and not self.active_workers)
            if client != previous:
                self.catalog_cache.clear()
            return self._catalog(project, client, refresh)

    def _catalog(self, project, client, refresh):
        client.check()
        key = (client, project)
        checked, result = self.catalog_cache.get(key, (0, None))
        if refresh or result is None or monotonic() - checked > 90:
            self.catalog_cache.pop(key, None)
            try:
                result = self.catalog_reader(client.path, project, cli_version=client.version)
            except CatalogError as error:
                raise CatalogError(f"{client.version} 目录读取失败，请核对官方 CLI 兼容性或使用 --codex。{error}") from error
            self.catalog_cache[key] = (monotonic(), result)
        return result

    @contextmanager
    def prepare_worker(self, project, roles=None, *, run=None):
        if self.worker_factory is not NativeCodex:
            yield self.worker_factory(self.executable or self.cli())
            return
        with self.catalog_lock:
            client = self.clients.for_run(run)
            directory = self._catalog(project, client, False)
            if not directory["account"]:
                raise RunError("Codex 尚未登录。请在本机终端使用官方 codex login，登录后继续。")
            if roles:
                available = {item["id"]: item["efforts"] for item in directory["models"]}
                for role, row in roles.items():
                    if row["enabled"] and row["effort"] not in available.get(row["model"], ()):
                        raise RunError(f"{role} 的模型或推理强度不可用。请刷新目录并重新选择。")
            self.active_workers += 1
        try:
            yield NativeCodex(client.path, client=client)
        finally:
            with self.catalog_lock:
                self.active_workers -= 1

    def activity(self, state):
        from .telemetry import scrub

        rows = deque(maxlen=75)
        directory = self.journal.location(state["id"])
        for turn in range(max(1, state["turns"] - 2), state["turns"] + 1):
            try:
                with (directory / f"turn-{turn}.jsonl").open("rb") as stream:
                    for line in stream:
                        try:
                            rows.append(scrub({"turn": turn, **json.loads(line)}, 1400))
                        except (TypeError, ValueError):
                            continue
            except OSError:
                continue
        return list(rows)


def project_context(project):
    for name in ("agent/context/INDEX.md", "AGENTS.md", "README.md"):
        try:
            path = project / name
            if not path.resolve().is_relative_to(project):
                continue
            with path.open("rb") as stream:
                data = stream.read(7001)
        except OSError:
            continue
        return {"path": name, "text": data[:7000].decode("utf-8-sig", "replace"), "truncated": len(data) > 7000}
    return {"path": None, "text": "", "truncated": False}
