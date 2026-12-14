"""Ordinary run settings shared by the command line and the workbench."""
import json
import os
import re
from time import sleep
from uuid import uuid4

from .journal import RunError

ROLE_NAMES = ("Planner", "Developer", "Reviewer", "Tester", "Observer")
DEFAULTS = {"turns": None, "retries": 1, "model": None}
LIMITS = {"turns": (1, 2**53 - 1), "retries": (0, 5)}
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


def turn_limit(options):
    # Old partial options inherited 16. Only an explicit JSON null means unlimited.
    value = options.get("turns", 16)
    if value is not None and (type(value) is not int or not 1 <= value <= LIMITS["turns"][1]):
        raise RunError("共享回合须为不限或 1 至 9007199254740991 的整数。")
    return value


def validate(options, *, turns=0, repairs=0, allow_incomplete=False):
    if not isinstance(options, dict) or options.keys() - (DEFAULTS.keys() | {"roles", "discussion", "network", "timeout", "repairs"}):
        raise RunError("运行设置包含无效字段。")
    options = DEFAULTS | options | {"turns": turn_limit(options)}
    for name, (minimum, maximum) in LIMITS.items():
        if name == "turns":
            continue
        if type(options[name]) is not int or not minimum <= options[name] <= maximum:
            raise RunError(f"{name} 应在 {minimum} 至 {maximum} 之间。")
    if options["turns"] is not None and options["turns"] < turns:
        raise RunError("新上限小于本运行的既有消费。")
    # Old clients may still send it. Its value never controls a new dispatch.
    options.pop("network", None)
    check_model(options["model"], None)
    for name,lo in (("repairs",0),("timeout",1)):
        if name in options and (type(options[name]) is not int or options[name]<lo):
            raise RunError("历史运行参数格式错误。")
    if "discussion" in options:
        validate_selection("Discussion", options["discussion"], allow_incomplete=True)
    if "roles" in options:
        roles = options["roles"]
        if isinstance(roles, dict) and set(roles) == set(ROLE_NAMES[:-1]) and isinstance(roles["Planner"], dict):
            options["roles"] = roles = roles | {"Observer": roles["Planner"] | {"enabled": True, "timeout": None}}
        if not isinstance(roles, dict) or set(roles) != set(ROLE_NAMES):
            raise RunError("请分别配置五个后台角色。")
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
    if timeout is not None and (type(timeout) is not int or timeout < 1):
        raise RunError(f"{role} 的回合时限无效。")
    return row


def role_options(options, role):
    row = options.get("roles", {}).get(role, model_settings(options.get("model"), "medium"))
    return options | row | {"timeout": None}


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


