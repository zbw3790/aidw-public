"""Opt-in shared test slot v1. Controller owns the grant, rename and receipt.

No project code runs here. Only a single direct child of the current manual
test payload may move. The project's own lock protocol remains mandatory.
"""
from contextlib import ExitStack, contextmanager
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
from time import time
from uuid import uuid4

from . import settlement, winprocess
from .settings import write_json
from .slot_windows import Budget, Refused, key, move, opened, pin, plain, present, require
from .workspace_inputs import identity, fingerprint, relative, local_directory, input_profile

CONFIG = ".aidw-test-slot.json"
RECORD = "slot-v1.json"
OWNERSHIP = "job-and-exclusive-lock-v1"
MIN_FREE = 8 * 1024 * 1024


def strict(path, limit=32768):
    def pairs(values):
        require(len(dict(values)) == len(values), "材料字段重复。", "evidence")
        return dict(values)
    require(plain(path).st_size <= limit, "登记材料过大。", "limit")
    with path.open("rb") as stream:
        data = stream.read(limit+1)
    require(len(data) <= limit, "登记材料读取超限。", "limit")
    def invalid(value):
        raise Refused("evidence","非标准数值。")
    return json.loads(data, object_pairs_hook=pairs,parse_constant=invalid)


def component(text):
    require(isinstance(text, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}", text)
            and not text.endswith(".") and not Path(text).is_reserved()
            and not text.lower().startswith("aidw-preserved-"), "槽名或路径段不安全。")
    return text


def child(project, name):
    parts = relative(name).parts
    require(len(parts) <= 12, "声明路径过深。")
    p = project.joinpath(*(component(v) for v in parts))
    require(local_directory(p.parent) == p.parent and p.resolve(strict=True) == p, "声明路径不在项目内。")
    return p


def contract(project, profile):
    path = project / CONFIG
    if not present(path):
        return None
    doc = strict(path)
    require(profile["test"] == "manual" and isinstance(doc, dict) and
            set(doc) == {"version", "scope", "slot", "lock", "roots", "inputs", "payload_roots"} and
            type(doc["version"]) is int and doc["version"] == 1 and doc["scope"] == OWNERSHIP,
            "共享槽声明不完整或不支持此模式。", "contract")
    component(doc["slot"])
    aliases=doc["payload_roots"]
    require(isinstance(aliases,list) and len(aliases)<=8 and all(component(x) for x in aliases),
            "补充测试根不合法。","contract")
    for field, maximum in (("roots", 16), ("inputs", 64)):
        names = doc[field]
        require(isinstance(names, list) and 1 <= len(names) <= maximum
                and len(set(names)) == len(names), "共享槽根或候选输入清单无效。", "contract")
    lock_file = child(project, doc["lock"])
    require(lock_file.suffix.lower() == ".lock" and plain(lock_file).st_size == 0,
            "需项目自有的空独占锁文件。", "contract")
    roots = {name:identity(child(project, name)) for name in doc["roots"]}
    return dict(spec=doc, project=identity(project), lock=key(lock_file), roots=roots, config=key(path))


def current(state):
    project = Path(state["project"])
    require(not state.get("isolated") and state["workspace"] == str(project)
            and project == local_directory(project), "共享槽只支持本地原项目工作区。", "contract")
    profile=input_profile(project)
    require(profile==state["work_binding"]["profile"], "工作区模式已变化。","contract")
    actual = contract(project, profile)
    require(actual and actual == state["work_binding"]["slot"], "登记、项目或共享锁身份已变化。")
    return project, actual


def unreferenced(path):
    require(not present(path/".aidw-reference"), "存在活动引用，仍需占槽。", "referenced")


@contextmanager
def exclusive(project, cfg):
    path = child(project, cfg["spec"]["lock"])
    with ExitStack() as stack:
        pin(stack, path.parent)
        stack.enter_context(opened(path))
        require(key(path) == cfg["lock"], "共享锁文件身份已变化。")
        yield


