# AIDW Orchestrator · [v0.7.3](https://github.com/zbw3790/aidw-public/tree/v0.7.3)

Stable source tag `v0.7.3` maps to accepted build `v0.7.3-rc.1`. The formal product release remains v0.1.

| Runtime | SHA-256 |
| --- | --- |
| Internal frozen build | `24dc377234d438c93ea4e7600ed84945d36625fe58a10ce279418c42612df4e8` |
| Public checkout | `c3d095f08c40db5774a67ba5468b0d666a629b92072d6ff5f493cf2db093ec68` |
| Previous v0.6.1 tag | `81653bd4c560c532e1b84605b7e87e60f3a6c7481f2006be9f37efecaf9d8f9c` |

Run `orche.runtime.build()` from the repository root to identify the runtime. The digest hashes the compact, sorted UTF-8 JSON mapping of 69 relative paths to their SHA-256 values. The [Chinese homepage](../README.md) changes the digest. All 68 remaining entries match the internal build byte for byte. Use the tag's Git tree to verify other files, including the [English edition](../README.en.md), [compatibility link](../README.zh-CN.md) and [guide](AIDW-Development-Method-and-Project-Onboarding-v0.7.3.md).

## Scope

The portable command file and all other runtime files except the homepage match the accepted build. Verify bytes with line-ending conversion disabled. The prior [v0.7.0 guide](AIDW-Development-Method-and-Project-Onboarding-v0.7.0.md) documents an earlier UI, including the retired estimate. The screenshot is synthetic v0.5.0 material.

Public checkout scope on Windows includes the portable launcher, isolated storage, HTTP identity and shutdown, actual timers without ETA, optional turn limits, Observer and Planner, long receipts, failure preservation, protective pauses and restart reconciliation. Checks use deterministic fixtures and local processes without model generation. Internal Windows fixtures separately covered four handoffs across five Tester turns and six interruption points. This does not establish support for arbitrary projects or lock users. The older v0.7.0 internal test with three live calls does not validate live routing on this tag. Long-term savings and actual rollback remain unverified.

The [Apache-2.0 license](../LICENSE) covers material the project is entitled to license. The original [v0.6.1 tag](https://github.com/zbw3790/aidw-public/tree/v0.6.1) lacks a LICENSE file. Its corresponding eligible content was licensed in the subsequent [license update](https://github.com/zbw3790/aidw-public/commit/f3c0148cdd26182265c1744ee0b50b4517d5a33c). No historical tag was moved. Third-party terms remain in effect.
