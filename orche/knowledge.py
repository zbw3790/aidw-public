"""Project-local references and Markdown knowledge owned by the workbench."""
from hashlib import sha256
import json
from pathlib import Path
import re
from time import time

from .journal import RunError, project_key
from .settings import write_bytes

DOCS = {
    "agent/context/INDEX.md": "索引", "agent/context/PROJECT_BRIEF.md": "长期需求",
    "agent/context/CURRENT_STATE.md": "工程状态", "agent/context/HANDOFF.md": "接续",
    "agent/context/DECISIONS.md": "设计决定", "agent/context/LESSONS.md": "工程经验",
    "AGENTS.md": "工程指南", "README.md": "工程说明", "README.rst": "工程说明",
}
KINDS = {"CONFIRMED", "OBSERVED", "PENDING", "SUPERSEDED"}
FACT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
RECORD = re.compile(r"^<!-- aidw-fact (\{.+\}) -->$", re.MULTILINE)
MAX_NOTES = 48000


def file_ref(root, name, limit):
    path = root / name
    if not path.resolve().is_relative_to(root):
        return None
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
            modified = path.stat().st_mtime
    except FileNotFoundError:
        return None
    return {"path": name, "source": str(path), "kind": DOCS[name], "updated_at": modified,
            "version": sha256(data).hexdigest(), "version_scope": "preview" if len(data) > limit else "file",
            "text": data[:limit].decode("utf-8-sig", "ignore"), "partial": len(data) > limit}


def project_documents(project, limit):
    rows, errors = [], []
    for name in DOCS:
        try:
            if item := file_ref(project, name, limit):
                rows.append(item)
        except (OSError, ValueError) as error:
            errors.append({"path": name, "reason": str(error)})
    return rows, errors


def facts_from(document):
    return [json.loads(match) for match in RECORD.findall(document)]


def read_markdown(path):
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ""


def version_of(text):
    return sha256(text.encode()).hexdigest()


def decision_id(kind, statement, replaces):
    return "fact-" + version_of(json.dumps([kind, statement.strip(), replaces], ensure_ascii=False))[:24]


def user_decision(row):
    return row["authority"] == "user" or (
        row["authority"] == "discussion" and row["source"].get("user_message") is not None)


def fact_rows(value):
    """Treat optional model rows as auxiliary material even when malformed."""
    if not isinstance(value, list):
        return []
    return [row for row in value[:12] if isinstance(row, dict)
            and isinstance(row.get("id"), str) and FACT_ID.fullmatch(row["id"])
            and isinstance(row.get("kind"), str) and row["kind"] in KINDS
            and isinstance(row.get("statement"), str) and 0 < len(row["statement"].strip()) <= 1500
            and isinstance(row.get("supersedes", ""), str)
            and (not row.get("supersedes") or FACT_ID.fullmatch(row["supersedes"]))]


