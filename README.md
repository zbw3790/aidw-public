<p align="left"><img src="orche/static/aidw-lockup.svg" alt="AIDW Orchestrator" width="260"></p>

# AIDW Orchestrator

**Autonomous engineering, from planning to delivery.**

[简体中文](README.zh-CN.md) · [Source snapshot](docs/SOURCE.md) · [Synthetic example](examples/measurements/README.md)

AIDW is a local Windows workbench for long-running software projects with Codex. Discuss the goal, hand off an editable Markdown plan, and watch the run progress through development, independent checks, repair and delivery.

![AIDW workbench showing the four Agent lanes, pinned controls and three timers for a synthetic project](docs/media/workbench-v0.5.0.png)

## From a plan to a stage delivery

| Agent | Role |
| --- | --- |
| Discussion | Discuss requirements, read project materials and draft or revise Markdown plans |
| Planner | Choose the next step from the plan, results and evidence. Request independent checks and repair when needed |
| Developer | Implement and verify the changes in the assigned work directory |
| Reviewer | Independently examine the changes and their risks when dispatched |
| Tester | Independently run checks and record the observed results when dispatched |

- Start in Discussion, paste a task, or import a Markdown document or a stage ZIP containing PLAN.md. Apply PLAN_UPDATE.md at a checkpoint to hand off a change of plan.
- Use the project overview to see stages and next actions. The workbench has ordered step history, Agent lanes and a timeline. Follow the active Agent, scroll back without losing your place, and see total active time, current-step time and current-Agent time. Model use is a report of observed usage. Account balance is shown by the provider.
- Store scoped reusable instructions as Skills. Bind eligible workspaces and reuse supported dependency caches, test inputs and work environments. Storage Management shows retention and reclaimable resources. Actual reuse depends on the project's setup and evidence. Back up important work and review resource ownership before enabling automatic reclaim.
- Ask for a checkpoint pause, let in-flight workers settle and resume the same run later. Read agent reports, commands, tests and errors, then inspect the resulting stage delivery ZIP before moving to the next phase.

## Install on Windows

Use Python 3.12 or newer, a browser and the official Codex CLI. Install it with the [Codex CLI instructions](https://learn.chatgpt.com/docs/codex/cli) and sign in with your own account using `codex login`. The launcher looks for a compatible installed CLI. Codex CLI 0.172.0 was selected during Windows validation. Native file protections and network availability follow the local Codex environment and its managed policy.

```powershell
git clone https://github.com/zbw3790/aidw-public.git
Set-Location .\aidw-public
git checkout --detach v0.5.0
python --version
codex --version
.\Orchestrator.cmd
```

You can also extract the [tagged source archive](https://github.com/zbw3790/aidw-public/archive/refs/tags/v0.5.0.zip) and double-click Orchestrator.cmd. AIDW uses the Python standard library. PDF text extraction optionally uses pypdf in the launcher’s Python environment. Install your project’s compilers, SDK and dependencies separately.

In the workbench, register a project or a disposable copy of the [measurement example](examples/measurements/README.md). Open model and run settings, choose an available model and reasoning effort for each Agent, and set turn and repair budgets. Read the plan before starting. A normal run can edit its assigned workspace and real generation can consume your model allowance.

## Data, diagnostics and rollback

The default data root is `%LOCALAPPDATA%\AIDW\M2R`. For a separate trial, use a dedicated empty data root and a separate test project.

```powershell
$env:AIDW_M2R_HOME = Join-Path $env:TEMP 'aidw-public-v050-trial'
.\Orchestrator.cmd workbench --port 0 --no-open
```

Open the loopback address printed by the launcher. Delete the shell variable when returning to normal daily startup. To choose an installed CLI explicitly, use `--codex` with its full path on the `workbench` or `models` command. Use System Diagnostics to inspect role events, collect logs and check a dependency from its actual execution environment. Review diagnostic exports for private project information before sharing them.

For an update or rollback, reach a safe checkpoint and let running workers finish. Back up local data and the project, exit the workbench, start the intended source checkout and verify the same project and run records. Keep each checkout and its version information. Review changes and independent tests before accepting a result.

## Verification and licensing

Windows validation uses Edge, a clean checkout in a path with spaces and non-ASCII characters, and an isolated data root under the same Windows account. Synthetic workers run real local commands and generate stage deliveries with zero model generation. A separate machine, independent account and real-model development using this public snapshot are outside that coverage.

AIDW is an independent project that uses the Codex CLI. No open-source license has been granted for AIDW. Source visibility and the stable source tag identify the available snapshot. Third-party tools carry their own terms.
