<p align="left"><img src="orche/static/aidw-lockup.svg" alt="AIDW Orchestrator" width="260"></p>

# AIDW Orchestrator

**从规划到交付，让工程开发自主推进。**

[English](README.en.md) · [Apache-2.0](LICENSE) · [开发方法与新项目接入指南](docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md) · [下载中文完整指南](https://raw.githubusercontent.com/zbw3790/aidw-public/v0.6.1/docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md) · [合成示例](examples/measurements/README.md) · [源码身份](docs/SOURCE.md)

AIDW 是在 Windows 本机运行的工程开发工作台。你可以从一个想法开始讨论，把确定的需求写进 Markdown 计划，交给 Codex 分步开发，再通过实际修改、命令和测试记录验收阶段成果。

## 从一个全新开发对话开始

1. **下载指南。** 打开[简体中文完整指南](docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md)，在 GitHub 选择 **Download raw file**，或打开 [Raw 原文](https://raw.githubusercontent.com/zbw3790/aidw-public/v0.6.1/docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md) 另存为 `.md` 文件。[v0.6.1 源码 ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.6.1.zip) 的 `docs/` 目录也包含该文件。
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

本次许可与中文首页更新保留了 v0.6.1 的运行代码。要取得附带 `LICENSE` 的版本，请检出包含这次更新的 `main`，并保存提交 ID，方便日后复现。

准备 Python 3.12 或更高版本、浏览器和官方 Codex CLI，使用自己的账户登录。已安装 Git 时可在 PowerShell 执行以下命令。已有有效登录时可跳过 `codex login`。

```powershell
git clone https://github.com/zbw3790/aidw-public.git
Set-Location .\aidw-public
git switch main
python --version
codex --version
codex login
.\Orchestrator.cmd
```

如需复现历史快照，可改用 `git checkout --detach v0.6.1`，或解压 [v0.6.1 源码 ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.6.1.zip)，双击 `Orchestrator.cmd`。旧标签包内没有许可证文件，请同时阅读下方授权说明并保存 [LICENSE](LICENSE)。

启动器优先使用 `py.exe -3`，找不到该启动器时使用 `python.exe`。请核对实际选中的 Python 版本。核心使用标准库，PDF 文本读取可在对应环境中选装 `pypdf`。业务工程所需的 SDK、编译器和依赖需另行准备。

首次使用可复制[合成测量工程](examples/measurements/README.md)，先运行不消耗模型的示例测试和计划生成命令。若要单独试用，在新的 PowerShell 窗口进入源码根目录，执行以下命令并打开输出的本机地址。

```powershell
$env:AIDW_M2R_HOME = Join-Path $env:TEMP ("aidw-trial-" + [guid]::NewGuid())
.\Orchestrator.cmd workbench --port 0 --no-open
```

默认数据根为 `%LOCALAPPDATA%\AIDW\M2R`。试用结束后正常退出工作台并关闭这个窗口。数据根只隔离工作台数据，选中的工程仍可能被修改，试用时请另用工程副本。

打开「模型与运行」，点击「刷新目录」，为五个角色选择账户可用的模型及推理强度，再设置总回合和业务返修上限。真实调用会消耗账户额度。可为 `workbench` 或 `models` 命令提供 `--codex` 和完整路径来选择已安装的 CLI。实际文件权限和联网能力取决于原生环境及受管策略。

## v0.6.1 的模型选择与进度查看

新阶段默认使用已保存的日常模型。引用前序成果时会保留本阶段草稿中明确改过的选项。打开「模型对照」可区分日常值、Run 配置和实际向 CLI 请求的模型与推理强度。缺少提供方证据时，路由显示未知。

现有 Run 普通「继续」沿用原配置。需要更换模型时，等待在途工种自然结算，在安全暂停点选择「编辑本 Run 参数 → 套用日常模型配置」，核对四个后台角色后继续。Discussion、历史回合及预算保持不变。

顶部显示当前步骤与全局通过数。点击步骤按稳定 ID 定位历史记录或待执行位置，点击「定位当前」返回实时跟随。剩余时间只估算有效开发工作量，不含外部阻断等待。样本不足时显示估算中或未知，暂停后有样本时显示继续后所需的工作量。历史误差较大，不能据此承诺交付时间。估计只使用统计数据，零额外模型请求，不参与调度或验收。

此前同机维护使用 CLI 0.177.3 完成了 GPT-6.3 Astra High 的基础 Planner 调用。目录、订阅及 Persistent 能力以各自环境为准。该版 CLI 已将 `-c` 与 `--config` 标为弃用，原生策略仍可能限制 Git 索引写入。

[v0.6.1](https://github.com/zbw3790/aidw-public/tree/v0.6.1) · [v0.6.0 历史指南](docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.0.md)

## 运行中如何协作

![v0.5.0 合成工程工作台，展示四条工种泳道、固定控制区和三个计时器](docs/media/workbench-v0.5.0.png)

*图为 v0.5.0 合成数据界面，新版顶部步骤导航已调整。*

| 角色 | 职责 |
| --- | --- |
| Discussion | 读取材料、讨论需求、草拟计划。普通讨论不打断开发。 |
| Planner | 结合进展选择下一步，按需安排独立审查和测试，评估证据并裁定。 |
| Developer | 实施开发、构建、自检与必要返修。 |
| Reviewer | 依据原始需求独立审查实际变更及风险。 |
| Tester | 在测试工作区执行独立验证，记录实际结果。 |

外部主规划负责阶段验收，与这五个角色分工。按需调度仍须满足指定的验证要求。开发中若要调整需求，请提交 `PLAN_UPDATE.md`，在检查点应用。

- **自 v0.6.0 起的纠错能力**。Planner 可以局部修改步骤。错误提案会得到具体字段反馈，最多追加 3 个纠正回合。纠正计入总额度，不消耗业务返修次数。重复的相同错误可提前停下。选中的暂停记录可跨会话刷新，诊断页可辅助排查 Git 索引问题。
- **查看进度**。从项目总览进入步骤历史、工种泳道或时间线。向上滚动可回看，返回实时位置可继续跟随。三个计时器分别显示有效开发时间、当前步骤累计工种时间、当前工种本轮时间。用量来自实际记录，账户剩余额度以服务方为准。
- **复用工程资源**。用 Skills 保存已验证的工程经验，按工程配置复用工作区及支持的依赖缓存。自动释放默认关闭，启用前先核对归属，并将唯一成果另行保留。
- **备份与回退**。请求检查点暂停，等待在途工种结算，一起备份数据根、工程及必要工作材料。升级后核对原工程、Run 和历史。新版已写入状态时，先保全后续成果，再使用相互匹配的控制器、数据检查点和工程恢复。不要并行启动两个控制器读写同一数据根。

## 验证与许可

v0.6.1 稳定源码的验证范围为同一 Windows 用户下的干净检出、空格和非 ASCII 路径、Edge、独立数据根及 CLI 0.177.3。确定性工种夹具执行真实本地命令，验证暂停、重启、同一运行接续与阶段 ZIP，真实模型生成 0。独立机器、其他账户及本公开快照的真实模型体验尚未验证。详见[源码及范围](docs/SOURCE.md)。

### 授权范围

Copyright 2026 AIDW Orchestrator contributors

本项目依据 [Apache-2.0](LICENSE) 授权。范围包括本次公开提交中 AIDW 自有且有权许可的源码、文档和示例，**也包括 [v0.6.1 原始快照](https://github.com/zbw3790/aidw-public/tree/v0.6.1) 中相应的原始公开内容**。授权自本次声明起生效。原标签保持不变，当时未附 `LICENSE`。其他历史快照不作一概授权。

再分发时，请按许可证第 4 条附上许可全文，保留适用的版权与归属声明，并在修改过的文件中显著标明变更。同一代码另有私有副本或后续更换许可，都不会自动撤销已按本许可授予的权利。具体条件以英文许可正文为准。

未公开的内部材料、业务工程和用户数据不在授权范围内。第三方材料、Python、Codex CLI、可选的 `pypdf` 和其他独立工具各自适用原有条款。AIDW 是独立项目，非 OpenAI 官方项目。使用 Apache 许可证不代表 Apache 软件基金会或 OpenAI 为本项目背书。源码标签与正式产品发布分别记录。
