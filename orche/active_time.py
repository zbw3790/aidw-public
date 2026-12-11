"""Measure owned execution intervals independently of workbench polling."""
from math import isfinite
from threading import Event, Lock, Thread
from re import fullmatch
from time import monotonic

from .settings import read_json, write_json

PERIOD = 2.0
MAX_PROVABLE_GAP = 8.0


def value(state):
    stored = state.get("active_time")
    if not isinstance(stored, dict):
        return {"seconds": None, "partial": True}
    seconds = stored.get("seconds")
    if type(seconds) not in (int, float) or not isfinite(seconds) or seconds < 0:
        return {"seconds": None, "partial": True}
    return {"seconds": seconds, "partial": bool(stored.get("partial"))}


def sample_path(directory, session):
    return directory / ("active-time-" + session + ".json") if isinstance(session, str) and fullmatch("[a-f0-9]{32}", session) else None


def durable(state, directory):
    settled = value(state)
    if state["status"] != "RUNNING":
        return settled
    try:
        path = sample_path(directory, state.get("session"))
        sample = read_json(path, None) if path is not None else None
    except (OSError, ValueError):
        sample = None
    if isinstance(sample, dict) and sample.get("session") == state.get("session"):
        confirmed = value({"active_time": sample})
        if confirmed["seconds"] is not None:
            settled["seconds"] = max(settled["seconds"] or 0, confirmed["seconds"])
    return settled | {"partial": True}


class ActiveClock:
    def __init__(self, directory, state, *, now=monotonic, heartbeat=True):
        self.directory = directory
        self.now = now
        self.heartbeat = heartbeat
        sample = durable(state, directory)
        self.seconds = sample["seconds"] or 0
        self.known = sample["seconds"] is not None
        self.partial = sample["partial"]
        self.guard = Lock()
        self.stop = Event()
        self.thread = None
        self.last = None
        self.session = None

    def begin(self, session):
        self.session = session
        self.known = True
        self.last = self.now()
        self.checkpoint()
        if self.heartbeat:
            self.thread = Thread(target=self.beat, name="active-run-clock", daemon=True)
            self.thread.start()

    def advance(self):
        current = self.now()
        gap = current - self.last
        self.last = max(self.last, current)
        if 0 <= gap <= MAX_PROVABLE_GAP:
            self.seconds += gap
        else:
            # A suspended, stalled or discontinuous clock cannot establish this interval.
            self.partial = True

    def current(self):
        with self.guard:
            if self.last is not None:
                self.advance()
            return {"seconds": round(self.seconds, 3), "partial": self.partial, "live": self.last is not None}

    def checkpoint(self):
        with self.guard:
            if self.last is None:
                return
            self.advance()
            try:
                write_json(sample_path(self.directory, self.session), {"session": self.session, "seconds": round(self.seconds, 3),
                                       "partial": self.partial})
            except OSError:
                # A later sample can commit the same absolute total. A crash only recovers the last proof.
                pass

    def beat(self):
        while not self.stop.wait(PERIOD):
            self.checkpoint()

    def settle(self):
        with self.guard:
            if self.last is not None:
                self.advance()
                self.last = None
            self.stop.set()
            return {"seconds": round(self.seconds, 3) if self.known else None, "partial": self.partial}

    def close(self):
        self.stop.set()
        self.checkpoint()
        if self.thread:
            self.thread.join()
