"""Native, one-turn App Server transport for the foreground Discussion only."""
from collections import deque
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import sys
from threading import Thread
from time import monotonic, time

from .native import await_exit, drain
from .client import ClientError
from .settings import write_json
from .winprocess import OwnedProcess, ProcessUnknown, StartFailure
from .workflow import WorkerFailure


def reply_prefix(source):
    """Project the complete characters of the top-level `reply` string."""
    decoder = json.JSONDecoder()
    source = source.lstrip()
    if not source.startswith("{"):
        return None
    cursor = 1
    try:
        while True:
            while source[cursor:cursor+1] in (" ", "\t", "\r", "\n", ","):
                cursor += 1
            key, cursor = decoder.raw_decode(source, cursor)
            match = re.match(r"\s*:\s*", source[cursor:])
            if not match:
                return None
            cursor += match.end()
            if key == "reply":
                if source[cursor:cursor+1] != '"':
                    return None
                scanned = re.match(r'"(?:[^"\\]|\\(?:["\\/bfnrt]|u[\da-fA-F]{4}))*', source[cursor:])
                fragment = scanned.group()
                value = json.loads(fragment + '"')
                # An escaped UTF-16 high surrogate may arrive before its low half.
                if value and 0xD800 <= ord(value[-1]) <= 0xDBFF:
                    value = value[:-1]
                return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
            _, cursor = decoder.raw_decode(source, cursor)
    except (ValueError, IndexError, UnicodeError):
        return None


def app_command():
    return ["app-server", "--listen", "stdio://", "--disable", "multi_agent", "--disable", "multi_agent_v2"]


def reader_arguments(directory, materials, filename="bound-attachments.json"):
    if not materials:
        return []
    manifest = directory / filename
    write_json(manifest, materials)
    helper = Path(__file__).with_name("attachment_tool.py")
    return ["-c", "mcp_servers.aidw_bound_materials.command=" + json.dumps(sys._base_executable, ensure_ascii=False),
            "-c", "mcp_servers.aidw_bound_materials.args=" + json.dumps(
                ["-I", "-B", "-X", "utf8", str(helper), str(manifest)], ensure_ascii=False)]


class RPC:
    def __init__(self, process):
        self.process = process
        self.queue = Queue()
        self.pending = deque()
        self.counter = 0

        def read():
            try:
                drain(process.stdout, self.receive)
            finally:
                self.queue.put(None)

        self.readers = [Thread(target=read, daemon=True),
                        Thread(target=drain, args=(process.stderr, lambda _: None), daemon=True)]
        for reader in self.readers:
            reader.start()

    def receive(self, line):
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                self.queue.put(value)
        except (ValueError, UnicodeError):
            pass

    def send(self, value):
        self.process.stdin.write(json.dumps(value, ensure_ascii=True).encode() + b"\n")
        self.process.stdin.flush()

    def request(self, method, params, seconds=12, stop=lambda: False, handler=None):
        self.counter += 1
        number = self.counter
        self.send({"id": number, "method": method, "params": params})
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            if stop():
                raise InterruptedError("当前讨论已停止。")
            try:
                value = self.queue.get(timeout=.1)
            except Empty:
                continue
            if value is None:
                raise ValueError(f"Codex 在 {method} 返回前结束。")
            if value.get("id") == number and "method" not in value:
                if "error" in value:
                    error = value["error"]
                    raise ValueError(f"Codex {method} 拒绝请求（{error.get('code')}）。{str(error.get('message', ''))[:280]}")
                return value.get("result") or {}
            if "id" in value and "method" in value:
                self.send({"id": value["id"], "error": {"code": -32601, "message": "No foreground approval or client tools"}})
            elif handler:
                handler(value)
            else:
                self.pending.append(value)
        raise TimeoutError(f"等待 Codex {method} 超时。")

    def initialize(self, workspace, model=None, stop=lambda: False):
        from .network import thread_policy

        info = self.request("initialize", {"clientInfo": {"name": "aidw_discussion", "version": "0.5.0"},
                                           "capabilities": {"experimentalApi": True}}, stop=stop)
        self.send({"method": "initialized"})
        thread = self.request("thread/start", {"cwd": str(workspace), "model": model, "ephemeral": True,
                                              **thread_policy("discussion"), "approvalPolicy": "never"}, stop=stop)
        return info, thread


