# AIDW Orchestrator v0.6.1 · Source identity

The stable source tag is [v0.6.1](https://github.com/zbw3790/aidw-public/tree/v0.6.1). Check the tag against the remote repository to identify the published commit. The running workbench reports product `v0.6.1` and build `v0.6.1-rc.1`. These labels refer to the same accepted build.

| Runtime | SHA-256 |
| --- | --- |
| Accepted internal candidate | `sha256:ddc245a87693f5bb16e26843317f4ff08473923dd3bbc7a8aa15660d7ea49a78` |
| Public checkout | `sha256:81653bd4c560c532e1b84605b7e87e60f3a6c7481f2006be9f37efecaf9d8f9c` |

## Why the hashes differ

The [runtime](../orche/runtime.py) hashes 63 files. The portable Windows launcher, Python entry point, all top-level Python modules in `orche/` and all files directly under `orche/static/` match the accepted build byte for byte. The English [README](../README.md) is the remaining runtime input and is written for public use.

For each file, compute SHA-256 over its exact bytes. Map each relative path (forward slashes) to its lowercase hexadecimal digest. Serialize the map as UTF-8 JSON with sorted keys and no whitespace between tokens, then hash those bytes. The checkout preserves file bytes through `.gitattributes`. Reproduce the identity from the source root without starting a run.

```powershell
python -B -c "from orche.runtime import build; print(build())"
```

The new guide updates model selection, navigation, estimated active time and CLI compatibility. The [previous edition](AIDW-Development-Method-and-Project-Onboarding-v0.6.0.md) is preserved unchanged.

The Git tree additionally covers the [Chinese README](../README.zh-CN.md), [complete Chinese onboarding guide](AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md), this page, the v0.5.0 synthetic screenshot, [measurement example](../examples/measurements/README.md) and Git metadata files. These files do not change the runtime hash.

## Verification scope

The public packaging check uses a clean local checkout, Windows, Edge, Python and Codex CLI 0.177.3 under one Windows user. It checks isolated startup and restart, role settings, a plan package and the sample. Deterministic proposals and real local commands exercise rejection, correction, incremental planning, repair, checkpoint continuation and delivery. The v0.6.1 checks include model inheritance, checkpoint choices, step navigation, statistical estimates and request display. They make no model generation requests. A separate earlier internal maintenance probe exercised GPT-6.3 Astra High for one basic Planner turn. CLI configuration flags are deprecated. Model access, routing and Persistent support depend on the account and client.

Independent-machine portability, other accounts, real-model results and token savings are unverified here. Git index diagnostics cannot guarantee write access. Back up the project and matching data before switching versions. An older controller may not understand newer run state.

This independent project is unaffiliated with OpenAI. A stable source tag does not grant an open-source license or constitute a GitHub Release. The separately recorded product release remains v0.1. Third-party terms still apply.
