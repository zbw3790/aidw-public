"""The persisted projection of Planner decisions in a new run."""
from copy import deepcopy
import re

from .journal import RunError

PLANNER = {"plan", "replan"}
ACTIONS = ("develop", "repair", "review", "test", "decide", "complete", "pause")
DISPATCH = {"develop", "repair", "review", "test"}
STEP_FIELDS = ("id", "title", "goal", "acceptance", "depends_on", "source")
FIELDS = ("summary", "goal", "steps", "action", "step", "assignment", "accept_step", "basis", "resolve", "reopen")
IDENT = re.compile(r"[a-z][a-z0-9_-]{0,39}\Z")
STRING = {"type": "string"}

GUIDE = """
你负责同一总体计划的实际步骤、当前工种派发和总体验收。以实际工程与已取得的证据为依据。
先明确 goal，给出一项或多项有自然依赖的工程步骤；简单任务可以只需一步。steps 为实际步骤列表，
每项提供稳定小写 id、标题、目标、可验收条件、依赖 id 和推荐步骤/调整来源。后续保持 id 稳定。
外部路线可用 M1、M2，阶段内可建议 M1A、M1B。进一步拆分可用 M1A-1、M1A-2，使用 title/source 表明继承与调整。
描述性标题和 DV01 等原命名照常可用。顺序与通过由实际依赖和证据决定；内部 id 与程序的 Turn 编号独立。
如需拆分、合并、重排或补充，steps 提交新的完整顺序及来源；无需修订时用 []。
只能实施已确认的总体目标，原计划的建议、配套材料和未决事项不自动成为需求。
绑定的 PROJECT_BACKGROUND.md 和 ROADMAP.md 可按需从原材料读取，长期目标只作背景，本阶段以执行计划及已应用更新为准。
action 只选一个：develop（落实一个步骤），repair（真实缺陷返修），review（独立审查），
test（独立实际测试），decide（仍需 Planner 决定后续），complete（总体实际通过），pause（真实阻碍）。
step 与 assignment 只用于派发工种，分别指定派发目标与具体要求。总体审查或测试可将 step 留空。
complete、decide、pause 将 step 和 assignment 留空；用 accept_step 记录本轮通过的步骤。
Developer 完成后由你根据自检与实际难度决定是否需要独立审查、独立测试、两者或直接通过。
独立工种可以任意次序按需派发。有实际替代方法时优先合理继续，测试通过须有相关实际命令证据。
通过前一步并派发下一步时，accept_step 填前一步，step 填实际派发的下一步。
即使建议列表已用尽，也要核对总体目标和集成证据再 complete，条件不足就继续检查或推进。
basis 写裁定依据、可读实际文件/具体回合或命令、影响与复验覆盖；不存在的证据不得引用。
最终 complete 时，在现有 summary 和 basis 说明实际成果、架构或接口变化、验收依据、未验证范围、后续建议及待决定事项。程序会据此整理阶段交付，无需附加回合或固定报告标题。
resolve 仅填由实际修复、复验或明确专业分析处置的未决回合号，并用 basis 说明。
reopen 填被当前变更影响而需要重验的已通过步骤 id，说明影响；保留以往通过的历史。
只有实际必要条件无法满足、需要重要业务决定或超范围时才 pause，并说明具体缺口。
未使用的 goal、step、assignment、accept_step、basis 可留空，resolve、reopen 用 []。
"""


def fresh():
    return {"goal": "", "steps": [], "current": None, "assignment": "", "issues": [],
            "revision": 0, "generation": 0, "repair": None}


def schema_fields():
    properties = {key: STRING for key in ("summary", "goal", "step", "assignment", "accept_step", "basis")}
    definition = {key: STRING for key in STEP_FIELDS if key != "depends_on"}
    definition["depends_on"] = {"type": "array", "items": STRING}
    properties.update(action={"type": "string", "enum": list(ACTIONS)},
                      steps={"type": "array", "items": {"type": "object", "properties": definition,
                                                       "required": list(STEP_FIELDS), "additionalProperties": False}},
                      resolve={"type": "array", "items": {"type": "integer"}},
                      reopen={"type": "array", "items": STRING})
    return properties


def text(value, *, optional=False, limit=1600):
    if not isinstance(value, str) or len(value) > limit or "\0" in value or (not optional and not value.strip()):
        raise RunError("Planner 的说明或步骤字段缺失、格式无效或过长。")
    return value


def identifier(value):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise RunError("步骤 ID 必须为稳定的小写标识。")
    return value


