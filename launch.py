"""AIDW local CLI and workbench entry point."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from orche.journal import RunError
from orche.native import NativeCodex
from orche.runtime import VERSION
from orche.signals import budget_label
from orche.service import Service
from orche.settings import ROLE_NAMES, DEFAULTS, LIMITS, catalog_default, check_model, model_settings, validate
from orche.workflow import ROLES, WorkerFailure, response, schema


def parse_turns(text):
    if text == "unlimited":
        return None
    if not text.isascii() or not text.isdecimal() or not 1 <= int(text) <= LIMITS["turns"][1]:
        raise argparse.ArgumentTypeError("请使用 unlimited 或可精确表示的正整数。")
    return int(text)


def controls(command):
    for name, (minimum, maximum) in LIMITS.items():
        if name == "turns":
            command.add_argument("--turns", type=parse_turns, default=argparse.SUPPRESS,
                                 metavar="unlimited|N", help="共享回合总额，省略时沿用日常或原 Run")
        else:
            command.add_argument("--" + name, type=int, default=argparse.SUPPRESS, metavar=f"{minimum}..{maximum}")
    command.add_argument("--model", help="覆盖各工种的模型")
    command.add_argument("--effort", help="覆盖各工种的推理强度")


def adjust(baseline, args):
    options = baseline | {k: vars(args)[k] for k in LIMITS if k in vars(args)}
    model, effort = args.model, args.effort
    check_model(model, effort)
    if model and "roles" not in options:
        options["model"] = model
    if model or effort:
        roles = options.get("roles")
        if not roles and effort:
            if not options.get("model"):
                raise RunError("为旧运行指定推理强度时，请同时指定模型。")
            roles = {role: model_settings(options["model"], "medium") for role in ROLE_NAMES}
        if roles:
            options["roles"] = {role: row | ({"model": model} if model else {}) |
                                ({"effort": effort} if effort else {}) for role, row in roles.items()}
    return options


def progress(state):
    count = len(state.get("observations", []))
    print(f"{ROLES[state['stage']]}  共享 {budget_label(state)}  主 {state['turns']}  "
          f"观察 {count}  业务返修 {state['repairs']}", flush=True)


def show(data):
    print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)


def probe(service, model, effort):
    check_model(model, effort)
    service.journal.root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="model-check-", dir=service.journal.root) as folder:
        root = Path(folder)
        worker = service.worker_factory(service.cli())
        try:
            output, commands = worker.run("plan", root,
                                          '最小执行检测。不调用工具。按输出结构返回 summary="AIDW_OK" 和 verdict="pass"。',
                                          schema("plan", include_knowledge=False), root, DEFAULTS | model_settings(model, effort, timeout=90),
                                          lambda _: None)
            output = response("plan", output)
            if output != {"summary": "AIDW_OK", "verdict": "pass"} or commands:
                raise ValueError("返回与最小检测要求不符。")
            result = {"result": "available"}
        except WorkerFailure as error:
            result = {"result": error.kind or "execution", "detail": str(error), "safe_exit": error.safe_exit}
        except (ValueError, OSError) as error:
            result = {"result": "invalid_reply", "detail": str(error)}
    show({"model": model, "effort": effort, **getattr(worker, "metadata", {}), **result})
    return 0 if result["result"] == "available" else 2


def main(argv=None, *, state_root=None, worker_factory=NativeCodex):
    parser = argparse.ArgumentParser(description="AIDW Orchestrator 本地开发")
    parser.add_argument("--version", action="version", version=f"AIDW Orchestrator {VERSION}")
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("start", help="立即提交并运行当前项目任务")
    start.add_argument("--project", type=Path, default=Path.cwd())
    source = start.add_mutually_exclusive_group(required=True)
    source.add_argument("--task")
    source.add_argument("--task-file", type=Path)
    start.add_argument("--isolated", action="store_true", help="在独立副本开发")
    start.add_argument("--plan", action="store_true", help="将输入作为 PLAN.md 原文交接")
    controls(start)
    resume = commands.add_parser("resume", help="接续一个本机运行")
    resume.add_argument("run")
    controls(resume)
    for name, help_text in (("status", "查看本机运行"), ("stop", "停止并保留检查点"),
                            ("pause", "在当前工种结束后暂停")):
        commands.add_parser(name, help=help_text).add_argument("run")
    catalog = commands.add_parser("models", help="读取本机账号及模型目录，不启动模型")
    catalog.add_argument("--project", type=Path)
    test = commands.add_parser("probe-model", help="真实调用一次指定模型，检测其可用性")
    test.add_argument("--model", required=True)
    test.add_argument("--effort", default="medium")
    web = commands.add_parser("workbench", help="打开本机浏览器工作台")
    web.add_argument("--port", type=int, default=0)
    web.add_argument("--no-open", action="store_true")
    for subcommand in (start, resume, catalog, test, web):
        subcommand.add_argument("--codex", help="已安装的 Codex CLI 路径")
    args = parser.parse_args((sys.argv[1:] if argv is None else argv) or ["workbench"])
    try:
        if os.name != "nt":
            raise RunError("M2R 使用 Windows 本机进程 Job。")
        root = state_root or Path(os.environ.get("AIDW_M2R_HOME") or Path(os.environ["LOCALAPPDATA"]) / "AIDW" / "M2R")
        service = Service(root, getattr(args, "codex", None), worker_factory)
        if args.action == "status":
            show(service.status(args.run))
            return 0
        if args.action == "stop":
            print("已请求停止。" if service.stop(args.run) else "当前没有可停止的执行。")
            return 0
        if args.action == "pause":
            print("已请求在检查点暂停。" if service.pause(args.run) else "当前没有可暂停的执行。")
            return 0
        if args.action == "models":
            show(service.catalog(args.project))
            return 0
        if args.action == "probe-model":
            return probe(service, args.model, args.effort)
        if args.action == "workbench":
            from orche.workbench import serve

            return serve(service, args.port, not args.no_open)
        if args.action == "start":
            options = validate(adjust(service.settings()["options"], args), allow_incomplete=True)
            if "roles" not in options:
                entry = catalog_default(service.catalog(args.project)["models"], args.model)
                options["roles"] = {role: entry.copy() for role in ROLE_NAMES}
            task = args.task if args.task_file is None else args.task_file.read_bytes().decode("utf-8-sig")
            state = service.start(args.project, task, options, args.isolated, plan=args.plan, notify=progress,
                                  started=lambda state: print(f"已登记运行 {state['id']}  工程 {state['workspace']}",
                                                              flush=True))
        else:
            state = service.resume(args.run, lambda options: adjust(options, args), notify=progress)
        print(f"{state['status']}  {state['id']}  {state['note']}", flush=True)
        return 0 if state["status"] == "COMPLETED" else 2
    except (OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
