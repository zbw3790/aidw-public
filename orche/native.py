"""Run the installed Codex CLI with the user's normal policy and login."""
from collections import Counter, deque
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryFile
from threading import Lock
from time import monotonic, sleep, time

from . import network
from .client import ClientError
from .winprocess import OwnedProcess, ProcessUnknown, StartFailure, console_broker, quiescent
from .workflow import WorkerFailure, IncompleteReply
from .proposal import ProposalError

EVENT_LIMIT = 1024 * 1024
RESULT_LIMIT = 128 * 1024
EXIT_GRACE = 2.0
CLEANUP_GRACE = 4.0
MATERIAL_TOOL = "aidw_bound_materials"
ACTIVITY_FRAME = re.compile(rb'^\s*\{\s*"type"\s*:\s*"item\.(?:started|updated|completed)"\s*,'
                            rb'\s*"item"\s*:\s*\{[^{}]{0,2048}?"type"\s*:\s*'
                            rb'"(?:command_execution|agent_message|reasoning|file_change|mcp_tool_call)"\s*[,}]')
MATERIAL_FRAME = re.compile(rb'^\s*\{\s*"type"\s*:\s*"item\.completed"\s*,\s*"item"\s*:\s*\{'
                            rb'[^{}]{0,2048}?"type"\s*:\s*"mcp_tool_call"\s*,'
                            rb'[^{}]{0,2048}?"server"\s*:\s*"aidw_bound_materials"\s*,'
                            rb'\s*"tool"\s*:\s*"read_attachment"')


def classify(text):
    text = text.casefold()
    if any(value in text for value in ("model_not_found", "model_not_in_accessible_catalog", "does not have access to model")):
        return "model_unavailable"
    if any(value in text for value in ("unsupported reasoning", "invalid reasoning", "unsupported model", "invalid model",
                                       "unsupported value: 'minimal'", "invalid_model")):
        return "model_argument"
    if any(value in text for value in ("unexpected argument", "unknown feature", "unrecognized subcommand")):
        return "client_incompatible"
    if any(value in text for value in ("createdesktopw", "permission denied", "access is denied", "sandbox:")):
        return "environment"
    if any(value in text for value in ("authentication", "not logged in", "unauthorized", "invalid api key")):
        return "login"
    if any(value in text for value in ("insufficient_quota", "quota exceeded", "billing_hard_limit", "usage limit reached")):
        return "quota"
    if any(value in text for value in ("rate limit", "429 too many", "503 service", "temporarily unavailable",
                                       "overloaded", "stream disconnected")):
        return "transient"
    return None