def roots(manager, state, rows, cfg, expected=None, *, owner=None):
    project = Path(state["project"])
    name = cfg["spec"]["slot"]
    found = []
    paths = {child(project, x) for x in cfg["roots"]}
    require(all(identity(child(project,k))==v for k,v in cfg["roots"].items()),"项目测试根已变化。")
    for r in rows.values():
        if r["kind"] != "test" or r["state"] == "RELEASED":
            continue
        if Path(r["workspace"]) != project and Path(r["project"]) != project:
            continue
        require(r["state"] in ("HELD","AVAILABLE","PINNED") and r.get("trusted_exit") is True,
                "相关旧测试存在在途或退出未明的对象。","exit_unknown")
        require(len(paths) < 1024, "测试根数量超限。", "limit")
        payload=manager.payload(r)
        if r.get("slot_intent") and (expected is None or payload/name!=expected):
            # A renamed tree without a committed receipt is still an occupied
            # lease for every other Run. The original transaction may reconcile.
            if r["id"]!=owner:
                verify_preservation(manager,r,payload,rows)
        paths.add(payload)
        for alias in cfg["spec"]["payload_roots"]:
            if present(payload/alias):
                paths.add(payload/alias)
    for p in paths:
        require(p == local_directory(p), "检查根身份变化。")
        if present(p/name):
            found.append(p/name)
    require(found == ([expected] if expected else []), "发现其他占用、未知旧租约或原槽缺失。", "occupied")
    return len(paths)


def verify_preservation(manager,r,payload,rows):
    intent=r["slot_intent"]
    require(r.get("slot_status")=="available" and r.get("slot_receipt"),
            "其他租约的交接尚未完成。","occupied")
    plan=intent["plan"]
    grant=plan["owner"]
    target=payload/("aidw-preserved-"+grant["lease"])
    require(re.fullmatch("[a-f0-9]{32}",grant["lease"]) and grant["run"]==r["run"]
            and r["turn"]==grant["turn"] and r["id"]==grant["objects"]["main"]
            and str(target)==plan["destination"] and identity(target)==plan["identity"]
            and intent["sha256"]==fingerprint(plan),"原保全对象或凭据发生变化。")
    tmp=rows[grant["objects"]["temp"]]
    require(tmp["run"]==r["run"] and tmp["turn"]==r["turn"]
            and tmp.get("slot_intent")==intent and tmp.get("slot_receipt")==r["slot_receipt"]
            and all(x["retained"] and x["state"]=="HELD" for x in (tmp,r)),
            "临时区或测试现场的保护信息不一致。")
    manager.payload(tmp)
    path=manager.journal.location(r["run"])/f"slot-{r['turn']}.receipt.json"
    rec=strict(path,262144)
    require(fingerprint(rec)==r["slot_receipt"] and rec["intent"]==intent["sha256"],
            "保全回执未核实。","conflict")


def prepare(manager, state, cancelled):
    project, cfg = current(state)
    budget = Budget(cancelled)
    with manager.rows() as rows, exclusive(project, cfg):
        roots(manager, state, rows, cfg)
        values = {name:budget.checksum(child(project, name)) for name in cfg["spec"]["inputs"]}
        budget.check()
        return dict(lease=uuid4().hex, config=fingerprint(cfg), slot=cfg["spec"]["slot"], inputs=values,
                    lock=cfg["lock"],project_identity=cfg["project"])


def grant(manager, state, roles, attempt):
    p = state.get("progress", {})
    data = dict(**attempt, run=state["id"], workspace=state["workspace"], turn=state["turns"]+1,
                step=p.get("current"), generation=p.get("generation"), revision=state.get("plan_revision", 0),
                actual_revision=p.get("revision"), objects=roles)
    with manager.rows(write=True) as rows:
        data["payloads"] = {k:rows[v]["payload_identity"] for k,v in roles.items() if k in ("main","temp")}
        for k in ("main","temp"):
            rows[roles[k]]["slot_grant"] = data
    return data


