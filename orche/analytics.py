"""Bounded read-only projections of workbench receipts and resource measurements."""
from collections import OrderedDict, defaultdict
from datetime import datetime, timezone
from math import isfinite
from threading import Lock
from time import monotonic, time

from .journal import RunError
from .usage import FIELDS, discussion_rows, run_rows, summarize


def short(value, limit=240):
    return str(value or "").strip()[:limit]


def count(value):
    return type(value) is int and value >= 0


def stats(rows):
    observed = [row for row in rows if row.get("model_state", "observed") == "observed"]
    paired = [(row["input_tokens"], row["cached_input_tokens"]) for row in observed
              if count(row["input_tokens"]) and count(row["cached_input_tokens"])
              and row["cached_input_tokens"] <= row["input_tokens"]]
    result = summarize(rows)
    # Wire integers as decimal text for precision beyond JavaScript's safe range.
    for key in FIELDS:
        value = result["totals"][key]
        result["totals"][key] = None if value is None else str(value)
    result["paired"] = {"calls":len(paired), "input":str(sum(total for total, _ in paired)),
                        "cached":str(sum(cached for _, cached in paired))}
    return result


def backend_rows(state):
    history = group([row for row in state["history"] if row.get("outcome") in
                     {"completed","recovered","failed","interrupted"}],
                    lambda row:row.get("source_turn",row.get("turn")))
    pending = state.get("pending")
    if pending:
        history[pending["turn"]].append(pending)
    for item in state.get("observations", []):
        history["observer/" + item["id"]].append(item | {"outcome": "completed" if item["status"] == "judged" else item["status"]})
    result = []
    for row in run_rows(state):
        versions = history.get(row["id"], [])
        evidence = [item.get("model") or {} for item in versions]
        observed = any(item.get("outcome") in {"completed","recovered"} for item in versions) or any(
            model.get("turn_started") is True or model.get("turn_completed") is True or
            any(count((model.get("cli_usage") or {}).get(field)) for field in FIELDS[:3]) for model in evidence)
        used = next((model.get("provider_model") for model in evidence if model.get("provider_model")),None)
        result.append(row | {"run":state["id"],"project":state["project"],"channel":"backend",
                              "model":used or row["model"],"model_state":"observed" if observed else "unconfirmed"})
    return result


