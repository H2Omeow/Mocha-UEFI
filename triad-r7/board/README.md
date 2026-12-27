# Optional R7 RAM firmware: CPU, GPU, speaker (no Wi-Fi)

Board firmware parts for the original Xiaomi Mi Pad A0101 / Tegra124 Mocha. Use the corrected plain R7 as A and these optional parts as B, with the same 256 MiB GPT in both. No Windows files, drivers, full disk or bootable image are produced here.

## Handoff

[Published layout](../../build/windows-triad-r7/board/layout.json), [acceptance record](../../build/windows-triad-r7/board/verification.json) and [SHA-256 inventory](../../build/windows-triad-r7/board/SHA256SUMS). The exterior uses the existing packer format; a prefix or suffix by itself is not bootable.

| Extent | Image offset | Bytes | SHA-256 |
| --- | ---: | ---: | --- |
| Prefix | 0 | 972800 | `823f70a2f49b2e5795fbd1c22a217670f4d06c8f665919cecb0bfd2e3c7d0205` |
| GPT (supplied separately) | 972800 | 268435456 | determined by media owner |
| Suffix | 269408256 | 112640 | `c3ac4b7a033f27b27b3ca65023e10fda7c0f430180fac733871feafe0dda38d2` |

The packed length is 269520896 bytes (2048-byte Android v0 page); the known transport size limit is 645922816 bytes. ARM link starts at `0x80a00000`. The early 256 KiB stack ends at `0x80aec980`, below the media span `[0x80aed000, 0x90aed000)`. The loaded kernel plus DT ends at `0x90b0828d`, below the top reservation at `0xf1f00000`. These are static bounds, not proof of a boot.

## What changed

[build.py](build.py) first reproduces the corrected R7 binary, symbol map, DT and both exteriors. It then links the same objects except for the ACPI publisher: append the exact 227-byte [R6 AUD0 scope](../../audio-speaker/AUD0.asl) to the base DSDT and use the unmodified [R6 board guard](../../av-pe-r6/board/board_guard.h) instead of the generic board match. No WLAN AML or preparation code is added. The guard checks the exact model and compatibles, SDMMC3 enabled, eMMC disabled, disabled SDMMC1 and its resource identity, real Tegra124 HIDREV and an earlier sealed, online RMI or MXT touch result. Unsupported boards stop before publishing ACPI. This is a board filter, not authentication.

- Both DSDT branches retain CPU0, SD3 and resident touch. Fallback goes from 420 to 647 bytes; its complete DSDT equals the [frozen R6 RAM no-radio result](../../av-pe-r6/board/README.md#executed-acceptance). With all three genuine AP witnesses the DSDT goes from 514 to 741 bytes and adds CPU1-3. Matching control/candidate MADT, FADT, GTDT and MOCH0016 GPU SSDT are byte-identical under the same host fixture. The relocated GPU table pointer and corresponding root checksums are expected.
- AUD0/MOCH0002 is declarative: 13 exact R6 windows, including CAR limited to 0x500, APBDMA CH0 only and I2S at 0x70301000/0x68; GSI 136. No firmware audio MMIO writes, new register owners, unmute sequence or forced ready flags. The existing sink driver remains responsible for resource/clock/busy checks, amplifier sequencing and mute. Its [prior 29 synthetic driver cases](../../build/windows-avwifi-15035-r6-delta/signed-replay/speaker-armnt.json) are provenance, not newly executed audio tests.
- The linked AP writer and reader use 4096-byte pages. Three records, not a partial count, are required within 500 ms. Failure retains CPU0 and one matching GICC. GPU keeps both resource windows and GSIs 189/190; it describes the device, not a graphics driver. The DT is unchanged: CPU/memory/GPU/PLLX thermal channels poll at 1000 ms, without explicit trip children. No thermal cutoff is claimed.
- Only the physical SD3 controller is required; boot is from the RAM blkmap ESP. The physical block write/erase wrappers still return zero blocks. eMMC and SDMMC1 remain disabled. There is no physical card boot or disk servicing in this wrapper.

## Verification and reproduction

The fresh link passed both [ACPI/ELF checks](checks.py) and [native AP/table](host_gates.py) and [board guard](guard_checks.py) fixtures: both runtime table layouts and checksums, 33 AP witness cases, two accepted and 16 rejected board configurations, same 4040 defined symbol names, and unchanged AP reset/parking bytes. These fixtures run selected production C on the host with synthetic inputs. No firmware, VM, Windows image or physical device was run. Boot, physical AP count, actual temperatures, GPU acceleration, endpoint enumeration and audible stereo remain unverified.

Rebuild from the workspace root with host cc, Python 3 and the existing pinned Mocha source/build dependencies. The destination must not exist. Omit `--keep-work` to discard private link intermediates. The default output is intentionally not overwritten.

```sh
python3 -B mocha-uefi/triad-r7/board/build.py --out /var/tmp/triad-r7-new-parts --keep-work /var/tmp/triad-r7-new-link
(cd mocha-uefi/build/windows-triad-r7/board && sha256sum --check --strict SHA256SUMS)
```
