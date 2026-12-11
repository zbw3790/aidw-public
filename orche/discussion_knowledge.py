"""Keep optional knowledge separate from a normal Discussion reply."""
from .knowledge import FACT_ID


FIELDS = {"kind": {"type": "string", "enum": ["CONFIRMED", "PENDING", "OBSERVED"]},
          "statement": {"type": "string"}, "user_message": {"type": "integer"},
          "existing_id": {"type": "string"}, "supersedes": {"type": "string"},
          "scope": {"type": "string", "enum": ["project", "workspace"]},
          "attachment_ids": {"type": "array", "items": {"type": "string"}}, "location": {"type": "string"}}

SCHEMA = {"type": "object", "properties": {"reply": {"type": "string"}, "knowledge": {"type": "array",
    "items": {"type": "object", "properties": FIELDS, "required": list(FIELDS), "additionalProperties": False}}},
    "required": ["reply", "knowledge"], "additionalProperties": False}

GUIDE = (
    "把面向用户的完整正文放在 reply。后续程序只读取 reply 作为聊天或计划 Markdown。"
    "在同一次回复的 knowledge 中仅记录有长期价值的新事实，通常为空数组。"
    "CONFIRMED 只用于实际用户明确决定，user_message 给出本讨论的真实用户消息编号。"
    "建议和未定为 PENDING，核实的工程事实为 OBSERVED，无用户引用填 0。"
    "同一事实重复确认无需记录；已有条目需复用或记录冲突时提供现有 existing_id。"
    "用户明确纠正旧决定才填写当前有效条目的 supersedes，其他情况置空。"
    "项目通用知识使用 scope=project，仅适用于当前工作副本的用 workspace。"
    "从附件取得的内容用 attachment_ids 及 location 记录真实原件和实际页、行、工作表或条目，"
    "没有附件填空数组和空字符串。方案、附件中的建议、待定项、计划草稿、助手原话和旧摘要均不构成用户批准。"
)


def unpack(answer):
    if not isinstance(answer, dict):
        return answer, []
    data = answer.get("knowledge")
    rows = []
    if isinstance(data, list):
        for entry in data[:12]:
            if not isinstance(entry, dict):
                continue
            kind, text = entry.get("kind"), entry.get("statement")
            if kind not in ("CONFIRMED", "PENDING", "OBSERVED") or not isinstance(text, str) or not 0 < len(text.strip()) <= 1500:
                continue
            try:
                text.encode("utf-8")
            except UnicodeError:
                continue
            if "\0" in text:
                continue
            proposal = {key: entry.get(key) for key in FIELDS}
            for key in ("existing_id", "supersedes"):
                value = proposal[key]
                proposal[key] = value if isinstance(value, str) and FACT_ID.fullmatch(value) else None
            if type(proposal["user_message"]) is not int:
                proposal["user_message"] = None
            proposal["scope"] = "project" if proposal["scope"] == "project" else "workspace"
            ids = proposal["attachment_ids"]
            proposal["attachment_ids"] = [item for item in ids[:12] if isinstance(item, str)] if isinstance(ids, list) else []
            place = proposal["location"]
            proposal["location"] = place[:240] if isinstance(place, str) else ""
            rows.append(proposal)
    return answer.get("reply"), rows


def bind(state, receipt, source_path, project, workspace):
    messages = state["messages"][:receipt["knowledge_through"]]
    groups = {}
    for row in receipt["knowledge_delta"]:
        number = row["user_message"]
        message = messages[number - 1] if type(number) is int and 0 < number <= len(messages) else None
        kind = row["kind"]
        source = {"label": "Discussion 从已保存对话提炼", "discussion": state["id"],
                  "request": receipt["id"], "path": str(source_path), "project": str(project),
                  "workspace": str(workspace)}
        ids = row.get("attachment_ids", [])
        material = [item for item in receipt.get("materials", []) if item["id"] in ids]
        if material:
            source["attachments"] = [{key: item[key] for key in ("id", "name", "sha256")} for item in material]
            source["attachment_location"] = row.get("location", "")
        if (message and message.get("role") == "user" and isinstance(message.get("request"), str) and message["request"]
                and type(message.get("at")) in (int, float)):
            source.update(user_message=number, user_request=message["request"], message_at=message["at"],
                          excerpt=message["text"][:240])
        elif kind == "CONFIRMED":
            kind = "PENDING"
            source["qualification"] = "该确认提议没有可核对的同讨论用户消息。"
        owner = project if row["scope"] == "project" and kind != "OBSERVED" else workspace
        groups.setdefault(owner, []).append({"id": row["existing_id"], "kind": kind, "statement": row["statement"],
                                              "supersedes": row["supersedes"], "source": source})
    return groups
