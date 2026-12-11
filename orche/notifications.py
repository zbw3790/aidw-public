"""Optional in-process Windows alerts. No browser, polling, or model calls."""
from collections import deque
import json
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic


def transition(before, after, error=None):
    if not after or (before and before.get("session") == after.get("session")
                     and before.get("updated_at") == after.get("updated_at")
                     and before.get("status") == after.get("status")):
        return None
    status = after.get("status")
    source = after.get("pause_source")
    if error or status == "FAILED":
        label = "运行失败"
    elif status == "COMPLETED":
        label = "开发完成"
    elif status == "PAUSED":
        label = {"checkpoint": "已在检查点暂停", "stop": "已停止", "execution": "执行受阻，待处理"}.get(
            source, "运行暂停，待处理")
    else:
        return None
    return {
        "key": (after["id"], after.get("session"), status, after.get("updated_at"), bool(error)),
        "label": label, "project": Path(after.get("project") or "").name,
        "task": (after.get("task") or "").split("\n", 1)[0][:160],
        "run": after["id"], "reason": (error or after.get("note") or "")[:400],
    }


class Notifications:
    def __init__(self, *, command=None):
        self.command = command or [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve())]
        self.events = SimpleQueue()
        self.finished = Event()
        self.guard = Lock()
        self.recent = deque(maxlen=512)
        self.thread = None
        self.status = "ready"

    def report(self, before, after, error=None):
        alert = transition(before, after, error)
        if not alert:
            return
        with self.guard:
            if self.finished.is_set() or self.status == "unavailable" or alert["key"] in self.recent:
                return
            self.recent.append(alert["key"])
            self.events.put(alert)
            if self.thread is None:
                self.thread = Thread(target=self.run, name="aidw-local-notifications", daemon=True)
                self.thread.start()

    def close(self):
        self.finished.set()
        self.events.put(None)
        if self.thread:
            self.thread.join(timeout=2)

    def run(self):
        if self.finished.is_set():
            return
        try:
            process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, AttributeError):
            self.status = "unavailable"
            return
        def read_status():
            with process.stdout:
                for line in process.stdout:
                    if line.strip() in {"unavailable", "visual_only"}:
                        self.status = line.strip()
                    if self.status == "unavailable":
                        self.events.put(None)
            if not self.finished.is_set():
                self.status = "unavailable"
                self.events.put(None)

        Thread(target=read_status, daemon=True).start()
        try:
            with process.stdin:
                while not self.finished.is_set():
                    alert = self.events.get()
                    if alert is None:
                        break
                    process.stdin.write(json.dumps(alert, ensure_ascii=False) + "\n")
                    process.stdin.flush()
        except OSError:
            self.status = "unavailable"
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=1)


def display(events, finished, sound, status, *, interval=5, audible_for=60):
    try:
        import tkinter as tk

        root = tk.Tk()
    except Exception:
        status("unavailable")
        return
    windows = {}
    sounding = set()
    visual_only = False
    root.withdraw()
    def callback_error(*_):
        status("unavailable")
        root.quit()

    root.report_callback_exception = callback_error

    def play(on):
        nonlocal visual_only
        try:
            sound(on)
        except (OSError, RuntimeError):
            visual_only = True
            status("visual_only")

    def dismiss(key):
        window, _, _ = windows.pop(key)
        window.destroy()
        if key in sounding:
            sounding.discard(key)
            if not sounding:
                play(False)

    def popup(alert):
        key = tuple(alert["key"])
        window = tk.Toplevel(root)
        window.title("AIDW · " + alert["label"])
        window.attributes("-topmost", True)
        window.attributes("-toolwindow", True)
        window.configure(background="#171d26")
        window.minsize(345, 146)
        title = tk.Label(window, text=alert["label"], bg="#171d26", fg="#a7e8d0",
                         anchor="w", font=("Segoe UI", 13, "bold"))
        title.pack(fill="x", padx=20, pady=(14, 5))
        text = "\n".join(filter(None, (alert["project"], alert["task"], "运行 " + alert["run"], alert["reason"])))
        body = tk.Label(window, text=text, anchor="w", justify="left", wraplength=440,
                        bg="#171d26", fg="#edf2f6", font=("Microsoft YaHei UI", 10))
        body.pack(fill="x", padx=20)
        done = tk.Button(window, text="确认", width=9, command=lambda: dismiss(key))
        done.pack(anchor="e", padx=20, pady=12)
        window.protocol("WM_DELETE_WINDOW", lambda: dismiss(key))
        window.bind("<Escape>", lambda _: dismiss(key))
        begin = monotonic()
        windows[key] = (window, begin + audible_for, begin)

    def tick():
        if finished.is_set():
            play(False)
            root.quit()
            return
        while True:
            try:
                alert = events.get_nowait()
            except Empty:
                break
            popup(alert)
        now = monotonic()
        due = set()
        was_sounding = bool(sounding)
        for key, (window, deadline, next_play) in windows.items():
            if now + .001 >= deadline:
                sounding.discard(key)
            elif now >= next_play:
                due.add(key)
                windows[key] = (window, deadline, next_play + interval * (1 + int((now - next_play) / interval)))
        if due and not visual_only:
            sounding.clear()
            sounding.update(due)
            play(True)
        elif was_sounding and not sounding:
            play(False)
        root.after(100, tick)

    try:
        root.after(0, tick)
        root.mainloop()
    finally:
        root.destroy()


def dialog_process(sound):
    events, finished = SimpleQueue(), Event()

    def read_alerts():
        try:
            for line in sys.stdin:
                events.put(json.loads(line))
        finally:
            finished.set()

    Thread(target=read_alerts, daemon=True).start()
    display(events, finished, sound, lambda message: print(message, flush=True))


def system_sound(on):
    import winsound

    if on:
        winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    else:
        winsound.PlaySound(None, 0)


if __name__ == "__main__":
    dialog_process(system_sound)
