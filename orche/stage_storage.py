"""Read-only stage observations. Never infer recovery rights from space usage."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from time import monotonic, time

from .settings import read_json
from .storage_measure import measure

WARNING = 20_000_000_000
ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError)


def sample(journal, state, *, light=False):
    result = {"at": time(), "free": {}, "warning": [], "complete": False}
    try:
        manager = journal.workspaces
        project = Path(state["project"])
        binding = state.get("work_binding") or {}
        paths = [project, journal.root]
        if binding:
            paths.append(Path(binding["root"]))
        free = result["free"]
        for volume, item in manager.volumes(paths).items():
            free[volume] = item["free"]
        result["warning"] = [k for k, n in free.items() if n is not None and n < WARNING]
        rows = [r for r in read_json(manager.index, {}).values()
                if r.get("project") and Path(r["project"]) == project]
        owned = [r for r in rows if r.get("run") == state["id"]]
        result.update(states=dict(Counter(r["state"] for r in owned)),
                      held=dict(Counter(r.get("guard") or "unknown" for r in owned if r["state"] == "HELD")),
                      auto_reclaim=manager.settings()["auto_reclaim"])
        if light:
            return result
        seen = set()
        volumes = result["by_volume"] = {}

        def group(items):
            total = {"bytes": 0, "logical": 0, "entries": 0, "missing": 0, "roots": len(items)}
            end = monotonic() + 1.25
            for i, row in enumerate(items):
                remaining = 50000 - total["entries"]
                if remaining <= 0 or monotonic() >= end:
                    total["missing"] += len(items) - i
                    break
                try:
                    path = manager.object_path(row) if isinstance(row, dict) else row
                    m = measure(path, seen=seen, max_entries=remaining, seconds=max(0, end-monotonic()),
                                require_identity=True)
                    total["bytes"] += m["allocated_lower_bound"]
                    total["logical"] += m["logical"]
                    total["entries"] += m["entries"]
                    total["missing"] += int(not m["complete"])
                    # Physical bytes are already deduplicated across both groups.
                    part = volumes.setdefault(path.anchor, {"logical": 0, "bytes": 0})
                    part["logical"] += m["logical"]
                    part["bytes"] += m["allocated_lower_bound"]
                except ERRORS:
                    total["missing"] += 1
            if total["missing"]:
                # A failed root lookup is not a measurement of an empty root.
                if total["entries"]:
                    total["measured"] = {"logical": total["logical"], "bytes": total["bytes"]}
                total.update(bytes=None, logical=None)
            return total
        result["project"] = group([project])
        extra = [r for r in rows if r["state"] != "RELEASED"]
        if state.get("isolated") and not binding:
            extra.append(Path(state["workspace"]))
        result["external"] = group(extra)
        result["complete"] = not (result["project"]["missing"] or result["external"]["missing"])
        if result["complete"]:
            result["allocated"] = result["project"]["bytes"] + result["external"]["bytes"]
        else:
            # Unvisited or unidentified roots cannot be attributed to a volume.
            result.pop("by_volume")
    except ERRORS as error:
        result["error"] = type(error).__name__
    return result


def latest(state):
    last = next((r["storage_check"] for r in reversed(state.get("history", [])) if r.get("storage_check")),
                state.get("storage_start"))
    if last:
        return {k: last[k] for k in ("at", "free", "warning", "states", "error") if k in last}


def diff(a, b):
    if isinstance(a, int) and isinstance(b, int):
        return b - a


def readable(n):
    return "未知" if n is None else f"{n:,}"


def format_counts(values):
    if values is None:
        return "未知"
    return "、".join(f"{key} {n}" for key, n in sorted(values.items())) or "无"


def render(data):
    first, last = data["start"], data["end"] or {}
    lines = ["# 阶段存储实测", "", "本次 Run `" + data["run"] + "`。时间为 UTC，数值单位为字节。",
             "", "| 时点 | 工程已分配 | 外部去重占用 | 未完整的根 | 本 Run 已释放 / 保留对象数 |",
             "|---|---:|---:|---:|---:|"]
    for label, point in (("启动", first), ("交付采集", last)):
        if not point:
            lines.append(f"| {label} | 未采集 | 未采集 | 未知 | 未知 |")
            continue
        when = datetime.fromtimestamp(point["at"], timezone.utc).isoformat(timespec="seconds")
        a, b = point.get("project", {}), point.get("external", {})
        count = point.get("states")
        counts = f"{count.get('RELEASED', 0)} / {count.get('HELD', 0)}" if count is not None else "未知"
        missing = str(a["missing"] + b["missing"]) if a and b else "未知"
        def size(group):
            return readable(None if group.get("missing") else group.get("bytes"))
        lines.append(f"| {label} {when} | {size(a)} | {size(b)} | {missing} | {counts} |")
    change = diff(first.get("allocated"), last.get("allocated"))
    lines += ["", "**范围内净占用变化（末减初）**　" + readable(change) +
              ("。盘点不完整或缺少同期终值，不能推算净释放。" if change is None else "。负数表示占用减少。"),
              "", "工程优先计入，相同卷与文件身份仅计一次。外部去重占用含本工程已登记且未释放的受管资源和独立工作副本，跨目录硬链接不重复计入。"
              "不含平台元数据、其他工程、未登记的外部路径及封包后发生的变化。盘点不完整时该组总量未知，已测部分单列在采样数据中。",
              "", "| 时点 | 卷 | 逻辑大小 | 去重已分配 |", "|---|---|---:|---:|"]
    for label, point in (("启动", first), ("交付采集", last)):
        parts = point.get("by_volume") or {}
        if not parts:
            lines.append(f"| {label} | 未完整采集 | 未知 | 未知 |")
        for volume, part in sorted(parts.items()):
            lines.append(f"| {label} | {volume} | {readable(part['logical'])} | {readable(part['bytes'])} |")
    lines += [
              "", "| 卷 | 初始可用 | 末次可用 | 可用差值 |", "|---|---:|---:|---:|"]
    for key in sorted(set(first["free"]) | set(last.get("free", {}))):
        a, b = first["free"].get(key), last.get("free", {}).get(key)
        lines.append(f"| `{key}` | {readable(a)} | {readable(b)} | {readable(diff(a,b))} |")
    lines += ["", "可用空间受其他写入影响，不能直接归因于本任务。20 GB 以下仅复核，不强删。累计周转量不计作净释放。",
              "", "## 步骤与回收", ""]
    previous = {}
    for name, point in [("开始", first), *((f"T{x['turn']}", x["sample"]) for x in data["steps"]), ("结尾", last)]:
        if not point:
            continue
        parts = []
        for vol, n in point["free"].items():
            delta = diff(previous.get(vol), n)
            parts.append(f"{vol} {readable(n)}" + (f"（较上次 {delta:+,}）" if delta is not None else ""))
        previous = point["free"]
        free = "、".join(parts) or "未知"
        alert = "，低于预警线，请复核" if point["warning"] else ""
        lines.append(f"- {name}　{free}{alert}")
    lines += ["", "采集时自动回收设置　" + {True:"开启", False:"关闭"}.get(last.get("auto_reclaim"), "未知") + "。",
              "", "采集时本 Run 资源状态　" + format_counts(last.get("states")) +
              "。保留原因　" + format_counts(last.get("held")) + "。",
              "", "只记录已确认的 RELEASED。未结算、保护中及计划回收对象不算已释放。自动回收沿用原配置和归属校验。"
              "独立部署、后续异步回收、项目自管文件与保护材料复核以相应执行回执为准。"
              "历史补导不以今天的目录重建当时事实。详见 [采样数据](evidence/storage.json) 和 [阶段验收依据](REPORT.md)。", ""]
    return "\n".join(lines)


def attach(journal, state, documents, *, historical):
    data = {"run": state["id"], "start": state["storage_start"],
            "steps": [{"turn": row["turn"], "sample": row["storage_check"]}
                      for row in state["history"] if row.get("storage_check")],
            "end": None if historical else sample(journal, state)}
    data["allocated_delta"] = diff(data["start"].get("allocated"), (data["end"] or {}).get("allocated"))
    try:
        documents["evidence/storage.json"] = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        documents["STORAGE_REPORT.md"] = render(data)
    except ERRORS as error:
        documents["STORAGE_REPORT.md"] = f"# 阶段存储实测\n\n数据不完整，未计算净释放。{type(error).__name__}\n"
