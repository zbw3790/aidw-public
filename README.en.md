<p align="left"><img src="orche/static/aidw-lockup.svg" alt="AIDW Orchestrator" width="260"></p>

# AIDW Orchestrator

**Autonomous engineering, from planning to delivery.**

[简体中文](README.md) · [Apache-2.0](LICENSE) · [Development method & project onboarding (中文)](docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md) · [Download guide](https://raw.githubusercontent.com/zbw3790/aidw-public/v0.7.3/docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md) · [Example](examples/measurements/README.md) · [Source identity](docs/SOURCE.md)

AIDW is a local Windows workbench for software projects that span many Codex turns. Bring a goal or a Markdown plan, watch the work unfold, and inspect the tests and decisions that led to each stage delivery. The workbench UI is in Simplified Chinese.

## Start a new project with an AI planning conversation

1. Open the [full guide in Simplified Chinese](docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md). Choose **Download raw file** on GitHub, or open [Raw](https://raw.githubusercontent.com/zbw3790/aidw-public/v0.7.3/docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md) and save it as a `.md` file. The [v0.7.3 source ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.7.3.zip) also includes it under `docs/`.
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

Use the [v0.7.3 stable source tag](https://github.com/zbw3790/aidw-public/tree/v0.7.3) for reproducibility. It includes the Apache-2.0 license. The formal product release remains v0.1.

Use Python 3.12 or later, a browser and the official Codex CLI. Sign in with your own account. From PowerShell with Git installed, run the following commands. Skip `codex login` if already signed in.

```powershell
git clone https://github.com/zbw3790/aidw-public.git
Set-Location .\aidw-public
git checkout --detach v0.7.3
python --version
codex --version
codex login
.\Orchestrator.cmd
```

Alternatively, extract the [v0.7.3 source ZIP](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.7.3.zip) and double-click `Orchestrator.cmd`.

The launcher tries `py.exe -3` first and falls back to `python.exe` if the launcher is unavailable. Check the Python environment it selects. The core uses the standard library. PDF text extraction optionally uses `pypdf`. Install the project's SDK, compiler and dependencies separately.

For a first trial, use a disposable copy of the [measurement example](examples/measurements/README.md). Its local checks and plan generator need no model. For a separate workbench, run this in a fresh PowerShell window from the source root and open the printed loopback URL.

```powershell
$env:AIDW_M2R_HOME = Join-Path $env:TEMP ("aidw-trial-" + [guid]::NewGuid())
.\Orchestrator.cmd workbench --port 0 --no-open
```

The default data root is `%LOCALAPPDATA%\AIDW\M2R`. Exit the trial workbench and close its shell when done. A separate data root does not isolate edits to a project you select. Use a different project copy as well.

Open **模型与运行** (Models and runs), choose **刷新目录** (Refresh catalog), then select a model and reasoning effort for each role. Optionally set a shared turn limit for the four main roles and Observer. Discussion is metered separately. Old settings initialize Observer from Planner. Configure or disable it independently. Fixed repair and per-role execution time caps no longer apply. A real run can edit the selected workspace and consume account allowance. Use `--codex` on `workbench` or `models` to select an installed CLI by full path. Native file permissions and network access depend on the local environment and managed policy.

## Upgrading from v0.7.0

**v0.7.1 · Optional turn limits.** Fresh installations default to unlimited turns. Existing finite settings survive upgrades. The four main roles and Observer share cumulative usage. Discussion is counted separately. Pass `--turns unlimited` or `--turns 240` to `start` or `resume`. A finite value includes turns already spent. At a safe pause, open **编辑本 Run 参数 → 运行资源** to set an existing run to unlimited or choose a total above current usage, then resume. Provider quotas, failure handling, stop controls and correction limits still apply.

**v0.7.2 · Reviews follow progress.** The six roles remain. Observer considers open issues, progress and actual anomalies. Routine follow-ups default to 30 minutes of active work with a 20-minute minimum. Ordinary advice waits for the next natural planning point without forcing Planner to repeat a turn. Urgent risks still require review. Schedule reviews by risk, check the delta after repairs and reuse valid evidence. Long receipts are archived. CLI selection stays stable within a run. The UI shows elapsed time and has removed ETA. Mainline development remains serial.

**v0.7.3 · Retain a failed test and retry.** On Windows, configure managed storage, use the original local project with a `manual` Tester and explicitly register one shared slot. Every participant must respect the same exclusive lock. Project leases are distinct from managed test objects. After checking exit, grant, inputs, references and evidence, AIDW renames the directory within its parent on the same volume and records the mapping. Old test and temporary objects stay HELD without deletion or automatic release. A fresh lease leaves the original failure intact. Verification allows 45 seconds, 50,000 entries and 1 GiB of hash input. Excess work, uncertain ownership or incomplete evidence can trigger a protective pause. See [section 7.4 of the guide](docs/AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md). Never migrate past leases by name. Roll back with a matching controller, full data checkpoint, project and work resources.

The long-term goal is to keep authoritative project knowledge locally across sessions, models and agent frameworks. Today you still need the official Codex CLI and your own Python installation.

## Choosing models and tracking progress in v0.7.3

A new stage starts with your saved daily models. Linking a previous stage brings its work forward and keeps your explicit draft edits. To see which model ran, open **模型对照**. Daily preferences, run settings and the model and reasoning effort requested from the CLI are separate. Provider routing stays unknown without provider evidence.

Ordinary **继续** keeps the run settings. After a checkpoint settles, **编辑本 Run 参数 → 套用日常模型配置** applies model and effort choices to all five background roles on resume. Enablement, Discussion, prior turns and the budget stay intact.

Use the top bar to check the current step and overall pass count. Select a step by its stable ID to inspect its history or planned position. **定位当前** resumes live following.

The main workflow runs serially. Long turns, repeated failures or environment problems can wake an independent read-only Observer alongside any main role, including Planner. The controller settles snapshot-bound findings serially. Planner explains whether it agrees. Read-only files do not imply offline operation. Check actual worker output for access failures, especially when escaped Windows paths prevent a structured record.

[v0.7.3](https://github.com/zbw3790/aidw-public/tree/v0.7.3) · [v0.6.0 guide](docs/AIDW-Development-Method-and-Project-Onboarding-v0.6.0.md)

## Inside a run

![Synthetic project in the v0.5.0 workbench showing Agent lanes, pinned controls and three clocks](docs/media/workbench-v0.5.0.png)

*The screenshot uses synthetic data from v0.5.0. The step controls have since changed.*

| Role | What it does |
| --- | --- |
| Discussion | Reads project materials, discusses requirements and drafts plans. Ordinary chat leaves running work alone. |
| Planner | Chooses the next step, dispatches independent checks as needed and assesses the evidence. |
| Developer | Implements changes, runs local checks and repairs confirmed defects. |
| Reviewer | Examines the actual changes and risks against the original requirements. |
| Tester | Runs independent checks and records evidence and gaps. |
| Observer | Wakes on signals, assesses risks and returns to sleep. It cannot edit or dispatch work and adds no mandatory approval. |

The external planning conversation reviews the stage as a whole. It is separate from these six roles. Explicit verification requirements still apply. To change the plan during a run, submit `PLAN_UPDATE.md` for application at a checkpoint.

- **Planner corrections since v0.6.0** — Planner can revise individual steps. Invalid proposals receive field-specific feedback and up to three additional correction turns. These count against the shared turn budget and leave the business repair count unchanged. Repeated identical errors can stop sooner. A selected paused run refreshes across sessions, and diagnostics help investigate Git index failures.
- **Follow progress** — Use the project overview, step history, Agent lanes and timeline. Scroll back or follow current work. Track active run, step and turn time. Overlapping observations count once. Check provider balances separately.
- **Reuse work** — Store tested project procedures as Skills. Configure workspace reuse and supported caches per project. Automatic reclamation starts off. Check ownership and keep unique evidence outside temporary directories.
- **Recover safely** — Request a checkpoint pause and wait for active workers to settle. Back up the data root, project and necessary working materials together. After an upgrade, confirm the project, run and history before continuing. Once a newer controller writes state, restore only a matching controller, checkpoint and project, preserving later work first. Older controllers cannot resume ledgers with observation usage. Never run two controllers against the same data root.

## Verification and terms

Internal Windows fixtures covered four handoffs, five Tester turns and recovery at six interruption points. The public checkout has separate deterministic checks without model generation. Project adoption, recovery from arbitrary lock contention, cross-account routing and sustained savings remain unverified. See [source and coverage](docs/SOURCE.md).

### License scope

Copyright 2026 AIDW Orchestrator contributors

The [Apache-2.0 license](LICENSE) covers the public source code, documentation and examples that AIDW owns and is entitled to license in this commit. **This grant also covers the corresponding original public materials in the [v0.6.1 snapshot](https://github.com/zbw3790/aidw-public/tree/v0.6.1).** The earlier grant for that snapshot remains in effect. The unchanged tag did not include a license file. This statement makes no blanket grant for other historical snapshots.

When redistributing, include the license text, retain applicable copyright and attribution notices, and prominently mark modified files as specified in Section 4. Keeping a private copy or changing the license later does not automatically revoke rights already granted under this license. See the full license for the governing terms.

Unpublished internal materials, business projects and user data are outside this grant. Third-party materials and independent tools, including Python, the Codex CLI and optional `pypdf`, retain their own terms. AIDW is independent of OpenAI. No endorsement by OpenAI or the Apache Software Foundation is implied. The source tag and a formal product release are separate.
