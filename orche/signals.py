"""Bounded factual projections. No model output is treated as a clock or access check."""
from collections import Counter
from hashlib import sha256
from statistics import median
from .settings import turn_limit
from .telemetry import encoded, scrub

LIMITS = dict(repair=3, dispatch=10, role=2700, step=7200, repeat=2, tick=12)


def digest(value):
    return sha256(encoded(value)).hexdigest()


def scope(state):
    progress = state.get("progress", {})
    key = progress.get("current")
    item = next((s for s in progress.get("steps", []) if s["id"] == key), {})
    return key, state.get("plan_revision", 0), item.get("reopened_at_turn", 0)


def summarize(state, elapsed, thresholds):
    key, revision, epoch = scope(state)
    p = state.get("progress", {})
    item = next((s for s in p.get("steps", []) if s["id"] == key), {})
    target = state.get("pending") or (state["history"] or [{}])[-1]
    history = state["history"]
    # Same stable step across incremental plan edits, separate explicit reopening/update epochs.
    unique = {r["turn"]:r for r in history if r.get("step_id")==key and r["turn"]>epoch
              and r.get("revision",0)==revision and r.get("outcome") in {"completed","failed","interrupted","recovered"} and not r.get("source_turn")}
    rows = list(unique.values())
    spans = [r.get("active_seconds", max(0,r["finished_at"]-r["started_at"])
             if r.get("finished_at") and r.get("started_at") else None) for r in rows]
    model = target.get("model", {})
    samples = [r["active_seconds"] for r in history if r.get("stage")==target.get("stage")
               and r.get("active_seconds") and r.get("outcome")=="completed"
               and r.get("model",{}).get("selected")==model.get("selected")]
    role = thresholds["role"]
    if len(samples)>=4:
        role = min(role*2, max(role, 2*median(samples[-12:])))
    repairs = {r["repair"] for r in rows if r.get("repair") and r.get("stage")=="develop"
               and r.get("outcome") in {"completed","recovered"} and not r.get("correction_of")}
    if not p:
        repairs = {r["turn"] for r in rows if r.get("stage")=="accept"
                   and r.get("result",{}).get("verdict")=="changes"}
    issues = [x for x in p.get("issues",[]) if x.get("step")==key and not x.get("closed_by") and x["status"] in ("changes","blocked")]
    repeats = Counter(digest([x["stage"],x["status"],x.get("summary")]) for x in issues if x["turn"] in unique)
    # Count only attributable, settled evidence. File lists and bare exit codes are not milestones.
    closed = [i["closed_by"] for i in p.get("issues", []) if i.get("step")==key and i.get("closed_by") in unique]
    tests = set()
    progress = max(closed, default=0)
    for row in rows:
        result = row.get("result", {})
        proof = result.get("evidence", {})
        if (row.get("outcome")!="completed" or proof.get("gap") or proof.get("cleanup_effect")=="unverified"
                or result.get("verdict")!="pass" or row.get("stage")!="test"):
            continue
        for cmd in result.get("commands", []):
            if cmd.get("exit_code")==0 and cmd.get("sequence") in result.get("checks", []) and cmd.get("command"):
                test = digest([row.get("generation"),cmd["command"]])
                if test not in tests:
                    tests.add(test)
                    progress = max(progress,row["turn"])
    info = dict(progress_turn=progress or None, open_turns=[x["turn"] for x in issues],
                quiet_seconds=elapsed+sum(t or 0 for x,t in zip(rows,spans) if x["turn"]>progress),
                step=item, scope=list(scope(state)), revision=p.get("revision"), generation=p.get("generation"),
                assignment=p.get("assignment"), open_count=len(issues), issues=issues[-4:],
                done=[x["id"] for x in p.get("steps",[]) if x["status"]=="passed"][-20:],
                dispatch=len(rows), role_dispatch=dict(Counter(r["stage"] for r in rows)),
                repairs=len(repairs) if p or all("result" in r for r in rows) else None,
                seconds=sum(x or 0 for x in spans)+elapsed, partial=None in spans,
                current_seconds=elapsed, comparable_seconds=samples[-12:], role_threshold=role,
                repeated=max(repeats.values(),default=0))
    if any(r.get("outcome")=="completed" and r.get("stage")=="develop" and "repair" not in r for r in rows) and p:
        info["repairs"]=None if not repairs else len(repairs)
        info["partial"]=True
    return info


def triggers(stats, limits, live, recent):
    """One complexity crossing, independent of successive multiples."""
    result = {}
    if any(stats.get(k) is not None and stats[k]>=limits[name] for k,name in
           (("repairs","repair"),("dispatch","dispatch"),("seconds","step"),("repeated","repeat"))):
        if stats["open_count"] or not stats.get("progress_turn") or stats.get("quiet_seconds",0)>=limits["step"]:
            result["complexity"]=True
    if live and stats["current_seconds"]>=stats["role_threshold"]:
        result["role"]=True
    if isinstance(env:=recent.get("environment"),dict):
        # Keep the failing operation distinct, ignore changing stderr, timestamps and process IDs.
        result["environment"]=digest([env.get(k) for k in ("stage","category","code","command")])
    if recent.get("consecutive",0)>=limits["repeat"]:
        result["failure"]=recent["failure"]
    return result


def target(state):
    row = state.get("pending") or state["history"][-1]
    p = state.get("progress", {})
    return dict(run=state["id"], session=state["session"], scope=list(scope(state)),
                revision=p.get("revision"), generation=p.get("generation"),
                turn=row["turn"], stage=row["stage"], process=row.get("process"),
                channel="live" if state.get("pending") else "checkpoint")


def evidence(state, stats, recent):
    rows = state["history"][-5:]
    return scrub(dict(task=state["task"][:3000], plan="PLAN.md / plan-updates", stats=stats,
                      recent=recent, remaining=remaining(state, reserve=1),
                      previous=[dict(turn=r["turn"], stage=r["stage"], result=(r.get("result") or {}).get(
                          "summary",r.get("reason")), outcome=r["outcome"], usage=r.get("model",{}).get("cli_usage"),
                          log=f"turn-{r['turn']}.jsonl") for r in rows]), 1200)


def spent(state):
    return state["turns"]+len(state.get("observations",[]))


def remaining(state, *, reserve=0):
    """Unbounded is None. A checkpoint Observer leaves one slot for the main workflow."""
    cap = turn_limit(state["options"])
    return None if cap is None else max(0, cap - spent(state) - reserve)


def budget_label(state):
    limit = turn_limit(state["options"])
    return f"{spent(state)}/{limit if limit is not None else '不限'}"

