# AIDW Orchestrator

**Autonomous engineering, from planning to delivery.**

[简体中文](README.zh-CN.md)

AIDW Orchestrator is a local workbench for long-running software projects with Codex. It carries plans, decisions, progress, and evidence across development steps and stages. You can pause at a checkpoint and return to the same run later. Agent output can be incomplete or incorrect. Check the actual changes and tests before accepting or shipping them.

## How a project moves forward

| Role | Responsibility |
| --- | --- |
| Discussion | Discusses the project with you and drafts or revises Markdown plans. |
| Planner | Reads the plan, checks current evidence, chooses the next steps and decides when to ask for repair or verification. |
| Developer | Implements changes in the assigned workspace. |
| Reviewer | Examines the implementation and its risks independently when dispatched. |
| Tester | Runs checks and reports what was actually exercised when dispatched. |

Choose a model and reasoning effort for each role from the installed client's available catalog. Planner calls Reviewer and Tester where the work warrants it. A completed step may have different evidence from its neighbors.

```mermaid
flowchart LR
  A["Optional external planning"] --> D["Local Discussion"]
  D --> P["PLAN.md / PLAN_UPDATE.md"]
  P --> L["Planner: choose and track steps"]
  L --> V["Developer"]
  L --> R["Reviewer as needed"]
  L --> T["Tester as needed"]
  V --> L
  R --> L
  T --> L
  L --> Z["Stage delivery ZIP"]
  Z --> N["Next stage"]
```

Stage names such as M1 and M2 are useful conventions. The workbench also accepts your own names.

## Install on Windows

Use a normal interactive Windows user session with Python **3.12 or newer**, a browser, and the official Codex CLI. Install the CLI using the [official instructions](https://learn.chatgpt.com/docs/codex/cli). Sign in using your own account via `codex login`. The workbench reads the installed CLI's account status and model catalog. It never ships an account or its credentials. Codex CLI **0.172.0** is a tested version. Compatibility varies with CLI versions and managed policies.

The core uses Python's standard library. PDF text extraction is optional and has been checked with `pypdf 6.21.3`. Install it only if you need that feature, using the same Python as the launcher. Git is needed to clone the source. An ordinary browser suffices for the workbench. Edge was used in deployment testing. Install your project's SDK, compiler and dependencies separately.

Clone and check out the tested source tag:

```powershell
git clone https://github.com/zbw3790/aidw-public.git
Set-Location .\aidw-public
git checkout r11-fix
python --version
codex --version
.\Orchestrator.cmd
```

You can also download the [source ZIP for the tag](https://github.com/zbw3790/aidw-public/archive/refs/tags/r11-fix.zip), extract it and double-click `Orchestrator.cmd` in the extracted folder. If the launcher selects a different Python, use Python 3.12+ directly as shown below. No administrator privileges are required to start the workbench.

## First use

1. Register a project directory by opening the folder picker or entering its path. A typical run edits the project in place. Use a separate project copy and your own backup when preserving the original matters.
2. Open model and run settings. Choose the model and reasoning effort for each role and set the run's turn and repair limits. Real model calls may consume your account's allowance.
3. Start with a local Discussion, upload attachments, import Markdown or a stage ZIP containing `PLAN.md`, or enter a task directly. Edit the plan before starting. Apply a `PLAN_UPDATE.md` to send new instructions at an execution checkpoint.
4. Use the work view to follow steps, elapsed time, role results, command evidence and run history. Inspect the stage delivery ZIP and its remaining work before using it to plan the next stage.
5. Keep durable facts in project knowledge. Attachments, discussion history, plans and run history belong to the selected project. Review sensitive information before giving it to a model or sharing it outside the workbench.

Try the [synthetic measurement example](examples/measurements/README.md). It includes a working reader, tests, two stage plans, and a command to package the first plan. Starting the workbench or running the sample tests makes no model request.

## CLI and local data

With Python 3.12+ available as `python`, the commands below use a separate data root for evaluation. Register a separate test project there. Remove the environment variable from this shell to return to the default data location.

```powershell
$env:AIDW_M2R_HOME = Join-Path $env:TEMP 'aidw-public-trial'
python -I -B -X utf8 .\launch.py --help
.\Orchestrator.cmd models
.\Orchestrator.cmd workbench --port 0 --no-open
```

Open the printed loopback URL in your browser. The default data root is `%LOCALAPPDATA%\AIDW\M2R`. Keep the service on loopback and use it from the local Windows session. To select a particular CLI, add `--codex` with the full path to your installed executable to `models` or `workbench`. The launcher otherwise discovers an installed stable Codex CLI. Resolve missing or incompatible tools with the official installation instructions. The workbench uses the CLI's native file protections and requests networking for its five roles, subject to local and managed policy.

For a manual version change, request a checkpoint pause and let active workers settle. Back up the project and local data, exit normally and then use the intended version. Resume the original run only after checking the data and checkpoint. Automatic hot updates are unavailable.

## Diagnose a problem

Use System Diagnostics to inspect events, run a native network probe and create a diagnostic ZIP. A recovery check for a specific dependency needs evidence from the same target and execution environment. Read the newest evidence alongside earlier failures. An HTTP response alone cannot establish a full download, successful build or working application. Review or remove private details before sharing a diagnostic ZIP. Redaction has limits.

## What was verified

The public tree was deployed from a path with spaces and non-ASCII characters under an existing Windows user, with a new data root and a separate test project. Verification used Edge, the actual Codex model catalog and native role probes, plus deterministic worker fixtures for the two-stage run, checkpoint continuation and recovery behavior. The fixtures execute real local sample commands and make no model-generation requests. A clean machine or independent Windows account, real-model autonomous recovery, long-running production use of this snapshot and builds for arbitrary project dependencies remain outside this verification.

## Source and licensing

This independent project uses the Codex CLI and is not an official OpenAI product. External dependencies are installed separately and carry their own terms.

No open-source license has been granted for AIDW at this time. Public availability of the source does not itself grant permission to modify or redistribute it.