def check_worker(worker, row, path):
    proc, model = row["process"], row["model"]
    trace = model.get("lifecycle", {})
    require(proc and proc.get("control") == "job_at_creation_suspended" and proc["cwd"] == str(path)
            and type(proc["created_filetime"]) is int and proc["created_filetime"] > 0
            and type(proc["pid"]) is int and 0 < proc["pid"] < 2**32
            and proc == worker and winprocess.quiescent(proc), "Worker 身份、会话或 Job 退出未知。", "exit_unknown")
    api = winprocess.kernel()
    ctypes.set_last_error(0)
    handle = api.OpenProcess(0x1000, False, proc["pid"])
    if handle:
        api.CloseHandle(handle)
        raise Refused("exit_unknown", "原 PID 仍在使用或已重用。")
    require(ctypes.get_last_error() == 87, "无法确认 PID 状态。", "exit_unknown")
    require(model.get("turn_completed") is True and model.get("exit_code")==0 and
            trace.get("main_exit_code")==0 and trace.get("active_at_main_exit")==0
            and all(trace.get(k) for k in ("main_exit_at","job_empty_at","streams_drained_at","resources_released_at"))
            and not any(trace.get(k) for k in ("cleanup_action","observation_gap","close_error","residual_processes"))
            and not any(row.get(k) for k in ("intervention_intent","effect_unknown","exit_unverified"))
            and not row["result"].get("evidence"), "退出、流或操作终态不完整。", "exit_unknown")


def terminal(journal, state, row):
    n = row["turn"]
    folder = journal.location(state["id"])
    rec = strict(settlement.receipt_path(journal,state,n), 2**20)
    require(rec["binding"] == settlement.binding(state,row) and rec["model"] == row["model"]
            and rec["output"]["verdict"] == row["result"]["verdict"]
            and all(row["result"].get(k)==v for k,v in rec["output"].items())
            and rec["commands"] == row["result"]["commands"] and rec["commands"],
            "正式结算、命令或回合绑定不一致。", "unsettled")
    log=folder/f"turn-{n}.jsonl"
    require(plain(log).st_size <= 8*1024**2, "工具日志超出核验范围。", "limit")
    active=set()
    done=[]
    finished=exited=False
    for line in log.read_bytes().splitlines():
        e=json.loads(line)
        k=e["kind"]
        if k in ("item.started","item.completed","material_tool.item.started","material_tool.item.completed",
                 "tool.item.started","tool.item.completed"):
            ident=(e.get("tool","command"),e["tool_id"])
            require(ident[1] and ((ident in active) == k.endswith(".completed")), "工具回执无法配对。","unsettled")
            if k.endswith(".started"):
                active.add(ident)
            else:
                active.remove(ident)
                if k=="item.completed":
                    require(type(e["exit_code"]) is int, "命令未结算。","unsettled")
                    done.append(dict(command=e["command"][:1024],sequence=e["sequence"],exit_code=e["exit_code"]))
                else:
                    require(e.get("status") in ("completed","failed"), "材料调用未结算。","unsettled")
        elif k=="turn.completed":
            finished=True
        elif k=="lifecycle.main_exit":
            exited=e.get("exit_code")==0 and e.get("active")==0
        elif k in ("turn.failed","error"):
            raise Refused("unsettled","有未解决的执行故障。")
    require(not active and finished and exited and done[-len(rec["commands"]):]==rec["commands"]
            and [x["sequence"] for x in done]==list(range(1,len(done)+1)),
            "缺少完整的命令结束记录。","unsettled")
    return fingerprint(rec)