def group(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return groups


def page(values, raw, size=32):
    try:
        offset = min(max(0, int(raw or "0")), len(values))
    except (TypeError, ValueError) as error:
        raise RunError("分页位置无效。") from error
    return values[offset:offset+size], {"offset":offset,"size":size,"total":len(values)}


def storage_view(raw):
    scan = raw["scan"]
    measurements = scan.get("measurements", {})
    owned = defaultdict(list)
    by_run = defaultdict(list)
    for row in raw["resources"]:
        owned[row["project"]].append(row)
        if row["kind"] not in {"cache","base"}:
            by_run[row["run"]].append(row)

    def reduce(rows):
        live = [row for row in rows if row["state"] != "RELEASED"]
        samples = [measurements[row["id"]] for row in live if row["id"] in measurements]
        allocated = [row["allocated_lower_bound"] for row in samples if count(row.get("allocated_lower_bound"))]
        return {"registered":len(rows), "live":len(live), "samples":len(samples),
                "complete_samples":sum(row.get("complete") is True for row in samples),
                "allocated_lower_bound":str(sum(allocated)) if allocated else None,
                "reuse":sum(row.get("reuse") or 0 for row in rows),
                "released":sum(row.get("release") or 0 for row in rows)}

    return ({key:reduce(rows) for key, rows in owned.items()}, {key:reduce(rows) for key, rows in by_run.items()},
            {"at":scan.get("at"),"status":scan.get("status"),"sampled":scan.get("sampled"),
             "index_rows_returned":len(raw["resources"])})


class Analytics:
    def __init__(self, service):
        self.service = service
        self.journal = service.journal
        self.cache = OrderedDict()
        self.lock = Lock()

    def inventory(self):
        # Projects are assigned only from an unchanged registered project path.
        with self.lock:
            return self._inventory()

    def _inventory(self):
        if (previous := self.cache.get("inventory")) and monotonic() - previous[0] < 5:
            return previous[1]
        prior = self.cache.get("runs", {})
        fresh = {}
        projects = defaultdict(list)
        issues = 0
        for path in sorted((self.journal.root/"runs").glob("*/run.json")):
            ident = path.parent.name
            try:
                stamp = path.stat()
                signature = (stamp.st_mtime_ns,stamp.st_size)
                cached = prior.get(ident)
                if cached and cached[0] == signature and cached[1]["status"] != "RUNNING":
                    stage, rows = cached[1:]
                else:
                    state = self.journal.read(ident)
                    stage, rows = self.run(state)
                fresh[ident] = (signature,stage,rows)
                projects[stage["project"]].append((stage,rows))
            except (OSError, ValueError, KeyError, TypeError):
                issues += 1
        self.cache["runs"] = fresh
        self.cache["inventory"] = monotonic(), (projects,issues)
        return projects, issues

    def run(self, state):
        ident = state["id"]
        progress = state.get("progress") or {}
        planner = (state.get("results") or {}).get("accept") or {}
        stage_sources = state.get("stage_sources") or []
        title = short(next((line.lstrip("# ").strip() for line in state["task"].splitlines() if line.strip()),""),110)
        preceding = (state.get("preceding_stage") or {}).get("id")
        assigned = progress.get("current")
        steps = progress.get("steps",[])
        rows = backend_rows(state)
        stage = {"id":ident,"project":state["project"],"title":title,"goal":short(progress.get("goal") or state["task"],460),
                 "status":state["status"], "stage":state["stage"], "created_at":state.get("created_at"),
                 "updated_at":state.get("updated_at"),"preceding":preceding,
                 "sources":[short(row.get("name"),100) for row in stage_sources[:4]],
                 "turns":state["turns"]+len(state.get("observations", [])), "main_turns":state["turns"], "repairs":state["repairs"],
                 "current_step":assigned, "revision":progress.get("revision"),"steps":len(steps),
                 "passed_steps":sum(row.get("status") == "passed" for row in steps),
                 "verdict":short(planner.get("verdict"),35), "outcome":short(planner.get("summary"),460),
                 "external":None, "version":None, "delivery":self.service.deliveries.status(state)["status"],
                 "stage_delivery":state.get("stage_delivery", False),
                 "active_time":self.journal.actual_time(state),"usage":stats(rows),
                 "role_times":{role:summarize(parts)["totals"]["seconds"]
                               for role,parts in group(rows,lambda item:item["role"]).items()}}
        return stage,rows

    def overview(self, query):
        project = str(self.service.registration(query.get("path")))
        projects, issues = self.inventory()
        stages = [item[0] for item in sorted(projects.get(project,[]),
                                           key=lambda item:item[0]["created_at"] or 0,reverse=True)]
        active = [stage for stage in stages if stage["status"] == "RUNNING"]
        recorded = [row["active_time"]["seconds"] for row in stages if row["active_time"]["seconds"] is not None]
        needle = short(query.get("q"),150).casefold()
        status = query.get("status")
        dates = date_bounds(query)
        filtered = [row for row in stages if (not status or row["status"] == status)
                    and (not needle or needle in (row["title"]+" "+row["id"]).casefold())
                    and in_dates(row["created_at"],dates)]
        visible, meta = page(filtered,query.get("offset"))
        owners, resources, scan = storage_view(self.journal.workspaces.overview())
        rows = [entry for _,entries in projects.get(project,[]) for entry in entries]
        return {"at":time(),"name":self.service.project_path(project).name,"scope":project,
                "rows":[row | {"storage":resources.get(row["id"]),"delivery":self.delivery(row)} for row in visible],
                "page":meta,"total_runs":len(stages),"complete":sum(row["status"] == "COMPLETED" for row in stages),
                "active":active[:8],"active_count":len(active),"turns":sum(row["turns"] for row in stages),
                "repairs":sum(row["repairs"] for row in stages),"usage":stats(rows),
                "active_time":{"seconds":sum(recorded) if recorded else None,"known":len(recorded),
                               "partial":len(recorded) != len(stages) or any(row["active_time"]["partial"] for row in stages)},
                "storage":owners.get(project),"scan":scan,"unreadable_ledgers":issues}

    def delivery(self, row):
        return self.service.deliveries.status(row)["status"]

    def usage(self, query):
        which = query.get("scope","project")
        if which not in {"run","backend","discussion","project","all"}:
            raise RunError("未知的用量范围。")
        if which == "all":
            paths, project_page = page(list(dict.fromkeys(self.service.settings()["projects"])),
                                       query.get("project_offset"),20)
        else:
            paths = [str(self.service.registration(query.get("path")))]
            project_page = {"offset":0,"size":1,"total":1}
        catalog, issues = self.inventory()
        rows = []
        missing = 0
        selected_run = query.get("run")
        for path in paths:
            try:
                project = self.service.registration(path)
            except (OSError, ValueError):
                if which != "all":
                    raise
                missing += 1
                continue
            entries = catalog.get(str(project),[])
            if which == "run" and not any(stage["id"] == selected_run for stage, _ in entries):
                raise RunError("运行不属于当前工程。")
            if which != "discussion":
                rows.extend(row for stage, raw in entries if which != "run" or stage["id"] == selected_run for row in raw)
            if which in {"discussion","project","all"}:
                if not project.is_dir():
                    missing += 1
                for view in self.service.discussions.listing(project):
                    try:
                        rows.extend(row | {"run":None,"project":str(project),"channel":"discussion"}
                                    for row in discussion_rows(self.service.discussions.read(project,view["id"])))
                    except (OSError, ValueError, KeyError):
                        issues += 1
        role, model, run = (query.get(key) for key in ("role","model","stage"))
        role_options = sorted({short(row["role"],100) for row in rows})
        model_options = sorted({model_key(row) for row in rows})
        labels = {stage["id"]:stage["title"] for path in paths for stage, _ in catalog.get(path,[])}
        selected = [row for row in rows if (not role or row["role"] == role) and (not model or model_key(row) == model)
                    and (not run or (row["run"] or "discussion") == run)]
        output = []
        for (role_name,model_name,channel), entries in group(selected,
                lambda row:(row["role"],model_key(row),row["channel"])).items():
            output.append({"role":role_name,"model":model_name,"channel":channel,"stats":stats(entries)})
        output.sort(key=lambda row:(-row["stats"]["calls"],row["role"],row["model"]))
        visible, metadata = page(output,query.get("offset"))
        timestamps = group([row for row in selected if isinstance(row.get("started"),(float,int))
                            and isfinite(row["started"]) and 0 < row["started"] < 4_000_000_000],
                           lambda row:datetime.fromtimestamp(row["started"],timezone.utc).date().isoformat())
        stage_groups = group(selected,lambda row:row["run"] or "discussion")
        ranked_stages = sorted(stage_groups.items(),key=lambda item:(-len(item[1]),item[0]))
        stage_options = sorted({row["run"] or "discussion" for row in rows})
        stage_values, stage_page = page(stage_options,query.get("stage_offset"),40)
        if run and run not in stage_values:
            stage_values.append(run)
        return {"at":time(),"scope":which,"total":stats(selected),"page":metadata,"rows":visible,
                "projects":project_page,"unavailable_projects":missing,"unreadable":issues,
                "role_options":role_options[:120],"model_options":model_options[:120],
                "stage_options":[{"id":key,"title":labels.get(key,"未绑定阶段的 Discussion")} for key in stage_values],
                "stage_page":stage_page,
                "stages":[{"id":key,"title":labels.get(key,"未绑定阶段的 Discussion"),"stats":stats(values)}
                          for key,values in ranked_stages[:12]],
                "channels":{key:stats(values) for key,values in group(selected,lambda row:row["channel"]).items()},
                "roles":[{"role":key,"stats":stats(values)}
                         for key,values in group(selected,lambda row:row["role"]).items()][:24],
                "days":[{"day":key,"stats":stats(timestamps[key])} for key in sorted(timestamps)[-30:]],
                "dated_rows":sum(len(values) for values in timestamps.values())}


def model_key(row):
    return short(row.get("model"),160) or "未记录模型"


def date_bounds(query):
    try:
        return tuple(datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp() +
                     (86400 if index else 0) if value else None
                     for index,value in enumerate((query.get("from"),query.get("to"))))
    except ValueError as error:
        raise RunError("日期范围无效。") from error


def in_dates(value, bounds):
    start,end = bounds
    if start is None and end is None:
        return True
    return isinstance(value,(int,float)) and (start is None or value >= start) and (end is None or value < end)
