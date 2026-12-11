"""Read the installed Codex account and model catalog without opening a model turn."""
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic

from .client import ClientError, read_version
from .journal import RunError
from .native import await_exit, drain
from .settings import EFFORT, MODEL_ID
from .winprocess import OwnedProcess


class CatalogError(RunError):
    pass


def version(executable, cwd):
    try:
        return read_version(executable, cwd)
    except ClientError as error:
        raise CatalogError(str(error)) from error


def list_models(executable, cwd, *, cli_version=None):
    cli_version = cli_version or version(executable, cwd)
    process = OwnedProcess.start(executable, ["app-server", "--listen", "stdio://"], cwd, lambda _: None)
    messages = Queue()
    deadline = monotonic() + 24
    request_id = 0

    def receive(line):
        try:
            value = json.loads(line)
        except (ValueError, UnicodeError):
            return
        if isinstance(value, dict) and type(value.get("id")) is int and "method" not in value:
            messages.put(value)

    def read():
        try:
            drain(process.stdout, receive)
        finally:
            messages.put(None)

    readers = [Thread(target=read, daemon=True),
               Thread(target=drain, args=(process.stderr, lambda _: None), daemon=True)]
    for reader in readers:
        reader.start()

    def send(payload):
        process.stdin.write(json.dumps(payload).encode() + b"\n")
        process.stdin.flush()

    def request(method, params):
        nonlocal request_id
        request_id += 1
        try:
            send({"id": request_id, "method": method, "params": params})
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise Empty
                reply = messages.get(timeout=remaining)
                if reply is None:
                    raise CatalogError(f"Codex 提前结束，未收到 {method} 响应。")
                if reply["id"] == request_id:
                    break
        except Empty as error:
            raise CatalogError(f"等待 Codex {method} 超时。") from error
        except BrokenPipeError as error:
            raise CatalogError(f"Codex 在 {method} 前关闭了连接。") from error
        if rpc_error := reply.get("error"):
            code = rpc_error.get("code") if isinstance(rpc_error, dict) else None
            hint = "。该客户端可能不支持此查询" if code == -32601 else ""
            raise CatalogError(f"Codex {method} 返回错误（{code}）{hint}。")
        result = reply.get("result")
        if not isinstance(result, dict):
            raise CatalogError(f"Codex {method} 未返回对象。")
        return result

    try:
        request("initialize", {"clientInfo": {"name": "aidw_m2r", "version": "0.2.0"},
                               "capabilities": {"experimentalApi": True}})
        send({"method": "initialized"})
        auth = request("account/read", {"refreshToken": False})
        account = auth.get("account") or {}
        account_type = account.get("type")
        account_type = account_type if account_type in {"chatgpt", "apiKey", "amazonBedrock"} else None
        models = {}
        if account_type:
            cursor, seen = None, set()
            while True:
                params = {"includeHidden": False, "limit": 80}
                if cursor:
                    params["cursor"] = cursor
                page = request("model/list", params)
                if not isinstance(page.get("data"), list):
                    raise CatalogError("Codex 模型目录格式无效。")
                for row in model_rows(page["data"]):
                    models.setdefault(row["id"], row)
                cursor = page.get("nextCursor")
                if cursor is None:
                    break
                if not isinstance(cursor, str) or not cursor or cursor in seen:
                    raise CatalogError("Codex 模型目录分页游标无效或重复。")
                seen.add(cursor)
        result = {"version": cli_version, "account": account_type, "models": list(models.values()),
                  "executable": str(Path(executable)), "model_turns": 0}
    finally:
        process.stdin.close()
        try:
            try:
                exit_code = await_exit(process, 5)
            except TimeoutError:
                process.terminate()
                exit_code = await_exit(process, 5)
        finally:
            for reader in readers:
                reader.join(timeout=1)
            process.close()
    if exit_code:
        raise CatalogError(f"Codex 模型目录进程异常退出（{exit_code}）。")
    return result


def model_rows(rows):
    for row in rows:
        if not isinstance(row, dict) or row.get("hidden"):
            continue
        ident = row.get("model")
        if not isinstance(ident, str) or not MODEL_ID.fullmatch(ident):
            continue
        values = row.get("supportedReasoningEfforts")
        if not isinstance(values, list):
            values = []
        efforts = [item.get("reasoningEffort") for item in values if isinstance(item, dict)]
        efforts = list(dict.fromkeys(item for item in efforts if isinstance(item, str) and EFFORT.fullmatch(item)))
        default = row.get("defaultReasoningEffort")
        display_name = row.get("displayName")
        display_name = display_name.strip() if isinstance(display_name, str) else ""
        item = {"id": ident, "display_name": display_name or ident, "efforts": efforts,
                "default_effort": default if default in efforts else None,
                "default": row.get("isDefault") is True}
        if isinstance(row.get("inputModalities"), list):
            item["input_modalities"] = [value for value in row["inputModalities"] if value in ("text", "image")]
        yield item
