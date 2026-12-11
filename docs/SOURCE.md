# AIDW Orchestrator v0.6.0 · Source identity

The stable source tag is [v0.6.0](https://github.com/zbw3790/aidw-public/tree/v0.6.0). Check the tag against the remote repository to identify the published commit. The running workbench reports product `v0.6.0` and build `v0.6.0-rc.1`. These labels refer to the same accepted build.

| Runtime | SHA-256 |
| --- | --- |
| Accepted internal candidate | `sha256:229d7be4df9f4aa447a76380eaf6ba426ece864d06b7a6ae1203ab5a0b5632dd` |
| Public checkout | `sha256:241623b2a22469ae874420a8591287e398bd5cb60f36645c30a1090fc69cd76a` |

## Why the hashes differ

The [runtime](../orche/runtime.py) hashes 62 files. The portable Windows launcher, Python entry point, all top-level Python modules in `orche/` and all files directly under `orche/static/` match the accepted build byte for byte. The English [README](../README.md) is the remaining runtime input and is written for public use.

For each file, compute SHA-256 over its exact bytes. Map each relative path (forward slashes) to its lowercase hexadecimal digest. Serialize the map as UTF-8 JSON with sorted keys and no whitespace between tokens, then hash those bytes. The checkout preserves file bytes through `.gitattributes`. Reproduce the identity from the source root without starting a run.

```powershell
python -B -c "from orche.runtime import build; print(build())"
```

The Git tree additionally covers the [Chinese README](../README.zh-CN.md), [complete Chinese onboarding guide](AIDW-Development-Method-and-Project-Onboarding-v0.6.0.md), this page, the v0.5.0 synthetic screenshot, [measurement example](../examples/measurements/README.md) and Git metadata files. These files do not change the runtime hash.

## Verification scope

The public packaging check uses a clean local checkout, Windows, Edge, Python and Codex CLI 0.172.0 under one Windows user. It checks isolated startup and restart, role settings, a plan package and the sample. Deterministic proposals and real local commands exercise rejection, correction, incremental planning, repair, checkpoint continuation and delivery. It makes no real model generation requests.

Independent-machine portability, other accounts, real-model results and token savings are unverified here. Git index diagnostics cannot guarantee write access. Back up the project and matching data before switching versions. An older controller may not understand newer run state.

This independent project is unaffiliated with OpenAI. A stable source tag does not grant an open-source license or constitute a GitHub Release. The separately recorded product release remains v0.1. Third-party terms still apply.