def unique(values, normalise):
    if not isinstance(values, list):
        raise RunError("步骤、依赖或证据引用需要列表。")
    values = [normalise(value) for value in values]
    if len(values) != len(set(values)):
        raise RunError("步骤、依赖或证据引用重复。")
    return values


def turn_number(value):
    if type(value) is not int or value < 1:
        raise RunError("未决证据需要实际回合号。")
    return value


def graph(rows):
    specs = {}
    if not isinstance(rows, list):
        raise RunError("实际步骤需要列表。")
    for raw in rows:
        if not isinstance(raw, dict) or set(raw) != set(STEP_FIELDS):
            raise RunError("实际步骤字段不完整。")
        key = identifier(raw["id"])
        if key in specs:
            raise RunError("实际步骤 ID 重复。")
        spec = {name: text(raw[name], limit=180 if name == "title" else 1600) for name in ("title", "goal", "acceptance", "source")}
        specs[key] = {"id": key, **spec, "depends_on": unique(raw["depends_on"], identifier)}
    remaining, ordered = dict(specs), set()
    while remaining:
        ready = [key for key, value in remaining.items() if ordered.issuperset(value["depends_on"])]
        if not ready:
            raise RunError("步骤存在无效依赖或循环。")
        for key in ready:
            ordered.add(key)
            remaining.pop(key)
    return specs


def decision(state, raw):
    """Validate a proposed change without touching the ledger. It can be replayed from a receipt."""
    if not isinstance(raw, dict) or set(raw) - {"knowledge"} != set(FIELDS) or raw.get("action") not in ACTIONS:
        raise RunError("Planner 裁定字段或动作无效。")
    for name in ("summary", "goal", "step", "assignment", "accept_step", "basis"):
        text(raw[name], optional=name != "summary", limit=6000 if name in {"summary", "basis", "assignment"} else 1600)

    plan = deepcopy(state["progress"])
    turn = state["turns"]
    plan["goal"] = raw["goal"] or plan["goal"]
    action, target = raw["action"], raw["step"] or None
    reopen = unique(raw["reopen"], identifier)
    resolve = unique(raw["resolve"], turn_number)
    known = {step["id"]: step for step in plan["steps"]}
    for key in reopen:
        if key not in known or known[key]["status"] != "passed":
            raise RunError("只能重新打开已通过的实际步骤。")
        known[key].update(status="pending", reopened_at_turn=turn)
    specs = graph(raw["steps"])
    if specs:
        if any(step["status"] == "passed" and (
                key not in specs or any(step[k] != specs[key][k] for k in ("goal", "acceptance", "depends_on"))
                ) for key, step in known.items()):
            raise RunError("变更已通过步骤前，先明确标记 reopen。")
        if any(issue.get("closed_by") is None and issue["step"] is not None and issue["step"] not in specs
               and issue["turn"] not in resolve for issue in plan["issues"]):
            raise RunError("拆分或撤销步骤前，需要说明并处置该步骤的实际未决结果。")
        plan["steps"] = [known.get(key, {"status": "pending"}) | value for key, value in specs.items()]
        if plan["steps"] != state["progress"]["steps"]:
            plan["revision"] += 1
            plan["revision_turn"] = turn
    known = {step["id"]: step for step in plan["steps"]}
    if not plan["goal"] and action != "pause":
        raise RunError("需要明确总体工程目标。")
    if resolve or reopen or raw["accept_step"] or action == "complete":
        text(raw["basis"], limit=6000)
    open_issues = {issue["turn"]: issue for issue in plan["issues"] if issue.get("closed_by") is None}
    for number in resolve:
        if number not in open_issues:
            raise RunError("未决回合已经处置或不属于本运行。")
        open_issues.pop(number)["closed_by"] = turn
    accepted = raw["accept_step"]
    if accepted:
        item = known.get(accepted)
        if (not item or item["status"] == "passed" or any(known[key]["status"] != "passed" for key in item["depends_on"])
                or any(row["step"] == accepted for row in open_issues.values())):
            raise RunError("步骤尚有未完成依赖、未决问题，或身份/状态不符。")
        item.update(status="passed", accepted={"turn": turn, "evidence": raw["basis"], "generation": plan["generation"]})
    if target is not None:
        if action in DISPATCH:
            if target not in known:
                raise RunError(f"action={action} 的 step 未指向实际步骤，请使用现有步骤 ID。")
        elif not (action == "complete" and target == accepted):
            if action == "complete" and accepted:
                raise RunError("action=complete 的 step 与 accept_step 冲突。请清空 step，用 accept_step 指定验收步骤。")
            raise RunError(f"action={action} 不派发工种，请清空 step。通过步骤时填写 accept_step。")

    result = {"progress": plan}
    if action in DISPATCH:
        text(raw["assignment"], limit=6000)
        if action in {"develop", "repair"} and target is None:
            raise RunError("开发与返修需要指定实际步骤。")
        if target and any(known[key]["status"] != "passed" for key in known[target]["depends_on"]):
            raise RunError("派发前需先完成该步骤的依赖。")
        if action in {"develop", "repair"} and known[target]["status"] == "passed":
            raise RunError("修改通过的步骤前需要明确重新打开。")
        if action == "develop" and any(row["step"] == target and row["status"] == "changes" for row in open_issues.values()):
            raise RunError("工种已报告具体缺陷，修复时应明确选择 repair。")
        if action == "repair" and state["repairs"] >= state["options"]["repairs"]:
            return result | {"status": "PAUSED", "stage": "plan", "pause_source": "repair_budget",
                             "note": "已达到业务返修上限。 " + raw["summary"]}
        plan.update(current=target, assignment=raw["assignment"], repair=(state["repairs"] + 1 if action == "repair" else None))
        result["stage"] = "develop" if action == "repair" else action
        if action == "repair":
            result["repairs"] = state["repairs"] + 1
    else:
        plan.update(current=None, assignment="", repair=None)
        result["stage"] = "plan"
        if action == "pause":
            result.update(status="PAUSED", pause_source="planner", note=raw["summary"])
        elif action == "complete":
            if not known or any(step["status"] != "passed" for step in known.values()) or open_issues:
                raise RunError("总体目标仍有未通过步骤或未决证据。")
            result.update(status="COMPLETED", stage="accept", note=raw["summary"])
    return result