class Events:
    def __init__(self, activity=lambda **fields: None):
        self.activity = activity
        self.commands = []
        self.failure = None
        self.finished = False
        self.started = False
        self.failed = False
        self.errors = False
        self.model = None
        self.effort = None
        self.inflight = Counter()
        self.other_tools=set()
        self.unmatched_completions = 0
        self.command_count = 0
        self.usage = None

    def receive(self, line):
        try:
            event = json.loads(line.decode("utf-8-sig"))
        except UnicodeDecodeError:
            self.activity(kind="encoding_warning", category="invalid_cli_utf8")
            return
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind in {"turn.started", "turn.completed", "error", "turn.failed"}:
            native_error = event.get("error")
            native_error = native_error if isinstance(native_error, dict) else {}
            self.activity(kind=kind, message=native_error.get("message") or event.get("message"),
                          code=native_error.get("code") or event.get("code"))
        if kind == "turn.completed":
            self.finished = True
            usage = event.get("usage")
            if isinstance(usage, dict):
                self.usage = {key: usage[key] for key in ("input_tokens", "cached_input_tokens", "output_tokens")
                              if type(usage.get(key)) is int and usage[key] >= 0}
        if kind == "turn.started":
            self.started = True
        if kind in {"error", "turn.failed"}:
            self.errors = True
            self.failed = self.failed or kind == "turn.failed"
            self.failure = classify(line.decode("utf-8", errors="replace")) or self.failure
        item = event.get("item")
        if kind in {"turn.started", "turn.completed"}:
            observed = event.get("turn") or event.get("response") or event
            if isinstance(observed, dict):
                for key, target in (("model", "model"), ("reasoning_effort", "effort")):
                    if isinstance(observed.get(key), str):
                        setattr(self, target, observed[key][:128])
        if kind in {"item.started", "item.completed"} and isinstance(item, dict):
            if item.get("type") in {"mcp_tool_call","file_change","web_search","collab_tool_call"}:
                key=(item.get("type"),str(item.get("id")))
                if kind=="item.started":
                    self.other_tools.add(key)
                else:
                    self.other_tools.discard(key)
                if not (item.get("type")=="mcp_tool_call" and item.get("server")==MATERIAL_TOOL and item.get("tool")=="read_attachment"):
                    self.activity(kind="tool."+kind,tool_id=item.get("id"),tool=item.get("type"),status=item.get("status"))
            if item.get("type") == "command_execution":
                key = item.get("id")
                if not isinstance(key, str) or not key:
                    key = ("command", item.get("command")) if isinstance(item.get("command"), str) else None
                if kind == "item.started":
                    self.inflight[key] += 1
                elif key is not None and self.inflight[key]:
                    self.inflight[key] -= 1
                    if not self.inflight[key]:
                        del self.inflight[key]
                else:
                    self.unmatched_completions += 1
                if kind == "item.completed" and type(item.get("exit_code")) is int:
                    self.command_count += 1
                self.activity(kind=kind, command=item.get("command"), exit_code=item.get("exit_code"),
                              tool_id=item.get("id"), status=item.get("status"),
                              sequence=self.command_count if kind == "item.completed" else None,
                              output=item.get("aggregated_output"))
            if item.get("type") == "agent_message" and kind == "item.completed":
                self.activity(kind="agent_message", message=item.get("text"))
            if item.get("type") == "mcp_tool_call" and item.get("server") == MATERIAL_TOOL and item.get("tool") == "read_attachment":
                result = item.get("result") or {}
                blocks = [block for block in (result.get("content") or []) if isinstance(block, dict) and block.get("type") == "image"]
                image = blocks[0] if blocks else {}
                data = image.get("data")
                arguments = item.get("arguments")
                self.activity(kind="material_tool." + kind, tool=item["tool"], server=item["server"],
                              tool_id=item.get("id"), status=item.get("status"),
                              attachment_id=arguments.get("id") if isinstance(arguments, dict) else None,
                              read_ok=bool(result.get("content")) and not (result.get("isError") or result.get("is_error")),
                              image_mime=image.get("mimeType"), image_blocks=len(blocks),
                              encoded_chars=len(data) if isinstance(data, str) else None)
        if (kind == "item.completed" and isinstance(item, dict) and item.get("type") == "command_execution"
                and isinstance(item.get("command"), str) and type(item.get("exit_code")) is int):
            self.commands.append({"sequence": self.command_count, "command": item["command"][:1024],
                                  "exit_code": item["exit_code"]})


def drain(stream, consume):
    truncated = False
    while line := stream.readline(EVENT_LIMIT + 1):
        complete = line.endswith(b"\n")
        if not truncated and len(line) <= EVENT_LIMIT and (complete or len(line) < EVENT_LIMIT):
            consume(line)
        truncated = not complete


class StopRequested(Exception):
    pass


def await_exit(process, timeout, stop_requested=lambda: False):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        code = process.poll()
        if code is not None and process.active() == 0:
            return code
        if stop_requested():
            raise StopRequested
        sleep(.04)
    raise TimeoutError


