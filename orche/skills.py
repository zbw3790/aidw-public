"""Project-local Skill library, explicit sharing, and settled evidence."""
from contextlib import contextmanager
from pathlib import Path
from time import time

from .journal import RunError, project_key
from .settings import write_json
from .skill_files import canon, conditions_at, digest, load, markdown, safe_path, text, valid_name

LIMIT = 8 * 1024 * 1024
ACTIVE = {"verified", "trial"}
MAX_VISIBLE = 40


def blank():
    return {"version": 1, "projects": {}, "general": {}, "opt_in": {}, "seen": {}}


def head(entry):
    return entry["revisions"][entry["current"]]


def sign(entry, enabled):
    return digest(canon([entry["current"], entry["status"], entry["changed"], enabled]))


def revision(content, origin):
    return {"content": content, "origin": origin}


def mark(entry, status, why):
    if (entry["status"], entry["reason"]) != (status, why):
        entry.update(status=status, reason=why, changed=time())


def new_entry(content, origin, status):
    key = digest(canon(content))
    return {"current": key, "status": status, "changed": time(), "reason": "",
            "revisions": {key: revision(content, origin)}, "proofs": [], "conditions": {},
            "last_use": None, "last_verified": None}


def tag(scope, name):
    return {"project": "p-", "general": "g-"}[scope] + name


def binding(row, planner=None):
    return {key: row[key] for key in ("turn", "stage", "controller") if key in row} | {
        "step": row.get("step_id"), "plan_revision": row.get("revision", 0),
        "generation": row.get("generation"), "accepted_turn": planner,
        "client_version": row.get("model", {}).get("client_version"),
        "native_environment": row.get("model", {}).get("skill_environment"),
        "transport": row.get("model", {}).get("transport", "fixture_or_unreported"),
    }


