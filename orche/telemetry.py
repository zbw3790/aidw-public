"""Append-only local diagnostics. The run ledger remains authoritative."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from time import time
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile


REDACTED = "[已脱敏]"
_SECRET_KEY = re.compile(r"(?i)^(?:authorization|cookie|set-cookie|headers?|environment|env|"
                         r"(?:access_|refresh_|id_)?token|password|passwd|secret|api[-_]?key|private[-_]?key)$")
_ASSIGNMENT = re.compile(r"""(?ix)(\b[\w-]*(?:authorization|cookie|api[-_]?key|password|passwd|secret|private[-_]?key|token)["']?\s*(?:[:=]|\s+))(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)""")
_BEARER = re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._+/=-]{6,}")
_HEADER = re.compile(r"(?im)(^\s*(?:[<>]\s*)?(?:authorization|proxy-authorization|set-cookie|cookie)\s*:\s*)[^\r\n]+")
_TOKENS = re.compile(r"\b(?:sk-[\w-]{12,}|gh[pousr]_[\w]{15,}|github_pat_[\w]+|"
                     r"eyJ[a-zA-Z0-9_-]{8,}\.[\w-]+\.[\w-]+|AKIA[A-Z0-9]{16})\b")
_PRIVATE = re.compile(r"-----BEGIN [^-\r\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)")
_URL = re.compile(r"""(?i)(https?://)([^\s<>\x22'?#]+)(?:[?#][^\s<>\x22']*)?""")
_ID = re.compile(r"^[a-f0-9]{32}$")


def _safe_url(match):
    scheme, address = match.groups()
    if "@" in address.partition("/")[0]:
        address = REDACTED + "@" + address.split("@", 1)[1]
    return scheme + address + ("?" + REDACTED if "?" in match[0] else "")


def scrub(value, limit=12000, depth=0):
    if depth > 9:
        return "[深度限制]"
    if isinstance(value, str):
        if len(value) > 500_000:
            return "[超大内容未收集]"
        value = _PRIVATE.sub(REDACTED, value)
        value = _HEADER.sub(r"\1" + REDACTED, value)
        value = _BEARER.sub(REDACTED, value)
        value = _ASSIGNMENT.sub(r"\1" + REDACTED, value)
        value = _TOKENS.sub(REDACTED, value)
        value = _URL.sub(_safe_url, value)
        return value if len(value) <= limit else value[:limit] + "\n[已截断]"
    if isinstance(value, dict):
        return {key: REDACTED if _SECRET_KEY.fullmatch(key) else scrub(item, limit, depth + 1)
                for key, item in list(value.items())[:100] if isinstance(key, str)}
    if isinstance(value, (tuple, list)):
        result = [scrub(item, limit, depth + 1) for item in value[:100]]
        return result + (["[其余项目未收集]"] if len(value) > 100 else [])
    return value if isinstance(value, (int, float, bool)) or value is None else str(type(value).__name__)


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