class Output:
    """Read only bytes already available. There is no reader thread holding a pipe lock."""
    def __init__(self, stream, consume, *, image_event_limit=0):
        self.stream, self.consume = stream, consume
        self.buffer = bytearray()
        self.skipping = self.eof = False
        self.truncated_event = False
        self.truncated_activity = 0
        self.truncated_protocol = False
        self.image_event_limit = image_event_limit

    def line_limit(self, more):
        if self.image_event_limit and len(self.buffer) + len(more) > EVENT_LIMIT:
            prefix = self.buffer[:4096]
            if len(prefix) < 4096:
                prefix += more[:4096 - len(prefix)]
            if MATERIAL_FRAME.match(prefix):
                return self.image_event_limit
        return EVENT_LIMIT

    def pump(self, process):
        if self.eof:
            return
        data = process.output(self.stream)
        if data is None:
            self.eof = True
            if self.buffer and not self.skipping:
                self.consume(bytes(self.buffer))
            return
        while data:
            line, newline, data = data.partition(b"\n")
            if not self.skipping and len(self.buffer) + len(line) <= self.line_limit(line):
                self.buffer.extend(line)
            else:
                if not self.skipping:
                    prefix = self.buffer[:4096]
                    if len(prefix) < 4096:
                        prefix += line[:4096 - len(prefix)]
                    if prefix.lstrip().startswith(b"{"):
                        self.truncated_event = True
                        if ACTIVITY_FRAME.match(prefix):
                            self.truncated_activity += 1
                        else:
                            self.truncated_protocol = True
                self.skipping = True
                self.buffer.clear()
            if newline:
                if not self.skipping:
                    self.consume(bytes(self.buffer))
                self.buffer.clear()
                self.skipping = False
            else:
                break


def settle(process, outputs, events, seconds, stop, brokers, telemetry, activity):
    # Work duration is a signal, never a reason to kill a healthy worker.
    exit_deadline = drain_deadline = cleanup_deadline = None
    action = None
    waited_for_command = False
    exit_code = None
    try:
        while True:
            for output in outputs:
                output.pump(process)
            now = monotonic()
            exit_code = process.poll()
            active = process.active()
            if exit_code is not None and exit_deadline is None:
                telemetry["main_exit_at"] = time()
                telemetry["active_at_main_exit"] = active
                activity(kind="lifecycle.main_exit", exit_code=exit_code, active=active)
                exit_deadline = now + EXIT_GRACE
            if active == 0 and "job_empty_at" not in telemetry:
                telemetry["job_empty_at"] = time()
                # A child can exit after PeekNamedPipe and before the Job query.
                # Give the now-empty Job's pipes their own bounded drain window.
                drain_deadline = now + EXIT_GRACE
            if all(output.eof for output in outputs):
                telemetry.setdefault("streams_drained_at", time())
            settled = exit_code is not None and active == 0 and all(output.eof for output in outputs)

            if action is None:
                if stop():
                    action = "stopped"
                elif exit_code is not None and not active and not all(output.eof for output in outputs) and now >= drain_deadline:
                    raise WorkerFailure("Job 已退出，输出管道仍未收尾。保留结果待核查。",
                                        safe_exit=True, kind="output_unverified")
                elif not settled and (exit_code is None or (active and events.inflight)):
                    if exit_deadline is not None and active:
                        waited_for_command = True
                        if "business_wait_at" not in telemetry:
                            telemetry["business_wait_at"] = time()
                            activity(kind="lifecycle.known_command_still_running", active=active)
                elif waited_for_command:
                    # A command can emit its completion just before its last child exits.
                    exit_deadline = now + EXIT_GRACE
                    waited_for_command = False
                elif active and now >= exit_deadline:
                    if (exit_code == 0 and events.started and events.finished and not events.errors
                            and not outputs[0].truncated_event):
                        evidence = telemetry["residual_processes"] = {}
                        action = "broker_cleanup" if process.only_brokers(brokers, evidence) else "unknown_residue"
                    else:
                        action = "unverified_children"
                if action and active:
                    telemetry["job_termination_at"] = time()
                    activity(kind="lifecycle.job_termination", action=action, active=active)
                    process.terminate()
                if action:
                    cleanup_deadline = now + CLEANUP_GRACE
                    telemetry["cleanup_action"] = action

            if settled:
                if action == "stopped" or stop():
                    telemetry["cancellation_gap"]=bool(getattr(events,"other_tools",None) or events.inflight or events.unmatched_completions
                        or outputs[0].truncated_protocol or outputs[0].truncated_activity)
                    raise WorkerFailure("已停止，受管进程和输出已收尾。", safe_exit=True, kind="stopped")
                gap = {"unfinished_commands": sum(events.inflight.values()),
                       "unmatched_completions": events.unmatched_completions,
                       "truncated_activity": outputs[0].truncated_activity}
                explained = exit_code == 0 and events.started and events.finished and not events.errors and action is None
                if action == "unverified_children" or outputs[0].truncated_protocol or (
                        any(gap.values()) and not explained) or (
                        action == "unknown_residue" and events.errors):
                    raise WorkerFailure("工种退出时仍有未核实的子进程或命令。已保全结果，需检查工程后继续。",
                                        safe_exit=True, kind="incomplete_work")
                if any(gap.values()):
                    telemetry["observation_gap"] = gap
                    activity(kind="lifecycle.observation_gap", **gap)
                return exit_code
            if cleanup_deadline is not None and now >= cleanup_deadline:
                raise WorkerFailure("有界清理后仍无法确认工种退出或输出完整。保留现场。",
                                    safe_exit=False, kind="unknown_exit")
            sleep(.02)
    except (OSError, KeyboardInterrupt) as error:
        safe = False
        kind = "stopped" if isinstance(error, KeyboardInterrupt) else "output_unverified"
        try:
            process.terminate()
            exit_code = await_exit(process, CLEANUP_GRACE)
            safe = True
            telemetry.setdefault("job_empty_at", time())
        except (OSError, TimeoutError):
            pass
        raise WorkerFailure("工种监测中断。请核查退出及已产生的结果。", safe_exit=safe, kind=kind) from error
    finally:
        telemetry["main_exit_code"] = exit_code


