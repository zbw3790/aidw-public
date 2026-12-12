# AIDW Orchestrator v0.6.1 · Source identity

The stable source tag is [v0.6.1](https://github.com/zbw3790/aidw-public/tree/v0.6.1). Check the tag against the remote repository to identify the published commit. The running workbench reports product `v0.6.1` and build `v0.6.1-rc.1`. These labels refer to the same accepted build.

| Runtime | SHA-256 |
| --- | --- |
| Accepted internal candidate | `sha256:ddc245a87693f5bb16e26843317f4ff08473923dd3bbc7a8aa15660d7ea49a78` |
| Stable tag `v0.6.1` (original English homepage) | `sha256:81653bd4c560c532e1b84605b7e87e60f3a6c7481f2006be9f37efecaf9d8f9c` |
| `main` at this license and language update | `sha256:f9318b14888bff20c5330b9b7dbba6d3438d951ea4935407d94489da57778bbb` |

## Which copy to use

Use the `main` commit containing this update to obtain the [license file](../LICENSE) and the [Simplified Chinese homepage](../README.md). The [English README](../README.en.md) has its own path. The [former Chinese path](../README.zh-CN.md) remains a link for earlier readers.

The original [tagged commit](https://github.com/zbw3790/aidw-public/commit/4761f81d6c42544b6fd2e9d5a805b386f2e4ef9c) predates the license file. The present Apache-2.0 grant covers the AIDW-owned public source, documentation and examples that AIDW has the right to license here, including the corresponding original materials in that tag. The tag itself is unchanged. See the grant in either README for scope and redistribution. No blanket statement is made for other historical snapshots.

## Why the hashes differ

The [runtime](../orche/runtime.py) hashes 63 files. The portable Windows launcher, Python entry point, all top-level Python modules in `orche/` and all files directly under `orche/static/` match the accepted build byte for byte. Only the root `README.md` varies across these three identities. The other 62 inputs are byte-identical. The documentation and licensing change does not create a new executable build.

For each file, compute SHA-256 over its exact bytes. Map each relative path (forward slashes) to its lowercase hexadecimal digest. Serialize the map as UTF-8 JSON with sorted keys and no whitespace between tokens, then hash those bytes. The checkout preserves file bytes through `.gitattributes`. Reproduce the identity from the source root without starting a run.

```powershell
python -B -c "from orche.runtime import build; print(build())"
```

The new guide updates model selection, navigation, estimated active time and CLI compatibility. The [previous edition](AIDW-Development-Method-and-Project-Onboarding-v0.6.0.md) is preserved unchanged.

The Git tree additionally covers `LICENSE`, `README.en.md`, the compatibility page `README.zh-CN.md`, [complete Chinese onboarding guide](AIDW-Development-Method-and-Project-Onboarding-v0.6.1.md), this page, the v0.5.0 synthetic screenshot, [measurement example](../examples/measurements/README.md) and Git metadata files. These files do not change the runtime hash.

## Verification scope

This update checks the runtime digest, isolated Windows startup, loopback HTTP identity, clean shutdown and port release without model generation. It does not repeat the full development tests.

The earlier v0.6.1 tag packaging check used a clean local checkout, Windows, Edge, Python and Codex CLI 0.177.3 under one Windows user. It checks isolated startup and restart, role settings, a plan package and the sample. Deterministic proposals and real local commands exercise rejection, correction, incremental planning, repair, checkpoint continuation and delivery. The v0.6.1 checks include model inheritance, checkpoint choices, step navigation, statistical estimates and request display. They make no model generation requests. A separate earlier internal maintenance probe exercised GPT-6.3 Astra High for one basic Planner turn. CLI configuration flags are deprecated. Model access, routing and Persistent support depend on the account and client.

Independent-machine portability, other accounts, real-model results and token savings are unverified here. Git index diagnostics cannot guarantee write access. Back up the project and matching data before switching versions. An older controller may not understand newer run state.

This independent project is unaffiliated with OpenAI. The license is Apache-2.0. This update creates no new tag or GitHub Release. The separately recorded product release remains v0.1. Third-party terms still apply.
