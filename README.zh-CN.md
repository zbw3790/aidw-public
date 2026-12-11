# AIDW Orchestrator

**Autonomous engineering, from planning to delivery.**

[English](README.md)

AIDW Orchestrator 是基于 Codex 的本机长程软件开发工作台。它在开发步骤与阶段之间保留计划、决策、进度和证据，支持在检查点暂停并回到同一运行。Agent 的交付可能错误或不完整。验收或发布前，请检查实际改动和测试结果。

## 工程如何推进

| 角色 | 职责 |
| --- | --- |
| Discussion | 和你讨论项目，起草或修改 Markdown 计划。 |
| Planner | 读取计划和工程证据，选择后续步骤，决定何时返修及验证。 |
| Developer | 在分配的工作区实施改动。 |
| Reviewer | 被派发后独立审查实现及风险。 |
| Tester | 被派发后执行测试，报告实际覆盖。 |

在已安装客户端提供的模型目录内，为每个角色选择模型及推理强度。Planner 按需派发 Reviewer 和 Tester，各步骤可使用不同的验收证据。

```mermaid
flowchart LR
  A["外部长期规划（可选）"] --> D["本机 Discussion"]
  D --> P["PLAN.md / PLAN_UPDATE.md"]
  P --> L["Planner 制定和跟踪步骤"]
  L --> V["Developer"]
  L --> R["Reviewer 按需审查"]
  L --> T["Tester 按需测试"]
  V --> L
  R --> L
  T --> L
  L --> Z["阶段交付 ZIP"]
  Z --> N["下一阶段"]
```

M1、M2 等阶段号有助于组织材料。也可以使用适合自己项目的名称。

## 在 Windows 安装

使用正常 Windows 交互用户会话，准备 **Python 3.12 或更新版本**、浏览器和官方 Codex CLI。按[官方文档](https://learn.chatgpt.com/docs/codex/cli)安装 CLI，通过 `codex login` 使用自己的账户登录。工作台从本机客户端读回登录状态及模型目录。分发包无账户或认证数据。**Codex CLI 0.172.0** 为已测版本。其他版本的兼容性以及受管策略需以实际行为为准。

核心使用 Python 标准库。PDF 文本提取是可选功能，已核对安装环境的 `pypdf 6.21.3`。有此需求时，将它安装到启动工作台所用的 Python。克隆需要 Git。工作台可在常用浏览器中打开，部署验证使用 Edge。业务工程的 SDK、编译器和依赖另行安装。

克隆并检出已验证的源码 Tag：

```powershell
git clone https://github.com/zbw3790/aidw-public.git
Set-Location .\aidw-public
git checkout r11-fix
python --version
codex --version
.\Orchestrator.cmd
```

也可下载 [Tag 对应的源码 ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/r11-fix.zip)，解压后双击目录内的 `Orchestrator.cmd`。启动器选中其他 Python 时，参照下文直接使用 Python 3.12+。启动工作台无需管理员权限。

## 首次使用

1. 用目录选择器或手动输入路径登记工程。一般运行会就地改工程。需要保全原件时，请使用独立工程副本并自行备份。
2. 在模型与运行设置中，为五角色分别选择模型和推理强度，并设定回合与返修额度。真实模型调用可能消耗你账户的额度。
3. 通过本地 Discussion 讨论、上传附件，导入 Markdown 或含 `PLAN.md` 的阶段 ZIP，也可直接提交任务。启动前可编辑计划。应用 `PLAN_UPDATE.md` 后，更新将在执行检查点传递。
4. 在工作视图查看步骤、实际耗时、工种结果、命令证据和运行历史。核对阶段交付 ZIP 及剩余事项，再据此推进下一阶段。
5. 用项目知识维护长期事实。附件、对话、计划和运行历史随项目存储。将数据交给模型或向外部分享前，先检查敏感信息。

[合成测量示例](examples/measurements/README.md)提供可运行的读取器、测试、两份阶段计划及生成阶段 ZIP 的命令。打开工作台或单独运行示例测试均不发起模型请求。

## CLI 和本机数据

以下命令假定 `python` 指向 Python 3.12+，并使用独立数据根试用。登记一份单独的测试工程。移除当前终端中的环境变量即可使用默认数据位置。

```powershell
$env:AIDW_M2R_HOME = Join-Path $env:TEMP 'aidw-public-trial'
python -I -B -X utf8 .\launch.py --help
.\Orchestrator.cmd models
.\Orchestrator.cmd workbench --port 0 --no-open
```

浏览器打开终端打印的回环地址。默认数据根为 `%LOCALAPPDATA%\AIDW\M2R`。保持服务绑定回环地址，并在当前 Windows 用户会话内使用。可在 `models` 或 `workbench` 后通过 `--codex` 指定已安装的可执行文件完整路径。默认发现已安装的稳定版 CLI。工具缺失或不兼容时，请依官方安装说明排查。五角色默认请求联网，文件保护由 Codex 原生沙箱提供，实际可达性受本机及受管策略约束。

手动切换版本前，先请求检查点暂停，等待活跃工种结算，备份工程和本机数据，再正常退出并启动目标版本。核对数据和检查点后才继续原运行。当前不支持自动热更新。

## 故障诊断

在系统诊断页查看事件、执行真实原生网络探针并生成诊断 ZIP。具体依赖恢复要看同一目标及实际执行环境的复验。把最新证据与历史失败一起读。单次 HTTP 响应不足以证明完整下载、成功构建或程序能运行。诊断包分享前请检查并去除私密内容，自动脱敏的覆盖有限。

## 已验证范围

在已有 Windows 用户下，从含空格和非 ASCII 字符的路径部署公开源码，使用全新数据根和独立测试工程。验证使用 Edge、真实 Codex 模型目录、五角色原生探针以及确定性工种夹具，覆盖两阶段运行、检查点接续及故障恢复。夹具实际执行本地样例命令，模型生成调用为零。干净机器或独立 Windows 用户、真实模型自主恢复、本快照的长期真实使用，以及任意业务依赖的完整构建均不在本次验证范围内。

## 源码和许可

本项目独立使用 Codex CLI，并非 OpenAI 官方产品。外部依赖须单独安装，遵循各自条款。

AIDW 当前未授予开源许可证。源码公开可见本身不授予修改或再分发权限。
