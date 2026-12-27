# Which tree reaches Windows' CPU table on Mocha?

**The two passive ARM32 images select the device tree appended to U-Boot, not the address supplied in entry register r2. Their ACPI publisher consumes the relocated tree, but emits just CPU0 with either four CPU nodes or one.** This is a result about these two receivers. It does not establish which values Xiaomi supplied in the registers, who owned CPU1-3, or which cores ran on a tablet.

## Paired result

Both the [menu-9 field image](<../2026-12-04-passive-audio-host-path.json#L9>) and the [CPU name console candidate](<../cpu-identity-console/README.md>) were read and checked against their separate whole-image SHA-256 values. Their appended trees are identical: 28,861 bytes, SHA-256 `319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063`. The [original MIUI OS tree](<../cpu-stock-boot-id/README.md#L10>) is a different 84,648-byte input, not a capture from the vendor loader. The [receipt](<receipt.json#L64>) lists all input hashes, register values, selected addresses, reads and writes.

| Input (each image) | Actual selection and publication in emulated RAM |
| --- | --- |
| Default environment, valid MIUI tree in r2 | Select and relocate the appended tree, never read the MIUI input. One enabled GICC for UID 0, MPIDR 0; performance GSIV 176. |
| Change r0 marker, r1, r2 or r3 individually | Same selection. Null, Android tags hint, unmapped and valid one-CPU r2 do not redirect it. The matching r0 marker changes a flag, not the tree. |
| Damage appended magic; valid MIUI tree still in r2 | Header check fails, returns -2. No fallback to r2. A separate unaligned explicit override returns -2 before reading its header. No publication attempted after either error. |
| Select MIUI tree by a separate, nonzero early environment override | Its FDT header passes and its 84,648 bytes survive relocation. The passive board/resource check returns EFI_UNSUPPORTED (0x80000003) before reading HIDREV or allocating ACPI pages. Its root is nvidia,mocha, not xiaomi,mocha; it has no /cpus node. |
| Select controlled four-CPU and one-CPU copies | The two trees use the same CPU0 PMU reference and interrupt. Both produce the same 144-byte MADT as the original tree, byte for byte, including exactly one enabled CPU0 entry. |
| Change just CPU0's PMU interrupt number, from 0x90 to 0x98 | The GICC performance GSIV changes from 176 to 184. Only MADT byte 64 and the checksum byte at 9 differ. This separates real tree consumption from CPU counting. This is a test value, not a proposed board IRQ. |
| Correct tree; wrong simulated chip ID | This time the board code *does* read HIDREV and rejects the input before allocating or publishing ACPI. |

34 entry runs (17 per image); 14 continued through relocation and the ACPI publisher; 10 installed tables in the modeled EFI interface, 4 returned unsupported. An additional 4 of the 34 ended at early rejection. The identical MADTs have SHA-256 `3165f743a922afcfc430156b69d053c151db854ed096a3857d68e348538e5aa6` at the same modeled addresses. [Four versus one](<receipt.json#L1007>) · [Marked IRQ](<receipt.json#L1241>) · [Second image](<receipt.json#L1453>).

## What actually ran

1. The [entry harness](<early.py#L36>) authenticates each whole Android image and link map and maps both packed firmware exteriors at their linked addresses. The embedded RAM disk is not mapped or booted. From the A32 reset branch through return from fdtdec_setup, the CPU model executes the code that builds early global data, looks up fdtcontroladdr in the linear environment, writes the selected address and source, and checks the FDT. The unmodified 3,340-byte default environment has no such key. Only named fixtures supply an alternative RAM environment or damage a private tree copy. The Android header's tags address 0x10000100 and kernel address 0x10008000 are file fields, not measured registers or first PC.
2. Starting with that **same** global-data instance, the [relocation harness](<consume.py#L15>) supplies a RAM ceiling and runs the linked reservation, FDT memcpy, whole-GD memcpy and stack/GD-switch blocks. It checks the copy lengths, complete bytes, adjacent sentinel bytes, source reads and the new GD pointer. For the original packed tree the code reserves 28,864 bytes but copies precisely 28,861. Intermediate board initialization and executable relocation do not run; this is not a continuous reset-to-Windows boot.
3. The [passive board installer](<../../build/windows-triad-r7/passive-board/passive-acpi.c#L364>) executes against the relocated tree using the actual libfdt, board checks and table generator. The harness supplies a modeled Cortex-A15, sealed board state, HIDREV and EFI service callbacks. It checks both root tables, every referenced table's checksum, the enabled processor entry and the ordinary CPU0 parking page. The registered before-EBS event is **not** fired. No real EFI call, device register access, AP start, kernel scheduling, or Windows boot occurs. [Consumer checks](<consume.py#L43>) · [Test matrix](<check.py>).

## Physical boundary

The [earlier A0101 record](<../../README.md#L55>) demonstrates that vendor fastboot could chainload an AArch32 U-Boot. Its bootloader version was **not** recorded with R7 Run2. The [upstream Mocha chainload instructions](https://github.com/u-boot/u-boot/blob/v2025.10/doc/board/xiaomi/mocha.rst#L98-L112) describe a no-SPL linked receiver at 0x80a00000. The [ARM Linux boot protocol](https://docs.kernel.org/arch/arm/booting.html) describes registers for entry to **Linux**; it does not identify the incoming registers or AP state when the vendor enters this U-Boot. A Linux OS device tree is not a provider contract for the Windows chain.

[Actual CPU observations](<../2026-12-03-passive-audio-trace.json#L15>) remain one Windows logical processor, one enabled GICC and successful CPU0 affinity work. Do not infer that CPU1-3 were off, parked or available at the earlier handoff. Before any new four-core test, establish the version-matched provider/entry contract or an independently observed per-core handoff; then require CPU0-3 to pass separate affinity workloads in the **same physical Windows boot**. The [existing active-image holds](<../EXPERIMENT-HOLDS.md#L3>) are unchanged. No boot is requested and no new image is produced here.

From the Mocha project root, verify the [measurement record](<receipt.json#L3>) without modifying either input image:

~~~sh
/usr/bin/python3 -B triad-r7/cpu-entry-tree/check.py --verify
~~~
