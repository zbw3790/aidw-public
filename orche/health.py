"""Record observations, never run a host operation on behalf of a role."""
from pathlib import Path
from time import time
import json
import os
import sys
from .signals import digest
from .telemetry import scrub

SCRIPT=Path(__file__).with_name("exec_health.py")
FAULTS={"file_access","missing_path","sharing","sandbox_init","command_start","network_policy","network_connectivity"}


def guide(state,stage):
    if stage in {"develop","test"}:
        return (f'\n有关键写入、已有文件替换、构建、部署或回滚时，在当前原生命令环境先单独运行 '
                f'& "{sys.executable}" -I -B "{SCRIPT}" {stage} "{state["workspace"]}" '
                '并在命令末尾传入本次实际必要目标路径（最多六个，逐个加引号）。不触碰凭据。'
                '仅请求打开既有对象，不改权限。Git 独立判断，允许打开不保证替换成功。拒绝时保全现场，报告实际错误与替代方案。')
    if not state.get("blocks"):
        return ""
    return ("\n阻断记录 "+json.dumps(list(state["blocks"].values())[-6:],ensure_ascii=False)
            +"\n检查当前实际条件，延后不可执行工作，优先派发无依赖步骤，明确恢复条件。"
             "不可重复派发相同未解除操作，环境变化须先复验，不得绕过权限。")


def capture(pending,fields,category,event_id):
    command=str(fields.get("command") or "")
    output=str(fields.get("output") or "")
    if (fields.get("kind")=="item.completed" and fields.get("exit_code")==0 and
            str(SCRIPT).casefold() in command.casefold() and output.startswith("AIDW_ACCESS ") and len(output)<8192):
        try:
            data=json.loads(output[12:])
            if isinstance(data,dict) and isinstance(data.get("checks"),list):
                pending["access"]={"event":event_id,"role":pending["stage"],"at":time(),
                    "actual":scrub(data,160),"source":"role_command_output","tool":fields.get("tool_id")}
        except ValueError:
            pass
    if category not in FAULTS:
        return None
    first=dict(event=event_id,at=time(),category=category,stage=pending["stage"],
               step=pending.get("step_id"),turn=pending["turn"],process=pending.get("process"),
               tool=fields.get("tool_id"),code=fields.get("exit_code",fields.get("code")),
               command=scrub(command,360),detail=scrub(output or fields.get("message"),420))
    first["fingerprint"]=digest([first[k] for k in ("step","stage","category","code","command","detail")])
    pending.setdefault("first_cause",first)
    return first


def register(state,row):
    if not (fault:=row.get("first_cause")):
        return
    if row.get("result",{}).get("verdict")=="pass":
        return
    key=fault["fingerprint"]
    table=state.setdefault("blocks",{})
    prior=table.get(key,{})
    table[key]=fault | dict(repeat=(0 if prior.get("resolved_at") else prior.get("repeat",0))+1,
                           alternatives=alternatives(state,fault["step"]),revision=row.get("revision",0),
                           assignment=digest(row.get("assignment")),condition="同角色目标能力复验或有效替代方案")


def alternatives(state,key):
    steps=state.get("progress",{}).get("steps",[])
    passed={x["id"] for x in steps if x["status"]=="passed"}
    return [x["id"] for x in steps if x["id"]!=key and x["id"] not in passed
            and set(x["depends_on"])<=passed]


def inventory(state,folder,row):
    """Bounded metadata, no file contents, no claim that every recent write belongs to this worker."""
    root=Path(state["workspace"])
    result={"changed_since_start":[], "partial":False,"resources":row.get("work_resources"),
            "commands":row.get("activity_summary"), "artifacts":{}}
    for path in folder.glob(f"turn-{row['turn']}.*"):
        try:
            result["artifacts"][path.name]=path.stat().st_size
        except OSError:
            result["partial"]=True
    stack=[root]
    count=0
    try:
        while stack:
            with os.scandir(stack.pop()) as entries:
                for e in entries:
                    count+=1
                    if count>1500 or len(result["changed_since_start"])>=60:
                        result["partial"]=True
                        return result
                    stat=e.stat(follow_symlinks=False)
                    if getattr(stat,"st_file_attributes",0)&1024 or e.name==".git":
                        result["partial"]=True
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(Path(e.path))
                    elif stat.st_mtime>=row["started_at"]-1:
                        result["changed_since_start"].append([str(Path(e.path).relative_to(root)),stat.st_size])
    except OSError:
        result["partial"]=True
    return result

