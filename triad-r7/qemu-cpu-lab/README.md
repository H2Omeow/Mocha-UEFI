# Mocha secondary entry: Linux does not hand R7 a parking page

**Result:** Executing the board-matched MiCode A15 secondary path on three virtual APs gave every AP the same `r0` (`0x00c51878`), equal to SCTLR, with the instruction cache on. R7 requires a different physical page address in each AP's `r0` and the instruction cache off. Supplying just the correct virtual page changed the rejection point; it did not park a core. This is a reproducible incompatibility at the **Linux secondary entry**, not a measurement of Xiaomi firmware, a successful Windows handoff, or a reason to change CPU0-only publication.

## What actually ran

- **Board input:** the [packaged MIUI Mocha DT](<../../build/windows-avwifi-15035/wifi-board/miui-cn-board.dtb>) (SHA-256 `4a274221594e83fee7a721a69e3178f5a8c1474302eb948165f2166e78661f54`) identifies `nvidia,mocha` / `nvidia,tegra124` and has no advertised PSCI service. The [MiCode Mocha defconfig](<../../build/windows-avwifi-15035/wifi-board/xiaomi-mocha_user_defconfig>) has SMP, Tegra12, PM_SLEEP and TEGRA_USE_SECURE_KERNEL enabled; ARM_PSCI and TEGRA_VIRTUAL_CPUID are off. These are board-matched public sources, not an OEM binary identity or a live DT capture. Neither TN8 recovery nor Jetson code was used as the Mocha provider.
- **Selected Linux instructions:** [MiCode revision `79b4898e`](<https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/79b4898e25fe3b506ff902e182b47068598c838a>). The [board's reset initializer](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/reset.c#L102>) assigns one common secondary target, `tegra_secondary_startup`, not three parking pages. The [dispatcher](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/headsmp.S#L410>) reads MPIDR and checks present, LP1, LP2, and the common target. The [secondary routine](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/headsmp.S#L51>) calls [the A15 initialization path](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/headsmp.S#L235>); it writes zero to ACTLR and, in this configuration, [returns SCTLR OR 0x1800 in r0](<../../.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra/headsmp.S#L277>) before branching to Linux `secondary_startup`. The build verifies Git blobs against the commit's tree (including the exact defconfig) and preprocesses the selected assembly without changing those instructions. It does **not** run the OEM Android binary, a whole Linux kernel, or the actual firmware reset-vector installation.
- **Virtual AP supply:** a fresh QEMU 8.2.2 `virt`/TCG machine per case, Cortex-A15 x4, 32 MiB, no disk or NIC. Its generated DT advertises PSCI/HVC for CPU IDs 0..3. The guest obtained PSCI version 1.1; for each CPU1..3 it observed AFFINITY_INFO=1 (OFF), CPU_ON=0 (success), then AFFINITY_INFO=0 (ON). A unique opaque context (`0x1234a001`..`003`) was supplied to each AP. This HVC starts **virtual** APs only. Do not infer a Mocha or Jetson HVC/SMC service, or that any physical AP is off or on.
- **Fixture boundary:** a guest BSP initializes the six reset-data words in emulated RAM. Wire-up code and observers replace later Linux startup, resume and the error action (before controller access). Some controls deliberately change these inputs. QMP verifies loaded text; the runner checks translated blocks, per-AP architectural receipts, and stopped PCs. No Tegra reset, CAR/PMC, GIC or vendor monitor programming was added. All virtual addresses below are fixture-only.

## Nine measured cases

Each case sampled MPIDRs `0x80000001`, `0x80000002`, `0x80000003`. With the normal slot, all three reached the Linux entry boundary with `r0 = SCTLR = 0x00c51878`, `ACTLR = 0`, and CPSR low ten bits `0x1d3`. I and Z are set; M and D are clear. The exact SCTLR/ACTLR values are **model readbacks**; only the transformations in the selected assembly are source facts. With the raw control, all three distinct virtual input contexts arrived unchanged and SCTLR was `0x00c50078`.

| Case | CPU1 / CPU2 / CPU3 result |
|---|---|
| Normal Linux secondary slot, present mask 0xf | Linux / Linux / Linux; none carries its input context. |
| LP1 marked on AP2, LP2 on AP3 | Linux / error observer / LP2 observer. LP1 is not an AP cold-start path. |
| AP2 absent but marked LP2 | Linux / error observer / Linux. The present check wins. |
| Null secondary slot | Error observer on all three; no Linux path. |
| Raw common-slot destination (non-stock control) | Three distinct input contexts survive: `0x1234a001`, `0x1234a002`, `0x1234a003`. |
| Normal Linux state into each frozen entry | All three stop at their own page + `0xb20`; the outer PC/page comparison rejects the unchanged `r0`. |
| Supply own page only; leave SCTLR unchanged | All three pass the outer page check and stop at page + `0xdbc`, `r12=2`, `r7 & 0x1005 = 0x1000`: the I bit alone fails that mask. |
| Rotate `r0` to the next AP's page after assignment validation | All three stop at their own page + `0xb20` before any descriptor access. |
| Corrupt one full identity and one page assignment | CPU1 reaches the same cache rejection. CPU2 fixture rejects claimed `0x80000102` vs actual `0x80000002` (same low two bits). CPU3 fixture rejects CPU2's page. Neither CPU2 nor CPU3 enters the frozen code. |

For the last four cases the fixture reserved separate code pages at `0x41100000`, `0x41101000`, and `0x41102000`. Each embeds the entire unchanged [1,472-byte resident binary](<../../build/windows-triad-r7/cpu-handoff/resident.bin>), SHA-256 `5baedc5ef1cb9936978b4d3bd18ca07e52c12d1a34ec0325af8b3999fca42f95`, at +0x800. The only branch into the resident is its public [outer entry](<../cpu-handoff/resident.S#L13>) at +0xb00. QMP compared all 4,096 bytes of every page before and after each run. All were unchanged. The reported hold PCs point to the instruction **after** each WFI; none is a parking receipt, a qualifying interrupt, or a Windows-visible page. No fabricated owner descriptor is supplied.

## Why there is no positive Windows handoff

- Repairing `r0` alone is experimentally insufficient. The [unchanged late adapter](<../../cpu-r6/firmware/tegra124_late.S#L15>) next requires A32 masked SVC on an A15 with SCTLR.M/I/D off. This selected Linux path intentionally enables I; clearing that bit in an observer would not establish the provenance or coherency of a real transition. ACTLR.SMP also read zero in QEMU, and even a set bit would not prove coherent visibility.
- The model reports RAM `[0x40000000, 0x42000000)` and GICD/GICC `0x08000000/0x08010000`. The adapter requires aligned Mocha RAM in `[0x80000000, 0xf1f00000)`, Tegra124 chip ID / G cluster, full intended affinity, a valid descriptor and banked GIC state at `0x50041000/0x50042000`. These later guards were **not reached**. The fixture does not fake register returns or remap hardware to make them pass. The earlier [mailbox wake regression](<../cpu-wake-test/README.md>) concerns an AP already in the inner parking routine; it cannot fix cold entry.
- **What can change the board conclusion:** identify a version-matched, authorized predecessor for the observed Mocha boot chain and its real AP handoff contract. It must own the transition while APs are under its control, establish architectural state and coherent visibility, bind each live AP and actual GIC interface to its own reserved executable page through ExitBootServices, and provide and observe a fresh, qualifying wake before publication. See [the exact owner obligations](<../cpu-handoff/README.md#L27>) and [the matched-chain evidence gap](<../cpu-owner-audit/README.md#L22>). Source for an OS reset *client* is not that predecessor. No cache transition, hardware release, firmware/image edit or change to trust policy follows from this test. The [observed PE1 board run](<../2026-12-02-passive-pe1-run2.json>) still supports **one** active Windows processor and **one** enabled GICC.

## Reproduce offline

From the workspace root, with the retained cross-binutils and QEMU:

```sh
python3 -B mocha-uefi/triad-r7/qemu-cpu-lab/run.py
```

The [runner](<run.py>), [virtual guest](<guest.S>) and [link map](<virt.ld>) create disposable build products in a mode-0700 temporary directory under this lab. No network fetch, media, or hardware is needed; each VM has a deadline and is reaped. A successful run prints the complete JSON. The [captured measurements](<measured.json>) contain all 27 AP observations, 12 page-test outcomes, per-case hashes and the cleanup check. The normal reset-dispatch image hashes to `aa397a741c9c613e2c84c7b032259c6329959e0a2c05c88e0e8d432a60194b5a`.
