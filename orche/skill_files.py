"""Bounded Skill content and paths shared by the library and the native command helper."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

MAX_TEXT = 16000
MAX_ARTIFACT = 1024 * 1024
NAME = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z")
SEGMENT = re.compile(r"[\w.-][\w. -]{0,79}\Z")
PRIVATE = re.compile(
    r"(?im)(?:\b(?:gh[pousr]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{16,}"
    r"|sk-(?:proj-)?[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_=-]{8,}\."
    r"[A-Za-z0-9_=-]{8,}\.[A-Za-z0-9_=-]{8,})"
    r"|-----BEGIN [^\r\n]*PRIVATE KEY-----|authorization\s*[:=]\s*['\"]?(?:bearer|basic)\s+"
    r"|(?:password|access_token|api_key|refresh_token|client_secret)\s*['\"]?\s*[:=]\s*['\"][^'\"]{4,}"
    r"|[a-z]:[\\/]+[^\\/\s]|\\\\[^\\\s]+\\|/(?:home|users|mnt|etc|var|tmp)/"
    r"|\b[\w.%+-]+@[\w.-]+\.[a-z]{2,}\b|https?://[^/\s:]+:[^@\s]+@)"
)
RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{base}{n}" for base in ("COM", "LPT") for n in "123456789¹²³"
}
BLOCKED = {".git", ".codex", ".agents", "auth.json", "credentials.json", "secrets", "agent"}


def canon(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def digest(value):
    return sha256(value).hexdigest()


def valid_name(value):
    if not isinstance(value, str) or len(value) > 48 or not NAME.fullmatch(value):
        raise ValueError("技能名须为 1–48 字符的小写短横线名称。")
    return value


def text(value, limit=MAX_TEXT):
    if (not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > limit
            or any(ord(c) < 32 and c not in "\t\r\n" for c in value) or PRIVATE.search(value)):
        raise ValueError("技能文本为空、超限或包含敏感格式。")
    return value


def relative(value):
    if not isinstance(value, str) or len(value) > 220 or "\\" in value:
        raise ValueError("技能路径必须是工作区内的 POSIX 相对路径。")
    parts = value.split("/")
    if any(not SEGMENT.fullmatch(part) or part in {".", ".."} or part.endswith((".", " "))
           or part.casefold() in BLOCKED or part.lower().startswith(".env")
           or part.split(".", 1)[0].upper() in RESERVED for part in parts):
        raise ValueError("技能路径不安全或包含受保护目录。")
    return parts


def safe_path(root, name, *, missing=False):
    root = Path(root)
    path = root
    for part in (None, *relative(name)):
        if part:
            path = path / part
        try:
            info = path.lstat()
        except FileNotFoundError:
            if missing and part is not None:
                continue
            raise
        if path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("技能路径包含符号链接或重解析点。")
        if path.resolve() != path:
            raise ValueError("技能路径指向其它位置。")
    return path


def bounded(path, limit):
    with path.open("rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("技能证据必须是有界的普通文件。")
        if os.name == "nt":
            from ctypes import WinDLL, create_unicode_buffer
            from ctypes.wintypes import HANDLE, DWORD, LPWSTR
            from msvcrt import get_osfhandle

            final = WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
            final.argtypes, final.restype = (HANDLE, LPWSTR, DWORD, DWORD), DWORD
            buffer = create_unicode_buffer(32768)
            size = final(get_osfhandle(file.fileno()), buffer, len(buffer), 0)
            if not 0 < size < len(buffer) or Path(buffer.value.removeprefix("\\\\?\\")) != path:
                raise ValueError("技能文件打开后与绑定路径不一致。")
        elif (info.st_dev, info.st_ino) != (path.lstat().st_dev, path.lstat().st_ino):
            raise ValueError("技能文件在读取前已变化。")
        data = file.read(limit + 1)
    if len(data) > limit:
        raise ValueError("技能文件超过允许大小。")
    return data


def load(path, limit):
    with_reparse_check = safe_path(path.parent, path.name)
    return json.loads(bounded(with_reparse_check, limit))


def artifact(cwd, name, *, missing=False, expect=None):
    try:
        path = safe_path(cwd, name, missing=missing)
        data = bounded(path, MAX_ARTIFACT)
        result = {"sha256": digest(data), "mtime": path.stat().st_mtime_ns}
        if expect is not None:
            result["assertion"] = expect.encode("utf-8") in data
        return result
    except FileNotFoundError:
        if missing:
            return None
        raise


def proposal(cwd, path):
    raw = load(path, 28000)
    fields = {"name", "description", "instructions", "stack", "roles", "requires", "script", "artifact", "expect"}
    if not isinstance(raw, dict) or set(raw) != fields:
        raise ValueError("技能提案字段不完整。")
    name = valid_name(raw["name"])
    description, instructions = text(raw["description"], 360), text(raw["instructions"], 8000)
    stack = text(raw["stack"], 64)
    roles, requires = raw["roles"], raw["requires"]
    if (not isinstance(roles, list) or not roles or any(role not in ("develop", "test") for role in roles)
            or len(roles) != len(set(roles))):
        raise ValueError("脚本角色限 Developer 和 Tester。")
    if not isinstance(requires, list) or not 1 <= len(requires) <= 8 or any(not isinstance(n, str) for n in requires):
        raise ValueError("至少声明一个适用性文件，每项必须为实际文件。")
    if len(set(requires)) != len(requires):
        raise ValueError("重复的技能适用路径。")
    for filename in requires + [raw["artifact"], raw["script"]]:
        relative(filename)
    if raw["artifact"] in requires or raw["artifact"] == raw["script"]:
        raise ValueError("验证产物必须与脚本及输入分开。")
    if not raw["script"].lower().endswith(".py"):
        raise ValueError("此版本仅保存经验证的标准 Python 脚本。")
    script = text(bounded(safe_path(cwd, raw["script"]), MAX_TEXT).decode("utf-8"))
    conditions = conditions_at(cwd, requires)
    marker = text(raw["expect"], 200)
    content = {"name": name, "description": description, "instructions": instructions, "stack": stack,
               "roles": roles, "requires": requires, "artifact": raw["artifact"], "expect": marker,
               "script": script}
    return content, conditions, raw["script"]


def conditions_at(cwd, requires):
    return {name: artifact(cwd, name)["sha256"] for name in requires}


def markdown(content):
    return ("---\nname: " + content["name"] + "\ndescription: " + json.dumps(content["description"], ensure_ascii=False)
            + "\n---\n\n" + content["instructions"] + "\n")