def cleanup(process, rpc, metadata):
    try:
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            metadata["exit_code"] = await_exit(process, 4)
        except (TimeoutError, OSError):
            process.terminate()
            metadata["job_termination_requested"] = True
            metadata["exit_code"] = await_exit(process, 4)
        metadata["job_drained"] = True
        return True
    except (TimeoutError, OSError, ProcessUnknown):
        metadata["job_drained"] = False
        return False
    finally:
        for reader in rpc.readers if rpc else ():
            reader.join(.4)
        process.close()


def run(worker, workspace, prompt, schema, directory, options, launched):
    stop = options["stop_requested"]
    notify = options["stream"]
    metadata = worker.metadata = {"requested": options["model"], "requested_effort": options.get("effort"),
                                 "transport": "codex-app-server-stdio", "turn_started": False, "turn_completed": False}
    if stop():
        raise WorkerFailure("已在模型调用前停止。", safe_exit=True, kind="stopped")
    process, rpc = None, None
    error = None
    output = None
    terminal = None
    deltas, visible, finals, phases = {}, {}, {}, {}
    turn = thread_id = None
    start = monotonic()
    commands = []
    activity = options.get("event_sink") or (lambda _: None)

    def receive(frame):
        nonlocal terminal
        method, params = frame.get("method"), frame.get("params") or {}
        if params.get("threadId") != thread_id:
            return
        if method == "turn/completed" and params.get("turn", {}).get("id") == turn:
            terminal = params["turn"]
            metadata.update(native_finished_at=time(), native_status=terminal.get("status"))
        if params.get("turnId") != turn:
            return
        if method == "thread/tokenUsage/updated":
            total = params.get("tokenUsage", {}).get("total", {})
            fields = {key: total[provider] for key, provider in (("input_tokens", "inputTokens"),
                       ("cached_input_tokens", "cachedInputTokens"), ("output_tokens", "outputTokens"))
                      if type(total.get(provider)) is int and total[provider] >= 0}
            if fields:
                metadata["cli_usage"] = fields
        if method in ("item/started", "item/completed"):
            item = params.get("item") or {}
            if item.get("type") == "agentMessage":
                phases[item["id"]] = item.get("phase")
                if method == "item/completed" and item.get("phase") != "commentary":
                    finals[item["id"]] = item.get("text", "")
            if item.get("type") == "commandExecution":
                activity({"kind": method, "item_id": item.get("id"), "command": item.get("command"),
                          "exit_code": item.get("exitCode"), "output": item.get("aggregatedOutput")})
                if method == "item/completed":
                    commands.append({"command": str(item.get("command", ""))[:500], "exit_code": item.get("exitCode")})
            if item.get("type") == "mcpToolCall" and item.get("server") == "aidw_bound_materials" and method == "item/completed":
                arguments = item.get("arguments") or {}
                observed_result = item.get("result") or {}
                activity({"kind": "material_tool.item.completed", "status": item.get("status"),
                          "attachment_id": arguments.get("id") if isinstance(arguments, dict) else None,
                          "read_ok": bool(observed_result.get("content")) and not (
                              observed_result.get("isError") or observed_result.get("is_error"))})
                commands.append({"tool": item.get("tool"), "server": item["server"], "status": item.get("status"),
                                 "arguments": item.get("arguments"), "id": item.get("id")})
        if method == "item/agentMessage/delta":
            item_id = params.get("itemId")
            if not item_id or phases.get(item_id) == "commentary" or not isinstance(params.get("delta"), str):
                return
            previous = deltas.get(item_id, "")
            frame_text = previous + params["delta"]
            if len(frame_text) > 200_000:
                raise ValueError("模型输出超过本次 Discussion 上限。")
            deltas[item_id] = frame_text
            prefix = reply_prefix(frame_text)
            if prefix and prefix != visible.get(item_id):
                visible[item_id] = prefix
                notify(prefix, time())

    try:
        if worker.client:
            metadata.update(client_executable=worker.client.path, client_version=worker.client.version)
            worker.client.check()
        args = worker.discussion_command(directory, options.get("attachment_materials", []))
        process = OwnedProcess.start(worker.executable, args, workspace, launched,
                                     env=os.environ | {"PYTHONUTF8": "1"})
        metadata["process"] = process.identity
        rpc = RPC(process)
        _, thread = rpc.initialize(workspace, options["model"], stop)
        thread_id = thread["thread"]["id"]
        metadata["thread"] = thread_id
        from .network import policy_fields
        metadata["network"] = {"requested": "default", "role": "discussion",
                               "status": "native_readback", **policy_fields(thread)}
        if metadata["network"]["sandbox"] != "readOnly":
            raise ValueError("Discussion 原生只读策略未获确认。")
        images = options.get("images", [])
        metadata["native_images"] = [str(image) for image in images]
        inputs = [{"type": "text", "text": prompt, "text_elements": []}]
        inputs.extend({"type": "localImage", "path": str(image)} for image in images)
        if stop():
            raise InterruptedError("已在模型调用前停止。")
        result = rpc.request("turn/start", {"threadId": thread_id, "input": inputs, "model": options["model"],
                            "effort": options.get("effort"), "outputSchema": schema}, seconds=20)
        turn = result["turn"]["id"]
        metadata.update(turn=turn, turn_started=True)
        interrupted = False
        deadline = start + options["timeout"]
        while terminal is None:
            if not interrupted and (stop() or monotonic() >= deadline):
                interrupted = True
                metadata["interrupt_reason"] = "stopped" if stop() else "timeout"
                rpc.request("turn/interrupt", {"threadId": thread_id, "turnId": turn}, seconds=4, handler=receive)
                metadata["interrupt_acknowledged"] = True
                deadline = monotonic() + 4
            if interrupted and monotonic() >= deadline:
                raise InterruptedError("讨论已停止或超时，未收到模型终态。")
            try:
                frame = rpc.pending.popleft() if rpc.pending else rpc.queue.get(timeout=.09)
            except Empty:
                continue
            if frame is None:
                raise ValueError("Codex 连接已关闭，缺少讨论终态。")
            if "id" in frame and "method" in frame:
                rpc.send({"id": frame["id"], "error": {"code": -32601, "message": "No foreground approval or client tools"}})
            else:
                receive(frame)
        if interrupted or stop() or terminal.get("status") == "interrupted":
            raise InterruptedError("讨论已停止或超时；保留部分内容。")
        if terminal.get("status") != "completed":
            raise ValueError("Codex 未能完成讨论。" + str((terminal.get("error") or {}).get("message", ""))[:280])
        if not finals:
            raise ValueError("未取得完整的 Discussion 正文。")
        final_id, final = list(finals.items())[-1]
        output = json.loads(final)
        if not isinstance(output, dict) or not isinstance(output.get("reply"), str):
            raise ValueError("Discussion 正文结构无效。")
        if visible and (set(visible) != {final_id} or not output["reply"].startswith(visible[final_id])):
            raise ValueError("正文增量与原生终态不一致；未应用部分内容。")
        metadata["turn_completed"] = True
    except (OSError, ValueError, KeyError, TypeError, ProcessUnknown, ClientError) as failure:
        error = failure
    safe = cleanup(process, rpc, metadata) if process else not isinstance(error, StartFailure) or error.safe_exit
    if error or not safe:
        stopped = bool(metadata.get("interrupt_reason") or isinstance(error, InterruptedError))
        label = "图像请求未完成。" if options.get("images") and not stopped else ""
        raise WorkerFailure(label + (str(error) if error else "无法确认本请求进程已退出。"), safe_exit=safe,
                            kind="stopped" if stopped else "discussion_transport") from error
    return output, commands
