"""Ordinary run settings shared by the command line and the workbench."""
import json
import os
import re
from time import sleep
from uuid import uuid4

from .journal import RunError

ROLE_NAMES = ("Planner", "Developer", "Reviewer", "Tester")
DEFAULTS = {"turns": 16, "repairs": 2, "retries": 1, "timeout": 1800, "model": None}
LIMITS = {"turns": (1, 120), "repairs": (0, 20), "retries": (0, 5), "timeout": (1, 14400)}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}\Z")
EFFORT = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")


def model_settings(model, effort, *, enabled=True, timeout=None):
    return {"model": model, "effort": effort, "enabled": enabled, "timeout": timeout}


def catalog_default(models, model=None):
    entry = next((row for row in models if (row["id"] == model if model else row["default"])), None)
    return model_settings(entry["id"], entry["default_effort"]) if entry else model_settings(model, None)


def check_model(model, effort):
    if model is not None and (not isinstance(model, str) or not MODEL_ID.fullmatch(model)):
        raise RunError("模型 ID 格式无效。")
    if effort is not None and (not isinstance(effort, str) or not EFFORT.fullmatch(effort)):
        raise RunError("推理强度格式无效。")


def validate(options, *, turns=0, repairs=0, allow_incomplete=False):
    if not isinstance(options, dict) or options.keys() - (DEFAULTS.keys() | {"roles", "discussion", "network"}):
        raise RunError("运行设置包含无效字段。")
    options = DEFAULTS | options
    for name, (minimum, maximum) in LIMITS.items():
        if type(options[name]) is not int or not minimum <= options[name] <= maximum:
            raise RunError(f"{name} 应在 {minimum} 至 {maximum} 之间。")
    if options["turns"] < turns or options["repairs"] < repairs:
        raise RunError("新上限小于本运行的既有消费。")
    # Old clients may still send it. Its value never controls a new dispatch.
    options.pop("network", None)
    check_model(options["model"], None)
    if "discussion" in options:
        validate_selection("Discussion", options["discussion"], allow_incomplete=True)
    if "roles" in options:
        roles = options["roles"]
        if not isinstance(roles, dict) or set(roles) != set(ROLE_NAMES):
            raise RunError("请分别配置四个工种。")
        for role, row in roles.items():
            validate_selection(role, row, allow_incomplete=allow_incomplete)
    return options


def validate_selection(role, row, *, allow_incomplete=False):
    if not isinstance(row, dict) or row.keys() != {"model", "effort", "enabled", "timeout"}:
        raise RunError(f"{role} 配置字段不完整。")
    check_model(row["model"], row["effort"])
    if type(row["enabled"]) is not bool or (not allow_incomplete and row["enabled"]
                                            and (row["model"] is None or row["effort"] is None)):
        raise RunError(f"请明确指定 {role} 的模型、推理强度及启用状态。")
    timeout = row["timeout"]
    if timeout is not None and (type(timeout) is not int or not 1 <= timeout <= LIMITS["timeout"][1]):
        raise RunError(f"{role} 的回合时限无效。")
    return row


def role_options(options, role):
    row = options.get("roles", {}).get(role, model_settings(options.get("model"), "medium"))
    return options | row | {"timeout": row["timeout"] or options["timeout"]}


def read_json(path, default):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def write_json(path, value):
    write_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def write_bytes(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.pending")
    try:
        with temporary.open("xb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(3):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 2:
                    raise
                sleep(.03)
    finally:
        temporary.unlink(missing_ok=True)


