"""Immutable Markdown snapshots passed to the running Planner at a checkpoint."""
from pathlib import Path
from time import time

from .attachments import Attachments, references
from .journal import RunError
from .settings import read_json, write_bytes, write_json


def check_text(text, name, maximum=48000, *, empty=False):
    if not isinstance(text, str) or "\0" in text or len(text) > maximum or (not empty and not text.strip()):
        raise RunError(f"{name} 需要非空文本，最多 {maximum} 字符。" if not empty else f"{name} 最多 {maximum} 字符。")
    # A browser can send an isolated surrogate via an escaped JSON string.
    try:
        text.encode("utf-8")
    except UnicodeError as error:
        raise RunError(f"{name} 包含无效的 UTF-8 字符。") from error
    return text


def revisions(journal, ident):
    root = journal.location(ident) / "plan-updates"
    records = (read_json(path, None) for path in root.glob("*/update.json"))
    return sorted((row for row in records if row), key=lambda row: row["number"])


def submit(journal, ident, project, document, request):
    check_text(document, "PLAN_UPDATE.md")
    journal.location(request)  # Reuse the local identifier syntax for the idempotency key.
    journal.read(ident)
    with journal.handoff(ident):
        state = journal.read(ident)
        if Path(state["project"]) != project:
            raise RunError("开发运行属于另一个项目。")
        root = journal.location(ident) / "plan-updates"
        folder = root / request
        if previous := read_json(folder / "update.json", None):
            if (folder / "PLAN_UPDATE.md").read_bytes().decode("utf-8") != document:
                raise RunError("更新提交编号已用于其他内容。")
            return previous
        history = revisions(journal, ident)
        if history:
            latest = root / history[-1]["id"] / "PLAN_UPDATE.md"
            if latest.read_bytes().decode("utf-8") == document:
                return history[-1]
        if state["status"] == "COMPLETED":
            raise RunError("该运行已经完成。可为新任务使用 PLAN.md。")
        if sum(row["characters"] for row in history) + len(document) > 96000:
            raise RunError("本运行已达到计划更新文档总长度上限。")
        row = {"id": request, "number": len(history) + 1, "submitted_at": time(), "characters": len(document)}
        if ids := references(document):
            row["attachment_materials"] = Attachments(journal).bind(project, ids)
        write_bytes(folder / "PLAN_UPDATE.md", document.encode("utf-8"))
        write_json(folder / "update.json", row)
        return row


def consume(journal, state):
    """The run writer owns its usual project lock and the short handoff lock."""
    history = revisions(journal, state["id"])
    applied = state.get("plan_revision", 0)
    if len(history) <= applied:
        return False
    directory = journal.location(state["id"]) / "plan-updates"
    documents = [(directory / row["id"] / "PLAN_UPDATE.md").read_bytes().decode("utf-8") for row in history]
    if "progress" not in state:
        results = state["results"]
        if "plan" in results or not state.get("previous_plan_results"):
            state["previous_plan_results"] = results
        state["results"] = {"develop": results["develop"]} if "develop" in results else {}
    for record in state.get("observations",[]):
        if record["status"]=="judged" and not record.get("handled"):
            record.update(status="stale",discarded="plan_revision_changed")
    state.pop("correction", None)
    state.update(stage="replan", plan_revision=len(history), plan_updates=documents,
                 note="计划更新已交给 Planner。已完成工种与验收记录保留在原运行。")
    attachments = {row["id"]: row for row in state.get("attachment_materials", [])}
    for update in history[applied:]:
        attachments.update({row["id"]: row for row in update.get("attachment_materials", [])})
    if attachments:
        state["attachment_materials"] = list(attachments.values())
    event = {"stage": "replan", "outcome": "plan_update", "revision": len(history),
             "turn": state["turns"], "updates": history[applied:], "checkpoint_at": time()}
    if "progress" in state:
        event["step_id"] = state["progress"]["current"]
    state["history"].append(event)
    return True
