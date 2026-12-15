"""The persisted projection of Planner decisions in a new run."""

from copy import deepcopy

from . import proposal
from .proposal import ProposalError as Invalid, identifier, malformed

PLANNER = {"plan", "replan"}
ACTIONS = ("develop", "repair", "review", "test", "decide", "complete", "pause")
DISPATCH = {"develop", "repair", "review", "test"}
STEP_FIELDS = ("id", "title", "goal", "acceptance", "depends_on", "source")
FIELDS = (
    "summary",
    "goal",
    "steps",
    "action",
    "step",
    "assignment",
    "accept_step",
    "basis",
    "resolve",
    "reopen",
)
STRING = {"type": "string"}

GUIDE = """
你负责同一总体计划的实际步骤、当前工种派发和总体验收。以实际工程与已取得的证据为依据。
先交付可操作的完整路径再打磨。按自然依赖合并开发、构建和一次实机可覆盖的验收，不用测试数、审查轮数、报告长度或耗时衡量质量。
授权内按用户偏好优先做可恢复的决定，不逐项请示。估时和预计回合不是停止条件，尊重用户停止、真实额度和权限。
局部阻塞先自行排除，仍受阻则保留缺口并派发无冲突工作。无独立工作再找有效替代，确无路可走时说明恢复条件再暂停。非阻断问题集中交付。
不为补报告重做有效证据，不为假想边界扩测。仅为有证据的实际缺陷返修，明确受损需求。工具失效先修最小验证路径，不推定产品失败。
非必验轻微视觉差异随关联改动处理或留待人工反馈，不循环返修。明确的视觉要求和导致操作障碍的问题仍须处理。
阶段开始及大资源创建前评估容量和回收路径。核查独立实例、增量构建、唯一证据、故障解除后的留存价值。
交付前核实授权内本阶段临时资源回收、保护材料与复盘数据。部署在范围内时补实际部署后结果。在 basis 中写明自管资源的精简、复测、保护材料与未登记目录的实测或缺口，无相关操作时简述。
按授权目标、必要质量、实际风险和下一轮的机会成本决定工作。派发辅助工具前指出服务的验收目标、足够条件与结束条件。
独立核对 BLOCKER 的需求、复现和不修后果。仅增益有限、与必验无关或有可信替代时，说明依据后可延期 FOLLOWUP、记录 NOTE。
夹具失真会使必要证据无效，须补证。不得降低硬要求、用建议掩盖核心未知、以自测替代必要独立验收。用户决定重要目标取舍。
复用前核对旧回合、候选、输入、依赖与环境、实际变更和影响。先读相关长回执原件，摘要不排除未测和阻断。
最终交代每项必要验收、证据身份、未测和可延期限制。文本乱码只修文档和对应索引，保留既有有效测试。
先明确 goal，给出一项或多项有自然依赖的工程步骤；简单任务可以只需一步。steps 为实际步骤列表，
每项提供稳定小写 id、标题、目标、可验收条件、依赖 id 和推荐步骤/调整来源。后续保持 id 稳定。
外部路线可用 M1、M2，阶段内可建议 M1A、M1B。进一步拆分可用 M1A-1、M1A-2，使用 title/source 表明继承与调整。
描述性标题和 DV01 等原命名照常可用。顺序与通过由实际依赖和证据决定；内部 id 与程序的 Turn 编号独立。
首次用 steps 提交完整步骤，patch=null。无修改或仅验收、派发时 steps=[] 且 patch=null，不复写已通过条款。
局部调整用 steps=[]，patch 的 base 原样取本轮 proposal_base，ops 按顺序执行。add 给完整 row，move 用 id，
两者 after 为插至哪个步骤之后（空串表示最前）。remove 给 id；set 每次改 id 的一个文字 field 及 value；
depends 给 id 和完整新依赖 ids。不要重复操作同一字段。完整替换仍可用 steps，但不可与增量混用。
非当前条款为预览，完整原文见 ledger 中 progress.steps。错误提示只作诊断，不能据此推定任何问题已经解决。
Git 提交受阻时保留快照与真实提交、从提交复建的未决要求。可先推进无依赖的工作；若缺失硬性前置则暂停说明。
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
    return {
        "goal": "",
        "steps": [],
        "current": None,
        "assignment": "",
        "issues": [],
        "revision": 0,
        "generation": 0,
        "repair": None,
    }


def schema_fields():
    properties = {key: STRING for key in ("summary", "goal", "step", "assignment", "accept_step", "basis")}
    definition = {key: STRING for key in STEP_FIELDS if key != "depends_on"}
    definition["depends_on"] = {"type": "array", "items": STRING}
    properties.update(
        action={"type": "string", "enum": list(ACTIONS)},
        steps={
            "type": "array",
            "items": {
                "type": "object",
                "properties": definition,
                "required": list(STEP_FIELDS),
                "additionalProperties": False,
            },
        },
        resolve={"type": "array", "items": {"type": "integer"}},
        reopen={"type": "array", "items": STRING},
    )
    properties["patch"] = proposal.schema(properties["steps"]["items"])
    return properties


def text(value, field, *, optional=False, limit=1600):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or "\0" in value
        or (not optional and not value.strip())
    ):
        malformed(field, f"{field} 缺失、格式无效或过长（最多 {limit} 字符）。")
    try:
        value.encode("utf-8")
    except UnicodeError:
        malformed(field, f"{field} 包含无效 UTF-8。")
    return value


def unique(values, field):
    if not isinstance(values, list):
        malformed(field, f"{field} 需要列表。")
    seen = set()
    for item in values:
        if field == "resolve":
            if type(item) is not int or item < 1:
                malformed(field, "resolve 需要实际回合正整数。")
        else:
            identifier(item, field)
        if item in seen:
            raise Invalid("DUPLICATE_REFERENCE", field, f"{field} 重复引用 {item}。", reference=item)
        seen.add(item)
    return values


def graph(rows):
    if not isinstance(rows, list):
        malformed("steps", "实际步骤需要列表。")
    specs = {}
    for i, raw in enumerate(rows):
        if not isinstance(raw, dict) or set(raw) != set(STEP_FIELDS):
            malformed(f"steps[{i}]", "实际步骤字段不完整。")
        key = identifier(raw["id"], f"steps[{i}].id")
        if key in specs:
            raise Invalid("DUPLICATE_STEP", "steps", f"实际步骤 ID {key} 重复。", step_id=key)
        spec = {
            name: text(raw[name], f"{key}.{name}", limit=180 if name == "title" else 1600)
            for name in proposal.TEXT
        }
        specs[key] = {"id": key, **spec, "depends_on": unique(raw["depends_on"], key + ".depends_on")}
    remaining = {}
    for key, spec in specs.items():
        deps = spec["depends_on"]
        missing = [dep for dep in deps if dep not in specs]
        if missing:
            raise Invalid(
                "UNKNOWN_DEPENDENCY",
                key + ".depends_on",
                f"{key} 依赖不存在的 {missing[0]}。",
                step_id=key,
                missing=missing[:32],
            )
        remaining[key] = set(deps)
    while remaining:
        ready = {key for key, deps in remaining.items() if not deps}
        if not ready:
            path, key = [], next(iter(remaining))
            while key not in path:
                path.append(key)
                key = min(remaining[key])
            cycle = path[path.index(key) :] + [key]
            raise Invalid(
                "DEPENDENCY_CYCLE",
                key + ".depends_on",
                "循环依赖 " + " → ".join(cycle[:8]),
                step_id=key,
                cycle=cycle[:32],
            )
        remaining = {key: deps - ready for key, deps in remaining.items() if key not in ready}
    return specs


def require_dependencies(item, known):
    waiting = [key for key in item["depends_on"] if known[key]["status"] != "passed"]
    if waiting:
        key = item["id"]
        raise Invalid(
            "DEPENDENCIES_PENDING",
            key + ".depends_on",
            f"{key} 尚有未完成依赖 " + ", ".join(waiting[:8]),
            step_id=key,
            pending=waiting[:32],
            required="passed",
        )


def unresolved(rows, key=None):
    issues = [{k: row.get(k) for k in ("turn", "stage", "step", "status")} for row in rows]
    if issues:
        refs = "、".join(f"{r['stage']} #{r['turn']}" for r in issues[:10])
        raise Invalid(
            "STEP_HAS_OPEN_ISSUES" if key else "OPEN_ISSUES",
            "resolve",
            f"{key or '总体'} 尚有未决问题（未决证据 {refs}）。请依据实际修复及复验裁定或补证。",
            step_id=key,
            open_issues=issues[:32],
            count=len(issues),
        )


def decision(state, raw):
    """Pure validation. All edits and verdicts are evaluated together on a private projection."""
    if not isinstance(raw, dict) or set(raw) - {"knowledge", "patch"} != set(FIELDS):
        missing = sorted(set(FIELDS) - raw.keys()) if isinstance(raw, dict) else list(FIELDS)
        malformed(
            "proposal",
            ("Planner 裁定结构无效。缺少字段 " + ", ".join(missing)) if missing else "提案字段超出定义。",
        )
    if not isinstance(raw["action"], str) or raw["action"] not in ACTIONS:
        malformed("action", "动作无效。请选择 " + " / ".join(ACTIONS), "INVALID_ACTION")
    for name in ("summary", "goal", "step", "assignment", "accept_step", "basis"):
        text(
            raw[name],
            name,
            optional=name != "summary",
            limit=131072 if name in {"summary", "basis", "assignment"} else 1600,
        )
    for key in ("step", "accept_step"):
        if raw[key]:
            identifier(raw[key], key)
    plan = deepcopy(state["progress"])
    turn = state["turns"]
    plan["goal"] = raw["goal"] or plan["goal"]
    action, target = raw["action"], raw["step"] or None
    reopen = unique(raw["reopen"], "reopen")
    resolve = unique(raw["resolve"], "resolve")
    known = {row["id"]: row for row in plan["steps"]}
    for key in reopen:
        if key not in known or known[key]["status"] != "passed":
            raise Invalid(
                "INVALID_REOPEN",
                "reopen",
                f"只能重新打开已通过的实际步骤。请核对 {key}。",
                step_id=key,
                current=known.get(key, {}).get("status", "unknown"),
            )
        known[key].update(status="pending", reopened_at_turn=turn)
    rows = proposal.expand(state, raw, STEP_FIELDS)
    # Identify a protected deletion before unrelated downstream dependency errors.
    if (
        rows
        and isinstance(rows, list)
        and all(isinstance(r, dict) and isinstance(r.get("id"), str) for r in rows)
    ):
        ids = {r["id"] for r in rows}
        for key, old in known.items():
            if key not in ids and old["status"] == "passed":
                raise Invalid(
                    "PASSED_STEP_CHANGED",
                    "steps." + key,
                    f"删除已通过的 {key} 前需明确 reopen。",
                    step_id=key,
                    changed=["deleted"],
                    current="passed",
                )
    specs = graph(rows)
    if specs:
        for key, old in known.items():
            if old["status"] != "passed":
                continue
            changed = [k for k in ("goal", "acceptance", "depends_on") if old[k] != specs[key][k]]
            if changed:
                raise Invalid(
                    "PASSED_STEP_CHANGED",
                    "steps." + key,
                    f"已通过 {key} 变更 " + ", ".join(changed) + "。无修改用空表；需重验时明确 reopen。",
                    step_id=key,
                    changed=changed,
                    current="passed",
                )
        for issue in plan["issues"]:
            if (
                issue.get("closed_by") is None
                and issue["step"] is not None
                and issue["step"] not in specs
                and issue["turn"] not in resolve
            ):
                raise Invalid(
                    "ISSUE_OWNER_REMOVED",
                    "steps",
                    f"撤销 {issue['step']} 会丢失未决 #{issue['turn']}。",
                    step_id=issue["step"],
                    reference=issue["turn"],
                )
        plan["steps"] = [known.get(key, {"status": "pending"}) | value for key, value in specs.items()]
        if plan["steps"] != state["progress"]["steps"]:
            plan.update(revision=plan["revision"] + 1, revision_turn=turn)
    known = {row["id"]: row for row in plan["steps"]}
    if not plan["goal"] and action != "pause":
        raise Invalid("MISSING_GOAL", "goal", "需要明确总体工程目标。")
    if (resolve or reopen or raw["accept_step"] or action == "complete") and not raw["basis"].strip():
        raise Invalid("BASIS_REQUIRED", "basis", "缺失裁定依据，请引用真实证据说明处置与复验覆盖。")
    issues = {i["turn"]: i for i in plan["issues"]}
    open_issues = {n: i for n, i in issues.items() if i.get("closed_by") is None}
    for number in resolve:
        if number not in issues:
            raise Invalid("UNKNOWN_ISSUE", "resolve", f"#{number} 不属于本运行的问题。", reference=number)
        if number not in open_issues:
            raise Invalid(
                "ISSUE_CLOSED",
                "resolve",
                f"#{number} 已处置。",
                reference=number,
                closed_by=issues[number]["closed_by"],
            )
        open_issues.pop(number)["closed_by"] = turn
    accepted = raw["accept_step"]
    if accepted:
        item = known.get(accepted)
        if not item:
            raise Invalid(
                "UNKNOWN_STEP", "accept_step", f"步骤尚有身份错误，找不到 {accepted}。", step_id=accepted
            )
        if item["status"] == "passed":
            raise Invalid(
                "ALREADY_PASSED", "accept_step", f"{accepted} 已通过，不要重复验收。", step_id=accepted
            )
        require_dependencies(item, known)
        unresolved([i for i in open_issues.values() if i["step"] == accepted], accepted)
        item.update(
            status="passed",
            accepted={"turn": turn, "evidence": raw["basis"], "generation": plan["generation"]},
        )
    if target is not None:
        if action in DISPATCH:
            if target not in known:
                raise Invalid(
                    "UNKNOWN_STEP",
                    "step",
                    f"action={action} 的 step 未指向实际步骤 {target}。",
                    step_id=target,
                )
        elif not (action == "complete" and target == accepted):
            if action == "complete" and accepted:
                raise Invalid(
                    "STEP_CONFLICT",
                    "step",
                    "action=complete 的 step 与 accept_step 冲突。请清空 step。",
                    step_id=target,
                    accepted=accepted,
                )
            raise Invalid(
                "UNEXPECTED_STEP", "step", f"action={action} 不派发工种，请清空 step。", step_id=target
            )
    result = {"progress": plan}
    if action in DISPATCH:
        from .signals import digest
        for block in state.get("blocks",{}).values():
            if (block["step"]==target and block["stage"]==("develop" if action=="repair" else action)
                    and block["revision"]==state.get("plan_revision",0) and block["repeat"]>=2
                    and block["assignment"]==digest(raw["assignment"]) and not block.get("resolved_at")):
                raise Invalid("REPEATED_BLOCK","assignment","同目标同操作持续受阻，改用独立步骤、先复验条件或明确暂停。",step_id=target)
        if not raw["assignment"].strip():
            raise Invalid(
                "ASSIGNMENT_REQUIRED", "assignment", "缺失 assignment，请说明本次实际工作。", step_id=target
            )
        if action in {"develop", "repair"} and target is None:
            raise Invalid("STEP_REQUIRED", "step", "开发与返修需要指定实际步骤。")
        if target:
            require_dependencies(known[target], known)
        if action in {"develop", "repair"} and known[target]["status"] == "passed":
            raise Invalid("ALREADY_PASSED", "step", f"修改已通过 {target} 前需明确 reopen。", step_id=target)
        defects = [
            row["turn"]
            for row in open_issues.values()
            if row["step"] == target and row["status"] == "changes"
        ]
        if action == "develop" and defects:
            raise Invalid(
                "REPAIR_REQUIRED",
                "action",
                f"{target} 有实际缺陷 #{defects[0]}，修复时应明确选择 repair。",
                step_id=target,
                references=defects[:32],
            )
        plan.update(
            current=target,
            assignment=raw["assignment"],
            repair=(state["repairs"] + 1 if action == "repair" else None),
        )
        result["stage"] = "develop" if action == "repair" else action
        if action == "repair":
            result["repairs"] = state["repairs"] + 1
    else:
        plan.update(current=None, assignment="", repair=None)
        result["stage"] = "plan"
        if action == "pause":
            result.update(status="PAUSED", pause_source="planner", note=raw["summary"])
        elif action == "complete":
            waiting = [k for k, item in known.items() if item["status"] != "passed"]
            if not known or waiting:
                raise Invalid(
                    "INCOMPLETE_PLAN",
                    "action",
                    "总体目标仍有未通过步骤 " + ", ".join(waiting[:8]),
                    pending=waiting[:32],
                    count=len(waiting),
                )
            unresolved(open_issues.values())
            result.update(status="COMPLETED", stage="accept", note=raw["summary"])
    return result


def record_worker(state, row, *, historical=False):
    plan = state["progress"]
    stage, output = row["stage"], row["result"]
    if stage == "develop" and not historical:
        plan["generation"] += 1
    needs_review = (
        historical
        or output.get("verdict") in {"changes", "blocked"}
        or output.get("evidence", {}).get("cleanup_effect") == "unverified"
    )
    if needs_review and not any(issue["turn"] == row["turn"] for issue in plan["issues"]):
        plan["issues"].append(
            {
                "turn": row["turn"],
                "step": row["step_id"],
                "stage": stage,
                "status": "changes" if output.get("verdict") == "changes" else "blocked",
                "summary": output["summary"][:1500],
            }
        )
    state["stage"] = "plan"


def current_context(state, folder=None, *, for_discussion=False):
    plan = state["progress"]
    current = plan["current"]
    entries = [
        {
            "id": step["id"],
            "title": step["title"],
            "status": step["status"],
            "depends_on": step["depends_on"],
            "goal": step["goal"][:240],
            "acceptance": step["acceptance"][:240],
            "accepted": (
                step["accepted"] | {"evidence": step["accepted"]["evidence"][:400]}
                if step["status"] == "passed"
                else None
            ),
        }
        for step in plan["steps"]
    ]
    active = next((step for step in plan["steps"] if step["id"] == current), None)
    overview = {
        "goal": plan["goal"],
        "current": active,
        "assignment": plan["assignment"],
        "actual_steps": entries,
        "plan_revision": plan["revision"],
        "user_update": state.get("plan_revision", 0),
        "generation": plan["generation"],
        "issues": [row for row in plan["issues"] if not row.get("closed_by")],
    }
    if for_discussion:
        return overview
    overview["proposal_base"] = proposal.base(state)
    overview["ledger"] = str(folder / "run.json") if folder else "run.json"
    rows = [row for row in state["history"] if "step_id" in row and row["stage"] not in PLANNER]
    chosen = [row for row in rows if row["step_id"] == current][-5:]
    if not chosen:
        chosen = rows[-4:]
    overview["recent_evidence"] = [
        {
            "step": row["step_id"],
            "stage": row["stage"],
            "turn": row["turn"],
            "generation": row.get("generation"),
            "outcome": row["outcome"],
            "settlement_gap": row.get("result", {}).get("evidence", {}).get("gap"),
            "original_reply": row.get("model",{}).get("raw_reply") or row.get("result", {}).get("evidence", {}).get("raw_reply"),
            "long_fields": row.get("long_fields"), "text_check":row.get("text_check"),
            "summary": (row.get("result", {}).get("summary") or row.get("reason") or "")[:1200],
            "verdict": row.get("result", {}).get("verdict"),
            "checks": row.get("result", {}).get("checks"),
            "commands": str(folder / f"turn-{row['turn']}.jsonl") if folder else f"turn-{row['turn']}.jsonl",
        }
        for row in chosen
    ]
    return overview
