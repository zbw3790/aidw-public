<p align="left"><img src="orche/static/aidw-lockup.svg" alt="AIDW Orchestrator" width="260"></p>

# AIDW Orchestrator

**Autonomous engineering, from planning to delivery.**

[简体中文](README.md) · [Apache-2.0](LICENSE) · [Development method & project onboarding (中文)](docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md) · [Download guide](https://raw.githubusercontent.com/zbw3790/aidw-public/v0.6.1/docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md) · [Example](examples/measurements/README.md) · [Source identity](docs/SOURCE.md)

AIDW is a local Windows workbench for software projects that span many Codex turns. Bring a goal or a Markdown plan, watch the work unfold, and inspect the tests and decisions that led to each stage delivery. The workbench UI is in Simplified Chinese.

## Start a new project with an AI planning conversation

1. Open the [full guide in Simplified Chinese](docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md). Choose **Download raw file** on GitHub, or open [Raw](https://raw.githubusercontent.com/zbw3790/aidw-public/v0.6.1/docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md) and save it as a `.md` file. The [v0.6.1 source ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.6.1.zip) also includes it under `docs/`.
2. Attach that one file to a fresh planning conversation and paste the prompt below. The planner can read the downloaded guide without repository access. Keep private source out of the public repo. Sharing the guide grants no permission to run commands.
3. Discuss the goal, trade-offs, roadmap and a testable first stage. After you confirm the scope, ask for `PLAN.md` or a stage ZIP. Section 5.3 has a reusable plan template. Section 12 includes longer prompts for planning and local setup.
4. Register your project in the local workbench. Open **计划与开发** (Planning and development) and import Markdown or the stage package. Check the workspace, budget and acceptance criteria before starting. The local agents then carry out the agreed work.
5. Return the stage delivery ZIP to your planning conversation for review. Inspect it before sharing, provide any missing test evidence separately, and decide together whether to accept the stage or request changes.

```text
Act as my external project planner. Read the attached AIDW guide and ask about my goals,
constraints and test environment. Discuss a roadmap and the first stage with me.
Only after I confirm the scope, prepare PLAN.md or a stage ZIP for the local workbench.
Do not start development or assume you can access my files. When I return the delivery,
assess the actual changes and test evidence, flag gaps and recommend the next step.
```

## Install on Windows

For a copy that includes `LICENSE`, use `main` with this documentation update. Record the commit ID for reproducible installs. The executable code is unchanged from v0.6.1.

Use Python 3.12 or later, a browser and the official Codex CLI. Sign in with your own account. From PowerShell with Git installed, run the following commands. Skip `codex login` if already signed in.

```powershell
git clone https://github.com/zbw3790/aidw-public.git
Set-Location .\aidw-public
git switch main
python --version
codex --version
codex login
.\Orchestrator.cmd
```

To reproduce the earlier snapshot, use `git checkout --detach v0.6.1` or extract the [tagged source ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.6.1.zip) and double-click `Orchestrator.cmd`. The original archive lacks the license file. Read the grant below and keep a copy of [LICENSE](LICENSE).

The launcher tries `py.exe -3` first and falls back to `python.exe` if the launcher is unavailable. Check the Python environment it selects. The core uses the standard library. PDF text extraction optionally uses `pypdf`. Install the project's SDK, compiler and dependencies separately.

For a first trial, use a disposable copy of the [measurement example](examples/measurements/README.md). Its local checks and plan generator need no model. For a separate workbench, run this in a fresh PowerShell window from the source root and open the printed loopback URL.

```powershell
$env:AIDW_M2R_HOME = Join-Path $env:TEMP ("aidw-trial-" + [guid]::NewGuid())
.\Orchestrator.cmd workbench --port 0 --no-open
```

The default data root is `%LOCALAPPDATA%\AIDW\M2R`. Exit the trial workbench and close its shell when done. A separate data root does not isolate edits to a project you select. Use a different project copy as well.

Open **模型与运行** (Models and runs), choose **刷新目录** (Refresh catalog), then select a model and reasoning effort for each role. Set turn and repair budgets before starting. A real run can edit the selected workspace and consume account allowance. Use `--codex` on `workbench` or `models` to select an installed CLI by full path. Native file permissions and network access depend on the local environment and managed policy.

## Choosing models and tracking progress in v0.6.1

A new stage starts with your saved daily models. Linking a previous stage brings its work forward and keeps your explicit draft edits. To see which model ran, open **模型对照**. Daily preferences, run settings and the model and reasoning effort requested from the CLI are separate. Provider routing stays unknown without provider evidence.

For an existing run, ordinary **继续** keeps its settings. To switch models, wait for a safe pause, then select **编辑本 Run 参数 → 套用日常模型配置**. Review the four background roles and continue. This leaves Discussion, settled turns and budgets intact.

Use the top bar to check the current step and overall pass count. Select a step by its stable ID to inspect its history or planned position. **定位当前** resumes live following. The remaining time estimate uses historical work only. It makes no extra model calls and has no effect on dispatch or acceptance. Sparse data can leave the estimate unknown. A paused run can show work left after resumption. External delays are excluded and past errors were large, so avoid using it as a deadline.

An earlier same-machine maintenance check with CLI 0.177.3 confirmed a basic GPT-6.3 Astra High Planner request. Models, account access and Persistent availability vary. Both `-c` and `--config` are deprecated in this CLI. Native policy may still restrict Git index writes.

[v0.6.1](https://github.com/zbw3790/aidw-public/tree/v0.6.1) · [v0.6.0 guide](docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.0.md)

## Inside a run

![Synthetic project in the v0.5.0 workbench showing Agent lanes, pinned controls and three clocks](docs/media/workbench-v0.5.0.png)

*The screenshot uses synthetic data from v0.5.0. The step controls have since changed.*

| Role | What it does |
| --- | --- |
| Discussion | Reads project materials, discusses requirements and drafts plans. Ordinary chat leaves running work alone. |
| Planner | Chooses the next step, dispatches independent checks as needed and assesses the evidence. |
| Developer | Implements changes, runs local checks and repairs confirmed defects. |
| Reviewer | Examines the actual changes and risks against the original requirements. |
| Tester | Runs independent checks in a test workspace and records observed results. |

The external planning conversation reviews the stage as a whole. It is separate from these five roles. Explicit verification requirements still apply. To change the plan during a run, submit `PLAN_UPDATE.md` for application at a checkpoint.

- **Planner corrections since v0.6.0** — Planner can revise individual steps. Invalid proposals receive field-specific feedback and up to three additional correction turns. These count against the shared turn budget and leave the business repair count unchanged. Repeated identical errors can stop sooner. A selected paused run refreshes across sessions, and diagnostics help investigate Git index failures.
- **Follow progress** — Use the project overview, step history, Agent lanes and timeline. Scroll back or follow current work. Three clocks track active run time, time spent by Agents on this step and the current turn. Token totals report observed use. Check your provider for account balance.
- **Reuse work** — Store tested project procedures as Skills. Configure workspace reuse and supported caches per project. Automatic reclamation starts off. Check ownership and keep unique evidence outside temporary directories.
- **Recover safely** — Request a checkpoint pause and wait for active workers to settle. Back up the data root, project and necessary working materials together. After an upgrade, confirm the project, run and history before continuing. Once a newer controller writes state, restore only a matching controller, checkpoint and project, preserving later work first. Never run two controllers against the same data root.

## Verification and terms

Verification of the v0.6.1 source tag covered a clean checkout on Windows under the same user, paths with spaces and non-ASCII characters, Edge, an isolated data root and CLI 0.177.3. Deterministic role fixtures run local commands, pause, restart and produce a stage ZIP with zero model generation. A separate machine, another account and live model performance on this snapshot remain unverified. See [source and coverage](docs/SOURCE.md).

### License scope

Copyright 2026 AIDW Orchestrator contributors

The [Apache-2.0 license](LICENSE) covers the public source code, documentation and examples that AIDW owns and is entitled to license in this commit. **This grant also covers the corresponding original public materials in the [v0.6.1 snapshot](https://github.com/zbw3790/aidw-public/tree/v0.6.1).** The grant is made now. The unchanged tag did not include a license file. This statement makes no blanket grant for other historical snapshots.

When redistributing, include the license text, retain applicable copyright and attribution notices, and prominently mark modified files as specified in Section 4. Keeping a private copy or changing the license later does not automatically revoke rights already granted under this license. See the full license for the governing terms.

Unpublished internal materials, business projects and user data are outside this grant. Third-party materials and independent tools, including Python, the Codex CLI and optional `pypdf`, retain their own terms. AIDW is independent of OpenAI. No endorsement by OpenAI or the Apache Software Foundation is implied. The source tag and a formal product release are separate.
