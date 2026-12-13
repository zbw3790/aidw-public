"""Read-only estimates. Never an input to orchestration."""
from collections import Counter, defaultdict
from itertools import islice
import json
from math import isfinite
from statistics import median, quantiles
from threading import Lock, Thread
from time import monotonic

ROLES = dict(plan="Planner", replan="Planner", accept="Planner", develop="Developer",
             test="Tester", review="Reviewer")


def samples(run):
    """Observed turn seconds and demand per accepted step, including ordinary repairs."""
    turns, groups, closed, seen = [], defaultdict(Counter), [], set()
    for h in run["history"]:
        if h.get("outcome") not in ("completed", "recovered", "failed", "interrupted"):
            continue
        number = h.get("source_turn") or h.get("turn")
        role = ROLES.get(h.get("stage"))
        if not number or number in seen or not role:
            continue
        seen.add(number)
        seconds = h.get("active_seconds")
        if seconds is None and h.get("started_at") and h.get("finished_at"):
            seconds = h["finished_at"] - h["started_at"]
        if isinstance(seconds, (float, int)) and 0 < seconds and isfinite(seconds):
            model = h.get("model") or {}
            key = (model.get("requested"), model.get("requested_effort")) if model.get("requested") else (
                None, None)
            turns.append((role, key, seconds))
        step = h.get("step_id")
        if step:
            groups[step][role] += 1
        if h.get("decision_applied"):
            accepted = (h.get("result") or {}).get("accept_step")
            if accepted and groups.get(accepted):
                closed.append(groups.pop(accepted))
    return turns, closed, groups


def band(values):
    """An empirical spread, not a confidence interval."""
    if len(values) < 5:
        return min(values), max(values)
    cuts = quantiles(values, n=5, method="inclusive")
    return cuts[0], cuts[-1]


def estimate(state, pool=()):
    if state["status"] == "COMPLETED" and not state.get("pending"):
        return {"seconds": 0}
    progress = state.get("progress") or {}
    if state["status"] not in ("RUNNING", "PAUSED") or not progress.get("steps"):
        return None
    remaining = [s["id"] for s in progress["steps"] if s["status"] != "passed"]
    turns, closed, used = samples(state)
    here = len(turns)
    other, same = [], []
    for ident, path, history, demands in pool:
        if ident != state["id"]:
            (same if path == state["project"] else other).append((history, demands))
    # Fill sparse histories in locality order. Pool entries are newest first.
    scope = "本阶段"
    for source, rows in [("同工程", same), ("跨工程", other)]:
        for history, demands in rows:
            if len(closed) >= 6 and len(turns) >= 12:
                break
            if history and demands:
                scope = source
                turns = history + turns
                closed = demands + closed
    if not closed or len(turns) < 2:
        return None
    demand = closed[-32:]
    enabled = state["options"].get("roles", {})
    pending = state.get("pending") or {}
    current = pending.get("step_id") or progress.get("current")
    next_role = ROLES.get(pending.get("stage") or state.get("stage"))
    if pending and (not next_role or state["status"] != "RUNNING" or state.get("recoverable_checkpoint")):
        return None

    # Replay each accepted step's role mix against unpaid work. Reserve the
    # committed assignment exactly once. In-flight time is conditional in the UI.
    low, high = [0.0]*len(demand), [0.0]*len(demand)
    center, live, durations = 0, 0, []
    weak = len(demand) < 6 or scope == "跨工程"
    for role in sorted(set(ROLES.values())):
        option = enabled.get(role, {})
        committed = role == next_role
        if not option.get("enabled", True) and not committed:
            continue
        counts = [sum(max(0, mix[role] - used[step][role] - int(committed and step == current))
                      for step in remaining) for mix in demand]
        if not committed and not any(counts):
            continue
        values = [(key, t) for r, key, t in turns if r == role]
        def comparable(key):
            matched = [t for k,t in values if k == key and all(key)]
            if len(matched) >= 4:
                return matched[-24:], True
            return [t for _, t in values[-40:]], False

        times, exact = comparable((option.get("model"), option.get("effort")))
        weak |= not exact
        if not times:
            times = [t for _, _, t in turns[-40:]]
        if committed and pending:
            request = pending.get("model") or {}
            durations, live_exact = comparable((request.get("requested"), request.get("requested_effort")))
            if len(durations) < 2:
                return None
            weak |= not live_exact
            live = median(durations)
        elif committed:
            counts = [x + 1 for x in counts]
        lo, hi = band(times)
        # Trim extreme step demand only when there are enough observations.
        trim = len(counts)//10
        typical = sorted(counts)[trim:len(counts)-trim]
        center += sum(typical) / len(typical) * median(times)
        for i, count in enumerate(counts):
            low[i] += count * lo
            high[i] += count * hi

    lower = min(center, band(low)[0])
    upper = max(center, band(high)[1])
    if not all(isfinite(x) for x in (lower, upper, center+live)) or center+live <= 0:
        return None
    return {"seconds":round(center+live,2), "live":live, "durations":sorted(durations),
            "future":[lower, upper], "steps":len(demand), "samples":len(turns),
            "local":here, "scope":scope, "confidence":"低" if weak else "中"}


class History:
    """Bounded background snapshot. No history IO on the polling thread."""
    def __init__(self, root):
        self.root = root
        self.pool = ()
        self.until = 0
        self.lock = Lock()

    def refresh(self):
        try:
            batch = []
            paths = islice((self.root/"runs").glob("*/run.json"), 128)
            for p in sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True)[:12]:
                try:
                    if p.stat().st_size > 3_000_000:
                        continue
                    run = json.loads(p.read_bytes())
                    if run["status"] == "COMPLETED":
                        turns, closed, _ = samples(run)
                        batch.append((run["id"], run["project"], turns[-120:], closed[-32:]))
                except (ValueError, OSError, KeyError, TypeError, AttributeError):
                    continue
            self.pool = tuple(batch)
        except Exception:
            pass
        finally:
            self.lock.release()

    def read(self, state):
        try:
            if state.get("progress") and state["status"] in ("RUNNING","PAUSED") and monotonic() >= self.until and self.lock.acquire(False):
                self.until = monotonic()+300
                Thread(target=self.refresh, daemon=True).start()
            return estimate(state, self.pool)
        except Exception:
            return None