def owners(manager,state,row,rows,cfg):
    roles=row["work_resources"]
    require(roles["main"] != roles["temp"], "对象重叠。")
    test,tmp=[rows[roles[k]] for k in ("main","temp")]
    auth=row["slot_grant"]
    if "prior_authority" not in row:
        require(auth["lock"]==cfg["lock"] and auth["project_identity"]==cfg["project"] and
                set(auth["inputs"])==set(cfg["spec"]["inputs"]),"锁、工程或输入登记不一致。")
    require(auth["run"]==state["id"] and auth["workspace"]==state["workspace"] and
            auth["objects"]==roles and auth["config"]==fingerprint(cfg)
            and re.fullmatch("[a-f0-9]{32}",auth["lease"]) and auth["step"]==row.get("step_id")
            and all(auth[k]==row.get(k) for k in ("turn","revision","generation","actual_revision")),
            "授权、候选代次或原所有者不一致。")
    for k,r,kind in (("main",test,"test"),("temp",tmp,"temp")):
        require(r["id"]==roles[k] and manager.valid_id(r["id"]) and r["kind"]==kind and
                all(r[name]==state[name] for name in ("workspace","project")) and
                r["run"]==state["id"] and r["turn"]==row["turn"] and
                r["root"]==state["work_binding"]["root"] and r["payload_identity"]==auth["payloads"][k]
                and r["worker"]==row["process"] and r["generation"]==row.get("generation")
                and (r.get("slot_grant")==auth if "prior_authority" not in row else "slot_grant" not in r)
                and r["trusted_exit"] is True and not r["release"]
                and r["state"]=="HELD" and not r.get("release_intent")
                and r["guard"] in ("manual_workspace","declared_reference","test_failure","unresolved"),
                "项目、对象、结算或代次不匹配。")
        s=strict(manager.settlement_path(state["id"],row["turn"],r["id"]),2**20)
        require(s["exit"]==row["model"]["lifecycle"] and s["resource"]==r["id"]
                and s["proof"]==r["evidence"] and s["state"]=="HELD" and s["step"]==row.get("step_id")
                and s["commands"]==row["result"]["commands"] and s["checks"]==row["result"].get("checks")
                and all(s[q]==r.get(q) for q in ("guard","kind","turn","candidate","generation","worker")),
                "资源结算文件不匹配。","unsettled")
    require(test.get("mode")=="manual" and test["candidate"]==row["work_facts"]["main"]["candidate"]
            and auth["slot"]==cfg["spec"]["slot"],"候选身份或临时区归档范围不符。")
    return test,tmp


def archive(manager, row, resource, payload, budget):
    proof = resource["evidence"]
    expected = manager.settlement_path(resource["run"],row["turn"],resource["id"]).with_suffix("")
    origin = payload/".aidw-evidence"
    require(proof and set(proof)=={"source","files","bytes","sha256","exclude","policy"}
            and proof["exclude"]==[] and proof["policy"]=="all_except_git"
            and proof["source"]==str(expected) and proof["files"]<=512
            and proof["bytes"]<=16*1024**2 and expected==local_directory(expected)
            and origin==local_directory(origin), "归档不存在、越界或超限。", "evidence")
    # Reproduce the existing copy_inputs digest without copying. Refuse ignored material.
    import hashlib
    signatures = {}
    for base in (expected,origin):
        digest=hashlib.sha256()
        count=size=0
        def visit(folder, depth):
            nonlocal count,size
            require(depth<=32,"证据层次超限。","limit")
            identity(folder)
            children=[]
            for x in folder.iterdir():
                budget.check()
                require(len(children)<512,"归档项数超限。","limit")
                children.append(x)
            for x in sorted(children,key=lambda v:v.name.casefold()):
                name=x.relative_to(base).as_posix()
                require(x.name.casefold() not in (".git",".aidw-reference",".aidw-retain",
                        "lifecycle-release-claim.json"),"证据存在引用或未纳入归档的内容。","referenced")
                if x.is_dir():
                    digest.update(b"D\0"+name.encode()+b"\n")
                    visit(x, depth+1)
                else:
                    count+=1
                    size+=plain(x).st_size
                    require(count<=512 and size<=16*1024**2, "归档预算超限。","limit")
                    value=budget.checksum(x)
                    digest.update(b"F\0"+name.encode()+b"\0"+value.encode()+b"\n")
                    if base==expected:
                        signatures[name]=value
        visit(base,0)
        require((count,size,digest.hexdigest())==(proof["files"],proof["bytes"],proof["sha256"]),
                "现场和结算归档不一致。","evidence")
    if resource["kind"]=="temp":
        return
    auth=row["slot_grant"]
    if "prior_authority" in row:
        old=row["prior_authority"]
        require(proof["sha256"]==old["archive"] and "legacy.json" in signatures and len(signatures)>1
                and strict(expected/"legacy.json")==dict(lease=auth["lease"],tree=old["tree"],
                    inputs=auth["inputs"],lock=old["config"]["lock"]),
                "旧授权和实际归档登记不匹配。","evidence")
        return old["tree"],"legacy.json",signatures["legacy.json"]
    require(RECORD in signatures and len(signatures)>1, "缺少租约登记或实际失败证据。","evidence")
    rec=strict(expected/RECORD)
    require(set(rec)=={"version","lease","tree","grant","outcome","evidence"} and
            type(rec["version"]) is int and rec["version"]==1 and rec["lease"]==auth["lease"]
            and rec["grant"]==fingerprint(auth) and rec["outcome"]=="retained_failure"
            and rec["evidence"]=={n:v for n,v in signatures.items() if n!=RECORD},
            "租约、原所有者或证据清单不匹配。","evidence")
    return rec["tree"],RECORD,signatures[RECORD]