class Knowledge:
    def __init__(self, journal):
        self.journal = journal

    def folder(self, project):
        root = self.journal.root / "knowledge" / project_key(project)
        if root.resolve() != root:
            raise RunError("项目知识路径越出当前数据目录。")
        return root

    def read(self, project, *, prompt=False):
        root = self.folder(project)
        documents, issues = project_documents(project, 2500 if prompt else 16000)
        notes = self._read(root / "NOTES.md", issues)
        log = self._read(root / "FACTS.md", issues)
        if notes is None:
            notes = {"path": None, "text": "", "version": None, "updated_at": None}
        try:
            rows = facts_from(log["text"]) if log else []
        except ValueError as error:
            rows = []
            issues.append({"path": str(root / "FACTS.md"), "reason": str(error)})
        return {"project": str(project), "documents": documents, "notes": notes,
                "facts": annotate(rows), "issues": issues}

    @staticmethod
    def _read(path, issues):
        try:
            if path.resolve() != path:
                raise RunError("知识文件不是原项目内的常规路径。")
            text = read_markdown(path)
            return {"path": str(path), "text": text, "version": version_of(text),
                    "updated_at": path.stat().st_mtime if path.is_file() else None}
        except (OSError, ValueError) as error:
            issues.append({"path": str(path), "reason": str(error)})
            return None

    def save_notes(self, project, text, version):
        if not isinstance(text, str) or len(text) > MAX_NOTES:
            raise RunError("知识笔记必须为不超过 48000 字符的 Markdown。")
        folder = self.folder(project)
        path = folder / "NOTES.md"
        if path.resolve() != path or (folder / "notes-history").resolve() != folder / "notes-history":
            raise RunError("知识文件不是原项目内的常规路径。")
        with self.journal.project(folder, wait=True):
            prior = read_markdown(path)
            if version_of(prior) != version:
                raise RunError("知识笔记已变化。请重新读取后合并编辑，输入内容仍保留在编辑框。")
            if text != prior:
                folder.mkdir(parents=True, exist_ok=True)
                if prior:
                    write_bytes(folder / "notes-history" / (version + ".md"), prior.encode())
                if read_markdown(path) != prior:
                    raise RunError("知识笔记编辑期间发生外部修改，请重新读取后合并。")
                write_bytes(path, text.encode())
        return self.read(project)

    def record(self, project, value, source, *, user=False):
        rows = fact_rows(value)
        if not rows:
            return
        self._append(project, lambda prior: [{"id": raw["id"],
            "kind": raw["kind"] if user or raw["kind"] == "OBSERVED" else "PENDING",
            "statement": raw["statement"], "supersedes": raw.get("supersedes") or None,
            "source": source, "authority": "user" if user else "agent"} for raw in rows])

    def confirm(self, project, statement, replaces, source):
        if not isinstance(replaces, str) or (replaces and not FACT_ID.fullmatch(replaces)):
            raise RunError("请选择要纠正的有效知识条目。")
        proposal = {"kind": "CONFIRMED", "statement": statement, "supersedes": replaces or None, "source": source}
        self._append(project, lambda prior: self._resolve([proposal], prior, "user"))

    def record_discussion(self, project, proposals):
        if proposals:
            self._append(project, lambda prior: self._resolve(proposals, prior, "discussion"))

    @staticmethod
    def _resolve(proposals, prior, authority):
        entries = annotate(prior)
        current = {row["id"]: row for row in entries if row["state"] != "superseded"}
        ids = {row["id"] for row in entries}
        for item in proposals:
            kind, text, replaces = item["kind"], item["statement"], item.get("supersedes")
            source = item["source"].copy()
            proposed_id = item.get("id")
            key = decision_id(kind, text, replaces)
            # An exact response replay after a later correction retains its historical identity.
            if key in ids:
                continue
            if kind == "CONFIRMED" and replaces:
                target = current.get(replaces)
                if not target or (authority == "discussion" and
                        source["message_at"] <= target["source"].get("message_at", target["at"])):
                    if authority == "user":
                        raise RunError("此条知识已经变化，请重新读取后选择要纠正的条目。")
                    kind, replaces = "PENDING", None
                    source["qualification"] = "替代关系无法依据当前知识与原始用户时间确认。"
                    key = decision_id(kind, text, None)
            elif replaces:
                source["qualification"] = "建议或观察不会改变现行决定。"
                replaces = None
                key = decision_id(kind, text, None)
            if not replaces:
                same = next((row for row in entries if row["kind"] == kind and row["statement"].strip() == text.strip()
                             and (kind != "CONFIRMED" or user_decision(row))), None)
                if same:
                    continue  # A repeat cannot reactivate an old superseded decision.
                if proposed_id in ids and kind == "CONFIRMED":
                    key = proposed_id
            yield {"id": key, "kind": kind, "statement": text, "supersedes": replaces,
                   "source": source, "authority": authority}

    def _append(self, project, facts):
        folder = self.folder(project)
        path = folder / "FACTS.md"
        if path.resolve() != path:
            raise RunError("知识文件不是原项目内的常规路径。")
        with self.journal.project(folder, wait=True):
            original = document = read_markdown(path)
            keys = ("id", "kind", "statement", "supersedes", "authority")
            prior = facts_from(document)
            known = {tuple(row[key] for key in keys) for row in prior}
            for fact in facts(prior):
                event = version_of(json.dumps(fact, sort_keys=True, ensure_ascii=False))
                identity = tuple(fact[key] for key in keys)
                if identity in known:
                    continue
                fact.update(event=event, at=time())
                statement = "\n".join("> " + line for line in fact["statement"].splitlines())
                document += ("\n\n" if document else "# 项目知识增量\n\n") + (
                    f"### {fact['id']} · {fact['kind']}\n\n{statement}\n\n"
                    f"来源 `{fact['source']['label']}`\n\n<!-- aidw-fact {json.dumps(fact, ensure_ascii=False)} -->\n")
                known.add(identity)
            folder.mkdir(parents=True, exist_ok=True)
            if document != original:
                write_bytes(path, document.encode())

    def record_turn(self, state, row):
        turn, stage = row["turn"], row["stage"]
        self.record(Path(state["workspace"]), (row.get("result") or {}).get("knowledge"), {
            "label": f"{state['id']}/#{turn} {stage}", "run": state["id"], "turn": turn,
            "role": stage, "verdict": row["result"].get("verdict"),
            "path": str(self.journal.location(state["id"]) / "run.json"),
            "workspace": state["workspace"],
        })

    def material(self, project):
        try:
            data = self.read(project, prompt=True)
        except (OSError, ValueError, KeyError) as error:
            documents, issues = project_documents(project, 2500)
            return {"权威文档摘录": documents, "项目知识增量": [], "其余知识原件": None,
                    "用户项目笔记": None, "知识读取问题": [*issues, {"path": str(project), "reason": str(error)}]}
        # Keep confirmed decisions available ahead of recent proposals.
        rows = [r for r in data["facts"] if r["state"] != "superseded"]
        ranked = sorted(rows, key=lambda row: (row["kind"] != "CONFIRMED", -row["at"]))[:12]
        facts = [{**row, "statement": row["statement"][:520], "partial": len(row["statement"]) > 520} for row in ranked]
        return {"权威文档摘录": data["documents"], "项目知识增量": facts,
                "其余知识原件": str(self.folder(project) / "FACTS.md") if rows else None,
                "用户项目笔记": preview(data["notes"]["text"], 3800, data["notes"]["path"]),
                "知识读取问题": data["issues"]}


