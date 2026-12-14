"""Bounded maintenance of registered resources. Workflow checkpoints remain authoritative."""
import json
from pathlib import Path
from time import time
from uuid import uuid4

from .journal import lock, RunError
from .resource_tree import TreeCancelled, compatible_remaining, erase, inventory
from .settings import read_json, write_json
from .storage_measure import measure
from .winprocess import quiescent
from .workspace_inputs import StorageBlocked, copy_inputs, hash_file, identity, relative

RETRY_DELAYS = (2, 8, 30, 120)


class ResourceLifecycle:
    def collect_evidence(self, state, resource, turn):
        source = self.payload(resource) / ".aidw-evidence"
        if not source.exists() and not source.is_symlink():
            return None
        inventory(source, limit=512)
        stats = measure(source, max_entries=512, seconds=4)
        if not stats["complete"] or stats["logical"] > 16 * 1024 * 1024:
            raise StorageBlocked("测试证据超出自动归档范围，原现场保留。")
        destination = self.settlement_path(state["id"], turn, resource["id"]).with_suffix("")
        destination.parent.mkdir(exist_ok=True)
        if destination.exists():
            actual = copy_inputs(destination, destination, {"exclude": []}, copies=False)
            source_hash = copy_inputs(source, source, {"exclude": []}, copies=False)["sha256"]
            if actual["sha256"] != source_hash:
                raise StorageBlocked("已有归档和当前证据摘要不一致。")
            return actual | {"source": str(destination)}
        temporary = destination.with_name(destination.name + "-" + uuid4().hex + ".pending")
        files = copy_inputs(source, temporary, {"exclude": []})
        temporary.rename(destination)
        return files | {"source": str(destination)}

    def check_evidence(self, resource):
        evidence = resource.get("evidence")
        if not evidence:
            return
        folder = Path(evidence["source"])
        run_path = self.journal.location(resource.get("evidence_run") or resource["run"])
        if not folder.is_relative_to(run_path) or folder.resolve(strict=True) != folder:
            raise StorageBlocked("证据路径超出该 Run。")
        if copy_inputs(folder, folder, {"exclude": []}, copies=False)["sha256"] != evidence["sha256"]:
            raise StorageBlocked("受保护证据已变更。")

    def archive_replay_inputs(self, resource, proof):
        inputs = resource.get("inputs") or {}
        profile = resource["rebuild"]["profile"]
        recipe = profile.get("replay")
        if (not recipe or not proof or not inputs.get("sha256") or inputs["bytes"] > 16 * 1024 * 1024
                or inputs["files"] > 512 or profile.get("base") or profile.get("cache")):
            return None
        if not (Path(proof["source"]) / relative(recipe)).is_file():
            return None
        original = Path(resource["workspace"])
        destination = self.settlement_path(resource["run"], resource["turn"], resource["id"]).with_suffix(".inputs")
        if not destination.exists():
            # Check the exact bounded candidate before making a copy. Large or
            # externally composed candidates keep their original environment.
            plan = {"exclude": inputs["exclude"]}
            actual = copy_inputs(original, original, plan, copies=False, file_limit=512, byte_limit=16 * 1024 * 1024)
            if actual["sha256"] != inputs["sha256"]:
                return None
            temporary = destination.with_name(destination.name + "-" + uuid4().hex + ".pending")
            copied = copy_inputs(original, temporary, plan, file_limit=512, byte_limit=16 * 1024 * 1024)
            if copied["sha256"] != inputs["sha256"]:
                raise StorageBlocked("复现输入在归档期间变更，保留失败现场。")
            temporary.rename(destination)
        actual = copy_inputs(destination, destination, {"exclude": []}, copies=False,
                             file_limit=512, byte_limit=16 * 1024 * 1024)
        if actual["sha256"] != inputs["sha256"]:
            raise StorageBlocked("复现输入归档与失败候选不匹配。")
        return actual

    def settlement_path(self, run, turn, ident):
        if type(turn) is not int or not isinstance(ident, str) or not self.valid_id(ident):
            raise StorageBlocked("工作资源结算编号无效。")
        return self.journal.location(run) / "storage-evidence" / f"turn-{turn}-{ident}.json"

    def defer(self, resource, error, *, operation="release"):
        retries = resource.get("retry_count", 0)
        code = getattr(error, "winerror", None)
        if isinstance(error, OSError) and retries < len(RETRY_DELAYS):
            self.update(resource["id"], state="DEFERRED", guard="io", retry_operation=operation,
                        retry_count=retries + 1, retry_at=time() + RETRY_DELAYS[retries],
                        note=f"文件或设备暂时不可访问（{type(error).__name__}，{code}）。")
        else:
            self.update(resource["id"], state="HELD", guard="io_exhausted" if isinstance(error, OSError) else "ownership",
                        note=f"保护现场，需有新的可核实条件（{type(error).__name__}，{code}）。")

    def settled(self, state, row):
        trace = (row.get("model") or {}).get("lifecycle", {})
        trusted = (row.get("outcome") == "completed" and not state.get("pending")
                   and trace.get("job_empty_at") is not None and trace.get("main_exit_code") == 0
                   and trace.get("streams_drained_at") is not None and not trace.get("cleanup_action"))
        result = row.get("result", {})
        verdict = result.get("verdict")
        succeeded = verdict == "pass" or row.get("stage") == "develop" and verdict is None
        fault = (state.get("recovery") or {}).get("current") or {}
        for ident in row.get("work_resources", {}).values():
            resource = self.read(ident)
            if (not resource or resource["state"] not in {"IN_USE", "DEFERRED"} or resource["run"] != state["id"]
                    or resource["turn"] != row["turn"]
                    or resource["state"] == "DEFERRED" and resource.get("retry_operation") != "settle"):
                continue
            if not trusted:
                self.update(ident, state="HELD", guard="exit_unknown", note="退出或正式结算未确认。")
                continue
            try:
                payload = self.payload(resource)
                evidence = (self.collect_evidence(state, resource, row["turn"])
                            if resource["kind"] in {"test", "temp"} else None)
                declared = json.dumps([result.get("summary"), result.get("files"), result.get("basis")],
                                      ensure_ascii=False).replace("\\\\", "\\").casefold()
                guard = None
                if resource.get("slot_grant") and guard is None and (not succeeded or
                        (payload / resource["slot_grant"]["slot"]).exists()):
                    guard = "declared_reference" if (payload / ".aidw-retain").exists() else "manual_workspace"
                elif (payload / ".aidw-retain").exists() or str(payload).casefold() in declared:
                    guard = "declared_reference"
                elif resource.get("mode") == "manual":
                    guard = "manual_workspace"
                elif not (succeeded or resource["kind"] in {"cache","base"} and verdict == "changes"):
                    guard = "test_failure" if verdict == "changes" and row.get("stage") == "test" else "unresolved"
                elif fault.get("turn") == row["turn"]:
                    guard = "recovery_reference"
                replay_inputs = (self.archive_replay_inputs(resource, evidence)
                                 if guard == "test_failure" and resource["kind"] == "test" else None)
                snapshot = {"resource": ident, "kind": resource["kind"], "turn": row["turn"], "proof": evidence,
                            "state": "HELD" if guard else "AVAILABLE", "guard": guard,
                            "candidate": resource.get("candidate"), "worker": row.get("process"),
                            "exit": trace, "step": row.get("step_id"), "generation": row.get("generation"),
                            "commands": result.get("commands"), "checks": result.get("checks"),
                            "replay_inputs": replay_inputs}
                write_json(self.settlement_path(state["id"], row["turn"], ident), snapshot)
                self.update(ident, state=snapshot["state"], guard=guard, evidence=evidence, evidence_run=state["id"],
                            trusted_exit=True, worker=row.get("process"), step=row.get("step_id"),
                            generation=row.get("generation"), retry_count=0, retry_at=0, retry_operation=None,
                            used_at=time(),
                            note=guard or "角色可信退出，回执已结算。")
            except (OSError, ValueError) as error:
                self.defer(resource, error, operation="settle")
        self.request_sweep()

    def resolved_failure(self, resource, state):
        """A later passage alone does not authorize discarding a failure."""
        turn, step = resource["turn"], resource.get("step")
        if not step or not resource.get("trusted_exit") or state.get("pending") or state["status"] != "COMPLETED":
            return None
        progress = state.get("progress") or {}
        issue = next((item for item in progress.get("issues", [])
                      if item["turn"] == turn and item["step"] == step and item["stage"] == "test"), None)
        closing = issue and issue.get("closed_by")
        if not isinstance(closing, int):
            return None
        history = {item["turn"]:item for item in state.get("history", [])}
        original = history.get(turn, {})
        decision = history.get(closing, {})
        candidate = original.get("work_facts", {}).get("main", {}).get("candidate") or {}
        original_commands = original.get("result", {}).get("commands") or []
        if (resource["id"] not in original.get("work_resources", {}).values()
                or not decision.get("decision_applied") or not candidate.get("inputs")
                or not any(type(command.get("exit_code")) is int and command["exit_code"] != 0
                           for command in original_commands)):
            return None
        repeated = next((item for item in history.values() if turn < item["turn"] < closing
                         and item.get("step_id") == step and item["stage"] == "test"
                         and item.get("outcome") == "completed" and item.get("result", {}).get("verdict") == "pass"
                         and (item.get("generation") or 0) > (resource.get("generation") or 0)
                         and (item.get("model", {}).get("lifecycle") or {}).get("job_empty_at") is not None
                         and (retested := item.get("work_facts", {}).get("main", {}).get("candidate") or {}).get("inputs")
                         and retested["inputs"] != candidate["inputs"]
                         and any(command.get("exit_code") == 0 and
                                 command.get("sequence") in item["result"].get("checks", [])
                                 for command in item["result"].get("commands", []))), None)
        if repeated is None or not self.finished_run(state):
            return None
        evidence = resource.get("evidence")
        main = original.get("work_resources", {}).get("main")
        if not main:
            return None
        archived = read_json(self.settlement_path(state["id"], turn, main), {})
        if resource["kind"] == "temp" and not evidence:
            evidence = archived.get("proof")
        inputs = archived.get("replay_inputs")
        if not inputs or inputs["sha256"] != candidate["inputs"]:
            return None
        self.check_evidence(resource | {"evidence": inputs})
        replay = (resource.get("rebuild", {}).get("profile") or {}).get("replay")
        if not replay or not evidence or not candidate.get("inputs"):
            return None
        recipe = Path(evidence["source"]) / relative(replay)
        if not recipe.is_file():
            return None
        self.check_evidence(resource | {"evidence": evidence, "evidence_run": state["id"]})
        return {"failure":turn, "retest":repeated["turn"], "planner":closing, "step":step,
                "recipe_sha256":hash_file(recipe), "candidate":candidate, "evidence":evidence, "replay_inputs":inputs}

    def finished_run(self, run):
        from .delivery import Deliveries
        return (run["status"] == "COMPLETED" and not run.get("pending")
                and Deliveries(self.journal, None, None).status(run)["status"] == "ready")

    def releasable(self, resource, context=None):
        if resource.get("slot_intent") or resource.get("retained") or resource.get("guard") not in {None, "io"}:
            return False
        if resource["kind"] not in {"base","cache","test","temp"} or not resource.get("trusted_exit"):
            return False
        if resource["kind"] == "cache" and not (resource.get("facts") or {}).get("seed"):
            return False
        worker = resource.get("worker")
        if worker is not None and not quiescent(worker):
            return False
        try:
            saved = self.journal.read(resource["run"])
        except (OSError, ValueError):
            return False
        # A closed, unrelated turn may release its own small scratch while the same
        # Run advances; a pending resource ID is always protected.
        pending = (saved.get("pending") or {}).get("work_resources", {})
        recovery = (saved.get("recovery") or {}).get("current") or {}
        if resource["id"] in pending.values() or recovery and recovery.get("turn") == resource["turn"]:
            return False
        if self.finished_run(saved):
            return True
        return saved["status"] == "RUNNING" and resource["kind"] == "temp" and not saved.get("pending")

    def release(self, ident, *, state=None):
        if not self.settings()["auto_reclaim"]:
            return False
        self.reclaim_dir.mkdir(parents=True, exist_ok=True)
        with self.rows(write=True) as rows:
            row = rows.get(ident)
            if (not row or row["state"] not in {"AVAILABLE","RELEASING","DEFERRED"}
                    or row.get("reset_after", 0) > time() or row.get("retry_at", 0) > time()
                    or row.get("retry_operation") == "settle" or not self.releasable(row, state)):
                return False
            if row["state"] == "RELEASING" and not row.get("release_intent"):
                return False
            row.update(state="RELEASING", release_intent=True)
            resource = row.copy()
        try:
            with lock(self.reclaim_dir / f"release-{ident[:1]}.lock"):
                return self.erase_intent(resource, state)
        except RunError:
            return False

    def erase_intent(self, resource, state):
        ident = resource["id"]
        plan_path = self.reclaim_dir / (ident + ".json")
        try:
            plan = read_json(plan_path, None)
            self.check_evidence(resource)
            if resource.get("resolution"):
                self.check_evidence(resource | {"evidence": resource["resolution"]["replay_inputs"]})
            path = self.resource_location(resource)
            if not path.exists() and not path.is_symlink():
                if not plan or plan.get("identity") != resource["identity"]:
                    raise StorageBlocked("无完整释放意图，不能登记目录已经释放。")
            else:
                self.object_path(resource)
                if plan is None:
                    payload = self.payload(resource)
                    if resource["kind"] == "cache":
                        seed = resource["facts"]["seed"]
                        self.verify_seed(seed)
                        actual = copy_inputs(payload, payload, {"exclude": []}, copies=False, ignore_git=False)
                        if actual["sha256"] != seed["sha256"]:
                            raise StorageBlocked("缓存含种子未验证的内容，原文件保留。")
                    full = inventory(path, delete=True, stop=self.reclaim_stop.is_set)
                    before = self.volumes([path]).get(path.anchor, {}).get("free")
                    self.update(ident, measured=measure(path), volume_free_before=before)
                    plan = {"identity": resource["identity"], "entries": full}
                    write_json(plan_path, plan)
                if plan["identity"] != resource["identity"]:
                    raise StorageBlocked("释放意图与登记对象不匹配。")
                remaining = inventory(path, delete=True, stop=self.reclaim_stop.is_set)
                compatible_remaining(plan["entries"], remaining)
                if not self.releasable(resource, state):
                    raise StorageBlocked("出现新的运行引用，释放停止。")
                def verify():
                    self.object_path(resource)
                    if not self.settings()["auto_reclaim"] or not self.releasable(resource, state):
                        raise TreeCancelled("保护条件变化，释放暂停。")

                erase(path, remaining, stop=self.reclaim_stop.is_set, verify_root=verify)
            after = self.volumes([path]).get(path.anchor, {}).get("free")
            before = self.read(ident).get("volume_free_before")
            self.update(ident, state="RELEASED", guard=None, release_intent=False, retry_at=0, used_at=time(),
                        release=resource["release"] + 1, note="完整核验后已释放。",
                        volume_free_delta=None if before is None or after is None else after - before)
            plan_path.unlink(missing_ok=True)
            return True
        except TreeCancelled:
            return False
        except (OSError, ValueError) as error:
            self.defer(resource, error)
            return False

    def reconcile_release(self):
        if not any(row["state"] == "RELEASING" and not row.get("release_intent")
                   for row in read_json(self.index, {}).values()):
            return
        with self.rows(write=True) as rows:
            for row in rows.values():
                if row["state"] == "RELEASING" and not row.get("release_intent"):
                    row.update(state="HELD", guard="historical_unknown", note="旧版或未知释放意图，保护原现场。")

    def sweep(self, *, pressure=False, volume=None):
        if not self.settings()["auto_reclaim"]:
            return
        self.reconcile_release()
        rows = list(read_json(self.index, {}).values())
        states = {}
        warm = set()
        ordered = sorted(rows, key=lambda row: row["used_at"], reverse=True)
        slots = self.settings()["cache_slots"]
        cached = {}
        eligible = []
        for row in ordered:
            if self.reclaim_stop.is_set():
                return
            if row.get("slot_intent"):
                continue
            if row["state"] == "HELD" and row.get("guard") == "test_failure" and not row.get("retained"):
                try:
                    if row["run"] not in states:
                        states[row["run"]] = self.journal.read(row["run"])
                    resolution = self.resolved_failure(row, states[row["run"]])
                    if resolution:
                        row = self.update(row["id"], state="AVAILABLE", guard=None, resolution=resolution,
                                          evidence=resolution["evidence"], note="复验证据和裁定已归档。")
                except (OSError, ValueError):
                    continue
            if row["state"] == "DEFERRED" and row.get("retry_operation") == "settle":
                if row.get("retry_at", 0) <= time():
                    try:
                        run = self.journal.read(row["run"])
                        turn = next(item for item in run["history"] if item["turn"] == row["turn"])
                        if not run.get("pending"):
                            self.settled(run, turn)
                    except (OSError, ValueError, StopIteration):
                        continue
                continue
            if (row["state"] not in {"AVAILABLE","DEFERRED","RELEASING"} or row.get("retained")
                    or row.get("retry_at", 0) > time() or row.get("reset_after", 0) > time()
                    or volume is not None and Path(row["root"]).anchor != volume):
                continue
            if row["kind"] in {"base","cache"} and row["state"] == "AVAILABLE":
                group = (row["root"], row["workspace"], row["kind"], (row.get("facts") or {}).get("role"))
                used = cached.get(group, 0)
                cached[group] = used + 1
                if used < slots and (not pressure or used == 0):
                    continue
            if (row["kind"] == "test" and not row.get("resolution") and row.get("mode") in {"reuse","base"}
                    and row["state"] == "AVAILABLE" and not pressure and row["key"] not in warm):
                warm.add(row["key"])
                continue
            # A resolved failure is cold evidence first, never retained as the hot instance.
            if row.get("resolution") and row["kind"] == "test":
                warm.discard(row["key"])
            if self.releasable(row):
                eligible.append(row)
        for row in sorted(eligible, key=lambda item: item["used_at"])[:12]:
            if self.reclaim_stop.is_set():
                break
            self.release(row["id"])
