"""Bounded, portable exports of durable stage results. Never dispatch work."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import os
import re
from shutil import which
import subprocess
from time import time
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from . import stage_storage
from .active_time import value as actual_time
from .attachment_reader import member
from .attachments import check_path, sha256_stream, verify
from .journal import RunError
from .plans import revisions
from .runtime import build
from .signals import budget_label
from .settings import read_json, write_bytes, write_json
from .settlement import workspace_stamp
from .usage import breakdown, run_rows

ARCHIVE = "stage-delivery.zip"
SECRET = re.compile(r"(?i)(bearer\s+|(?:api[_ -]?key|access[_ -]?token|password|secret)\s*[=:]\s*)[^\s,;]+")
ABSOLUTE = re.compile(r"(?i)(?:[a-z]:[/\\]|\\\\)[^\r\n`<>\])]+")


def excerpt(value, limit=2500):
    if not isinstance(value, str):
        return ""
    value = ABSOLUTE.sub("[本机路径略]", SECRET.sub(r"\1[已遮蔽]", value))
    return value if len(value) <= limit else value[:limit] + "［摘要限长，原件保留］"


def utc(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds") if value else "未知"


class Deliveries:
    def __init__(self, journal, knowledge, attachments):
        self.journal, self.knowledge, self.attachments = journal, knowledge, attachments

    def path(self, state, name):
        return check_path(self.journal.root, self.journal.location(state["id"]) / "delivery" / name)

    def status(self, state):
        if state["status"] != "COMPLETED":
            return {"status": "inactive"}
        try:
            row = read_json(self.path(state, "status.json"), None)
            if not row:
                if self.path(state, "snapshot.json").is_file() or state.get("stage_delivery"):
                    return {"status": "pending"}
                return {"status": "historical"}
            if row["status"] == "ready":
                path = self.path(state, ARCHIVE)
                if not path.is_file() or path.stat().st_size != row["size"]:
                    return {"status": "failed", "message": "交付文件不可用，可用保存的快照重试。"}
            return row
        except (OSError, ValueError, KeyError):
            return {"status": "failed", "message": "无法读回阶段交付，可重试。"}

    def generate(self, state, *, historical):
        if state["status"] != "COMPLETED":
            raise RunError("只有完成总体裁定的运行才能导出最终交付。")
        status_path = self.path(state, "status.json")
        with self.journal.project(status_path.parent):
            try:
                with self.open(state) as stream:
                    if stream:
                        return self.status(state)
            except (OSError, ValueError):
                pass
            try:
                snapshot = self.path(state, "snapshot.json")
                saved = read_json(snapshot, None)
                if saved is None:
                    documents = self.capture(state, historical)
                    saved = {"run": state["id"], "captured_at": time(), "historical": historical, "files": documents}
                    write_json(snapshot, saved)
                if saved["run"] != state["id"]:
                    raise RunError("交付快照与运行不符。")
                body = self.zip(saved["files"])
                write_bytes(self.path(state, ARCHIVE), body)
                result = {"status": "ready", "size": len(body), "sha256": sha256(body).hexdigest(),
                          "historical": saved["historical"], "captured_at": saved["captured_at"],
                          "name": f"{Path(state['project']).name}-{state['id'][:8]}-Delivery.zip"}
                write_json(status_path, result)
                return result
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                failure = {"status": "failed", "message": "阶段交付生成失败，可重试。已完成的工程裁定保留。"}
                try:
                    write_json(status_path, failure)
                except OSError:
                    pass
                return failure

    @contextmanager
    def open(self, state):
        row = self.status(state)
        if row["status"] != "ready":
            yield None
            return
        with self.path(state, ARCHIVE).open("rb") as stream:
            if os.fstat(stream.fileno()).st_size != row["size"] or sha256_stream(stream) != row["sha256"]:
                raise RunError("交付文件与保存的身份不一致，请重试生成。")
            stream.seek(0)
            yield stream

    @staticmethod
    def zip(files):
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            manifest = []
            for name, text in sorted(files.items()):
                data = text.encode("utf-8")
                archive.writestr(ZipInfo(name), data, ZIP_DEFLATED, compresslevel=5)
                manifest.append(f"{sha256(data).hexdigest()}  {name}")
            archive.writestr(ZipInfo("MANIFEST.sha256"), "\n".join(manifest) + "\n")
        return output.getvalue()

    def capture(self, state, historical):
        used = state["task"]
        final = state.get("results", {}).get("accept") or {}
        history = state["history"]
        finished = state.get("updated_at")
        captured = time()
        progress = state.get("progress") or {}
        steps = [step_record(row) for row in progress.get("steps", [])]
        turns = [turn_record(row) for row in history if row.get("outcome") in
                 {"completed", "recovered", "failed", "interrupted"}]
        scope = "独立副本，成果留在该副本，合并情况未由本 Run 验证" if state["isolated"] else "登记的原工程工作区"
        provenance = ("历史回溯，仅使用已有账本与可验证原件。完成时的工作区及持久知识未另行采集。"
                      if historical else "总体裁定及知识结算后、运行释放工程写入所有权前采集。")
        name = excerpt(Path(state["project"]).name)
        documents = {"PLAN.md": used if state.get("plan_document") else "# 直接任务原文\n\n" + used}
        materials = self.original_documents(state, documents)
        updates = self.updates(state, history, documents)
        knowledge, identity = self.engineering(state, historical)
        statistics = breakdown(run_rows(state))
        controller = next((row["controller"] for row in reversed(history)
                           if row.get("outcome") in {"completed", "recovered"} and row.get("controller")), None)
        conclusion = excerpt(final.get("summary") or state.get("note"), 6500) or "未记录"
        basis = excerpt(final.get("basis"), 6500) or "未记录单独依据，参见步骤及回合证据"
        if final.get("basis") and len(final["basis"])>6500 or len(final.get("summary",""))>6500:
            basis+="\n\n长回执仅展示摘要。请在原运行核查最终回合完整依据与限制，字段索引见交付回合记录。"
        goal = excerpt(progress.get("goal"), 1800) or "见 PLAN.md"
        plan_source = "见 evidence/materials.json 与 originals/" if materials else (
            "运行绑定的 PLAN.md" if state.get("plan_document") else "运行绑定的直接任务")
        measured = actual_time(state)
        seconds = measured["seconds"]
        elapsed = "未知" if seconds is None else f"{'至少 ' if measured['partial'] else ''}{seconds:.3f} 秒"
        heading = f"# {name} 阶段交付\n\n- 运行：`{state['id']}`\n- 阶段目标：{goal}\n- 工作区：{scope}\n"
        if state.get("observations"):
            documents["evidence/observer.json"] = json.dumps(state["observations"], ensure_ascii=False) + "\n"
        documents["evidence/active-time.json"] = json.dumps(measured, ensure_ascii=False) + "\n"
        if preceding := state.get("preceding_stage"):
            heading += f"- 前序运行：{preceding['id']}，独立副本：{preceding['isolated']}。\n"
            documents["evidence/preceding-stage.json"] = json.dumps({
                "id": preceding["id"], "source": preceding["source"], "isolated": preceding["isolated"],
                "readable_at_start": preceding["delivery"]["readable"],
                "external_acceptance": preceding["external_acceptance"]}, ensure_ascii=False) + "\n"
        documents["START_HERE.md"] = heading + (
            f"- 计划来源：{plan_source}\n- 完成：{utc(finished)}\n- 采集：{utc(captured)}\n"
            f"- 运行状态：{state['status']} / {state['stage']}\n- {provenance}\n\n"
            "依序阅读 [REPORT.md](REPORT.md)、[CURRENT_STATE.md](CURRENT_STATE.md)、[HANDOFF.md](HANDOFF.md)。"
            "实际执行原文见 [PLAN.md](PLAN.md) 与 [PLAN_UPDATES.md](PLAN_UPDATES.md)。"
            "内部总体裁定与外部主规划验收、用户试玩及正式发布分别记录。\n")
        trace = [f"- `{row['id']}` {row['title']} · {row['status']}\n"
                 f"  - 规划来源／调整：{row['source'] or '未记录'}\n"
                 f"  - 验收：{row['accepted'] or '未记录'}" for row in steps]
        roles = {key: [row for row in turns if row["stage"] == key] for key in ("develop", "review", "test")}
        role_lines = [f"- {label}：{len(roles[key])} 条回执／执行记录。" if roles[key] else f"- {label}：未派发。"
                      for key, label in (("develop", "Developer"), ("review", "Reviewer"), ("test", "Tester"))]
        problems = [f"- Turn {row['turn']} ({row['stage']})：{row['summary'] or row['outcome']}"
                    for row in turns if row["outcome"] in {"failed", "interrupted"} or row.get("verdict") in {"blocked", "changes"}
                    or row.get("cleanup_effect") == "unverified"]
        accepted = "\n".join(trace) or "旧账本未记录分步清单，见实际回合。"
        totals = statistics["totals"]
        documents["REPORT.md"] = (
            f"# 阶段工程报告\n\n## 目标与范围\n{goal}\n\n{scope}。{provenance}\n\n"
            f"## 总体裁定与依据\n{conclusion}\n\n{basis}\n\n"
            f"## 实际步骤与规划来源\n{accepted}\n\n"
            f"## 工种记录与失败\n" + "\n".join(role_lines + (problems or ["- 未记录失败或待处置回执。"])) +
            f"\n\n主回合 {state['turns']}，观察 {len(state.get('observations', []))}，共享回合 {budget_label(state)}，业务返修 {state['repairs']}。实际开发时长 {elapsed}（含调度与结算，排除暂停），"
            f"Agent 已记录累计用时 {shown(totals['seconds'])} 秒。计量覆盖与未知项见 [用量](evidence/usage.json)。"
            "\n\n[回合证据](evidence/turns.json)包含正式回执摘要、验证序号及实际退出码。"
            "Developer 自检与独立审查、独立测试分别记录。"
            "未记录的验证范围为未知，测试原始输出、视频和截图未默认纳入。\n"
        )
        changed = list(dict.fromkeys(file for row in roles["develop"] for file in row.get("files", [])))[:120]
        facts = "\n".join(f"- {row['statement']}（{row['kind']} · {row['id']}）" for row in knowledge["facts"])
        documents["CURRENT_STATE.md"] = (
            f"# 阶段完成时的工程状态\n\n{scope}。{provenance}\n\n"
            f"## 已有成果及验收\n{conclusion}\n\n{basis}\n\n"
            "## 工程身份与改动范围\n" + ("- " + "\n- ".join(changed) if changed else "文件变化未在 Developer 回执中列出。") +
            f"\n\n以上是工种报告的文件范围，实际采集身份见 [工作区记录](evidence/workspace.json)。"
            f"\n\n## 当阶段知识与决定\n{facts or '未记录可导出的阶段知识。'}\n\n"
            f"{knowledge['note']}。工程现行知识文档留在原工作区。\n"
        )
        documents["HANDOFF.md"] = (
            "# 交回外部主规划\n\n先核对 [阶段报告](REPORT.md)、[工程状态](CURRENT_STATE.md) 与当前批准范围。"
            f"\n\n## 已确认成果与技术上下文\n{conclusion}\n\n{basis}\n\n"
            "保留以上实际通过的步骤、既有设计决定和原失败记录。"
            "\n\n## 未验证、后续建议与待用户决定\n"
            "以总体裁定原文、阶段背景和路线判断哪些内容仍需核查。未明确记录的后续建议或业务决定为未知。"
            "外部主规划及用户确定下一阶段；路线与回执中的建议不产生执行授权。"
            f"\n\n{'已附绑定的长期规划材料，见 materials.json。' if materials else '未提供阶段计划包的长期背景或路线。'}\n"
        )
        documents["PLAN_UPDATES.md"] = updates
        if state.get("storage_start"):
            stage_storage.attach(self.journal, state, documents, historical=historical)
            documents["START_HERE.md"] += "\n- [阶段存储实测与未覆盖范围](STORAGE_REPORT.md)\n"
        skill_turns = []
        for row in history:
            if not row.get("skills_usage"):
                continue
            observations = [{key: item.get(key) for key in ("action", "revision", "status", "sequence",
                                                            "source", "script_sha256", "artifact_sha256")}
                            for item in row.get("skill_observations", [])]
            for item, original in zip(observations, row.get("skill_observations", [])):
                if original["action"] == "verify":
                    item["id"] = "p-" + original["content"]["name"]
            skill_turns.append({"turn": row["turn"], "role": row["stage"], "usage": row["skills_usage"],
                                "observations": observations, "superseded_by_update": row.get("superseded_by_update"),
                                "observation_issue": row.get("skill_observation_issue")})
        if skill_turns:
            documents["START_HERE.md"] += "\n- [技能阶段证据](evidence/skills.json)仅含本 Run 的索引、实际证据和验证范围。\n"
            documents["REPORT.md"] += "\n[技能阶段证据](evidence/skills.json)区分已提供索引、可观察读取、实际命令和已验证状态。\n"
            documents["evidence/skills.json"] = json.dumps({
                "origin": "historical" if historical else "stage",
                "turns": skill_turns, "states": state.get("skills_status", []),
                "sync_pending": state.get("skills_issue"), "token_use": statistics, "extra_model_requests": 0,
            }, ensure_ascii=False) + "\n"
        if state.get("work_binding"):
            workspace_inputs = state.get("workspace_inputs") or {}
            resource_turns = []
            for entry in history:
                if not entry.get("work_resources"):
                    continue
                resources = {}
                for name, ident in entry["work_resources"].items():
                    fact = entry.get("work_facts", {}).get(name, {})
                    path = self.journal.workspaces.settlement_path(state["id"], entry["turn"], ident)
                    proof = read_json(path, {}).get("proof")
                    prefix = f"storage-evidence/turn-{entry['turn']}"
                    local = f"{prefix}-{ident}" if path.with_suffix("").is_dir() else prefix
                    resources[name] = {"id": ident, "kind": fact.get("kind"), "reuse": fact.get("reuse"),
                                       "candidate": fact.get("candidate"),
                                       "dependency_inputs": (fact.get("facts") or {}).get("inputs"),
                                       "evidence": ({"sha256": proof["sha256"], "files": proof["files"],
                                                     "local": local}
                                                    if proof else None)}
                resource_turns.append({"turn": entry["turn"], "role": entry["stage"], "resources": resources})
            documents["evidence/work-resources.json"] = json.dumps({
                "isolated_inputs": {key: workspace_inputs.get(key) for key in ("sha256", "files", "bytes", "policy")},
                "turns": resource_turns,
            }, ensure_ascii=False) + "\n"
        evidence = {"workspace": identity, "steps": {"actual": steps, "issues": [
            {**{key: row.get(key) for key in ("turn", "step", "stage", "status", "closed_by")},
             "summary": excerpt(row.get("summary"))} for row in progress.get("issues", [])]},
            "turns": turns, "usage": statistics, "materials": materials, "knowledge": knowledge,
            "completion": {"status": state["status"], "stage": state["stage"], "summary": conclusion, "basis": basis,
                           "run_controller": controller, "exporter": build(), "completed_at": finished, "historical": historical}}
        documents.update({f"evidence/{key}.json": json.dumps(value, ensure_ascii=False, indent=2) + "\n"
                          for key, value in evidence.items()})
        return documents

    def original_documents(self, state, files):
        project = Path(state["project"])
        rows = []
        remaining = 8 * 1024 * 1024
        for index, source in enumerate(state.get("stage_sources", []), 1):
            row = {key: source[key] for key in ("name", "sha256", "plan", "imported_plan_sha256", "support", "members")}
            row["executed_plan_sha256"] = sha256(state["task"].encode()).hexdigest()
            row["documents"] = {}
            try:
                attachment, path = self.attachments.original(project, source["id"])
                if attachment["sha256"] != source["sha256"]:
                    raise RunError("原计划包身份不符。")
                with path.open("rb") as stream:
                    verify(stream, attachment)
                    if source["kind"] == ".zip":
                        with ZipFile(stream) as archive:
                            originals = {"PLAN.md": member(archive, source["plan"])}
                            originals.update({key: member(archive, name) for key, name in source["support"].items()})
                    else:
                        originals = {"PLAN.md": stream.read()}
                for key in ("PLAN.md", "PROJECT_BACKGROUND.md", "ROADMAP.md"):
                    if key in originals:
                        if len(originals[key]) > remaining:
                            row["note"] = "部分规划原文超出交付材料 8 MiB 总界限。原件仍保存在原运行。"
                            continue
                        location = f"originals/{index}/{key}"
                        files[location] = originals[key].decode("utf-8")
                        row["documents"][key] = location
                        remaining -= len(originals[key])
            except (OSError, ValueError, BadZipFile, RuntimeError, KeyError):
                row["note"] = "绑定原件无法校验或读取，保留执行计划与可用来源。"
            row["note"] = row.get("note", "以上为原始策划文档，执行版含导入索引或用户后续编辑。其他材料未默认附包。")
            rows.append(row)
        return rows

    def updates(self, state, history, files):
        applied = state.get("plan_updates", [])
        observed = revisions(self.journal, state["id"])
        lines = ["# 实际计划更新", ""]
        for i, text in enumerate(applied, 1):
            filename = f"updates/{i}.md"
            files[filename] = text
            lines.append(f"- 修订 {i}：已应用。[原文]({filename})")
        for row in observed:
            if row["number"] > len(applied):
                lines.append(f"- 修订 {row['number']}：已提交未应用，未纳入阶段执行。")
        for row in history:
            if row.get("superseded_by_update") is not None:
                lines.append(f"- Turn {row['turn']} 的旧裁定被修订 {row['superseded_by_update']} 替代。")
        return "\n".join(lines if len(lines) > 2 else lines + ["无。"]) + "\n"

    def engineering(self, state, historical):
        workspace = Path(state["workspace"])
        if historical:
            return {"facts": [], "note": "历史回溯未读取完成后可能变化的知识"}, {"identity": "完成时未采集"}
        knowledge = self.knowledge.read(workspace)
        # Export facts written by the current run. Discussion, private notes and
        # unrelated project facts stay in the local knowledge store.
        # source.run is supplied by Knowledge.record_turn, not worker text.
        rows = [row for row in knowledge["facts"] if row.get("source", {}).get("run") == state["id"]]
        facts = [dict(id=row["id"], kind=row["kind"], statement=excerpt(row["statement"]),
                      turn=row["source"].get("turn"), state=row.get("state")) for row in rows[:120]]
        partial = bool(knowledge["issues"] or state.get("knowledge_issue") or len(rows) > 120)
        return ({"facts": facts, "note": "阶段知识读回部分可用" if partial else "已读取当前运行的有效知识"},
                work_identity(workspace, state["isolated"]))


def shown(value):
    return "未知" if value is None else value


def work_identity(workspace, isolated):
    git = which("git")
    if git and not isolated and (workspace / ".git").exists():
        try:
            def run(*args):
                return subprocess.run([git, "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(workspace), *args],
                                      capture_output=True, check=True, timeout=2,
                                      creationflags=subprocess.CREATE_NO_WINDOW).stdout
            return {"git_head": run("rev-parse", "HEAD").decode("ascii").strip(),
                    "dirty": bool(run("status", "--porcelain=v1", "--untracked-files=normal"))}
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    stamp = workspace_stamp(workspace)
    return {"limited_workspace_sha256": stamp, "note": "限时小工程清点" if stamp else "未能取得有界工作区身份"}


def step_record(row):
    result = {key: row[key] for key in ("id", "depends_on", "status")}
    result.update({key: excerpt(row.get(key), 2000) for key in ("title", "goal", "acceptance", "source")})
    if value := row.get("accepted"):
        result["accepted"] = {**value, "evidence": excerpt(value.get("evidence"))}
    return {"accepted": None, **result}


def turn_record(row):
    output = row.get("result") or {}
    lifecycle = (row.get("model") or {}).get("lifecycle") or {}
    checks = output.get("checks", [])
    commands = output.get("commands", [])
    selected = [command for command in commands if command.get("exit_code") != 0 or command.get("sequence") in checks]
    selected = (selected + [command for command in commands[-8:] if command not in selected])[:64]
    return {
        **{key: row.get(key) for key in ("turn", "source_turn", "stage", "step_id", "outcome", "failure_kind",
                                         "revision", "generation", "decision_applied", "superseded_by_update")},
        "summary": excerpt(output.get("summary") or row.get("reason")),
        "local_unabridged":row.get("long_fields"),"text_check":row.get("text_check"),
        "verdict": output.get("verdict"), "action": output.get("action"), "basis": excerpt(output.get("basis")),
        "checks": checks, "commands": [{"sequence": item.get("sequence"), "exit_code": item.get("exit_code")}
                                      for item in selected],
        "commands_total": len(commands), "raw_command_text": "本机日志保留，避免夹带环境、密钥或无关数据",
        "activity_log_local_name": f"turn-{row['turn']}.jsonl",
        "cleanup_effect": (output.get("evidence") or {}).get("cleanup_effect"),
        "settlement_gap": excerpt((output.get("evidence") or {}).get("gap")),
        "native_exit_code": lifecycle.get("main_exit_code"), "job_empty": bool(lifecycle.get("job_empty_at")),
        "files": [text for name in output.get("files", [])[:80] if (text := excerpt(name, 240))],
    }
