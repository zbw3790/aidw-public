"""Durable local receipts and bounded readback of historical evidence."""
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from time import monotonic

from .settings import write_json

MAX_RECORD = 512 * 1024


def bounded_bytes(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("回执路径不是普通文件。")
    with path.open("rb") as stream:
        return stream.read(MAX_RECORD + 1)


def bounded_json(path):
    data = bounded_bytes(path)
    if len(data) > MAX_RECORD:
        raise ValueError("回执超过读取范围。")
    return json.loads(data)


def workspace_stamp(workspace):
    """An unavailable or over-budget inventory never establishes a recovery match."""
    deadline = monotonic() + 1
    digest = sha256()
    root = Path(workspace)
    folders = [root]
    count, remaining = 0, 32 * 1024 * 1024
    try:
        while folders:
            folder = folders.pop()
            children = []
            with os.scandir(folder) as entries:
                for entry in entries:
                    count += 1
                    if count > 1500 or monotonic() >= deadline:
                        return None
                    if folder == root and entry.name.casefold() == ".git":
                        continue
                    children.append(entry)
            for entry in sorted(children, key=lambda item: item.name):
                path = Path(entry.path)
                before = path.lstat()
                if (monotonic() >= deadline or stat.S_ISLNK(before.st_mode)
                        or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    return None
                name = path.relative_to(root).as_posix().encode("utf-8") + b"\0"
                if stat.S_ISDIR(before.st_mode):
                    digest.update(b"D" + name)
                    folders.append(path)
                    continue
                remaining -= before.st_size
                if not stat.S_ISREG(before.st_mode) or remaining < 0:
                    return None
                with path.open("rb") as stream:
                    data = stream.read(before.st_size + 1)
                after = path.lstat()
                if (len(data), after.st_mtime_ns, after.st_ctime_ns, after.st_ino) != (
                        before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_ino):
                    return None
                digest.update(b"F" + name + sha256(data).digest())
    except (OSError, ValueError, UnicodeError):
        return None
    return digest.hexdigest() if monotonic() < deadline else None


def receipt_path(journal, state, turn):
    if type(turn) is not int or turn < 1:
        raise ValueError("回合编号无效。")
    return journal.location(state["id"]) / f"turn-{turn}.settlement.json"


def binding(state, pending):
    bound = {"run": state["id"], "workspace": state["workspace"], "stage": pending["stage"],
            "turn": pending["turn"], "revision": pending["revision"], "process": pending["process"]}
    if "step_id" in pending:
        bound.update(step_id=pending["step_id"], generation=pending["generation"], actual_revision=pending["actual_revision"])
    return bound


def stage_receipt(journal, state, pending, output, commands):
    record = {"binding": binding(state, pending), "model": pending["model"], "output": output,
              "commands": commands, "workspace_stamp": workspace_stamp(state["workspace"])}
    write_json(receipt_path(journal, state, pending["turn"]), record)


def pending_receipt(journal, state, pending):
    if (pending["stage"] != state["stage"] or pending["revision"] != state.get("plan_revision", 0)
            or pending["turn"] != state["turns"]):
        return None
    if "step_id" in pending:
        progress = state["progress"]
        if (pending["actual_revision"], pending["generation"], pending["step_id"]) != (
                progress["revision"], progress["generation"], progress["current"]):
            return None
    record = bounded_json(receipt_path(journal, state, pending["turn"]))
    if record["binding"] != binding(state, pending):
        raise ValueError("暂存回执关联不符。")
    if not isinstance(record["model"], dict) or not isinstance(record["commands"], list):
        raise ValueError("暂存回执记录格式无效。")
    # A fresh scan is only required when reading a staged receipt after a restart.
    stamp = record.get("workspace_stamp")
    current = workspace_stamp(state["workspace"]) if stamp else None
    same = stamp == current if stamp and current else None
    return record["output"], record["commands"], record["model"], same


def observed_commands(path):
    """Old activity records are partial. Preserve only actual, unambiguous ordinals."""
    commands, ambiguous = {}, set()
    for line in bounded_bytes(path)[:MAX_RECORD].splitlines():
        try:
            entry = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(entry, dict) or entry.get("kind") != "item.completed":
            continue
        number, code, command = entry.get("sequence"), entry.get("exit_code"), entry.get("command")
        if type(number) is not int or number < 1 or type(code) is not int or not isinstance(command, str):
            continue
        row = {"sequence": number, "exit_code": code, "command": command[:1024]}
        if number in commands:
            ambiguous.add(number)
        else:
            commands[number] = row
    return [command for number, command in sorted(commands.items()) if number not in ambiguous][-32:]


def interrupted_worker(state):
    if not state["history"]:
        return None
    row = state["history"][-1]
    stage = row.get("stage")
    if (stage in {"develop", "review", "test"} and row.get("failure_kind") == "incomplete_work"
            and row.get("outcome") == "failed" and row.get("turn") == state["turns"]
            and (state["stage"] == stage or (stage == "develop" and state["stage"] == "plan"))):
        return row
    return None


def adaptive_receipt(journal, state, row):
    progress = state["progress"]
    if (row.get("step_id"), row.get("revision"), row.get("actual_revision"), row.get("generation")) != (
            progress["current"], state.get("plan_revision", 0), progress["revision"], progress["generation"]):
        return None
    model, process = row["model"], row["process"]
    trace = model.get("lifecycle", {})
    turn = row["turn"]
    reply = f"turn-{turn}.unsettled.json"
    cwd = Path(state["workspace"])
    if row.get("stage") == "test":
        if state.get("work_binding"):
            managed = journal.workspaces.worker_paths(state, "test", row.get("work_resources"))
            if managed is None:
                return None
            cwd = managed[0]
        else:
            cwd = journal.location(state["id"]) / "test-work"
    if (model.get("unsettled_reply") != reply or model.get("exit_code") != 0
            or model.get("turn_started") is not True or model.get("turn_completed") is not True
            or trace.get("main_exit_code") != 0
            or trace.get("cleanup_action") not in {None, "unverified_children", "broker_cleanup", "unknown_residue"}
            or not all(type(trace.get(key)) in (int, float) and trace[key] >= row["started_at"]
                       for key in ("main_exit_at", "job_empty_at", "streams_drained_at"))
            or Path(process["cwd"]).resolve(strict=True) != cwd.resolve(strict=True)):
        return None
    folder = journal.location(state["id"])
    activity = folder / f"turn-{turn}.jsonl"
    data = bounded_bytes(activity)
    if len(data) > MAX_RECORD:
        return None
    events = [json.loads(line) for line in data.splitlines() if line.strip()]
    for kind in ("turn.started", "turn.completed", "lifecycle.main_exit"):
        if not any(entry.get("kind") == kind for entry in events):
            return None
    if any(entry.get("kind") in {"turn.failed", "error"} for entry in events):
        return None
    return bounded_json(folder / reply), observed_commands(activity), reply


def legacy_receipt(journal, state, worker):
    if not state["history"]:
        return None
    row = state["history"][-1]
    turn = state["turns"]
    if (row.get("failure_kind"), row.get("outcome"), row.get("stage"), row.get("turn"), row.get("revision")) != (
            "incomplete_work", "failed", state["stage"], turn, state.get("plan_revision", 0)):
        return None
    model, process = row.get("model", {}), row.get("process")
    trace = model.get("lifecycle", {})
    reply_name = f"turn-{turn}.unsettled.json"
    if (not process or model.get("unsettled_reply") != reply_name or model.get("exit_code") != 0
            or model.get("turn_completed") is not True or trace.get("cleanup_action") != "unverified_children"
            or not all(trace.get(key) for key in ("main_exit_at", "job_empty_at", "streams_drained_at"))
            or not worker.quiescent(process)):
        return None
    folder = journal.location(state["id"])
    try:
        commands = observed_commands(folder / f"turn-{turn}.jsonl")
    except (OSError, ValueError):
        commands = []
    try:
        raw = bounded_json(folder / reply_name)
    except (OSError, ValueError, UnicodeError):
        raw = None
    return raw, commands, reply_name
