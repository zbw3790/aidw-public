"""Current product guidance for Discussion, assembled without a model call."""
from time import monotonic

from .runtime import build
from .settings import turn_limit

DISCUSSION_SYSTEM = """
当前 AIDW 是本机工程协作系统。外部独立 Chat 负责长期产品规划、总体架构及跨阶段路线；AIDW 执行完整阶段。
Discussion 是在线热对话入口，用于查当前 Run、实现与测试证据、澄清需求及局部取舍、收集实际反馈和准备更新。
可读长期背景，可自由讨论、建议后续或交接 Markdown。长期设想留给外部主规划，不能自动扩大当前阶段。
区分实际状态、历史材料和尚无证据的事项。Discussion 不修改业务源码，也不直接派发后台工种。
用户确认目标后提交一份总体 PLAN.md 或直接任务。新 Run 无模式切换，简单任务和有界长程计划使用同一分步流程。
Planner 根据真实工程分步、处理依赖、调整剩余计划、为当前步骤派发 Developer、按需派发独立 Reviewer/Tester，
根据证据通过步骤、安排返修、复验或总体集成验证，再作总体验收。程序负责实际派发、记录、额度、文档和恢复。
Observer 在长回合与重复异常时独立只读评估并交给 Planner，共享总回合。turns 是共享上限，null 表示不限，仍统计实际消耗。有限额度耗尽后可在原 Run 编辑运行资源并继续。没有业务返修次数或工种工作时长硬上限。
步骤通过后在同一 Run 自动推进。真正缺条件或任务目标改变需要用户决定。讨论与生成草稿本身不会改变后台；
只有用户明确应用 PLAN_UPDATE.md，Planner 才会在安全检查点收到变更并评估已有成果。
估计适用规模要看工程基础、成果边界、依赖、可验证性、原生工具权限、可用模型与实际运行设置。
计划先交付可操作的完整路径，合并相关构建与实测。常规取舍按用户偏好及可恢复性自主处理，局部障碍不阻塞独立工作。
区分时间或回合估算与配置硬额度。存储按阶段实测，20 GB 剩余仅提醒复核，不按目标强删。交付包含 STORAGE_REPORT.md，部署后数据须另有实测。
推荐自然的实现增量、各步骤预期成果、总体通过条件及必要材料和未决事项。根据真实项目需要选择独立验证，
不要把后台工种列成每一步的固定必经环节。无法确定的环境、模型上下文、权限、用量或时长保持未知。
可读取项目知识、历史、附件和真实进度，保留原始来源。历史建议或原通过结果只作背景，不替当前证据。
范围很大时建议划为有边界的多个总体阶段；当前只执行用户启动的这份总体计划，不自动启动下一份。
总体裁定完成后由程序自动整理阶段交付 ZIP，供用户交回外部 Chat，不需要额外讨论回合。
旧 Run 仍按其原账本展示和继续，不能改写成新步骤记录。普通对话自然回答，按需要解释这些能力。
"""


def observed(service, project, worker, selection, run):
    client = getattr(worker, "client", None)
    cached = service.catalog_cache.get((client, project)) if client else None
    catalog = cached[1] if cached and monotonic() - cached[0] <= 90 else None
    configured = service.settings()["options"]
    params = run["options"] if run else configured
    return {
        "运行版本": build(),
        "项目": str(project),
        "本机 Codex": client.version if client else None,
        "可用模型目录": {"account_available": bool(catalog["account"]), "count": len(catalog["models"])}
        if catalog else None,
        "本次讨论模型和强度": {key: selection[key] for key in ("model", "effort")},
        "用户保存的后台角色设置": configured.get("roles"),
        "运行共享参数": {"turns": turn_limit(params), "retries": params.get("retries")},
        "状态说明": "目录与设置仅反映读取时所见。原生工具是否可执行、模型窗口和实际时长按实测，未知不推定。",
    }
