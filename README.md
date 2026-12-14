<p align="left"><img src="orche/static/aidw-lockup.svg" alt="AIDW Orchestrator" width="260"></p>

# AIDW Orchestrator

**从规划到交付，让工程开发自主推进。**

[English](README.en.md) · [Apache-2.0](LICENSE) · [开发方法与新项目接入指南](docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md) · [下载中文完整指南](https://raw.githubusercontent.com/zbw3790/aidw-public/v0.7.3/docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md) · [合成示例](examples/measurements/README.md) · [源码身份](docs/SOURCE.md)

AIDW 是在 Windows 本机运行的工程开发工作台。你可以从一个想法开始讨论，把确定的需求写进 Markdown 计划，交给 Codex 分步开发，再通过实际修改、命令和测试记录验收阶段成果。

## 从一个全新开发对话开始

1. **下载指南。** 打开[简体中文完整指南](docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md)，在 GitHub 选择 **Download raw file**，或打开 [Raw 原文](https://raw.githubusercontent.com/zbw3790/aidw-public/v0.7.3/docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md) 另存为 `.md` 文件。[v0.7.3 源码 ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.7.3.zip) 的 `docs/` 目录也包含该文件。
2. **建立规划对话。** 上传这一份文档，粘贴下方提示词。对话无需访问仓库即可阅读本地下载的指南。阅读指南不会授予工程执行权，也无需把真实业务源码上传到公开仓库。
3. **确定第一阶段。** 讨论产品目标、约束、技术路线和长期 Roadmap。确认阶段范围和验收要求后，请主规划输出 `PLAN.md` 或阶段 ZIP。第 5.3 节提供计划模板，第 12 节提供完整的主规划及本地接入提示词。
4. **交给本机执行。** 在工作台接入工程，打开「计划与开发」，选择「导入 Markdown」或「导入阶段计划包」。核对工作目录、额度和验收要求后启动，由本机工种自主实施。
5. **把成果带回主规划。** 先检查阶段交付 ZIP 的内容，再交给原规划对话。必要时另附缺少的测试原件或体验反馈，依据实际证据决定接受或返修。

```text
请担任我的外部项目主规划，完整阅读所附的 AIDW 指南。
先和我讨论项目目标、约束、技术路线、长期路线图和第一个可验收阶段。
等我确认范围后，生成可交给本机工作台的 PLAN.md 或阶段计划 ZIP。
不要自行启动开发，也不要假定能读取本机工程。
收到阶段交付后，请依据真实变更和测试证据验收，标出缺口并建议下一步。
```

## Windows 安装与启动

建议固定到 [v0.7.3 稳定源码标签](https://github.com/zbw3790/aidw-public/tree/v0.7.3)。它包含 Apache-2.0 许可文本。正式产品 Release 仍为 v0.1。

准备 Python 3.12 或更高版本、浏览器和官方 Codex CLI，使用自己的账户登录。已安装 Git 时可在 PowerShell 执行以下命令。已有有效登录时可跳过 `codex login`。

```powershell
git clone https://github.com/zbw3790/aidw-public.git
Set-Location .\aidw-public
git checkout --detach v0.7.3
python --version
codex --version
codex login
.\Orchestrator.cmd
```

也可直接解压 [v0.7.3 源码 ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.7.3.zip)，双击 `Orchestrator.cmd`。

启动器优先使用 `py.exe -3`，找不到该启动器时使用 `python.exe`。请核对实际选中的 Python 版本。核心使用标准库，PDF 文本读取可在对应环境中选装 `pypdf`。业务工程所需的 SDK、编译器和依赖需另行准备。

首次使用可复制[合成测量工程](examples/measurements/README.md)，先运行不消耗模型的示例测试和计划生成命令。若要单独试用，在新的 PowerShell 窗口进入源码根目录，执行以下命令并打开输出的本机地址。

```powershell
$env:AIDW_M2R_HOME = Join-Path $env:TEMP ("aidw-trial-" + [guid]::NewGuid())
.\Orchestrator.cmd workbench --port 0 --no-open
```

默认数据根为 `%LOCALAPPDATA%\AIDW\M2R`。试用结束后正常退出工作台并关闭这个窗口。数据根只隔离工作台数据，选中的工程仍可能被修改，试用时请另用工程副本。

打开「模型与运行」，点击「刷新目录」，为六个角色选择模型和推理强度。旧配置缺少 Observer 时从 Planner 初始化，可单独设置或停用。Observer 和四个主线角色共享回合计数，Discussion 单独计量。已取消固定总返修上限和单工种执行硬时限。真实调用会消耗账户额度。可在 `workbench` 或 `models` 后用 `--codex` 指定 CLI 完整路径。实际文件与网络能力取决于原生环境及受管策略。

## 从 v0.7.0 升级

**v0.7.1 · 回合额度可选。** 新安装默认不限，已有有限设置保留。主线与 Observer 共享累计回合，Discussion 另计。CLI 的 `start` 和 `resume` 可用 `--turns unlimited` 或 `--turns 240`。240 是总额，已用回合仍占用它。已有 Run 可在安全暂停点打开「编辑本 Run 参数 → 运行资源」，明确选择不限或大于已用数的总额，再继续。提供方额度、故障保护、停止和技术纠错边界仍有效。

**v0.7.2 · 让复查跟随进展。** 六个角色分工不变。Observer 结合未决问题、实际进展与异常判断何时介入。普通复查默认间隔 30 分钟，最短 20 分钟，按有效工作时间计算。普通意见在下一自然规划点处理，不强制重跑 Planner。紧急风险仍须核查。按风险安排审查，返修后优先复核差异，复用仍然有效的证据。长回执可查归档，Run 内保持 CLI 选择稳定。顶部保留实际耗时，已移除 ETA。主线仍串行执行。

**v0.7.3 · 保全失败现场后复验。** 只有 Windows 本机原工程显式登记一个共享槽、配置工作数据根、使用 `manual` Tester 且所有使用者遵守同一独占锁时才能交接。项目槽租约和 AIDW 受管测试对象各有身份。程序核验退出、授权、输入、引用及证据后在同卷同父目录更名并记录映射。旧测试和临时对象固定为 HELD，不删除、不自动释放。复验使用新租约，旧失败结论保留。核验预算为 45 秒、50,000 条、1 GiB 摘要输入。超限、未知占用或证据不全会保护性暂停。请按[指南第 7.4 节](docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md)接入，勿按同名迁移旧现场。回退时还原匹配版本、完整数据检查点、工程和工作资源。

长期目标是以本地持久化知识跨会话接续工作，逐步独立于具体模型和 Agent 框架。当前仍需官方 Codex CLI 和自行准备的 Python 环境。

## v0.7.3 的模型选择与进度查看

新阶段默认使用已保存的日常模型。引用前序成果时会保留本阶段草稿中明确改过的选项。打开「模型对照」可区分日常值、Run 配置和实际向 CLI 请求的模型与推理强度。缺少提供方证据时，路由显示未知。

现有 Run 普通「继续」沿用原配置。需要更换模型时，等待在途工种结算，在安全暂停点选择「编辑本 Run 参数 → 套用日常模型配置」，核对五个后台角色后继续。启用状态、Discussion、历史和额度保留。

顶部显示当前步骤与全局通过数。点击步骤按稳定 ID 定位历史记录或待执行位置，点击「定位当前」返回实时跟随。

后台主线按顺序工作。Observer 平时休眠，在长回合、重复失败或环境异常等事件出现时可以并行只读分析，包括观察 Planner。建议仅适用于匹配的现场，控制器串行结算，Planner 说明采纳与否。文件只读仍可能联网。发现关键路径拒写时，以实际工种的命令和访问记录为准。部分 Windows 转义路径可能缺少结构化记录，请检查原始输出。

[v0.7.3](https://github.com/zbw3790/aidw-public/tree/v0.7.3) · [v0.6.0 历史指南](docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.0.md)

## 运行中如何协作

![v0.5.0 合成工程工作台，展示四条工种泳道、固定控制区和三个计时器](docs/media/workbench-v0.5.0.png)

*图为 v0.5.0 合成数据界面，新版顶部步骤导航已调整。*

| 角色 | 职责 |
| --- | --- |
| Discussion | 读取材料、讨论需求、草拟计划。普通讨论不打断开发。 |
| Planner | 结合进展选择下一步，按需安排独立审查和测试，评估证据并裁定。 |
| Developer | 实施开发、构建、自检与必要返修。 |
| Reviewer | 依据原始需求独立审查实际变更及风险。 |
| Tester | 在独立测试工作区复验需求，记录结果和未覆盖项。 |
| Observer | 仅按事件唤醒，评估风险和继续条件。无改写工程或调度权，不增加固定审批。 |

外部主规划负责阶段验收，与这六个角色分工。按需调度仍须满足指定的验证要求。开发中若要调整需求，请提交 `PLAN_UPDATE.md`，在检查点应用。

- **自 v0.6.0 起的纠错能力**。Planner 可以局部修改步骤。错误提案会得到具体字段反馈，最多追加 3 个纠正回合。纠正计入总额度，不消耗业务返修次数。重复的相同错误可提前停下。选中的暂停记录可跨会话刷新，诊断页可辅助排查 Git 索引问题。
- **查看进度**。从项目总览进入步骤历史、工种泳道或时间线。向上滚动可回看，返回实时位置可继续跟随。查看总有效时间、当前步骤和工种实际耗时。并行观察不重复计时。账户剩余额度以服务方为准。
- **复用工程资源**。用 Skills 保存已验证的工程经验，按工程配置复用工作区及支持的依赖缓存。自动释放默认关闭，启用前先核对归属，并将唯一成果另行保留。
- **备份与回退**。请求检查点暂停，等待在途工种结算，一起备份数据根、工程及必要工作材料。升级后核对原工程、Run 和历史。旧控制器不能接续记录了观察消耗的新账本。新版已写入状态时，先保全后续成果，再使用相互匹配的控制器、数据检查点和工程恢复。不要并行启动两个控制器读写同一数据根。

## 验证与许可

内部 Windows 隔离夹具完成四次交接、五次 Tester 及六个中断点恢复。公开检出另做确定性抽验，无模型生成。未证明特定业务已适配、所有锁竞争可恢复、跨账户路由或长期节时。见[源码及范围](docs/SOURCE.md)。

### 授权范围

Copyright 2026 AIDW Orchestrator contributors

本项目依据 [Apache-2.0](LICENSE) 授权。范围包括本次公开提交中 AIDW 自有且有权许可的源码、文档和示例，**也包括 [v0.6.1 原始快照](https://github.com/zbw3790/aidw-public/tree/v0.6.1) 中相应的原始公开内容**。原标签对应内容的授权延续此前许可声明。原标签保持不变，当时未附 `LICENSE`。其他历史快照不作一概授权。

再分发时，请按许可证第 4 条附上许可全文，保留适用的版权与归属声明，并在修改过的文件中显著标明变更。同一代码另有私有副本或后续更换许可，都不会自动撤销已按本许可授予的权利。具体条件以英文许可正文为准。

未公开的内部材料、业务工程和用户数据不在授权范围内。第三方材料、Python、Codex CLI、可选的 `pypdf` 和其他独立工具各自适用原有条款。AIDW 是独立项目，非 OpenAI 官方项目。使用 Apache 许可证不代表 Apache 软件基金会或 OpenAI 为本项目背书。源码标签与正式产品发布分别记录。
