# AIDW Orchestrator · [v0.7.4](https://github.com/zbw3790/aidw-public/tree/main)

Source version `v0.7.4` maps to accepted build `v0.7.4-rc.2`. The formal product release remains v0.1.

| Runtime | SHA-256 |
| --- | --- |
| Internal frozen build | `c5c25a132a0965b253480654c3be978b27844e10e2c12791de15e672c84914d6` |
| Public checkout | `c651675f33ccf1661b3ae800819fe046cea610e8936ebc86124fa109abe80c93` |
| Previous v0.6.1 tag | `81653bd4c560c532e1b84605b7e87e60f3a6c7481f2006be9f37efecaf9d8f9c` |

Run `orche.runtime.build()` from the repository root to identify the runtime. The digest hashes the compact, sorted UTF-8 JSON mapping of 67 relative paths to their SHA-256 values. The [Chinese homepage](../README.md) changes the digest. All 66 remaining entries match the internal build byte for byte. Use the commit's Git tree to verify other files, including the [English edition](../README.en.md), [compatibility link](../README.zh-CN.md) and [guide](AIDW-Development-Method-and-Project-Onboarding-v0.7.4.md).

## Scope

The portable command file and all other runtime files except the homepage match the accepted build. Verify bytes with line-ending conversion disabled. The prior [v0.7.0 guide](AIDW-Development-Method-and-Project-Onboarding-v0.7.0.md) documents an earlier UI, including the retired estimate. The screenshot is synthetic v0.5.0 material.

Windows tests of the internal build covered managed test directories, retained failures, process termination, storage limits and legacy declarations. Tests used isolated fixtures. These results do not establish live model routing or long-term performance on other machines.

The [Apache-2.0 license](../LICENSE) covers material the project is entitled to license. The original [v0.6.1 tag](https://github.com/zbw3790/aidw-public/tree/v0.6.1) lacks a LICENSE file. Its corresponding eligible content was licensed in the subsequent [license update](https://github.com/zbw3790/aidw-public/commit/f3c0148cdd26182265c1744ee0b50b4517d5a33c). No historical tag was moved. Third-party terms remain in effect.