def annotate(rows):
    confirmed = {row["supersedes"] for row in rows if user_decision(row)
                 and row["kind"] in {"CONFIRMED", "SUPERSEDED"} and row["supersedes"]}
    resolved = {row["supersedes"] for row in rows if row["kind"] == "OBSERVED" and row["supersedes"]
                and row["source"].get("role") == "accept" and row["source"].get("verdict") == "pass"}
    versions = {}
    for row in rows:
        versions.setdefault(row["id"], set()).add(row["statement"])
    return [dict(row, state="superseded" if row["id"] in confirmed or row["kind"] == "SUPERSEDED" or
                 (row["authority"] == "agent" and row["id"] in resolved) else
                 "conflict" if len(versions[row["id"]]) > 1 else "current") for row in rows]


def preview(text, maximum, source):
    if not text:
        return None
    return {"source": source, "text": text[:maximum], "partial": len(text) > maximum}


def history_material(journal, project, current_id):
    previous = [r for r in journal.runs(project) if r["id"] != current_id][:3]
    rows = []
    for run in previous:
        source = journal.location(run["id"])
        recent = {}
        for turn in reversed(run["history"]):
            stage, result = turn.get("stage"), turn.get("result")
            if stage in {"review", "test", "accept", "develop"} and result and stage not in recent:
                log = str(source / f"turn-{turn['turn']}.jsonl")
                recent[stage] = {"turn": turn["turn"], "verdict": result.get("verdict"),
                                 "summary": preview(result.get("summary"), 1100, str(source / "run.json")),
                                 "activity": log, "checks": result.get("checks")}
        rows.append({"id": run["id"], "status": run["status"], "project": run["project"],
                     "workspace": run["workspace"], "isolated": run["isolated"], "updated_at": run.get("updated_at"),
                     "plan_revision": run.get("plan_revision", 0),
                     "task": preview(run["task"], 900, str(source / ("PLAN.md" if run.get("plan_document") else "run.json"))),
                     "roles": recent, "ledger": str(source / "run.json")})
    return rows
