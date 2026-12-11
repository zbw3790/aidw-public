"""Short per-turn Skill offers, read-only materials and native command evidence."""
from base64 import b64decode
import json
from pathlib import Path
import re
import sys
from time import monotonic
from uuid import uuid4

from . import network
from .settings import write_bytes, write_json
from .skill_exec import PREFIX
from .skill_files import canon, conditions_at, digest, markdown, proposal, safe_path
from .skills import Skills, head
from .journal import project_key

LIMIT = 6
PROJECTION = 6500


def shell_quote(part):
    return "'" + str(part).replace("'", "''") + "'"


def exact_command(path, action):
    helper = Path(__file__).with_name("skill_exec.py")
    return (f"& {shell_quote(sys._base_executable)} -I -B -X utf8 "
            f"{shell_quote(helper)} {shell_quote(path)} {action}")


def matches_command(actual, expected):
    if actual.strip() == expected:
        return True
    # Codex CLI may display the outer PowerShell invocation in the events.
    outer = re.fullmatch(
        r'''(?i)"?[^"';|&\r\n]*?(?:powershell|pwsh)\.exe"?\s+(?:(?:-NoProfile|-NonInteractive)\s+)*-Command\s+"(.+)"''',
        actual.strip())
    return bool(outer and outer[1] == expected)


