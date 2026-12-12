"""Read-only estimates. Never an input to orchestration."""
from collections import Counter, defaultdict
from itertools import islice
import json
from math import isfinite
from statistics import median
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
        seconds = (h.get("finished_at") or 0) - (h.get("started_at") or 0)
        if h.get("started_at") and 0 < seconds <= 86400 and isfinite(seconds):
            model = h.get("model") or {}
            key = (model.get("requested"), model.get("requested_effort")) if model.get("requested") else (
                model.get("selected"), model.get("effort"))
            turns.append((role, key, seconds))
        step = h.get("step_id")
        if step:
            groups[step][role] += 1
        if h.get("decision_applied"):
            accepted = (h.get("result") or {}).get("accept_step")
            if accepted and groups.get(accepted):
                closed.append(groups.pop(accepted))
    return turns, closed, groups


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
    # Never charge time already spent on a currently open step twice.
    scope = "本阶段"
    local = set(role for role, _, _ in turns)
    for source, rows in [("同工程", same), ("跨工程", other)]:
        if not rows:
            continue
        if len(closed) >= 6 and len(local) == 4:
            break
        scope = source
        for history, demands in rows:
            turns = history + turns
            closed = demands + closed
            local.update(r for r, _, _ in history)
    if not closed or not turns:
        return None
    demand = closed[-32:]
    enabled = state["options"].get("roles", {})
    pending = state.get("pending") or {}
    current = progress.get("current")
    next_role = ROLES.get(pending.get("stage") or state.get("stage"))
    exact = total = 0
    seconds = live = 0
    for role in set(ROLES.values()):
        option = enabled.get(role, {})
        if not option.get("enabled", True) and role != next_role:
            continue
        expected = sum(c[role] for c in demand) / len(demand)
        count = sum(max(0, expected - used[step][role]) for step in remaining)
        if role == next_role:
            # A committed next assignment is stronger than the empirical mean.
            count += max(0, 1 - (max(0, expected-used[current][role]) if current in remaining else 0))
        if not count:
            continue
        preferred = (option.get("model"), option.get("effort"))
        values = [t for r, k, t in turns if r == role]
        matched = [t for r, k, t in turns if r == role and k == preferred and all(k)]
        fallback = values or [t for _, _, t in turns]
        weight = min(1, len(matched)/4)
        typical = median(fallback[-40:])*(1-weight) + median((matched or fallback)[-24:])*weight
        seconds += count * typical
        if pending and role == next_role:
            live = typical
        exact += count * weight
        total += count
    if not seconds or not isfinite(seconds):
        return None
    return {"seconds":round(seconds,2), "live":round(live,2), "steps":len(demand),
            "samples":len(turns), "local":here, "scope":scope,
            "confidence":"低" if len(demand)<6 or exact < total*.75 or scope=="跨工程" else "中"}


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