def publish(path, record):
    # Windows rename fails if the receipt already exists.
    tmp = path.with_name(uuid4().hex+".slot-pending")
    write_json(tmp,record)
    tmp.rename(path)


def prior(journal,state,row,path):
    """Optional pre-v1 authority deposited by the owner in the trusted Run domain.

    The project itself cannot enroll historical resources. Never edit a historical
    row, infer a path from the archive, or reconstruct a missing owner by name.
    """
    approval=strict(path)
    require(set(approval)=={"version","history","config","archive","tree","grant"}
            and type(approval["version"]) is int and approval["version"]==1
            and approval["history"]==fingerprint(row) and row["controller"]["source"]==
            "sha256:078fdcdf182655f68bd092d813170f0a2d336bb7cfae5e33d11ca60e1d43adef",
            "旧回合缺少可核验的原授权。","ownership")
    cfg=approval["config"]
    auth=approval["grant"]
    require(set(auth)=={"run","turn","workspace","step","generation","revision","actual_revision",
                         "config","inputs","objects","payloads","slot","lease"}
            and set(auth["inputs"])==set(cfg["spec"]["inputs"])
            and all(re.fullmatch("[a-f0-9]{64}",x) for x in auth["inputs"].values())
            and state["work_binding"].get("slot",cfg)==cfg, "旧候选及输入不匹配。","ownership")
    view=state | {"work_binding":state["work_binding"] | {"slot":cfg}}
    current(view)
    return view,row | {"slot_grant":auth,"prior_authority":approval}