def record_worker(state, row, *, historical=False):
    plan = state["progress"]
    stage, output = row["stage"], row["result"]
    if stage == "develop" and not historical:
        plan["generation"] += 1
    needs_review = (historical or output.get("verdict") in {"changes", "blocked"}
                    or output.get("evidence", {}).get("cleanup_effect") == "unverified")
    if needs_review and not any(issue["turn"] == row["turn"] for issue in plan["issues"]):
        plan["issues"].append({"turn": row["turn"], "step": row["step_id"], "stage": stage,
                               "status": "changes" if output.get("verdict") == "changes" else "blocked",
                               "summary": output["summary"][:1500]})
    state["stage"] = "plan"


def current_context(state, folder=None, *, for_discussion=False):
    plan = state["progress"]
    current = plan["current"]
    entries = [{"id": step["id"], "title": step["title"], "status": step["status"], "depends_on": step["depends_on"],
                "goal": step["goal"][:240], "acceptance": step["acceptance"][:240],
                "accepted": step["accepted"] | {"evidence": step["accepted"]["evidence"][:400]}
                if step["status"] == "passed" else None} for step in plan["steps"]]
    active = next((step for step in plan["steps"] if step["id"] == current), None)
    overview = {"goal": plan["goal"], "current": active, "assignment": plan["assignment"],
                "actual_steps": entries, "plan_revision": plan["revision"], "user_update": state.get("plan_revision", 0),
                "generation": plan["generation"], "issues": [row for row in plan["issues"] if not row.get("closed_by")]}
    if for_discussion:
        return overview
    overview["ledger"] = str(folder / "run.json") if folder else "run.json"
    rows = [row for row in state["history"] if "step_id" in row and row["stage"] not in PLANNER]
    chosen = [row for row in rows if row["step_id"] == current][-5:]
    if not chosen:
        chosen = rows[-4:]
    overview["recent_evidence"] = [{"step": row["step_id"], "stage": row["stage"], "turn": row["turn"],
        "generation": row.get("generation"), "outcome": row["outcome"],
        "settlement_gap": row.get("result", {}).get("evidence", {}).get("gap"),
        "original_reply": row.get("result", {}).get("evidence", {}).get("raw_reply"),
        "summary": (row.get("result", {}).get("summary") or row.get("reason") or "")[:1200],
        "verdict": row.get("result", {}).get("verdict"),
        "checks": row.get("result", {}).get("checks"),
        "commands": str(folder / f"turn-{row['turn']}.jsonl") if folder else f"turn-{row['turn']}.jsonl"}
        for row in chosen]
    return overview