def structured_reply(raw,metadata):
    # Strip only a single Markdown envelope. No extra text or invented fields.
    text=raw.decode("utf-8-sig")
    wrapped=re.fullmatch(r"\s*```(?:json)?[ \t]*\r?\n(.*)\r?\n```\s*",text,re.S|re.I)
    if wrapped:
        value=json.loads(wrapped[1])
        if not isinstance(value,dict):
            raise ValueError("expected one object")
        metadata["local_format"]={"operation":"unwrap_json","raw_sha256":sha256(raw).hexdigest(),"calls":0}
        return value
    return json.loads(text)


class NativeCodex:
    quiescent = staticmethod(quiescent)

    def __init__(self, executable, *, client=None):
        self.executable = str(Path(shutil.which(executable) or executable).resolve(strict=True))
        self.client = client

    def independent_observer(self):
        return NativeCodex(self.executable, client=self.client)

    def command(self, stage, workspace, schema_file, result_file, options):
        roots = options.get("managed_write_roots")
        if roots is None:
            roots = (result_file.parent / "developer-temp",) if stage == "develop" else ()
        if stage not in network.WRITE_STAGES:
            roots = ()
        material_args = []
        if options.get("attachment_materials"):
            from .discussion_transport import reader_arguments
            material_args = reader_arguments(result_file.parent, options["attachment_materials"],
                                             result_file.stem + ".attachments.json")
        return [*material_args, "exec", "--cd", str(workspace), "--skip-git-repo-check", "--ephemeral", "--json",
                *network.launch_policy(stage), "-c", 'approval_policy="never"', "--color", "never",
                "--disable", "multi_agent", "--disable", "multi_agent_v2",
                "-c", 'model_reasoning_effort=' + json.dumps(options.get("effort", "medium")),
                *(["--output-schema", str(schema_file)] if schema_file else []),
                "--output-last-message", str(result_file),
                *(arg for root in roots for arg in ("--add-dir", str(root))),
                *(["--model", options["model"]] if options["model"] else []), "-"]

    def broker_paths(self):
        paths = {Path(self.executable).with_name("codex-exec-server.exe")}
        if console := console_broker():
            paths.add(console)
        return paths

    def discussion_command(self, directory, materials):
        from .discussion_transport import app_command, reader_arguments
        return reader_arguments(directory, materials) + network.launch_policy("discussion") + app_command()

    def keep_unsettled(self, result_file, turn):
        if type(turn) is not int:
            return
        try:
            if 0 < result_file.stat().st_size <= RESULT_LIMIT:
                path = result_file.with_name(f"turn-{turn}.unsettled.json")
                result_file.rename(path)
                self.metadata["unsettled_reply"] = path.name
        except OSError:
            pass

    def run(self, stage, workspace, prompt, schema, directory, options, launched):
        if stage == "discussion" and options.get("stream") and schema is not None:
            from .discussion_transport import run
            return run(self, workspace, prompt, schema, directory, options, launched)
        stop_requested = options.get("stop_requested", lambda: False)
        self.metadata = {"requested": None, "requested_effort": None, "provider_model": None,
                         "provider_effort": None, "turn_started": False, "turn_completed": False}
        if self.client:
            self.metadata.update(client_executable=self.client.path, client_version=self.client.version)
            try:
                self.client.check()
            except ClientError as error:
                raise WorkerFailure(str(error), safe_exit=True, kind="client_incompatible") from error
        if stop_requested():
            raise WorkerFailure("已停止，未启动本回合。", safe_exit=True, kind="stopped")
        turn = options.get("turn")
        tracked = schema is not None and type(turn) is int
        schema_file = directory / "reply-schema.json"
        result_file = directory / (f"turn-{turn}.reply.json" if tracked else "reply.json")
        activity = Activity(directory, turn, options.get("event_sink"))
        trace = self.metadata["lifecycle"] = {}
        phase = "prepare_reply"
        process = None
        try:
            if schema is not None:
                schema_file.write_text(json.dumps(schema), encoding="utf-8")
            else:
                schema_file = None
            result_file.unlink(missing_ok=True)
            phase = "prepare_work_directory"
            managed = options.get("managed_environment")
            workspace, env, roots = network.role_environment(stage, workspace, directory, create=True, managed=managed)
            self.metadata["network"] = {"requested": "default", "role": stage,
                                        "requested_sandbox": network.sandbox(stage), "status": "requested"}
            if self.client and options.get("skill_binding"):
                try:
                    self.metadata["skill_environment"] = network.environment_id(
                        self.executable, stage, workspace, env, roots)
                except (OSError, ValueError):
                    self.metadata["skill_environment"] = None
            if managed is not None:
                options = options | {"managed_write_roots": roots}
            argv = self.command(stage, workspace, schema_file, result_file, options)
            phase = "prepare_stdin"
            with TemporaryFile(dir=directory) as input_file:
                input_file.write(prompt.encode("utf-8"))
                input_file.seek(0)
                trace["stdin_ready_at"] = time()
                if stop_requested():
                    raise WorkerFailure("已停止，未启动本回合。", safe_exit=True, kind="stopped")
                phase = "start_worker"
                process = OwnedProcess.start(self.executable, argv, workspace, launched, env=env, input_file=input_file)
                phase = "close_stdin"
        except StartFailure as error:
            transient_save = error.phase == "journal.before_resume" and error.code in (5, 13, 32, 33)
            kind = "startup_checkpoint" if transient_save else "environment"
            self.metadata.update(startup_phase=error.phase, startup_code=error.code, startup_clean=error.safe_exit)
            activity(kind="lifecycle.start_failed", phase=error.phase, code=error.code)
            label = "恢复主线程前写入运行记录失败，可从原阶段重试" if transient_save else "请检查本机 CLI、工作目录或原生执行环境"
            raise WorkerFailure(f"Codex 启动于 {error.phase} 失败（系统错误 {error.code}）。{label}。",
                                safe_exit=error.safe_exit, kind=kind, retryable=transient_save) from error
        except OSError as error:
            code = getattr(error, "winerror", None) or error.errno
            safe = process is None
            if process is not None:
                try:
                    process.terminate()
                    await_exit(process, CLEANUP_GRACE)
                    safe = True
                except (OSError, TimeoutError):
                    pass
                finally:
                    process.close()
            self.metadata.update(startup_phase=phase, startup_code=code, startup_clean=safe)
            activity(kind="lifecycle.start_failed", phase=phase, code=code)
            raise WorkerFailure(f"Codex 启动于 {phase} 失败（系统错误 {code}）。",
                                safe_exit=safe, kind="environment") from error
        except ProcessUnknown as error:
            raise WorkerFailure(str(error), safe_exit=False, kind="unknown_exit") from error
        self.metadata.update(requested=options["model"], requested_effort=options.get("effort", "medium"))
        trace["resumed_at"] = time()
        events, diagnostics = Events(activity), deque(maxlen=12)

        def stderr(line):
            if result := classify(line.decode("utf-8", errors="replace")):
                diagnostics.append(result)
                activity(kind="diagnostic", category=result)

        from .attachments import MAX_FILE
        largest = max((row["size"] for row in options.get("attachment_materials", []) if row.get("image")), default=0)
        image_event_limit = EVENT_LIMIT + 4 * ((min(MAX_FILE, largest) + 2) // 3) if largest else 0
        outputs = (Output(process.stdout, events.receive, image_event_limit=image_event_limit), Output(process.stderr, stderr))
        failure = None
        try:
            code = settle(process, outputs, events, None, stop_requested, self.broker_paths(), trace, activity)
        except WorkerFailure as error:
            failure = error
            self.keep_unsettled(result_file, options.get("turn"))
            raise
        finally:
            self.metadata.update(provider_model=events.model, provider_effort=events.effort,
                                 exit_code=trace.get("main_exit_code"),
                                 turn_started=events.started, turn_completed=events.finished)
            if events.usage:
                self.metadata["cli_usage"] = events.usage
            try:
                process.close()
                trace["resources_released_at"] = time()
            except (OSError, ProcessUnknown) as error:
                trace["close_error"] = {"type": type(error).__name__,
                                        "code": getattr(error, "winerror", None) or getattr(error, "errno", None)}
                if failure is None:
                    self.keep_unsettled(result_file, options.get("turn"))
                    raise WorkerFailure("工种退出后无法确认资源释放，已保留回执待核对。",
                                        safe_exit=False, kind="unknown_exit") from error
        if code != 0 or events.failed:
            reason = events.failure or (diagnostics[-1] if diagnostics else None)
            label = {"environment": "本机权限或沙箱环境阻止了执行", "login": "需要核对 Codex 登录",
                     "transient": "服务暂时不可用", "quota": "模型服务额度已达上限",
                     "model_unavailable": "当前账户可调用目录不支持该模型",
                     "model_argument": "模型 ID 或推理强度不受支持",
                     "client_incompatible": "当前 Codex CLI 不支持所用调用参数"}.get(reason, "Codex 未正常完成")
            self.keep_unsettled(result_file, options.get("turn"))
            raise WorkerFailure(f"{label}（退出码 {code}）。", safe_exit=True,
                                retryable=reason == "transient", kind=reason or "execution")
        try:
            with result_file.open("rb") as stream:
                raw = stream.read(RESULT_LIMIT + 1)
            if not events.finished or len(raw) > RESULT_LIMIT:
                self.keep_unsettled(result_file, options.get("turn"))
                raise IncompleteReply("Codex 结果超限或缺少回合结束事件。")
            try:
                output = raw.decode("utf-8") if schema is None else structured_reply(raw,self.metadata)
            except (ValueError, UnicodeError) as error:
                raise ProposalError("INVALID_JSON", "response", "Codex 返回了无效的结果编码或格式。", kind="proposal_json") from error
        except OSError as error:
            raise IncompleteReply("Codex 没有写入结果。") from error
        except ValueError:
            self.keep_unsettled(result_file, options.get("turn"))
            raise
        if tracked:
            self.metadata["raw_reply"] = result_file.name
            self.metadata["raw_sha256"] = sha256(raw).hexdigest()
        else:
            result_file.unlink(missing_ok=True)
        return output, list(events.commands)


def excerpt(text, limit):
    if not isinstance(text, str):
        return None
    return re.sub(r"(?i)(bearer\s+|(?:api[_-]?key|(?:access|refresh)_token|password)\s*[:=]\s*)\S+",
                  r"\1[redacted]", text[-limit:])


def output_flags(value):
    if not isinstance(value, str):
        return {}
    return {"output_truncated": len(value) > 1400,
            "output_encoding_issue": "\ufffd" in value or "\0" in value}


class Activity:
    def __init__(self, directory, turn, sink=None):
        self.path = directory / f"turn-{turn}.jsonl" if type(turn) is int else None
        self.count = 0
        self.lock = Lock()
        self.sink = sink

    def __call__(self, **fields):
        if self.sink is not None:
            self.sink(fields)
        if self.path is None:
            return
        with self.lock:
            if self.count >= 800:
                return
            self.count += 1
            row = {key: excerpt(value, 1400) if isinstance(value, str) else value
                   for key, value in fields.items() if isinstance(value, (str, int))}
            if "output" in row:
                row.update(output_flags(fields["output"]))
            try:
                with self.path.open("ab") as stream:
                    stream.write((json.dumps({"at": time(), **row}, ensure_ascii=False) + "\n").encode("utf-8"))
            except (OSError, ValueError):
                return
