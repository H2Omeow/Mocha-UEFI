# Where the ARM32 CPU level and revision come from

On the pinned Windows 15035 ARM RAM candidate, **GetNativeSystemInfo returns two cached kernel halfwords initially computed from MIDR**. It does not read MIDR at the time of the Win32 call, read these two numbers from the user shared-data page, or parse the SMBIOS/registry name. The [field transcription](../2026-12-05-passive-state-origin-screen.json#L20-L43) reports level 3087 (0xc0f) and revision 0x0303. On the traced successful initialization and reporting path those mean MIDR part 0xc0f, variant 3, revision 3 (r3p3). The pair neither contains the implementer byte nor constitutes a board MIDR readback.

## Exact providers and instructions

Addresses below are RVAs within the named member, with the Thumb tag removed for instructions; structure displacements are bytes. [Provider pins](providers.py#L14-L28) cover the final RAM image, build receipt, WIM, packed reader, API-set schema and four OS code providers. The check verifies the receipt and image, reads back the WIM, verifies both its digest and its sole ARM 15035 boot index, and extracts the selected ARMNT PEs to memory. It does not use the baseline PE WIM in place of the final WIM.

| Stage | Evidence in the pinned image |
|---|---|
| Initialization record | Kernel 0x27d00a reads the per-processor control block (PRCB) from the loader object at +0x4c. 0x27d00c/10 set TPIDRPRW to PRCB-0x580. The call at 0x27d058 leads to 0x27e28e..296, which read TPIDRPRW, clear its low 12 bits and add 0x580. At 0x27e36e/370 this pointer is passed in r0 to 0x27e98c; r6 holds it during extraction. |
| Register to halfwords | Kernel 0x27e9a2, bytes `10ee109f`: `mrc p15, 0, r9, c0, c0, 0` (MIDR; Capstone calls r9 `sb`). After separate architecture/feature checks, 0x27ed04/08 execute `ubfx r3,r9,#4,#12; strh r3,[r6,#0x3c0]`. At 0x27ed0c/10/14/18: `ubfx r2,r9,#20,#4; and r3,r9,#15; orr r3,r3,r2,lsl #8; strh r3,[r6,#0x3c2]`. Thus level = bits [15:4] and revision = (bits [23:20] << 8) &#124; bits [3:0]. The successful branch at 0x27e9aa..b4 separately checks [19:16] == 0xf; those bits are *not* carried in either output. |
| Publication | Kernel 0x27d096..a6 calls 0x27d940 with that record in r3 and [PRCB+0x14] as stack argument 5. At 0x27d9e2/e4 a nonzero fifth argument branches over publication. On zero, 0x27d9f0..fc copy the two halfwords from PRCB+0x3c0/+0x3c2 to kernel image RVAs 0x26ad18/0x26aecc. Those addresses follow from the literal at 0x27db60 plus 0x98/0x24c. |
| Kernel query | Service number 0x36 also appears in the kernel ZwQuerySystemInformation stub; the on-image service-table entry at 0x27198 + 4*0x36 points to the Thumb NtQuerySystemInformation export at 0x29ca44. Its helper dispatch at 0x29cfc4 selects 0x29d188 for class 1 (SystemProcessorInformation); a 12-byte query reaches 0x29d1a2's call to 0xa9df0. At 0xa9e06..0e, two `ldrh/strh` pairs copy the same globals to result+2 and result+4. The first base comes from literal RVA 0xa9e30; the second load is base+0x1b4. The immediate source is the published globals, not a fresh PRCB or MIDR read. |
| Win32 query and copy | The packed reader's IAT RVA 0x392c imports kernel32!GetNativeSystemInfo (entry 0x12460). Its thunk at 0x5a0a8 jumps through IAT 0x72c98, sysinfo API-set family l1-2; the staged schema's default host is kernelbase. There GetNativeSystemInfo at 0xf5ac0 calls RtlGetNativeSystemInformation for class 0/44 bytes and then class 1/12 bytes. Its ntdll export aliases NtQuerySystemInformation at 0x212d0: `mov.w ip,#0x36; svc #1; bx lr`. On success kernelbase 0xe2b52/54 and 0xe2b56/58 copy class-1 halfwords +2/+4 to SYSTEM_INFO+0x20/+0x22. These are separate from the class-0 processor count. |
| Compatibility gate | Kernelbase 0xe2b70 calls GetProcessVersion(0); 0xe2b74..80 compare the unsigned return to the literal 0x00030033 and zero both fields below that threshold. Failed class 0 or 1 takes an earlier exit without writing the caller's buffer. The packed reader has PE subsystem version 6.2; using that value (0x00060002) as the process-query response is a **fixture**, not a measurement of the running process. |

## Reproduce

From the repository root on the host containing the pinned release:

~~~sh
/usr/bin/python3 -B triad-r7/cpu-native-id/check.py --trace
~~~

Omit `--trace` for only the comparisons and PASS line. Tested with Python 3.12.3, pefile 2023.2.7, Capstone 5.0.7, Unicorn 2.1.4 and the existing host media helpers (mtools, wimlib). No network, device, VM boot, mounted image, or new target executable is needed. The only temporary file is a readback copy of the already pinned WIM; the source image and providers are not changed.

| Input/perturbation | Returned level / revision |
|---|---|
| Synthetic `0x413fc0f3` | 3087 / 0x0303 (matches the photographed pair) |
| Cortex-A15 emulator's own MIDR `0x412fc0f1` | 3087 / 0x0201 |
| Part only: `0x413fc093` | 3081 / 0x0303 |
| Variant only: `0x414fc0f3` | 3087 / 0x0403 |
| Revision only: `0x413fc0f7` | 3087 / 0x0307 |
| Implementer only: `0x513fc0f3` | 3087 / 0x0303, unchanged |

[Replay](replay.py#L68-L188) executes bounded original instructions, not Windows startup. It checks the emulator's real MRC result, substitutes the test value in r9 immediately after MRC, and runs the feature checks and stores. It enters the publisher slice with controlled registers and previously different global values, then overwrites the local fields before querying. The original Nt export runs to return with a synthetic user-mode caller, thread and valid-buffer probe ceiling. The Win32 run binds the checked imports in emulator memory and intercepts only the system-call boundary, supplying synthetic basic/process information and the actual bytes returned by that kernel run. No registry or user shared-data page is mapped. The SVC exception vector, full scheduler/boot, loader, all possible writers, and actual field-time RAM were **not** reproduced. An additional cached-value test proves the nonzero publication branch leaves 0x1234/0x5678 intact. Controls cover the version cutoff on both sides, an 11-byte class-1 query (STATUS_INFO_LENGTH_MISMATCH), separate failed Win32 queries, and output canaries.

The [existing reader test](../cpu-identity-console/reader_test.py) addresses the output boundary; the [existing name trace](../cpu-name-flow/README.md) addresses the displayed SMBIOS-derived name. Neither a matching string nor 0xc0f/0x0303 establishes the full MIDR, CPU topology, execution or identity of any secondary processor, physical silicon attestation, or what any particular core did on the tablet. No target commands, privilege/trust changes, private-firmware searches or image writes are part of this check.
