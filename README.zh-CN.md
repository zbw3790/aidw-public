<p align="left"><img src="orche/static/aidw-lockup.svg" alt="AIDW Orchestrator" width="260"></p>

# AIDW Orchestrator

**从规划到交付的自主工程协作。**

[English](README.md) · [源码快照](docs/SOURCE.md) · [合成示例](examples/measurements/README.md)

AIDW 是面向长程软件开发的本机 Windows 工作台。与 Discussion 讨论需求，编辑 Markdown 计划，再由 Planner 调度开发、独立审查、独立测试和必要返修。

![合成项目的 Agent 泳道、固定控制区及三个实时计时](docs/media/workbench-v0.5.0.png)

## 主要功能

- Discussion 可读取附件，生成或修订 Markdown 计划。也可以直接填写任务、导入 Markdown，或导入带有 PLAN.md 的外部阶段计划 ZIP。
- Planner 按工程实际进展安排分步开发，并按需要派发 Developer、Reviewer 和 Tester。PLAN_UPDATE.md 可在检查点交接计划调整。阶段交付 ZIP 汇总工程成果与证据，供下一阶段使用。
- 项目总览、资源用量、步骤历史、Agent 泳道及时间线集中展示实际进度。工作台实时跟随在途工种，手动回看保持阅读位置。总耗时、步骤耗时和 Agent 耗时分别计量。用量显示来自已观察的调用记录，账户余量由模型服务提供方负责。
- Skills 保存可复用的项目指令；工作区绑定、依赖缓存、测试环境和资源生命周期按具体项目配置管理。使用自动回收前请核对归属、留存与复验条件，重要成果单独备份。
- 支持检查点暂停、同 Run 接续、原生文件保护、系统诊断和诊断包。查看工种实际修改、命令和测试后再验收。

## Windows 启动

需要 Python 3.12+、浏览器及官方 Codex CLI。按 [Codex CLI 安装说明](https://learn.chatgpt.com/docs/codex/cli) 安装，并运行 `codex login` 登录自己的账户。实机核验由启动器选中 Codex CLI 0.172.0。实际联网和文件权限遵守当前 Codex 及受管策略。

```powershell
git clone https://github.com/zbw3790/aidw-public.git
Set-Location .\aidw-public
git checkout --detach v0.5.0
python --version
codex --version
.\Orchestrator.cmd
```

也可以解压 [Tag 对应源码 ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.5.0.zip)，双击目录中的 Orchestrator.cmd。核心使用标准库。PDF 文本提取可在启动所用的 Python 环境中选装 pypdf。工程本身需要的 SDK、编译器及依赖自行安装。

首次运行建议接入一个独立副本，例如 [合成测量工程](examples/measurements/README.md)。在「模型与运行」选择账户可用模型、推理强度、回合和返修预算，确认计划后启动。真实生成可能消耗账户额度。

## 独立试用、备份与回退

默认数据根是 `%LOCALAPPDATA%\AIDW\M2R`。独立试用可使用空目录和测试工程，避免混入日常数据。

```powershell
$env:AIDW_M2R_HOME = Join-Path $env:TEMP 'aidw-public-v050-trial'
.\Orchestrator.cmd workbench --port 0 --no-open
```

在浏览器打开命令输出的回环地址。回到日常使用时移除当前 shell 中的该变量。可在 `workbench` 或 `models` 命令使用 `--codex` 指定本机已安装的 CLI。共享诊断 ZIP 前检查是否含私有工程信息。

升级或回退前，等正在执行的工种自然结算，备份工程与本机数据，再正常退出工作台。切换到指定独立源码目录后核对实际版本、项目和原 Run 状态，再决定是否接续。

## 验证与许可

在同一 Windows 用户下，使用含空格与非 ASCII 字符的干净路径、独立数据根和真实 Edge 完成可移植验证。合成工种运行真实本地命令并生成阶段交付，真实模型生成 0。独立机器、独立账号和公开快照的真实模型开发体验仍待验证。

AIDW 是使用 Codex CLI 的独立项目。AIDW 尚未授予开源许可证。稳定 Tag 标识公开源码快照。第三方工具适用各自条款。
