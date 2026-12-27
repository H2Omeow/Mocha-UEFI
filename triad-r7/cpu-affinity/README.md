# Windows ARM32 15035 CPU affinity acceptance

**The archived physical result is one core.** On the passive PE1 second RAM boot, Windows reported one active logical CPU and one enabled GICC. The CPU0 sample and probe exit succeeded. The [field observation](../2026-12-02-passive-pe1-run2.json#L2-L23) was transcribed from operator photographs, not exported raw output. An [older keyboard-PE observation](../cpu-evidence/README.md#L19) was CPU0 inventory only. Neither is a four-core scheduling result.

## Why the frozen test is insufficient

The field [cores mode](../../cpu-gpu-check/main.c#L19-L25) verifies the target and [really pins its thread](../../cpu-gpu-check/cpu.c#L36-L52). On each allowed logical bit it samples the Windows processor number, executes 64 volatile integer steps, samples again, restores the prior mask and checks the result. Zero means *all Windows-active processors tested*, including when only CPU0 is online. It does not measure simultaneous execution. The [R7 transcript verifier](../cpu-evidence/parse_cores.py#L68-L112) already distinguishes the one- and four-core shapes, rejects partial rows and checks all four one-bit masks, scheduled samples, UIDs and parking pages. It cannot recover fields the writer omitted.

Specifically, the [production MADT reader](../../cpu-gpu-check/logic.c#L14-L20) ignores the GICC CPU interface number at offset 4 and the full 64-bit MPIDR at offset 68. With four valid Windows core records, UIDs and mailbox pages, all four MPIDRs can be zero. Separately, all four interface numbers can be zero. On these two synthetic tables and on a correct table, the **same pinned field executable** produced byte-identical cores-mode reports and returned zero; the existing parser returned `four_core_transcript` in each case. No stricter text parser alone can distinguish those inputs. For the one-core control it correctly returned `single_core_transcript` even though the executable again returned zero.

## Isolated candidate

[The source-only candidate](candidate.c) is a separate normal user process, not an update to the pinned [field component](../../cpu-gpu-check/desktop/make_release.py#L19-L26) or [triad menu](../media/build.py#L56). It expects the board's [R7 publisher contract](../../mocha_winacpi.c#L495-L507), not arbitrary ACPI machines. One invocation takes all inputs directly from Windows. It does not consume, pair or augment text reports. Version 5 returns zero and prints `candidate.result=four_target_specific_workloads` when all of the following checks pass.

- Native ARM32 Windows 10 build 15035. One processor group, active and native counts of 4, and native active, process and system masks all equal to `0x0f`. After the workloads the probe checks the counts, masks, Windows core records and ACPI processor declarations again.
- Four group-0, non-SMT Windows core records, each containing exactly one of bits 0..3, with no duplicates. Enumeration order is immaterial.
- A length- and checksum-valid MADT with exactly four enabled GICCs in board order. Each declared 64-bit MPIDR, interface number and UID must equal its index 0..3. The flags, v1 parking protocol and contiguous aligned, in-range mailbox pages must also match.
- Both snapshots must declare the board CPU interface base `0x50042000` on all four GICCs and exactly one 24-byte GIC distributor record (ID 0, base `0x50041000`, vector base 0, version 2). The high address word must be zero for every controller. Other well-formed record types are skipped. The topology queries are capped at 4 KiB.
- A single invocation binds its thread to each of CPUs 0 through 3. For each target it checks the group and processor number before, during each of 64 integer steps and after work. Each seed and result belongs to that run and target. Restoring the previous thread mask must return the one-bit mask just displaced. Every target, report write and final topology check must succeed.

The result is stronger **same-process Windows evidence**, not silicon attestation. The GICCs are firmware declarations, and Windows exposes scheduler logical numbers, not the executing core's hardware MPIDR. On a trusted bare-metal system the two observations support the board inference; a hypervisor, erroneous firmware/OS mapping or fabricated report is not ruled out. This also does not establish concurrent execution, performance, power state or that any offline processor was enabled. No driver, CP15 access, firmware action, installation or package change is involved.

## Bounded offline reproduction

From the project root, with its existing SDK, LLVM, WIM and Python dependencies:

~~~sh
/usr/bin/python3 -B triad-r7/cpu-affinity/validate.py
~~~

The validator verifies the SDK and Enterprise WIM, builds the candidate twice in temporary storage and audits its PE type, protection, entry and imports. It also reads the CPU executable and required DLLs from the finished RAM images. It runs the linked Thumb code from process entry to `ExitProcess` with modeled Win32 calls. The frozen controls pass `cores` to the real field CLI and model only the outer triad trailer. The regular offline parser receives the resulting stdout and native exit. [Validator](validate.py) · [API fixtures and CLI controls](fixtures.py)

Verified with version 2: 55 candidate cases (5 accepted, 50 refused as expected), plus 4 archived field-executable controls. Two clean ARMNT Thumb PE32 builds produced the same 5,120-byte executable, SHA-256 `221bc33b7f78c11a0f03f37ee7ecae64bf2858d19c579f8b24872ebae3a3635f`. All 17 imports resolved against Enterprise 15035 index 1. Each completed pin retained the seed and all 64 linked-PE workload stores. Builds and provider DLLs are discarded.

### Parking-page consistency

The original standalone probe (v1, SHA-256 `17d7df5a6577c8fff1645a0dfd1d03b9076d71150d40ae33be25b0f2cbbd2b1a`) checked both snapshots independently. In paired ARM32 replay it returned success even when the four valid, checksum-correct GICC parking pages moved together between snapshots. This was a false acceptance by the probe, not an observed change on the tablet.

Version 2 compares the validated parking base before and after the four pinned workloads. Because both snapshots must already satisfy `page[uid] == base + 4096 * uid` for UIDs 0 through 3, equal bases establish equal declared **parking addresses**. This is not a byte-for-byte comparison of the entire MADT and cannot detect a change that reverts between observations.

| Synthetic inputs (before and after work) | v2 result |
| --- | --- |
| Same valid base at either supported boundary (2 cases) | Exit 0 |
| Valid base moves up or down by one page (2 cases) | Exit 4, `refused=parking_map_changed` |
| Valid base moves from one boundary to the other (2 cases) | Same refusal |

All six fixtures check the eight reported parking addresses and the completed workload and restoration of the prior thread mask. The [field record](<../2026-12-02-passive-pe1-run2.json>) remains one active processor. This change neither starts another CPU nor changes any boot image.

### Interrupt controller declarations (v3)

Version 2 checked the four parking pages, but it accepted checksum-correct tables with a missing or duplicate distributor or with an incorrect controller address. All four modeled Windows workloads still completed. Treating that result as confirmation of the board topology was a false positive.

Version 3 checks both snapshots against the controller layout of the [held four-CPU table](<../cpu-hal-enumeration/tables.py#L122>) (372 bytes, SHA-256 `160d7bf1462f6af310cdb5391380004610bb778e28138448b3b7a2d7a9a190b2`). These bytes came from the board publisher running on the host with synthetic resources, not from the tablet. The probe reads declarations through Windows; it does not read controller registers.

| Input in the ARM32 replay | Required result |
| --- | --- |
| Unmodified held table before and after work | Exit 0; report both complete controller observations, finish workloads on modeled logical CPUs 0 through 3 and restore the original thread mask. |
| Controller fault present before work (10 cases) | Exit 4, `refused=gicc_declarations`; no affinity call or workload. |
| Same faults introduced only after work (10 cases) | Exit 4, `refused=topology_after_workload`; complete all four pin/work/restore cycles first. |

The ten variants remove, duplicate or shorten the distributor record; change its ID, low or high address word, vector base or version; or change the low or high address word of one CPU interface. Each altered table has a correct length and checksum. The second-snapshot variants start with the exact held table.

Two independent validator runs each built the same 5,120-byte ARMNT PE twice (SHA-256 `16f11c06ba1ad7daa169216e17ba6b90012c80ce37467324c8aaf5e0bdae9e18`). Each run resolved 17 imports against build 15035 and matched all **76 candidate cases** (6 accepted, 70 refused) plus the 4 frozen field-executable controls.

Replay note: on Unicorn 2.1.4 the second-snapshot missing-distributor case faulted at a cached Thumb return (`UC_ERR_FETCH_UNMAPPED`). With the same PE and inputs, discarding translations before the second table query produced the expected refusal. The [fixture](<fixtures.py#L143>) does this for every candidate reaching that query. It leaves guest registers, memory, masks and workload assertions intact. This is a host replay observation, not a Windows or tablet fault.

### Native active processor mask (v4)

Version 3 accepted eight inconsistent Windows snapshots in host replay. Everything except `SYSTEM_INFO.dwActiveProcessorMask` described four active logical CPUs (0 through 3), and the held board MADT was unchanged. The native mask was `0x0` (empty), `0x1` (CPU0 only), `0x17` (four bits, but CPU4 instead of CPU3), or `0x1f` (one extra CPU). For each mask, v3 returned success both when the mismatch was present before work and when it appeared only after work.

Version 4 prints the native mask alongside the active count and the process and system masks. In the single processor group required here, all three masks must equal `0x0f` on both workload snapshots.

| Modeled native mask | v4 result |
| --- | --- |
| `0x0f` before and after work | Exit 0. All four pin/work/restore cycles complete. |
| Inconsistent before work (4 cases) | Exit 2, `refused=not_four_visible`; no pin or workload runs. |
| `0x0f` before work, inconsistent after work (4 cases) | Exit 4, `refused=coverage_changed_or_io`; all four workloads finish and the original thread mask is restored, but no success result is emitted. |

Two independent validator runs each produced two identical 5,120-byte ARMNT builds (SHA-256 `1531276e18a2ef9dad0c17bcaaede2130ce7631707d318153312886b65e84633`). All 17 imports resolved against build 15035. Both runs matched the expected outcomes for 84 candidate cases (6 accepted, 78 refused) and all 4 frozen field-executable controls. The masks and scheduling calls in this replay are modeled Windows API inputs. This corrects the reader, not the firmware: the field evidence still covers CPU0 only.

### Run-bound workloads (v5)

The December 9 RAM boot image and the subsequent endpoint candidate both contain the 9,216-byte ARMNT reader with SHA-256 `39af2b1162b5c6f3e272338210de8d7ec304b55402118152b9f29d5b9b057a4d`. In paired process-entry replays, leaving CPU0's number outputs unwritten, or returning a nonzero unexpected mask on restoration, produced exactly the healthy four-row stdout and exit 0. The writer initialized both numbers to zero and treated any nonzero restore as success. It did reject CPU0 reported for target 1. The separate v4 candidate already rejected both faults, but substituting CPU0's captured checksum for the other three checksums gave identical stdout and exit 0 in v4. All four inputs then used seed 1. [December 9 image receipt](<../../build/windows-triad-r7/ram-passive-audio-live-1/verification.json>) · [Endpoint image receipt](<../../build/windows-triad-r7/ram-passive-audio-endpoint-1/verification.json>) · [Frozen reader source](../../cpu-gpu-check/cpu.c#L36)

Version 5 calls `BCryptGenRandom(NULL, run, 8, BCRYPT_USE_SYSTEM_PREFERRED_RNG)` once after the first topology snapshot. Failure returns exit 4 before any pin. Both random words appear in the header and each sample. For CPU `i`, the 32-bit seed is `(run[0] ^ run[1]) + i + 1`. Every step queries the Windows group/number and performs the unsigned update `x = 1664525*x + 1013904223`. There are 66 position observations per successful target, counting both endpoints. The PE checks the result against the independently composed 64-step formula `0x27c47101*seed + 0x74a4c940` modulo 2³². The parser recomputes the recurrence and checks the complete run ID in each row. The mixed-run test uses two distinct IDs with the same XOR. A repeated random ID or a copied original can produce a byte-identical report. The reader has no persistent run history. [Workload](candidate.c#L110) · [Offline result check](../cpu-evidence/parse_cores.py#L147)

| Input in the linked-PE replay | Observed result |
| --- | --- |
| Run `123456789abcdef0`, four healthy targets | CPU0–3 each report 64/64 and checksums `a955cac9`, `d11a3bca`, `f8deaccb` and `20a31dcc`. Exit 0. |
| CPU1 has correct endpoint samples, every work-step sample reports CPU0 | CPU1 reports 0/64. Exit 4 after mask restoration. |
| One interior CPU3 sample reports CPU0, or one CPU2 observation is unwritten or in another group | The affected target reports 63/64. Exit 4. |
| CPU1 reports 64/64, its result slot receives CPU0's actual result | CPU1 reports `a955cac9`. Its expected checksum is `d11a3bca`. Exit 4. |
| A different run's row, CPU0's checksum copied onto CPU1, a missing target, pin/restore rows alone, aggregate only, inventory only, a second complete run or a failed exit | The regular file CLI rejects the report with exit 2. A complete frozen four-row report retains its historical JSON classification and returns 1. |

The validator matched **92 candidate cases** (8 accepted and 84 refused), 8 controls for each of two frozen executables and 20 file-CLI controls. The replay checks that the linked PE stores the seed after the initial processor sample and writes each of the 64 updates after its corresponding in-work sample. The file CLI also rejects a report with 63/64 steps or the wrong displaced affinity mask. Two clean ARMNT PE32 builds produced 5,120 bytes, SHA-256 `91f3cd95750278b15192221b61ad2337cc70594428734ecd60a10b788b9efdb2`. Both RAM WIMs contain Windows ARM build 15035, index 1. Their actual system DLLs resolve all 18 normal imports to executable Thumb exports, with zero delay imports. In the December 9 WIM, `BCryptGenRandom` resolves to RVA `0x4dc1` in bcrypt and the number query resolves to `RtlGetCurrentProcessorNumberEx` at RVA `0x5ef11` in ntdll. These are host replays and loader checks. The two physical scheduling observations still cover CPU0 alone. [Archived physical records and SMBIOS controls](../cpu-field-inventory/README.md)