class Telemetry:
    def __init__(self, root, *, segment_bytes=2**20):
        self.directory = Path(root) / "diagnostics"
        self.segment_bytes = segment_bytes
        self.error = None

    def emit(self, module, event, *, level="INFO", state=None, data=None, origin="observed"):
        from .journal import lock

        state = state or {}
        pending = state.get("pending") or {}
        ident = uuid4().hex
        try:
            row = {"id": ident, "module": module, "event": event, "level": level, "origin": origin,
                   "project": state.get("project"), "run": state.get("id"),
                   "turn": pending.get("turn"), "role": pending.get("stage"),
                   "step": pending.get("step_id"), "data": scrub(data)}
            self.directory.mkdir(parents=True, exist_ok=True)
            with lock(self.directory / "append.lock", wait=True):
                segments = sorted(self.directory.glob("events-*.jsonl"))
                number = int(segments[-1].stem.split("-")[-1]) if segments else 1
                path = self.segment(number)
                offset = path.stat().st_size if path.exists() else 0
                row["at"] = time()
                row["order"] = f"{number}.{offset}"
                payload = encoded(row)
                if len(payload) > 125000:
                    row["data"] = {"content": "[事件总体积超限，未收集]"}
                    payload = encoded(row)
                if offset and offset + len(payload) > self.segment_bytes:
                    path = self.segment(number + 1)
                    row["order"] = f"{number + 1}.0"
                    payload = encoded(row)
                with path.open("a+b") as stream:
                    stream.seek(0, os.SEEK_END)
                    size = stream.tell()
                    if size:
                        stream.seek(-1, os.SEEK_END)
                        if stream.read(1) != b"\n":
                            # Preserve the damaged bytes. Readers skip their original line.
                            stream.write(b"\n")
                            row["order"] = f"{number}.{size + 1}"
                            payload = encoded(row)
                    stream.write(payload)
                    stream.flush()
                    if level in {"WARNING", "ERROR", "CRITICAL"}:
                        os.fsync(stream.fileno())
            if self.error:
                self.error["last_write_succeeded_at"] = time()
            return ident
        except (OSError, ValueError, TypeError) as error:
            self.error = {"last_error_at": time(), "type": type(error).__name__, "potential_gap": True}
            return None

    def segment(self, number):
        return self.directory / f"events-{number:09d}.jsonl"

    def query(self, filters=None, *, cursor="", limit=50, time_bounds=(None,None)):
        filters = filters or {}
        limit = min(max(int(limit), 1), 150)
        files = sorted(self.directory.glob("events-*.jsonl"), reverse=True)
        boundary = tuple(map(int, cursor.split("."))) if re.fullmatch(r"\d{1,9}\.\d{1,12}", cursor) else None
        rows, damaged, scanned = [], 0, 0
        keyword = filters.get("q", "").casefold()[:180]
        for path in files:
            number = int(path.stem.split("-")[-1])
            if boundary and number > boundary[0]:
                continue
            offset = None
            if boundary and number == boundary[0]:
                offset = boundary[1]
            try:
                with path.open("rb") as stream:
                    content = stream.read(min(offset, self.segment_bytes + 125001) if offset is not None
                                          else self.segment_bytes + 125001)
            except OSError:
                damaged += 1
                continue
            position = len(content)
            for line in reversed(content.splitlines(keepends=True)):
                position -= len(line)
                scanned += 1
                if scanned > 4000 or len(rows) == limit:
                    return {"events": rows, "cursor": f"{number}.{position + len(line)}", "damaged": damaged,
                            "health": self.error}
                try:
                    row = json.loads(line) if line.endswith(b"\n") else None
                    if not isinstance(row, dict):
                        raise ValueError()
                except (UnicodeError, ValueError):
                    damaged += 1
                    continue
                if any(str(row.get(key, "")) != value for key, value in filters.items() if key != "q" and value):
                    continue
                begin,end = time_bounds
                at = row.get("at")
                if (begin is not None or end is not None) and (type(at) not in {int,float} or
                        begin is not None and at < begin or end is not None and at >= end):
                    continue
                if keyword and keyword not in json.dumps(row, ensure_ascii=False).casefold():
                    continue
                rows.append(row)
        return {"events": rows, "cursor": None, "damaged": damaged, "health": self.error}

    def bundle_prefix(self, state, project=None):
        from .journal import project_key

        ident = state["id"] if state else ("project-" + project_key(project)[:24] if project else "system")
        if state and not _ID.fullmatch(ident):
            raise ValueError("运行编号无效。")
        return f"diagnostic-{ident}-"

    def archive(self, state=None, *, project=None, automatic=False, system=None, recovery=None):
        prefix = self.bundle_prefix(state, project)
        folder = self.directory / "bundles"
        folder.mkdir(parents=True, exist_ok=True)
        cause = ((state or {}).get("recovery") or {}).get("current") or {}
        key = cause.get("id") or (state.get("pause_source"), state.get("turns")) if state else "system"
        tag = sha256(encoded(key)).hexdigest()[:16] if automatic else uuid4().hex[:16]
        name = prefix + tag + ".zip"
        path = folder / name
        if automatic and path.is_file():
            return path
        filters = {"run": state["id"]} if state else ({"project": str(project)} if project else {})
        logs = self.query(filters, limit=150)
        if cause.get("event") and not any(row["id"] == cause["event"] for row in logs["events"]):
            key_event = self.query(filters | {"id": cause["event"]}, limit=1)
        else:
            key_event = {"events": []}
        snapshot = {key: state.get(key) for key in ("id", "project", "workspace", "status", "stage", "turns", "repairs",
                    "options", "pause_source", "note", "plan_revision", "plan_document", "progress", "pending", "pause_events", "observations", "blocks")} if state else None
        files = {"START_HERE.md": ("# AIDW 诊断快照\n\n"
                 "快照包含最多 150 条可用事件。事件与运行权威账本分开保存。"
                 "内容按模式脱敏并限长，分享前请核对预览。未收集完整工程、原始对话、账户配置或隐藏推理。"
                 "进行中的运行可能在生成快照时继续变化。\n").encode(),
                 "SYSTEM.json": encoded(scrub({"at": time(), "system": system, "log_health": logs["health"],
                                               "damaged_lines_seen": logs["damaged"], "has_older": bool(logs["cursor"])})),
                 "RUN_STATE.json": encoded(scrub(snapshot)), "RECOVERY.json": encoded(scrub(recovery)),
                 "EVENTS.jsonl": b"".join(encoded(row) for row in reversed(logs["events"])),
                 "evidence/INDEX.json": encoded(scrub({"fault": cause, "additional_events": key_event["events"]}))}
        files["MANIFEST.sha256"] = "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in files.items()).encode()
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as bundle:
            for item, contents in files.items():
                bundle.writestr(item, contents)
        temporary = folder / (name + "." + uuid4().hex + ".tmp")
        try:
            temporary.write_bytes(buffer.getbuffer())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return path
