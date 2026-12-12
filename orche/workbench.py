"""A small loopback workbench for the existing local execution service."""
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
from secrets import compare_digest, token_hex
from threading import Event, Lock, Thread
from time import time
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

from .journal import RunError
from . import folder_picker
from .attachments import IMAGE_TYPES, verify
from .eta import History
from .analytics import Analytics, date_bounds
from .discussion_streams import DiscussionStreams
from .knowledge import fact_rows
from .plans import check_text, revisions
from . import recovery
from .notifications import Notifications
from .runtime import existing_workbench, instance
from .usage import breakdown, run_rows

ASSETS = Path(__file__).with_name("static")
BODY_LIMIT = 300_000


class Workbench(ThreadingHTTPServer):
    def __init__(self, service, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.service = service
        self.analytics = Analytics(service)
        self.eta = History(service.journal.root)
        self.host = f"127.0.0.1:{self.server_port}"
        self.url = "http://" + self.host
        self.runtime = instance(self.url, service.journal.root)
        self.token = token_hex(24)
        self.jobs = {}
        self.guard = Lock()
        self.closing = Event()
        self.foreground = set()
        self.project_actions = {}
        self.picker = None
        self.network_checks = {}
        self.streams = DiscussionStreams(service.discussions, self.closing)
        self.notifications = Notifications()
        service.journal.workspaces.request_sweep()
        self.service.journal.events.emit("workbench", "service.started", data=self.runtime)

    def launch(self, ident, operation, submission=None, *, project=None):
        self.service.journal.location(ident)
        with self.guard:
            if self.closing.is_set():
                raise RunError("工作台正在退出。")
            job = self.jobs.get(ident)
            if job and job["thread"].is_alive() and submission and job["submission"] != submission:
                raise RunError("此提交编号已经用于其他任务。")
            if not job or not job["thread"].is_alive():
                for key, row in list(self.jobs.items()):
                    if key != ident and not row["thread"].is_alive() and not row["error"]:
                        del self.jobs[key]
                job = {"ready": Event(), "error": None, "submission": submission, "project": project}

                def run():
                    before = None
                    try:
                        try:
                            before = self.service.journal.read(ident)
                        except (FileNotFoundError, OSError, ValueError):
                            pass
                        after = operation(lambda _: job["ready"].set())
                        if not self.closing.is_set():
                            self.notifications.report(before, after)
                    except (OSError, ValueError, KeyError) as error:
                        job["error"] = str(error)
                        self.service.journal.events.emit("workbench", "operation.failed", level="ERROR",
                            state={"id": ident, "project": str(project)}, data={"error": str(error)})
                        if not self.closing.is_set():
                            try:
                                after = self.service.journal.read(ident)
                                self.notifications.report(before, after, job["error"])
                            except (OSError, ValueError):
                                pass
                    finally:
                        job["ready"].set()

                job["thread"] = Thread(target=run, name="m2r-" + ident[:8], daemon=True)
                self.jobs[ident] = job
                job["thread"].start()
        job["ready"].wait(2)
        if job["error"]:
            raise RunError(job["error"])
        return {"id": ident, "queued": not job["ready"].is_set()}

    def run_details(self, ident):
        job = self.jobs.get(ident)
        if job and job["error"] and job["submission"] is not None:
            raise RunError(job["error"])
        try:
            state = self.service.status(ident)
            # A refused edit never invalidates the persisted safe checkpoint.
            if job and job["error"] and state.get("status") != "PAUSED":
                raise RunError(job["error"])
        except FileNotFoundError:
            if job and job["thread"].is_alive():
                return {"queued": True, "id": ident}
            raise
        changes = revisions(self.service.journal, ident)
        # Skill bodies and executable content are read only through the scoped detail endpoint.
        state["history"] = [row | {"skill_observations": [
            {key: value for key, value in item.items() if key != "content"}
            for item in row["skill_observations"]]} if row.get("skill_observations") else row
            for row in state["history"]]
        return {"run": state, "eta": self.eta.read(state), "activity": self.service.activity(state), "plan_updates": changes, "server_time": time(),
                "notifications": self.notifications.status, "usage": breakdown(run_rows(state)),
                "stage_delivery": self.service.deliveries.status(state),
                "active_time": self.service.journal.actual_time(state),
                "network": self.service.network_context(Path(state["project"]), state)}

    def discussion(self, project, data):
        if data.get("stream") is True:
            return self.streams.start(project, data)
        finished = Event()
        with self.guard:
            if self.closing.is_set():
                raise RunError("工作台正在退出。")
            self.foreground.add(finished)
        try:
            return self.service.discussions.ask(project, data.get("id"), data.get("kind"), data.get("run"),
                data.get("request"), data.get("text"), data.get("selection"), self.closing.is_set,
                attachment_ids=data.get("attachments"), retry=data.get("retry"))
        finally:
            finished.set()
            with self.guard:
                self.foreground.discard(finished)

    @contextmanager
    def project_action(self, project):
        with self.guard:
            if self.closing.is_set():
                raise RunError("工作台正在退出。")
            self.project_actions[project] = self.project_actions.get(project, 0) + 1
        try:
            yield project
        finally:
            with self.guard:
                self.project_actions[project] -= 1
                if not self.project_actions[project]:
                    del self.project_actions[project]

    def remove(self, value):
        project = self.service.registration(value)
        with self.guard:
            with self.streams.guard:
                streaming = any(key[0] == project for key in self.streams.active)
            if self.project_actions.get(project) or streaming:
                raise RunError("该工程正在写入计划、附件、讨论或交付。请等待操作结束。")
            if any(job["project"] == project and job["thread"].is_alive() for job in self.jobs.values()):
                raise RunError("该工程已有启动或继续请求在途，请查看原运行。")
            return {"projects": self.service.remove_project(project)}

    def pick_project(self, initial=None):
        done = Event()
        with self.guard:
            if self.closing.is_set() or self.picker is not None:
                raise RunError("文件夹选择窗口已打开，或工作台正在退出。")
            self.picker = done
            self.foreground.add(done)
        try:
            return {"path": folder_picker.select(self.closing.is_set, initial)}
        finally:
            with self.guard:
                self.picker = None
                self.foreground.discard(done)
                done.set()

    def network_check(self, data, *, cancel=False):
        request = data.get("request", "")
        self.service.journal.location(request)
        if cancel:
            with self.guard:
                pending = self.network_checks.get(request)
                if pending:
                    pending.set()
            return {"requested": pending is not None}
        stopped, finished = Event(), Event()
        with self.guard:
            if self.closing.is_set() or self.network_checks:
                raise RunError("已有网络诊断正在执行，或工作台正在退出。")
            self.network_checks[request] = stopped
            self.foreground.add(finished)
        try:
            return self.service.check_and_record(data.get("path"), data.get("id"),
                data.get("role"), data.get("url"), lambda: stopped.is_set() or self.closing.is_set())
        finally:
            finished.set()
            with self.guard:
                self.foreground.discard(finished)
                del self.network_checks[request]

    def stop_owned(self):
        self.closing.set()
        self.service.journal.workspaces.stop_maintenance()
        self.streams.close()
        self.notifications.close()
        with self.guard:
            jobs = list(self.jobs.items())
            foreground = tuple(self.foreground)
        for ident, job in jobs:
            if job["thread"].is_alive():
                job["ready"].wait(3)
                try:
                    self.service.stop(ident)
                except (OSError, ValueError):
                    pass
        for _, job in jobs:
            job["thread"].join(7)
        for finished in foreground:
            finished.wait(7)
        self.service.journal.events.emit("workbench", "service.stopped", data=self.runtime)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(12)
        super().setup()

    def log_message(self, _format, *_args):
        pass

    def send(self, code, body, kind="application/json; charset=utf-8"):
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def allowed(self):
        return (self.headers.get("Host") == self.server.host
                and self.headers.get("Origin", self.server.url) == self.server.url
                and self.headers.get("Sec-Fetch-Site") not in {"cross-site", "same-site"})

    def api_allowed(self):
        token = self.headers.get("X-AIDW-Session", "")
        return self.allowed() and token.isascii() and compare_digest(token, self.server.token)

    def diagnostic_scope(self, data):
        service = self.server.service
        path, ident = data.get("path"), data.get("id")
        if ident or path:
            project, state, _ = service.network_scope(path, ident)
            return str(project), state
        return None, None

    def diagnostics(self, query):
        service = self.server.service
        project, state = self.diagnostic_scope(query)
        filters = {key: query[key] for key in ("q", "level", "module", "event", "turn", "role") if key in query}
        if project:
            filters["project"] = project
        if state:
            filters["run"] = state["id"]
        events = service.journal.events
        folder = events.directory / "bundles"
        bundles = sorted(folder.glob(events.bundle_prefix(state, project) + "*.zip"),
                         key=lambda path: path.stat().st_mtime, reverse=True)
        return service.journal.events.query(filters, cursor=query.get("cursor", ""), limit=25,
                                           time_bounds=date_bounds(query)) | {
            "runtime": self.server.runtime, "active_workers": service.active_workers,
            "state": {key: state.get(key) for key in ("id", "status", "stage", "turns", "pause_source")} if state else None,
            "git": state.get("git_diagnostic") if state else None,
            "correction": state.get("correction") if state else None,
            "correction_turns": sum("correction_index" in row for row in state["history"]) if state else 0,
            "recovery": service.recovery_context(state),
            "fault": recovery.active_fault(state) if state else None,
            "bundles": [bundle.name for bundle in bundles[:10]],
            "network": service.network_context(Path(project), state) if project else None}

    def do_GET(self):
        parts = urlsplit(self.path)
        if not self.allowed():
            self.send(403, {"error": "此工作台仅供本机同源页面使用。"})
            return
        static = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                  "/diagnostics.js": ("diagnostics.js", "text/javascript"),
                  "/storage.js": ("storage.js", "text/javascript"),
                  "/timeline.js": ("timeline.js", "text/javascript"),
                  "/monitor.js": ("monitor.js", "text/javascript"),
                  "/markdown.js": ("markdown.js", "text/javascript"),
                  "/style.css": ("style.css", "text/css"), "/workbench-ui.css": ("workbench-ui.css", "text/css"),
                  "/insights.js": ("insights.js", "text/javascript"), "/flow.js": ("flow.js", "text/javascript"),
                  "/editor.js": ("editor.js", "text/javascript"),
                  "/aidw-symbol.svg": ("aidw-symbol.svg", "image/svg+xml"),
                  "/aidw-lockup.svg": ("aidw-lockup.svg", "image/svg+xml")}
        if parts.path in static:
            name, kind = static[parts.path]
            body = (ASSETS / name).read_bytes()
            if parts.path == "/":
                body = body.replace(b"{{session}}", self.server.token.encode())
            self.send(200, body, kind + "; charset=utf-8")
            return
        if not parts.path.startswith("/api/"):
            self.send(404, {"error": "页面不存在。"})
            return
        if not self.api_allowed():
            self.send(403, {"error": "请从已启动的本机工作台访问。"})
            return
        query = {key: values[-1] for key, values in parse_qs(parts.query).items()}
        try:
            service = self.server.service
            if parts.path == "/api/settings":
                result = service.settings()
            elif parts.path == "/api/storage":
                result = service.journal.workspaces.overview()
            elif parts.path == "/api/info":
                result = {**self.server.runtime, "server_time": time(), "notifications": self.server.notifications.status}
            elif parts.path == "/api/project":
                result = service.project(query.get("path"))
            elif parts.path == "/api/overview":
                result = self.server.analytics.overview(query)
            elif parts.path == "/api/insights":
                result = self.server.analytics.usage(query)
            elif parts.path == "/api/stage-defaults":
                project = service.project_path(query.get("path"))
                chosen = query.get("preceding")
                if query.get("none") == "1":
                    chosen = ""
                reference, options = service.previous_stage(project, chosen)
                result = {"reference": reference, "options": options}
            elif parts.path == "/api/folders":
                result = folder_list(query.get("path"))
            elif parts.path == "/api/run":
                result = self.server.run_details(query.get("id", ""))
            elif parts.path == "/api/network":
                project, state, _ = service.network_scope(query.get("path"), query.get("id"))
                result = service.network_context(project, state)
            elif parts.path == "/api/skills":
                result = service.skill_view(query.get("path"), query.get("id"), query.get("skill"))
            elif parts.path == "/api/diagnostics":
                result = self.diagnostics(query)
            elif parts.path == "/api/diagnostic-download":
                project, state = self.diagnostic_scope(query)
                events = service.journal.events
                prefix = events.bundle_prefix(state, project)
                name = query.get("name", "")
                if not re.fullmatch(re.escape(prefix) + r"[a-f0-9]{16}\.zip", name):
                    raise RunError("诊断包编号或归属无效。")
                folder = events.directory / "bundles"
                path = folder / name
                if path.resolve(strict=True).parent != folder.resolve(strict=True):
                    raise RunError("诊断包已移出受控目录。")
                with path.open("rb") as stream:
                    self.send_download(stream, name, os.fstat(stream.fileno()).st_size)
                return
            elif parts.path == "/api/models":
                result = service.catalog(query.get("path"))
            elif parts.path == "/api/discussion":
                project, ident = service.project_path(query.get("path")), query.get("id")
                result = service.discussions.view(project, ident, query.get("run"))
                result["stream"] = self.server.streams.read(project, ident)
            elif parts.path == "/api/discussion-progress":
                project = service.project_path(query.get("path"))
                result = self.server.streams.read(project, query.get("id"), query.get("request")) or {}
            elif parts.path == "/api/attachments":
                result = {"files": service.attachments.list(service.project_path(query.get("path")))}
            elif parts.path == "/api/attachment":
                self.send_file(service.project_path(query.get("path")), query.get("id"), query.get("preview") == "1")
                return
            elif parts.path == "/api/stage-delivery":
                state = service.stage_delivery(query.get("path"), query.get("id"))
                with service.deliveries.open(state) as stream:
                    if stream is None:
                        raise RunError("此运行没有可下载的最终交付。")
                    row = service.deliveries.status(state)
                    self.send_download(stream, row["name"], row["size"])
                return
            elif parts.path == "/api/knowledge":
                project = service.project_path(query.get("path"))
                bound = service.discussions.run(project, query.get("run"))
                workspace = Path(bound["workspace"]) if bound else project
                result = service.knowledge.read(workspace) | {"original_project": str(project), "isolated": workspace != project}
            elif parts.path == "/api/usage":
                result = service.project_usage(service.project_path(query.get("path")))
            else:
                self.send(404, {"error": "接口不存在。"})
                return
            self.send(200, result)
        except FileNotFoundError:
            self.send(404, {"error": "目录、记录或可执行文件不存在。"})
        except (OSError, ValueError, KeyError) as error:
            self.send(400, {"error": str(error)})

    def do_POST(self):
        if not self.api_allowed():
            self.send(403, {"error": "请从已启动的本机工作台操作。"})
            return
        try:
            parts = urlsplit(self.path)
            if parts.path == "/api/attachment":
                if self.headers.get_content_type() != "application/octet-stream" or self.headers.get("Transfer-Encoding"):
                    raise RunError("附件上传需要有界的原始文件内容。")
                query = {key: values[-1] for key, values in parse_qs(parts.query).items()}
                service = self.server.service
                with self.server.project_action(service.project_path(query.get("path"))) as project:
                    row = service.attachments.upload(project, query.get("id"), query.get("name"),
                                                     int(self.headers.get("Content-Length", -1)), self.rfile)
                self.send(200, row)
                return
            length = int(self.headers.get("Content-Length", 0))
            if self.headers.get_content_type() != "application/json" or not 0 < length <= BODY_LIMIT:
                self.send(400, {"error": "请求必须为有效且有界的 JSON。"})
                return
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise RunError("请求格式无效。")
            service = self.server.service
            with ExitStack() as actions:
                project_routes = {"/api/project", "/api/discussions", "/api/discussion", "/api/knowledge",
                                  "/api/plan", "/api/stage-import", "/api/stage-delivery", "/api/plan-update"}
                if self.path in project_routes:
                    actions.enter_context(self.server.project_action(service.project_path(data.get("path"))))
                self.dispatch(service, data)
        except (OSError, ValueError, KeyError) as error:
            self.send(400, {"error": str(error)})

    def dispatch(self, service, data):
        if self.path == "/api/settings":
            result = service.save_settings(data.get("options"))
        elif self.path == "/api/storage-settings":
            result = service.journal.workspaces.save_settings(data, service.settings()["projects"])
        elif self.path == "/api/storage-scan":
            if data.get("cancel") is True:
                service.journal.workspaces.scan_stop.set()
                result = {"cancel_requested": True}
            else:
                result = service.journal.workspaces.scan()
        elif self.path == "/api/storage-retain":
            service.journal.workspaces.retain(data.get("id"), data.get("retain"))
            result = {"saved": True}
        elif self.path == "/api/pick-storage":
            from .workspace_inputs import local_directory
            result = self.server.pick_project(local_directory(data["path"]) if data.get("path") else None)
        elif self.path == "/api/network-check":
            result = self.server.network_check(data)
        elif self.path == "/api/skills":
            result = service.skill_change(data)
        elif self.path == "/api/network-check-stop":
            result = self.server.network_check(data, cancel=True)
        elif self.path == "/api/recovery-evidence":
            result = service.attach_recovery(data.get("path"), data.get("id"), data.get("fault"),
                                             data.get("role"), data.get("report"))
        elif self.path == "/api/diagnostic-bundle":
            project, state = self.diagnostic_scope(data)
            path = service.journal.events.archive(state, project=project, system=self.server.runtime,
                                                  recovery=service.recovery_context(state))
            result = {"name": path.name}
        elif self.path == "/api/project":
            result = service.project(service.register(data.get("path")))
        elif self.path == "/api/project-remove":
            result = self.server.remove(data.get("path"))
        elif self.path == "/api/pick-project":
            initial = service.project_path(data["path"]) if data.get("path") else None
            result = self.server.pick_project(initial)
        elif self.path == "/api/discussions":
            result = service.discussions.create(service.project_path(data.get("path")))
        elif self.path == "/api/discussion":
            result = self.server.discussion(service.project_path(data.get("path")), data)
        elif self.path == "/api/discussion-stop":
            project = service.project_path(data.get("path"))
            result = {"requested": self.server.streams.stop(project, data.get("id"), data.get("request"))}
        elif self.path == "/api/knowledge":
            project = service.project_path(data.get("path"))
            action = data.get("action", "notes")
            if action == "notes":
                result = service.knowledge.save_notes(project, data.get("text"), data.get("version"))
            elif action == "confirm":
                request = data.get("request")
                service.journal.location(request)
                source = {"label": "用户直接编辑项目知识", "request": request}
                if "fact" in data:  # Older local workbench requests.
                    fact = data.get("fact")
                    if not fact_rows([fact]) or fact["kind"] not in {"CONFIRMED", "SUPERSEDED"}:
                        raise RunError("知识条目无效。")
                    service.knowledge.record(project, [fact], source, user=True)
                else:
                    statement = check_text(data.get("text"), "确认决定", 1500)
                    service.knowledge.confirm(project, statement, data.get("replaces", ""), source)
                result = service.knowledge.read(project)
            elif action == "discussion-replay":
                result = service.discussions.retry_knowledge(project, data.get("id"), data.get("run"))
            elif action == "replay":
                bound = service.discussions.run(project, data.get("run"))
                if not bound:
                    raise RunError("请先选择需要补存知识的运行。")
                for row in bound["history"]:
                    if row.get("outcome") in {"completed", "recovered"} and (row.get("result") or {}).get("knowledge"):
                        service.knowledge.record_turn(bound, row)
                result = service.knowledge.read(Path(bound["workspace"])) | {"isolated": bound["isolated"]}
            else:
                raise RunError("未知知识操作。")
        elif self.path == "/api/plan":
            result = service.discussions.save_document(service.project_path(data.get("path")), data.get("id"),
                data.get("kind"), data.get("run"), data.get("text"), data.get("base_version"))
        elif self.path == "/api/stage-import":
            result = service.discussions.import_stage(service.project_path(data.get("path")), data.get("id"),
                data.get("attachment"), data.get("base_version"))
        elif self.path == "/api/stage-delivery":
            state = service.stage_delivery(data.get("path"), data.get("id"))
            result = service.deliveries.generate(state, historical=True)
        elif self.path == "/api/plan-update":
            result = service.discussions.apply(service.project_path(data.get("path")), data.get("id"),
                data.get("run"), data.get("request"), data.get("text"))
        elif self.path == "/api/start":
            ident = data.get("id") or uuid4().hex
            path, task, isolated = data.get("project"), data.get("task"), data.get("isolated", False)
            plan = data.get("plan", False)
            project = service.project_path(path)
            preceding, discussion = data.get("preceding"), data.get("discussion")
            with self.server.project_action(project):
                result = self.server.launch(ident, lambda ready: service.start(project, task, data.get("options"), isolated,
                    ident=ident, plan=plan, started=ready, should_stop=self.server.closing.is_set,
                    preceding=preceding, discussion=discussion, require_registration=True),
                    (str(project), task, isolated, plan, preceding, discussion), project=project)
        elif self.path == "/api/resume":
            ident = data.get("id", "")
            options = data.get("options")
            if "network" in data:
                raise RunError("仅更新网络接口已停用。新版派发统一请求联网，请使用普通继续。")
            update = lambda old: old if options is None else options
            project = Path(service.journal.read(ident)["project"])
            with self.server.project_action(project):
                result = self.server.launch(ident, lambda ready: service.resume(
                    ident, update, started=ready, should_stop=self.server.closing.is_set), project=project)
        elif self.path == "/api/stop":
            result = {"requested": service.stop(data.get("id", ""))}
        elif self.path == "/api/pause":
            result = {"requested": service.pause(data.get("id", ""))}
        elif self.path == "/api/exit":
            self.server.closing.set()
            self.send(200, {"closed": True})
            Thread(target=self.server.shutdown, daemon=True).start()
            return
        else:
            self.send(404, {"error": "接口不存在。"})
            return
        if self.path in {"/api/plan", "/api/plan-update", "/api/stage-import"}:
            service.journal.events.emit("workbench", self.path.rsplit("/", 1)[-1],
                state={"project": data.get("path"), "id": data.get("run")},
                data={key: data.get(key) for key in ("id", "kind", "attachment", "request", "base_version")})
        self.send(200, result)

    def send_file(self, project, ident, preview):
        row, path = self.server.service.attachments.original(project, ident)
        inline = preview and row["image"] and row["type"] in IMAGE_TYPES
        with path.open("rb") as stream:
            verify(stream, row)
            self.send_download(stream, row["name"], row["size"], row["type"] if inline else None)

    def send_download(self, stream, name, size, inline_type=None):
        self.send_response(200)
        self.send_header("Content-Type", inline_type or "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", ("inline" if inline_type else "attachment") + "; filename*=UTF-8''" + quote(name, safe=""))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            shutil.copyfileobj(stream, self.wfile, length=256 * 1024)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass


def folder_list(value):
    path = Path(value or Path.cwd()).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise RunError("请选择目录。")
    folders = (entry for entry in path.iterdir() if not entry.name.startswith(".") and entry.is_dir())
    return {"path": str(path), "parent": str(path.parent),
            "folders": [str(folder) for folder in sorted(folders, key=lambda item: item.name.casefold())[:200]]}


def serve(service, port, open_browser):
    if other := existing_workbench(service.journal):
        print(f"此数据目录已有工作台 {other['version']} · {other['url']}。"
              "如需载入新版，请先在旧工作台点退出，再双击启动器。", flush=True)
        if open_browser:
            try:
                os.startfile(other["url"])
            except OSError:
                pass
        return 0
    with Workbench(service, port) as server:
        print(f"AIDW 工作台 {server.url}", flush=True)
        if open_browser:
            try:
                os.startfile(server.url)
            except OSError:
                print("可在浏览器中打开上方本机网址。", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.stop_owned()
    return 0
