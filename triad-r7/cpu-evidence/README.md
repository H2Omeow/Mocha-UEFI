# R7 CPU transcript evidence

The CLI reads one stable regular file named `CORES.TXT`, up to 4096 bytes of native ASCII/CRLF output. Its exit code reports whether the file meets the four-workload criterion. The JSON status also identifies complete historical reports. The Python interface is `parse_cores(data: bytes, *, native_exit=None) -> dict`. [Parser](parse_cores.py)

| JSON `status` | CLI exit | Meaning |
| --- | ---: | --- |
| `four_target_specific_workloads` | 0 | The v5 report contains four distinct verified results from one run, 64 matching Windows processor samples per workload, both topology observations and a successful process exit. |
| `four_core_transcript` | 1 | The archived writer reported four targets, four matching pairs of endpoint samples and the same fixed checksum on all four. JSON preserves the observations with `work_evidence=legacy_shared_checksum`. |
| `single_core_transcript` | 1 | The complete report describes CPU0 alone: both counts and masks are 1, one core record, one enabled GICC UID 0, and a successful sample on CPU0. Both native exits are still zero. |
| `incomplete_transcript` | 2 | The native terminator or a required next record is missing at end of file. No evidence fields are returned. |
| `out_of_contract_transcript` | 2 | A record, its order, encoding, size, exit, or cross-check disagrees with the supported report formats. No evidence fields are returned. |
| `input_error` | 2 | The named file could not be read as one stable regular file. |

## Four target-specific workloads

For standalone v5 stdout, pass `--native-exit` with the exit code observed from that exact invocation. For a report containing the triad trailer, the parser reads the exit there. It requires zero and checks both sources if supplied. The original format still requires the triad trailer. A bare v5 success line or a full stdout without its observed exit cannot qualify by itself.

The v5 parser consumes two complete Windows/MADT snapshots around four ordered samples. It matches each sample's full 64-bit run ID, seed, group-0 positions before and after work, 64 on-target steps and displaced one-bit mask on restore. It independently calculates the 64 integer steps from the run ID and target to check the four reported checksums. The successful JSON contains `per_cpu_work`. A complete historical four-row report still decodes as `four_core_transcript` and returns exit 1. Callers needing the stronger result use exit 0 or the exact `four_target_specific_workloads` status. [Candidate and test results](../cpu-affinity/README.md#run-bound-workloads-v5)

## Archived MochaCompute/2 reports

The [probe header](../../cpu-gpu-check/main.c#L19-L25) must identify MochaCompute/2, build 15035, ARM32 (`arch=5`) and `mode=cores`. The [CPU records](../../cpu-gpu-check/cpu.c#L26-L63) must independently report `arch=5`, group count 1, active/native counts 4, and process/system masks `0x0000000f`. Four indexed Windows core records must cover those bits exactly once in group 0; their masks need not appear in numerical order. The core and logical totals must both be 4.

The [MADT records](../../cpu-gpu-check/cpu.c#L3-L13) must report four enabled GICCs, in R7 index/UID order 0 through 3, flags 1, parking v1. R7 [allocates four contiguous 4-KiB pages](../../mocha_winacpi.c#L765-L779) even in fallback and [maps UID to base + UID * 4096](../../mocha_winacpi.c#L495-L507). The base must be aligned and the entire block must fit in the board DRAM interval from `0x80000000` to the [top reservation](../board/README.md#handoff) at `0xf1f00000` (exclusive). `0x80800000` is a [host fixture argument](../board/host_gates.py#L64), not a required runtime address. Address plausibility does not prove allocation or AP startup.

Each schedule request 0 through 3 must have `before` and `after` equal to its target in group 0, checksum `0x9c693a41`, and `ok=1`; the final coverage must be `4` and `yes`. The one-core form applies the same checks at count 1. Both require exact ASCII/CRLF framing through `probe.exit=0\r\n\r\n[triad] native_exit=0\r\n` and EOF (here `\r\n` denotes two bytes). The [wrapper](../media/triad.c#L65-L88) writes `CORES: native_exit=...` to the screen/session, **not** to this file. It is not a substitute trailer.

**Evidence limit.** No trimming, normalization, OCR, repair or joining fragments. Inventory, a session exit alone, a photograph and a MADT count alone cannot establish scheduling. An older physical keyboard-PE inventory photo reported one active processor, masks 1 and one enabled UID 0; it was not a cores exercise. No original raw report from that observation was available, so it was not reconstructed. [Tests](test_parse_cores.py) use explicitly synthetic byte fixtures, including both counts, all byte truncations, missing/duplicate records and contradictory fields.

The 64-bit v5 run ID distinguishes rows when invocations receive different random values. A repeated ID with identical observations, an unchanged copy of an earlier report, or fabricated bytes can yield the same single-file result. Device provenance and physical execution need independent field evidence.
