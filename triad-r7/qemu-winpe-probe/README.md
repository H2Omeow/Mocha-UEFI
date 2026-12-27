# Fresh ARM32 Windows 15035 QEMU probe

**Result:** the generic ARM machine can execute the 15035 Windows boot environment, but these tests did not reach a Windows shell, AudioEndpointBuilder, or an MMDevice endpoint. A corrected Cortex-A15 emulator changed a reproducible Windows Recovery failure into a sustained Windows logo. This is not evidence of a working 15035 endpoint lab or of working Mocha hardware.

## What actually ran

Each run used a new read-only GPT with the original Microsoft 15035 ARM recovery WIM, removable boot application, SDI, BCD and boot fonts. WIM index 1 identifies itself as ARM WindowsPE 10.0.15035.0. The fresh GPT was assembled from ordinary files, not from any prior VM or VM disk. The [manifest](run-y74la576/manifest.json) records source and member SHA-256s and the complete QEMU arguments; [WIM metadata](run-y74la576/winre-info.txt) identifies the guest. The field image was hash-checked only; it was never attached. Its [launcher](../media/README.md#L22) can add two signing leaves to the volatile guest trust stores and load custom drivers, so it was intentionally not started. No trust settings, BCD options, or firmware were edited.

All four guests used the same unmodified [packaged ARM32 UEFI](../../.deps/qemu-efi-arm/sysroot/usr/share/qemu/firmware/60-edk2-arm.json), private copies of its stock variable template, `virt-8.2`, GICv2, one AArch32 vCPU under TCG, RAM framebuffer and virtio boot disk. No network, passthrough, audio device, GUI input, socket listener on TCP, or Windows debugger. Screens, serial and storage counters were recorded using a private Unix QMP monitor and serial file.

| Emulator / CPU | Memory | Last Windows milestone | Guest disk bytes read / written |
|---|---:|---|---:|
| Packaged 8.2.2 / `max` | 1280 MiB | [Recovery: 0xc0000017](run-2u0x13_7/frame-018.png), same pixels to 75 s. [Samples](run-2u0x13_7/observations.json) | 239,953,408 / 0 |
| Packaged 8.2.2 / `max` | 2048 MiB | [Same Recovery screen](run-s2duess_/frame-060.png), recorded to 60 s. [Samples](run-s2duess_/observations.json) | 239,953,408 / 0 |
| Packaged 8.2.2 / `cortex-a15` | 2048 MiB | [Same Recovery screen](run-gk3zxdlc/frame-075.png), recorded to 75 s. [Samples](run-gk3zxdlc/observations.json) | 239,953,408 / 0 |
| Rebuilt 8.2.2 / `cortex-a15`, PMUv2 + short-PAR corrections | 2048 MiB | [Blue Windows logo on black by 18 s](run-y74la576/frame-018.png); same pixels and disk counters at every remaining sample through [240 s](run-y74la576/frame-240.png). [Samples](run-y74la576/observations.json) | 239,848,448 / 0 |

The three Recovery samples have identical PNG SHA-256 `f01eb9195014cf2a4e11357c904ca38602237dbe62e38e12d6329a8f176d637f`. The corrected model logo SHA-256 is `4a8d35d621d1f991202ca4871511e271ec29b1009d38b5253a50739a417c5282`. The [serial log](run-y74la576/serial.log) shows ordinary UEFI starting the PCI boot option; it does not show an OS prompt. Extra RAM alone did not fix the observed error. The matched A15 comparison shows a change with the rebuilt emulator, not simply a different `-cpu` selection. The experiment did not isolate the two corrections individually or prove which subsequent boot stage stopped. An unchanged logo cannot establish whether Windows was still executing internally.

The [source and patch inventory](cpu-control-jp1x8b4d/model.json) identifies the Debian/Ubuntu 8.2.2+ds-0ubuntu1.18 sources, PMUv2 event-ID patch and short-descriptor physical-address register (PAR) cache attribute patch. The [earlier project report](../../build/par-audit.lscsbJzn/REPORT.md#L3) tied the PAR issue to a WB/UC allocation mismatch in a **different, 17763** WinPE and different firmware. It motivated this comparison; its command prompt is not a 15035 result. The earlier firmware included that older guest disk, so it was not used here.

## What this means for Mocha

- **Audio:** the stock WIM [contains the three endpoint/service DLLs](stock-audio-files.txt); no service query, endpoint enumeration or playback was observed. The [physical field record](../2026-12-03-passive-audio-trace.json#L38) is stronger evidence: board devnode problem 0, one topology-verified board endpoint, NOTPRESENT, zero active. The 12 required KS checks matched; the playback action refused at `NO_ACTIVE`, before any sound. A generic virtual sound card could serve as a Windows software control only after proving user mode; it would not reproduce that Mocha ownership or the board signal path.
- **Hardware:** the [packaged machine/device inventory](model-inventory.txt) contains no Mocha, Tegra124, GK20A, RT5671 or TFA9890 model. QEMU [documents virt as a generic machine](arm/virt.rst#L4); a RAM framebuffer is not a GK20A or a WDDM render test. The [real speaker path](../../audio-speaker/README.md#L7) needs Tegra APBDMA, APBIF, AHUB/I2S, the RT5671 and two TFA9890 amps, with 13 board resources and SPI 104. Generic framebuffer output or a host speaker cannot verify any of these.
- **CPU/firmware:** Cortex-A15 is a valid 32-bit CPU model, not a Tegra124 board. The generic [GIC register map](virt.c#L139) and [MADT builder](virt-acpi-build.c#L750) describe generic GICv2 resources; parking protocol/address are zero, with PSCI described separately in the FADT. What this particular AAVMF handed to Windows was not independently measured. One emulated vCPU cannot establish that Mocha can release and schedule its other three cores. The field run shows [CPU0 only and GPU Code 28](../2026-12-03-passive-audio-trace.json#L15).

**Decision:** do not use these guests to claim board endpoint activation, four-core operation, GPU rendering, or audible stereo. A future generic control first needs an observable 15035 user-mode witness and real endpoint/service queries. For the physical speaker issue, the next useful measurement remains Windows endpoint activation on the board, upstream of DMA or acoustic testing.

## Reproduce and clean up

Run from this directory with the existing project-local tools and source archives, no downloads or installs:

```sh
/usr/bin/python3 -B probe.py --ram-mib 1280
/usr/bin/python3 -B probe.py --ram-mib 2048
/usr/bin/python3 -B -c "import probe; probe.probe(2048, cpu='cortex-a15')"
/usr/bin/python3 -B cpu_control.py
```

The [guest runner](probe.py) creates a new disk and private variable file each time, verifies WIM and BCD readback, stops the guest at the deadline or on exit, and removes scratch. The [CPU control](cpu_control.py) verifies, unpacks and patches a temporary QEMU source tree, builds only the ARM system emulator, runs the same 15035 media and removes the build tree. The recorded compile took 258.7 s; guest budgets were 75 s (packaged) and 240 s (corrected). All four QEMUs exited 0. On the 2048 MiB `max` control the original recorder raced a clean guest exit at its last QMP request: wrapper exit 1, valid samples through 60 s. Its scratch was verified gone separately, and the runner now tolerates that clean QMP closure. No boot disk, variable copy, transient executable, VM process, or large build tree was retained.