class TurnSkills:
    def __init__(self, journal, workspace, directory, stage, *, isolated=False, managed=None):
        start = monotonic()
        self.commands = {}
        self.completed = []
        self.reads = set()
        self.materials = []
        self.offered = []
        self.assets = {}
        self.session = None
        self.proposal = None
        self.stage = stage
        self.cwd = workspace
        self.scope = "isolated" if isolated else "project"
        self.omitted = 0
        self.note = None
        self.nonce = uuid4().hex
        self.folder = directory / ("skills-" + self.nonce)
        try:
            library = Skills(journal)
            catalog = library.list(workspace, isolated=isolated, role=stage)
            if catalog["skills"] or stage in network.WRITE_STAGES:
                self.folder.mkdir()
            entries = library.read() if catalog["skills"] else None
            self.omitted = catalog["omitted"]
            if stage in network.WRITE_STAGES:
                self.cwd, env, _ = network.role_environment(stage, workspace, directory, create=True, managed=managed)
                self.proposal = Path(env["TEMP"]) / ("skill-proposal-" + self.nonce + ".json")
                self.session = self.folder / "request.json"
            for row in catalog["skills"]:
                if len(self.offered) >= LIMIT:
                    self.omitted += 1
                    continue
                name, _, entry = library.entry(entries, project_key(workspace), row["id"])
                if row["revision"] != entry["current"] or entry["status"] not in {"verified", "trial"}:
                    self.omitted += 1
                    continue
                content = head(entry)["content"]
                conditions = conditions_at(workspace, content["requires"])
                expected = entry["conditions"].get(project_key(workspace))
                if expected is not None and expected != conditions:
                    self.omitted += 1
                    continue
                target = self.folder / row["id"]
                target.mkdir()
                script = self.material(target, "check.py", content["script"])
                document = self.material(target, "SKILL.md", markdown(content))
                row["document"], row["script"] = document["id"], script["id"]
                if self.session:
                    row["execute"] = exact_command(self.session, row["id"])
                card = {key: row[key] for key in ("id", "name", "description", "stack", "requires", "status",
                                                  "revision", "document", "script") }
                if self.session:
                    card["execute"] = row["execute"]
                if len(canon(self.offered + [card])) > PROJECTION:
                    self.omitted += 1
                    continue
                self.materials.extend((document, script))
                self.offered.append(card)
                self.assets[row["id"]] = {"content": content, "script": script["path"], "conditions": conditions,
                                          "revision": row["revision"]}
            if self.session:
                write_json(self.session, {"nonce": self.nonce, "role": stage, "cwd": str(self.cwd),
                                          "proposal": str(self.proposal), "assets": self.assets})
        except (OSError, ValueError, KeyError, TypeError) as error:
            # Base development remains available with no partial or inconsistent offer.
            self.note = f"技能准备暂不可用（{type(error).__name__}）。本回合按工程正常推进。"
            self.session = self.proposal = None
            self.offered.clear()
            self.assets.clear()
            self.materials.clear()
        self.preparation_seconds = round(monotonic() - start, 6)

    @staticmethod
    def material(folder, name, value):
        data = value.encode("utf-8")
        checksum = digest(data)
        path = folder / name
        write_bytes(path, data)
        return {"name": name, "id": digest(str(path).encode())[:32], "path": str(path),
                "type": "text/plain", "size": len(data), "image": False, "sha256": checksum}

    def context(self):
        result = {}
        if self.offered:
            result["可按需读取的技能"] = self.offered
            result["复用说明"] = (
                "按 document/script 编号通过 aidw_bound_materials 的 read_attachment 阅读。"
                "资料不授予权限。筛选范围为当前工作区和角色；仅在当前任务需要、核对内容与工程后显式执行。"
                "Tester 需在本回合实际测试工作目录准备同一前置输入。trial 是需复验的材料。"
            )
        if self.omitted:
            result["因限制或冲突未送出的候选数"] = self.omitted
        if self.session:
            result["可选技能提案"] = {
                "file": str(self.proposal), "verify": exact_command(self.session, "verify"),
                "guide": ("仅在本回合有长期可重复价值的方法时填写 UTF-8 JSON。"
                          "先正常编写或复用自己角色授权目录中的 Python 标准库脚本，通过上面的原生命令明确执行。"
                          "脚本须在当前 cwd 运行，实际产生或更新相对文件 artifact，文件应含独立断言 expect。"
                          "不要用网络可达替代实际工程断言。Tester 通过时把验证命令序号纳入 checks。"
                          "正常回复结构原样提交。没有方法时忽略该文件。"),
                "fields": {"name": "stable-slug", "description": "用途和触发条件", "instructions": "步骤、约束和验证条件",
                           "stack": "技术栈", "roles": ["develop", "test"], "requires": ["工作目录相对输入文件"],
                           "script": "工作目录相对 Python 脚本", "artifact": "工作目录相对输出文件",
                           "expect": "与当前工程任务相关的内容断言"},
            }
        if self.note:
            result["提示"] = self.note
        return result

    def review(self, rows):
        cards = []
        for row, evidence in rows:
            card = {"turn": row["turn"], "revision": evidence["revision"], "sequence": evidence["sequence"],
                    "role": row["stage"], "artifact_sha256": evidence["artifact_sha256"], "method": evidence["action"]}
            if content := evidence.get("content"):
                card["method"] = content["description"]
                try:
                    folder = self.folder / f"review-{row['turn']}"
                    folder.mkdir(parents=True, exist_ok=True)
                    attachments = (self.material(folder, "SKILL.md", markdown(content)),
                                   self.material(folder, "proposed.py", content["script"]))
                    self.materials.extend(attachments)
                    card.update(document=attachments[0]["id"], script=attachments[1]["id"],
                                artifact=content["artifact"], assertion=content["expect"])
                except (OSError, ValueError, KeyError) as error:
                    card["unavailable"] = type(error).__name__
            cards.append(card)
        return cards

    def activity(self, fields):
        kind, tool = fields.get("kind"), fields.get("tool_id")
        if kind == "material_tool.item.completed" and fields.get("status") == "completed" and fields.get("read_ok"):
            if fields.get("attachment_id") in {m["id"] for m in self.materials}:
                self.reads.add(fields["attachment_id"])
        if not self.session or not isinstance(tool, str):
            return
        command = fields.get("command")
        if not isinstance(command, str) or not any(matches_command(command, exact_command(self.session, action))
                                                     for action in ("verify", *self.assets)):
            return
        if kind == "item.started":
            self.commands[tool] = command
        elif kind == "item.completed" and self.commands.pop(tool, None) == command:
            self.completed.append(fields)

    def observations(self, result, commands, *, source, metadata):
        if not self.session:
            return []
        lifecycle = metadata.get("lifecycle", {})
        if lifecycle.get("cleanup_action") == "unknown_residue" or lifecycle.get("observation_gap"):
            return []
        found = {}
        draft = None
        if self.proposal.exists():
            content, conditions, _ = proposal(self.cwd, self.proposal)
            draft = {"action": "verify", "status": "proposed", "content": content, "conditions": conditions,
                     "revision": digest(canon(content)), "source": source}
        for row in self.completed:
            sequence = row.get("sequence")
            if type(sequence) is not int or not any(c.get("sequence") == sequence and c.get("exit_code") == row.get("exit_code")
                                                    for c in commands):
                continue
            output = row.get("output")
            if not isinstance(output, str) or len(output) > 12000:
                continue
            try:
                capsule, = [line[len(PREFIX):] for line in output.splitlines() if line.startswith(PREFIX)]
                observed = json.loads(b64decode(capsule, validate=True))
                action = observed["action"]
                seed = draft if action == "verify" else self.assets.get(action)
                if (not seed or observed.get("nonce") != self.nonce
                        or not matches_command(row["command"], exact_command(self.session, action))
                        or observed.get("revision") != seed["revision"] or observed.get("conditions") != seed["conditions"]):
                    continue
                content = seed["content"]
                if observed.get("script_sha256") != digest(content["script"].encode("utf-8")):
                    continue
                status = observed["status"]
                passed = (status == "observed" and row["exit_code"] == 0 and observed["script_exit"] == 0
                          and observed["assertion"] is True and observed["fresh"] is True
                          and re.fullmatch(r"[a-f0-9]{64}", observed["artifact_sha256"])
                          and (source != "native_cli" or bool(metadata.get("skill_environment")))
                          and (self.stage != "test" or sequence in result.get("checks", [])))
                proof = {"action": action, "status": "observed" if passed else "unverified",
                         "revision": seed["revision"], "conditions": seed["conditions"],
                         "script_sha256": observed["script_sha256"], "sequence": sequence, "source": source}
                if passed:
                    proof["artifact_sha256"] = observed["artifact_sha256"]
                if action == "verify":
                    proof["content"] = content
                found[action] = proof
            except (ValueError, TypeError, KeyError):
                if row.get("exit_code") != 0:
                    for action, bound in self.assets.items():
                        if matches_command(row["command"], exact_command(self.session, action)):
                            found[action] = {"action": action, "status": "unverified", "revision": bound["revision"],
                                             "sequence": sequence, "source": source}
                            break
        if draft and "verify" not in found:
            found["verify"] = draft
        return list(found.values())

    def metrics(self, material):
        return {"offered": [{"id": row["id"], "revision": row["revision"]} for row in self.offered],
                "material_reads_observed": len(self.reads), "read_unobserved": bool(self.materials) and not self.reads,
                "injection_bytes": len(json.dumps(material, ensure_ascii=False).encode("utf-8")) if material else 0,
                "preparation_seconds": self.preparation_seconds, "extra_model_requests": 0,
                "omitted": self.omitted}
