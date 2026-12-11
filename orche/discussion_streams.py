"""Durable progress for one foreground request at a time per discussion."""
from hashlib import sha256
import json
from threading import Event, Lock, Thread
from time import monotonic, time

from .journal import RunError
from .settings import read_json, write_json

ACTIVE = {"processing", "streaming", "stopping"}


class DiscussionStreams:
    def __init__(self, discussions, closing):
        self.discussions = discussions
        self.closing = closing
        self.guard = Lock()
        self.active = {}

    def path(self, project, ident, request):
        self.discussions.journal.location(request)
        return self.discussions.folder(project, ident) / "streams" / (request + ".json")

    def read(self, project, ident, request=None):
        original = self.discussions.read(project, ident)
        if not request:
            pointer = read_json(self.discussions.folder(project, ident) / "current-stream.json", None)
            if not pointer:
                return None
            request = pointer["request"]
        with self.guard:
            running = self.active.get((project, ident))
            if running and running["state"]["request"] == request:
                return {**running["state"], "status": "stopping"} if running["stop"].is_set() else running["state"].copy()
        row = read_json(self.path(project, ident, request), None)
        if row and row["status"] in ACTIVE:
            receipt = next((item for item in original["calls"] if item["id"] == request), {})
            status = receipt.get("status")
            row |= {"status": status if status in {"completed", "failed", "stopped"} else "interrupted",
                    "error": receipt.get("error") or (None if status == "completed" else "工作台中断，已保留原输入及可读部分。")}
        return row

    def start(self, project, data):
        ident, request = data.get("id"), data.get("request")
        self.discussions.read(project, ident)
        self.discussions.run(project, data.get("run"))
        path = self.path(project, ident, request)
        key = (project, ident)
        digest = sha256(json.dumps(data, ensure_ascii=True, sort_keys=True).encode()).hexdigest()
        with self.guard:
            if self.closing.is_set():
                raise RunError("工作台正在退出。")
            prior = read_json(path, None)
            if prior:
                if prior["digest"] != digest:
                    raise RunError("此请求编号已用于其他内容。")
                return {"request": request, "id": ident}
            if key in self.active:
                raise RunError("此讨论已有请求在执行。")
            state = {"status": "processing", "request": request, "kind": data.get("kind"), "run": data.get("run"),
                     "at": time(), "text": "", "delta_count": 0, "digest": digest}
            job = {"state": state, "stop": Event()}
            write_json(path, state)
            write_json(path.parent.parent / "current-stream.json", {"request": request})
            self.active[key] = job

            def execute():
                saved_at = 0.
                final = {"status": "interrupted", "error": "本次记录未能结算。"}

                def publish(text, received):
                    nonlocal saved_at
                    with self.guard:
                        state.update(status="streaming", text=text, delta_count=state["delta_count"] + 1,
                                     native_delta_at=received)
                        state.setdefault("first_native_delta_at", received)
                        if monotonic() - saved_at >= .09:
                            try:
                                write_json(path, state)
                                saved_at = monotonic()
                            except OSError:
                                pass  # The next delta or the terminal snapshot retries the local write.

                try:
                    result = self.discussions.ask(project, ident, data.get("kind"), data.get("run"), request,
                        data.get("text"), data.get("selection"), lambda: job["stop"].is_set() or self.closing.is_set(),
                        attachment_ids=data.get("attachments"), retry=data.get("retry"), stream=publish)
                    receipt = next(row for row in result["calls"] if row["id"] == request)
                    final = {"status": receipt["status"], "error": receipt.get("error"),
                             "native_finished_at": (receipt.get("execution") or {}).get("native_finished_at")}
                except (OSError, ValueError, KeyError, StopIteration) as error:
                    final = {"status": "failed", "error": str(error)}
                finally:
                    with self.guard:
                        state.update(**final, finished_at=time())
                        try:
                            write_json(path, state)
                        finally:
                            self.active.pop(key, None)

            job["thread"] = Thread(target=execute, name="discussion-" + request[:8], daemon=True)
            job["thread"].start()
        return {"request": request, "id": ident}

    def stop(self, project, ident, request):
        self.path(project, ident, request)
        with self.guard:
            running = self.active.get((project, ident))
            if not running or running["state"]["request"] != request:
                return False
            running["stop"].set()
            return True

    def close(self):
        with self.guard:
            jobs = tuple(self.active.values())
            for job in jobs:
                job["stop"].set()
        for job in jobs:
            job["thread"].join(12)