def transact(manager,state,row,budget,diag,checkpoint):
    journal = manager.journal
    ids = row["work_resources"]
    project,cfg=current(state)
    name=cfg["spec"]["slot"]
    n=row["turn"]
    folder=journal.location(state["id"])
    receipt=folder/f"slot-{n}.receipt.json"
    diag.update(slot=name, turn=n, objects=ids, receipt=receipt.name,
                lease=row["slot_grant"]["lease"], verdict=row["result"]["verdict"],
                candidate=fingerprint(row["slot_grant"]["inputs"]))
    # Project and Run locks are held by drive. Acquire index then nonblocking native locks.
    with manager.rows() as rows, ExitStack() as stack:
        pin(stack, folder)
        actual=journal.read(state["id"])
        require(all(actual[k]==state[k] for k in ("id","project","workspace","isolated","turns")) and
                not actual["pending"] and actual["status"]=="RUNNING" and
                actual["session"]==state["session"] and actual["history"]==state["history"]
                and not actual.get("intervention_intent") and not actual.get("correction")
                and not any(x.get("status") in ("unknown","observing") for x in actual.get("observations",[])),
                "运行所有权、回合或观察尚未结算。","unsettled")
        require(row.get("outcome")=="completed" and row["stage"]=="test"
                and row["result"]["verdict"] in ("changes","blocked"),"不可交接的历史回合。","unsettled")
        manager.root_for(state)
        test,tmp=owners(manager,state,row,rows,cfg)
        pay,temp=manager.payload(test),manager.payload(tmp)
        pin(stack,pay)
        pin(stack,temp)
        require(manager.payload(test)==pay and manager.payload(tmp)==temp,"资源目录已变化。")
        auth=row["slot_grant"]
        source=pay/name
        target=pay/("aidw-preserved-"+auth["lease"])
        check_worker(test["worker"],row,pay)
        proof=terminal(journal,state,row)
        diag["exit_verified"]=True
        fault=(state.get("recovery") or {}).get("current") or {}
        # A completed assertion with a nonzero code remains a failure for Planner.
        require(not row.get("superseded_by_update") and (fault.get("turn")!=n or
                     (fault["category"]=="tool_failure" and
                      fault["details"]["kind"]=="item.completed" and
                      type(fault["details"]["exit_code"]) is int)),
                "该回合存在未解决影响或计划变更。","unsettled")
        for p in (pay,temp):
            unreferenced(p)
        with exclusive(project,cfg):
            diag["lock_verified"]=True
            budget.check()
            intent=test.get("slot_intent")
            require(intent==tmp.get("slot_intent"),"交接意图不一致。")
            exists=present(source)
            require(exists != present(target) and (exists or intent),
                    "原目录缺失、目标冲突或没有可信意图。","conflict")
            require(not present(receipt) or (intent and not exists),"交接回执和现场冲突。","conflict")
            active=source if exists else target
            count=roots(manager,state,rows,cfg,source if exists else None,owner=test["id"])
            tree_id,record_name,record_hash=archive(manager,row,test,pay,budget)
            # Slots v1 uses the archived registration's original as its per-lease
            # lock. Hold it through rename, slot re-open, receipt and index commit.
            registration=pay/".aidw-evidence"/record_name
            pin(stack,registration.parent)
            handle=stack.enter_context(opened(registration))
            require(budget.read_handle(handle,32768)==record_hash,"租约登记在加锁时已变化。","evidence")
            if tmp["evidence"]:
                archive(manager,row,tmp,temp,budget)
            require(tree_id==identity(active) and tree_id[0]==identity(pay)[0]
                    and active.resolve(strict=True)==active, "原工作树身份或卷不符。")
            diag.update(evidence_verified=True, archive=test["evidence"]["sha256"], roots=count)
            extra=[]
            for x in pay.iterdir():
                budget.check()
                if x not in (active,pay/".aidw-evidence"):
                    require(len(extra)<256,"附加证据数量超限。","limit")
                    extra.append(x)
            snapshot=budget.snapshot(active,temp,extra)
            plan=dict(version=1, owner=auth, binding=proof, source=str(source), destination=str(target),
                      identity=tree_id, lock=cfg["lock"], archive=test["evidence"], snapshot=snapshot,
                      temp_archive=tmp["evidence"], turn=n,prior=fingerprint(row.get("prior_authority")))
            if intent:
                require(intent["plan"]==plan and fingerprint(plan)==intent["sha256"] and
                        test["retained"] and tmp["retained"], "中断后证据或身份变化。","conflict")
            else:
                require(not test.get("slot_receipt") and not tmp.get("slot_receipt"),
                        "缺失对应意图。","conflict")
                require(shutil.disk_usage(folder).free>MIN_FREE+manager.index.stat().st_size*2
                        and shutil.disk_usage(pay).free>MIN_FREE,"交接所需可用空间不足。","space")
                intent=dict(plan=plan,sha256=fingerprint(plan),at=time())
                checkpoint("before_intent")
                budget.check()
                for r in (test,tmp):
                    r.update(slot_intent=intent, retained=True,slot_status="pending",
                             note=f"槽 {name} 保全中，等待独占复核。回执 {receipt.name}")
                write_json(manager.index,rows)
                checkpoint("intent")
            if exists:
                with opened(source,folder=True,rename=True,share=3) as handle:
                    require(identity(source)==tree_id,"更名前目录身份变化。")
                    budget.check()
                    for p in (source,pay,temp,pay/".aidw-evidence"):
                        unreferenced(p)
                    require(not present(source/".aidw-retain"),"仍要求原地保留。","referenced")
                    require(not present(target),"保留目标已存在。","conflict")
                    roots(manager,state,rows,cfg,source)
                    require(current(state)==(project,cfg),"交接前项目契约变化。")
                    budget.check()
                    move(handle,target)
                checkpoint("renamed")
            require(not present(source) and identity(target)==tree_id,"更名结果未确认。","conflict")
        # Release and reopen to verify admission under the project's actual exclusion protocol.
        checkpoint("reopen")
        with exclusive(project,cfg):
            count=roots(manager,state,rows,cfg,owner=test["id"])
            require(identity(target)==tree_id and current(state)==(project,cfg),"复开后租约身份变化。")
            budget.snapshot(target,temp,extra,previous=snapshot)
            remaining={target,pay/".aidw-evidence",*extra}
            for item in pay.iterdir():
                require(item in remaining,"附加证据发生变化。","evidence")
                remaining.remove(item)
            require(not remaining,"附加证据缺失。","evidence")
            for p in (target,pay,temp,pay/".aidw-evidence"):
                unreferenced(p)
            budget.check()
            fields=dict(intent=intent["sha256"],created=intent["at"],**plan,
                        release_requests=0,objects_removed=0)
            if not present(receipt):
                publish(receipt,dict(**fields,at=time(),metrics=budget.stats(),roots=count))
                checkpoint("receipt")
            record=strict(receipt,262144)
            require(set(record)==set(fields)|{"at","metrics","roots"} and
                    all(record[k]==v for k,v in fields.items()) and record["at"]>=intent["at"],
                    "持久回执无法匹配。","conflict")
            budget.check()
            stamp=fingerprint(record)
            for r in (test,tmp):
                require(r.get("slot_receipt", stamp)==stamp,"回执摘要冲突。","conflict")
                r.update(slot_receipt=stamp,slot_status="available",
                         note=f"现场保全，槽 {name} 已交接。原 {name} → {target.name}，回执 {receipt.name}")
            write_json(manager.index,rows)
            checkpoint("indexed")
            diag.update(status="available", message=test["note"], old_path=str(source),
                        retained_path=str(target), receipt_sha256=stamp, roots=count)


