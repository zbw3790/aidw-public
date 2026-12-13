"""Summarize original CLI observations by call identity, preserving missing fields."""
from collections import defaultdict
from copy import deepcopy
from time import time


FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "uncached_input_tokens", "prompt_bytes")
ROLES = {"plan": "Planner", "replan": "Planner", "accept": "Planner",
         "develop": "Developer", "review": "Reviewer", "test": "Tester"}


def integer(value):
    return value if type(value) is int and value >= 0 else None


def invoke(receipt, store, worker, *arguments):
    """Isolate each attempt's telemetry before calling a reusable worker."""
    worker.metadata = {}
    receipt.update(invocation=receipt["id"], invoked_at=time())
    store()
    try:
        return worker.run(*arguments)
    finally:
        receipt.update(execution=deepcopy(worker.metadata), invocation_finished_at=time())


def observation(row, role, ident, model):
    usage = model.get("cli_usage") or {}
    counts = {key: integer(usage.get(key)) for key in FIELDS[:3]}
    total, cached = counts["input_tokens"], counts["cached_input_tokens"]
    counts["uncached_input_tokens"] = total - cached if total is not None and cached is not None and cached <= total else None
    started = row.get("invoked_at", row.get("started_at", row.get("at")))
    finished = row.get("invocation_finished_at", row.get("finished_at"))
    elapsed = round(finished - started, 3) if all(type(v) in {int, float} for v in (started, finished)) and finished >= started else None
    if isinstance(row.get("active_seconds"),(float,int)):
        elapsed=row["active_seconds"]
    return {"id": ident, "role": role, "status": row.get("outcome", row.get("status")),
            "model": model.get("requested") or model.get("selected") or row.get("model"),
            "started": started,
            "seconds": elapsed, **counts, "prompt_bytes": integer(row.get("prompt_bytes"))}


def run_rows(state):
    rows = {}
    for row in state["history"]:
        if row.get("outcome") not in {"completed", "recovered", "failed", "interrupted"} or not row.get("turn"):
            continue
        number = row.get("source_turn", row["turn"])
        entry = observation(row, ROLES.get(row["stage"], row["stage"]), number, row.get("model") or {})
        prior = rows.get(number)
        if not prior or sum(entry[k] is not None for k in FIELDS) > sum(prior[k] is not None for k in FIELDS):
            rows[number] = entry
    if pending := state.get("pending"):
        number = pending["turn"]
        rows.setdefault(number, observation(pending | {"status": "running"}, ROLES[pending["stage"]], number, pending.get("model", {})))
    for record in state.get("observations", []):
        key = "observer/" + record["id"]
        rows[key] = observation(record, "Observer", key, record["model"])
        if not record["model"].get("turn_started") and record["status"]!="judged" and not record["model"].get("cli_usage"):
            rows[key]["model_state"] = "unconfirmed"
    return list(rows.values())


def discussion_rows(state):
    rows = {}
    auxiliary = {row["id"]: row for row in state.get("continuation_calls", [])}
    for group in (state["calls"], auxiliary.values()):
        for row in group:
            if row["kind"] == "continuation" and group is state["calls"]:
                continue  # Explicit retry action is represented by its auxiliary call only.
            execution = row.get("execution") or {}
            ident = row.get("invocation", row["id"])
            paired = auxiliary.get(row["id"] + "-continuation")
            model_state, reason = discussion_observation(row, execution, paired)
            entry = observation(row, row["kind"], ident, execution if model_state == "observed" else {})
            rows.setdefault(ident, {**entry, "model_state": model_state, "observation_reason": reason})
    return list(rows.values())


def lifecycle_identity(execution):
    lifecycle = execution.get("lifecycle") or {}
    fields = tuple(lifecycle.get(key) for key in ("stdin_ready_at", "resumed_at", "main_exit_at"))
    return fields if all(type(value) in (int, float) for value in fields) else None


def discussion_observation(row, execution, paired):
    if row.get("usage_schema") == 1:
        if not row.get("invocation"):
            return "not_dispatched", "before_worker_invocation"
    elif paired and row["status"] in {"failed", "interrupted"}:
        if "prompt_bytes" not in row:
            return "not_dispatched", "legacy_primary_prompt_not_prepared"
        identity = lifecycle_identity(execution)
        if identity and identity == lifecycle_identity(paired.get("execution") or {}):
            return "not_dispatched", "legacy_same_process_lifecycle"
        if not identity:
            return "unconfirmed", "legacy_continuation_and_primary_not_distinguishable"
    usage = execution.get("cli_usage") or {}
    if (execution.get("turn_started") is True or execution.get("turn_completed") is True or
            any(integer(usage.get(key)) is not None for key in FIELDS[:3])):
        return "observed", "cli_event"
    return "unconfirmed", "worker_attempt_unconfirmed" if row.get("invocation") else "legacy_lacks_execution_evidence"


def summarize(rows):
    observed = [row for row in rows if row.get("model_state", "observed") == "observed"]
    totals, coverage = {}, {}
    for key in (*FIELDS, "seconds"):
        values = [entry[key] for entry in observed if entry[key] is not None]
        totals[key], coverage[key] = (round(sum(values), 3) if values else None), len(values)
    return {"calls": len(observed), "totals": totals, "coverage": coverage,
            "unconfirmed": sum(row.get("model_state") == "unconfirmed" for row in rows),
            "not_dispatched": sum(row.get("model_state") == "not_dispatched" for row in rows)}


def breakdown(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["role"]].append(row)
    return {**summarize(rows), "roles": {key: summarize(group) for key, group in groups.items()}}
