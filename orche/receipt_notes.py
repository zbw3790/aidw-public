"""Small local projections of durable receipts. Never execute or claim a previous workspace."""
from hashlib import sha256
from pathlib import Path
import re

from .settlement import bounded_json, binding, receipt_path


def text_status(data):
    try:
        text=data.decode("utf-8-sig")
    except UnicodeError:
        return "OTHER_ENCODING_OR_DAMAGED"
    if "\ufffd" in text or re.search(r"\?{3,}",text):
        return "REVIEW_REPLACEMENTS"
    return "UTF8"


def changed_text(workspace, files):
    """Hints only. Do not transform legitimate punctuation or legacy encodings."""
    result=[]
    root=Path(workspace).resolve()
    for index,name in enumerate(files):
        if len(result)>=24:
            result.append({"status":"PARTIAL"})
            break
        path=Path(name)
        if path.anchor or ".." in path.parts or ":" in name or path.suffix.lower() not in {".md",".json",".txt"}:
            continue
        status="UNKNOWN"
        try:
            p=root/path
            if p.resolve(strict=True)==p and p.is_file() and p.is_relative_to(root):
                with p.open("rb") as stream:
                    data=stream.read(262145)
                status=text_status(data) if len(data)<=262144 else "TOO_LARGE"
        except (OSError,RuntimeError,ValueError):
            pass
        result.append(dict(file_index=index,status=status))
    return result


def annotate(journal,state,row):
    out=row["result"]
    # Never shorten the evidence used for a decision or resource retention.
    fields={k:v for k,v in out.items() if k in ("summary","basis","assignment") and isinstance(v,str) and len(v)>6000}
    if fields:
        ref=dict(run=state["id"],turn=row["turn"],raw_sha256=row.get("model",{}).get("raw_sha256"),revision=row.get("revision"),generation=row.get("generation"),
                 step=row.get("step_id"),source="run.json/history/result",base=row.get("actual_revision"),
                 fields={k:dict(chars=len(v),sha256=sha256(v.encode()).hexdigest()) for k,v in fields.items()})
        try:
            path=receipt_path(journal,state,row["turn"])
            record=bounded_json(path)
            if record["binding"]==binding(state,row) and all(record["output"].get(k)==v for k,v in fields.items()):
                ref["settlement"]=path.name
        except (KeyError,ValueError,OSError,TypeError,AttributeError):
            pass
        row["long_fields"]=ref
    if row["stage"]=="develop" and out.get("files"):
        try:
            row["text_check"]=changed_text(state["workspace"],out["files"])
        except (OSError,RuntimeError,ValueError,KeyError):
            row["text_check"]=[{"status":"UNKNOWN"}]


def previous_test(state,folder):
    last=next((x for x in reversed(state["history"]) if x.get("stage")=="test"
               and x.get("step_id")==state.get("progress",{}).get("current")),None)
    if not last:
        return None
    turn=last["turn"]
    slot=last.get("work_resources",{}).get("main")
    ref=dict(turn=turn,worker=last.get("process"),slot=slot,generation=last.get("generation"),
             log=str(folder/f"turn-{turn}.jsonl"),status="UNKNOWN",
             instruction="只用本次实例，不抢占、释放或重放旧槽操作。先核对未决影响。旧记录仅供核查。")
    if not slot or not re.fullmatch("[a-f0-9]{32}",slot):
        return ref
    try:
        path=folder/"storage-evidence"/f"turn-{turn}-{slot}.json"
        if path.resolve(strict=True)!=path:
            return ref
        proof=bounded_json(path)
        trace=last["model"]["lifecycle"]
        if (last.get("outcome")=="completed" and last.get("process")
                and trace.get("job_empty_at") and trace.get("streams_drained_at")
                and trace.get("main_exit_code")==0 and not trace.get("cleanup_action")
                and not trace.get("observation_gap") and proof["exit"]==trace
                and proof["step"]==last.get("step_id") and not last.get("effect_unknown")
                and proof["resource"]==slot and proof["turn"]==turn and proof["kind"]=="test"
                and proof["candidate"]==last.get("work_facts",{}).get("main",{}).get("candidate")
                and proof["worker"]==last["process"] and proof["generation"]==last.get("generation")):
            ref.update(status="SETTLED_HISTORY_ONLY",candidate=proof.get("candidate"),record=str(path),
                       guard=proof.get("guard"),archive_digest=(proof.get("proof") or {}).get("sha256"),
                       instruction="原进程已结算。只用当前实例，核验归档摘要与输入变化后可定向复用证据。保留原夹具锁及未知副作用。")
    except (KeyError,ValueError,OSError,RuntimeError,TypeError,AttributeError):
        pass
    return ref