def protected(error):
    if isinstance(error,Refused):
        return error.reason,str(error)
    if isinstance(error,OSError):
        if error.errno==28 or getattr(error,"winerror",None) in (39,112):
            return "space","磁盘空间不足，未清理原现场。"
        return "io",f"独占锁、文件占用或 I/O 暂不可用（{getattr(error,'winerror',None)}）。"
    return "identity","登记、原件或所有权无法证实，禁止交接。"


def boundary(journal,state,cancelled,*,checkpoint=lambda phase:None):
    """Called exactly at a natural dispatch boundary, never from sweeps or UI polling."""
    if not state.get("work_binding") or state.get("pending") or state["status"]!="RUNNING":
        return
    previous=next((x for x in reversed(state["history"]) if x.get("stage")=="test"
                   and x.get("outcome")!="plan_update"),None)
    if not previous:
        return
    n=previous["turn"]
    last=state.get("slot_handoff",{})
    if last.get("turn")==n and last.get("status")=="available":
        return
    approval=journal.location(state["id"])/f"slot-{n}.approved.json"
    if not previous.get("slot_grant") and not os.path.lexists(approval):
        if previous.get("result",{}).get("verdict") in ("blocked","changes") and last.get("turn")!=n:
            state["slot_handoff"]=dict(turn=n,status="undeclared",run=state["id"],
                objects=previous.get("work_resources"),verdict=previous["result"]["verdict"],
                message="未登记项目槽契约，保留原资源，不判断可用。")
            journal.save(state)
        return
    if previous.get("result",{}).get("verdict")=="pass":
        if state.get("slot_handoff"):
            state.pop("slot_handoff")
            journal.save(state)
        return
    diag=dict(turn=n, run=state["id"], status="protected", exit_verified=False, evidence_verified=False,lock_verified=False)
    budget=Budget(cancelled)
    try:
        require(journal.owns_boundary(state),"缺少项目或 Run 独占锁。","ownership")
        view=state
        require("prior_authority" not in previous,"历史授权位置错误。")
        if not previous.get("slot_grant"):
            view,previous=prior(journal,state,previous,approval)
        transact(journal.workspaces,view,previous,budget,diag,checkpoint)
        state["work_binding"]=view["work_binding"]
    except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,OverflowError,RecursionError) as error:
        diag["status"],diag["message"]=protected(error)
    diag.update(at=time(),attempt=budget.stats())
    state["slot_handoff"]=diag
    journal.save(state)
    journal.events.emit("storage","slot.handoff",state=state,data=diag,
                        level="INFO" if diag["status"]=="available" else "WARNING")
    if diag["status"]!="available":
        return f"测试槽交接受保护（{diag['status']}，T{n}）：{diag['message']}"