class Skills:
    def __init__(self, journal):
        self.journal = journal
        self.path = journal.root / "skills-v1.json"

    def read(self):
        try:
            state = load(self.path, LIMIT)
        except FileNotFoundError:
            return blank()
        if state.get("version") != 1 or any(not isinstance(state.get(key), dict) for key in blank() if key != "version"):
            raise RunError("技能库格式不可读。原工程和运行保留。")
        return state

    @contextmanager
    def transaction(self):
        with self.journal.project(self.path, wait=True):
            state = self.read()
            before = canon(state)
            yield state
            after = canon(state)
            if after != before:
                # write_json is indented. Account for the on-disk size before writing.
                import json

                if len((json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode()) > LIMIT:
                    raise RunError("技能库达到容量上限。请先保全历史再安排维护。")
                safe_path(self.path.parent, self.path.name, missing=True)
                write_json(self.path, state)

    def list(self, workspace, *, isolated=False, role=None):
        state = self.read()
        key = project_key(workspace)
        own = state["projects"].get(key, {})
        shared = state["opt_in"].get(key, {})
        rows = []
        for scope, entries in (("project", own), ("general", state["general"])):
            for name, entry in sorted(entries.items()):
                selected = scope == "project" or shared.get(name) == entry["current"]
                record = head(entry)
                content = record["content"]
                status = entry["status"]
                if scope == "general" and name in own:
                    status = "conflict"
                elif status in ACTIVE:
                    try:
                        found = conditions_at(workspace, content["requires"])
                        expected = entry["conditions"].get(key)
                        if expected is not None and found != expected:
                            status = "stale"
                    except (OSError, ValueError):
                        status = "inapplicable"
                if role and (not selected or status not in ACTIVE or (
                        role in {"develop", "test"} and role not in content["roles"])):
                    continue
                rows.append({"id": tag(scope, name), "scope": scope, "name": name, "selected": selected,
                             "status": status, "revision": entry["current"], "etag": sign(entry, selected),
                             "description": content["description"], "stack": content["stack"],
                             "requires": content["requires"], "roles": content["roles"],
                             "reason": entry["reason"], "last_verified": entry["last_verified"],
                             "last_use": entry["last_use"], "source": record["origin"]})
        return {"skills": rows[:MAX_VISIBLE], "omitted": max(0, len(rows) - MAX_VISIBLE),
                "scope": "isolated" if isolated else "project", "workspace": str(workspace),
                "binding": "COMPAT", "native_external": "unmanaged"}

    @staticmethod
    def entry(state, key, ident):
        if not isinstance(ident, str) or ident[:2] not in ("p-", "g-"):
            raise RunError("技能编号无效。")
        name = valid_name(ident[2:])
        scope = ident[:2]
        group = state["projects"].get(key, {}) if scope == "p-" else state["general"]
        if name not in group:
            raise RunError("技能未绑定到此工作区。")
        return name, scope, group[name]

    def detail(self, workspace, ident):
        state = self.read()
        name, scope, entry = self.entry(state, project_key(workspace), ident)
        content = head(entry)["content"]
        return {"markdown": markdown(content), "script": content["script"], "artifact": content["artifact"],
                "expect": content["expect"], "reason": entry["reason"], "revisions": [
                    {"digest": key, "source": row["origin"]} for key, row in entry["revisions"].items()],
                "evidence": entry["proofs"][-16:], "last_verified": entry["last_verified"],
                "last_use": entry["last_use"]}

    def change(self, workspace, ident, etag, action, body, *, isolated=False):
        key = project_key(workspace)
        with self.transaction() as state:
            name, scope, entry = self.entry(state, key, ident)
            prefs = state["opt_in"].setdefault(key, {})
            selected = scope == "p-" or prefs.get(name) == entry["current"]
            if etag != sign(entry, selected):
                raise RunError("技能版本或状态已变化，请刷新后再操作。")
            if action == "disable":
                if scope == "p-":
                    mark(entry, "disabled", "本工程已停用")
                else:
                    prefs.pop(name, None)
            elif action == "enable":
                if scope == "p-":
                    if entry["status"] == "disabled":
                        mark(entry, "stale", "重新启用，仍需原生复验")
                else:
                    if name in state["projects"].get(key, {}) or entry["status"] not in ACTIVE:
                        raise RunError("此通用技能冲突或当前不可选用。")
                    # Adoption is explicit and revision-specific. Independent copies opt in separately.
                    conditions_at(workspace, head(entry)["content"]["requires"])
                    prefs[name] = entry["current"]
            elif action == "update" and scope == "p-":
                content = head(entry)["content"] | {"instructions": text(body, 8000)}
                wanted = digest(canon(content))
                if wanted != entry["current"]:
                    entry["revisions"].setdefault(wanted, revision(content, {"source": "workbench", "at": time(),
                                                                             "supersedes": entry["current"]}))
                    entry["current"] = wanted
                    mark(entry, "draft", "已编辑，等待复验")
                    entry["changed"] = time()
                    entry.update(last_verified=None, conditions={})
            elif action == "retest" and scope == "p-":
                if entry["status"] not in {"draft", "stale"}:
                    raise RunError("仅草案或待复验技能可安排试验。")
                conditions_at(workspace, head(entry)["content"]["requires"])
                entry["conditions"].pop(key, None)
                mark(entry, "trial", "已选定下次检查点复验")
            elif action == "share" and scope == "p-" and not isolated:
                if entry["status"] != "verified" or name in state["general"]:
                    raise RunError("只能共享已验证且无同名通用版本的工程技能。")
                origin = head(entry)["origin"]
                shared = new_entry(head(entry)["content"], {"source": "explicit_share",
                                  "revision": entry["current"], "run": origin.get("run"), "turn": origin.get("turn"),
                                  "at": time()}, "trial")
                shared["portability"] = [key] if entry["last_verified"] else []
                shared["reason"] = "需另一工程显式选用并留下真实复验证据"
                state["general"][name] = shared
            else:
                raise RunError("此作用域不允许该技能操作。")

    def sync(self, state):
        history = state["history"]
        if not any(row.get("skill_observations") for row in history):
            return
        workspace = Path(state["workspace"])
        key = project_key(workspace)
        steps = {row["id"]: row.get("accepted") for row in state.get("progress", {}).get("steps", [])}
        decisions = {row["turn"]: row["result"].get("skill_decisions", []) for row in history
                     if row.get("decision_applied") and not row.get("superseded_by_update")}
        with self.transaction() as library:
            own = library["projects"].setdefault(key, {})
            for row in history:
                if row.get("outcome") != "completed" or row.get("superseded_by_update"):
                    continue
                for index, item in enumerate(row.get("skill_observations", [])):
                    accepted = steps.get(row.get("step_id"))
                    accepted = accepted if isinstance(accepted, dict) else {}
                    planner = accepted.get("turn")
                    valid_generation = (row.get("generation") is not None and
                                        accepted.get("generation") == row["generation"] + (row["stage"] == "develop"))
                    approved = (type(planner) is int and planner > row["turn"] and valid_generation
                                and row.get("revision", 0) == state.get("plan_revision", 0)
                                and any(decision.get("turn") == row["turn"] and decision.get("revision") == item["revision"]
                                        for decision in decisions.get(planner, []))
                                and row["result"].get("verdict") not in {"blocked", "changes"}
                                and not row["result"].get("evidence", {}).get("cleanup_effect"))
                    event = f"{state['id']}:{row['turn']}:{index}"
                    progress = library["seen"].get(event, 0)
                    if progress >= (2 if approved else 1):
                        continue
                    origin = binding(row, planner if approved else None) | {"run": state["id"],
                              "sequence": item.get("sequence"), "at": row.get("finished_at"), "source": item["source"]}
                    if item["action"] == "verify":
                        content = item["content"]
                        name = content["name"]
                        entry = own.get(name)
                        if entry is None and len(own) < MAX_VISIBLE:
                            entry = own[name] = new_entry(content, origin, "draft")
                        if entry is None:
                            raise RunError("工程技能库已满。")
                        wanted = item["revision"]
                        prior = entry["current"]
                        entry["revisions"].setdefault(wanted, revision(content, origin | {"supersedes": prior}
                                                                        if wanted != prior else origin))
                        if approved and self.verified(item, workspace) and entry["status"] != "disabled" and (
                                wanted == prior or entry["revisions"][wanted]["origin"].get("supersedes") == prior):
                            entry["current"] = wanted
                            self.verify(entry, key, item, origin)
                        elif progress == 0 and item["status"] not in ("observed", "proposed") and wanted == prior:
                            if entry["status"] in ACTIVE:
                                mark(entry, "stale", "关联脚本验证失败")
                    else:
                        try:
                            _, _, entry = self.entry(library, key, item["action"])
                        except RunError:
                            entry = None
                        if entry and entry["current"] == item["revision"]:
                            if progress == 0:
                                entry["last_use"] = origin | {"status": item["status"], "revision": item["revision"]}
                            if approved and self.verified(item, workspace) and entry["status"] in ACTIVE:
                                if "portability" in entry:
                                    entry["portability"] = sorted(set(entry["portability"]) | {key})
                                self.verify(entry, key, item, origin)
                            elif progress == 0 and item["status"] != "observed":
                                if entry["status"] in ACTIVE:
                                    mark(entry, "stale", "当前脚本需复验")
                    library["seen"][event] = 2 if approved else 1
                    if entry is not None and progress == 0:
                        entry["proofs"].append(origin | {field: item[field] for field in (
                            "revision", "status", "artifact_sha256", "script_sha256") if field in item})

    @staticmethod
    def verified(item, workspace):
        if item["status"] != "observed" or not item.get("conditions"):
            return False
        try:
            return conditions_at(workspace, item["conditions"]) == item["conditions"]
        except (OSError, ValueError):
            return False

    @staticmethod
    def verify(entry, key, item, origin):
        entry["conditions"][key] = item["conditions"]
        entry["last_verified"] = origin | {"revision": item["revision"], "artifact_sha256": item["artifact_sha256"]}
        status = "trial" if "portability" in entry and len(entry["portability"]) < 2 else "verified"
        mark(entry, status, "已有当前工作区及 Planner 证据" if status == "verified" else "待另一工程复验")
