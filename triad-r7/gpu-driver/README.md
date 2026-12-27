# Mocha GK20A: native gPMU queue transport

**Partial driver core, not an installable Windows driver.** The reported 15035 ARM32 board has ACPI\MOCH0016, problem 28, no loaded/started GPU driver and no hardware D3D result. That has not changed. This implements host-side communication with a GK20A power-management Falcon, not scanout or rendering. There is no dependency on an unverified 15035 DDI.

## Integration contract

The [API](<pmu_transport.h>) and [implementation](<pmu_transport.c>) operate on ordinary caller-owned CPU buffers. Offsets, head and tail are absolute byte offsets from DMEM byte zero. They are never physical, DMA, or CPU addresses. Supply serialized inputs from the same PMU and boot generation with authoritative buffer extents. Each success proposes a cursor value; no queue is published. Empty, no-space and error leave all outputs and shadow bytes unchanged.

| Operation | Result | Important limit |
| --- | --- | --- |
| Receive INIT v1 | Next tail, five logical queue descriptors (offset, size, physical index), software heap extent, debug entry metadata | Requires app version 17997577 and 42 defined wire bytes or its 44-byte padded representation. Bounds, publication, alignment and overlap are checked. No GID check, heap setup, or ready-state assertion. |
| Read a published message | Raw header and payload, and aligned next tail; handles one explicit REWIND | Does not dispatch events, complete a command or signal a fence. Excludes test/simulator units. The 44-byte cap matches the Linux message type. |
| Stage a no-payload LPQ PERFMON STOP | Five command bytes padded to eight, optional four-byte REWIND, proposed next head | Requires a private full DMEM shadow and a caller-reserved sequence ID. Emits only the appropriate LPQ spans, never performs a performance monitor transition. |

The ring preserves the four-byte rewind slot at the high end and a gap before the consumer on the low leg. BIOS/SMI descriptors may be empty. HPQ, LPQ and MSG must be active. The 64 KiB capture cap, rejection of aliased nonempty command indices, and other narrowing checks are policies of this implementation, not universal hardware requirements. Physical queue indices are metadata only; a future I/O layer must validate them against the controller. The message queue has a dedicated cursor.

## Evidence and reproduction

[Machine-readable verification](<../../build/windows-triad-r7/gpu-driver/verification.json>) | [Reusable ARMNT object](<../../build/windows-triad-r7/gpu-driver/pmu_transport.obj>) | [No-entry replay image](<../../build/windows-triad-r7/gpu-driver/pmu-replay.dll>). The PE is for executing the object's three exports in a deterministic instruction harness, not a SYS, UMD or installation candidate. Two independent clean compilations matched byte for byte. No PE entry point, imports, delay imports, TLS, or signature.

- 1,097 paired GCC/native (undefined-behavior checks enabled) and Cortex-A15 Thumb-2 cases. Of these, 1,054 ran against real compiled Linux routines: 17 INIT, 126 message read, 911 command submission. The other 43 verify local rejection policies without feeding malformed frames to the trusting Linux code. An additional 21 target-ABI pointer cases include wrap, alias, null and misalignment. Eight LPQ sizes exhausted all aligned cursor pairs: 671 straight writes, 82 rewinds and 154 full/too-small; separately tested four sequence-ID boundaries. Full buffers, cursor proposals and guards are checked.
- The [reference harness](<reference.c>) compiles exact slices from cached MiPadLinux commit 8e2ed51f321777d3e1f21d9d72effaa9420ddd4e, verified against the git tree. These include v1 INIT, word copies, queue space/push/pop/rewind/open/close, read-message, command validation, PERFMON STOP construction and command write. The adapter supplies ordinary word storage, cursor I/O, serialization, sequence, heap and work shims. It bypasses GID lookup. The Linux REWIND writer initializes only unit and size; the comparison ignores **only** the other two bytes, and our writer must clear both. No register map is inferred from the shims.
- The existing [R6 verifier](<../../gpu-r6/firmware-format/get_inputs.py>) rechecks the cached China V9.2.4.0.KXFCNEK stock gPMU file (38,284 bytes; SHA-256 a247db0929105e88f2a93c959fa2e418a1bfa313f0f1f217846e3759056fe140). Its SignApk witness uses the public AOSP test key, not exclusive OEM authentication. The [firmware parser](<../../gpu-r6/firmware-format/mocha_fw.c>) obtained the app version from its 652-byte descriptor, image size 37,632, tools version 2. Firmware was not executed or redistributed. All runtime data and cursors are synthetic: there are **no board captures** here.

Run from the Mocha repository root with the prepopulated R6 firmware/source cache and manifest witness, local Clang/LLD 18 and VC standard headers, GCC, system Python, pefile and Unicorn. The [builder](<check.py>) and [vectors](<vectors.py>) run offline and use a temporary directory. Only the optional second command writes the three final output files.

~~~sh
/usr/bin/python3 -B triad-r7/gpu-driver/check.py
/usr/bin/python3 -B triad-r7/gpu-driver/check.py --emit
~~~

## What is still required

1. **PnP and post-boot ownership:** get the actual raw/translated resource lists for this ACPI instance, including both apertures and IRQ assignments. The [older resource gate](<../../gpu-r6/miniport-stage1/README.md>) does not prove hardware ownership/D0. Establish a documented resident provider or a supported transfer of the rail, clocks, resets, clamps/powergate and shared-controller ownership. The [R7 contract audit](<../gpu-contract/check_runtime.py>) shows preboot routines, not such a service.
2. **Memory and firmware:** establish the Windows DMA adapter, IOMMU domain/stream mappings, coherent allocations and cache rules, actual DMEM capacity and supported authenticated firmware-loading/bootstrap path. Verify that this exact GK20A is running the intended image. First board validation for this object is a legitimately acquired coherent INIT DMEM/cursor trace compared with the parser, before any command write.
3. **Live transport:** prove queue index mapping, synchronized control/data access, barriers and cursor publication order, sequence allocation/release, IRQ-to-DPC processing, response correlation, timeout, reset/removal and teardown. The first bounded round-trip must correlate a real firmware response to a reserved sequence. Never copy the test shadow wholesale to live DMEM or infer permission to publish the proposed head/tail.
4. **Rendering:** provide GK20A FIFO/channels, GPU VA, command/memory scheduling, fences, FECS/GPCCS/GR initialization and recovery, plus a 15035-compatible WDDM KMD and matching ARM32 D3D UMD (or authenticated matching vendor pair). Establish supported loading on this device, then hardware-adapter LUID selection and rendered readback with the [existing D3D probe](<../../cpu-gpu-check/display.c>). [POST-display DOD](<../../gpu-r6/dod-post/README.md>) is a different, display-only path. Neither a framebuffer nor this firmware queue proves accelerated D3D.

No new SYS/INF/CAT, signing, policy changes, media changes, hardware access, VM, or disk target.
