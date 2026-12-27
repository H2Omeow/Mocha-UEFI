# Mocha R6 AV RAM board firmware

Parts only for the original Xiaomi Mi Pad A0101, Tegra124, previously identified as Mocha. The accepted reference transport serial was YOUR_SERIAL. This firmware does not read the tablet serial or motherboard EEPROM. Do not use on another device or a device of uncertain identity. No WIM is included; neither an OS boot nor a physical device test is claimed.

## Pack handoff

Release directory: `/var/tmp/mocha-avpe-r6-board.0LAjKvj5`. The media owner supplies an exactly 268435456-byte regular file containing an entire GPT disk and a FAT32 ESP. Neither a standalone partition nor a WIM is a pack input. Use an existing private output directory and a previously nonexistent output file. From the workspace root:

```sh
/usr/bin/python3 -B mocha-uefi/windows-desktop/touch-board/pack_winpe.py \
  --firmware-dir /var/tmp/mocha-avpe-r6-board.0LAjKvj5/parts \
  --disk "$NEW_RAW_GPT" --out "$NEW_IMG"
```

| Span | Image offset | Bytes | SHA-256 |
| --- | ---: | ---: | --- |
| Prefix | 0 | 968704 | `79bb837e62e69c07db3c6624aaf38d76683fa34f1ebca502e1be6caa042c7819` |
| RAM GPT | 968704 | 268435456 | Determined by media owner |
| Suffix | 269404160 | 112640 | `9c9b00d337244da566d82eae686737a342d84b88b881093cc0c955e43c10052d` |

Total 269516800 bytes, Android v0, page size 2048, original all-zero header ID, transport limit 645922816. This is not an AVB signature. Prefix and suffix are not standalone boot images. To check the release inventory, run `sha256sum -c SHA256SUMS` from the release directory.

## Board policy and controls

- The control reproduces the original R6 RAM prefix, suffix, DT and base AML byte-for-byte. It checks the original full RAM image SHA-256 `b89e6d015c1087e8614abe8317c105366a0b28f9cad2b7dca8bdb24157bb62fa` and compares against the frozen desktop image `c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c`. Its inputs are never overwritten.
- The desktop board recipe, unchanged speaker ASL and SDIO preparation code are joined to the original RAM/blkmap and resident R6 touch implementation. Physical block write/erase remain no-ops; the only boot target is the embedded RAM ESP. No change was made to Windows, its boot policy, signing or CI.
- Before radio preparation: require the exact A0101/dual-compatible FDT and the correct SDMMC3, disabled eMMC, disabled U-Boot SDMMC1 and its MMIO/IRQ/clock/reset resources. Check the actual Tegra HIDREV and the result of the earlier physical R6 touch probe (sealed RMI or MXT and not offline). An invalid result returns EFI_UNSUPPORTED, preventing the RAM boot and skipping radio access. This combines an embedded board description, silicon type and a physical peripheral fingerprint: it is not unique motherboard attestation. The operator must restrict any future live trial to the originally identified Mocha.
- OEM evidence is the pinned MIUI V9.2.4.0 boot DT, SHA-256 `4a274221594e83fee7a721a69e3178f5a8c1474302eb948165f2166e78661f54`: selectors 1780:1100:3:A:7 and 1845:1000:0:A:7; SDMMC1 pads/drive and SMPS8 1.8 V boot-on/always-on consumers. These are firmware provenance, not live EEPROM measurements. The radio path reuses the R6 desktop board sequencing; it does not power a generic T124 or query the radio without first establishing the accepted board context.
- On uncertain identity or if the required guard, media or touch conditions are not met, stop. An alternative is a new independent ordinary FAT/ESP image with the unmodified R6 desktop external-media stub, prepared separately and never by modifying the original card/firmware. No such secondary medium has been produced by this board task.

## Executed acceptance

| Model input | Installed namespace | WLAN power model | Installed DSDT SHA-256 |
| --- | --- | --- | --- |
| Matching board and SDMMC1 ready | CPU0, SDC3, MTCH, AUD0, SDC1, WFN1, WFN2 | 0, then 1; two 100 ms waits | `6533ce82c6e4a69b31501e3cd6976a100c2fe0ba31d033f226c672b9d4b7a499` |
| Matching board, DPD stuck | CPU0, SDC3, MTCH, AUD0 | No power transition | `ed1aa7b1f329c4bd16636b6cd4df8bb22220eb79ea17274b38e4237945e11aa5` |

The actual linked ARM publisher and libfdt produced both tables. Whole installed tables (1008/647 bytes) differ from the respective desktop tables only at the SDC3 `_CID` to `XCID` byte and the resulting checksum. Both describe MOCH0002/AUD0, 13 resource ranges including I2S1 at 0x70301000/0x68, GSI 136. Only ready describes MOCH0001/SDC1 at 0x700b0000/0x200, GSI 46, with functions 1 and 2. It is a host-preparation result, not a BCM identification, WLAN association or SDIO-card probe.

Twelve wrong model/compatible/SD resource/SoC/seal cases returned EFI_UNSUPPORTED before ACPI allocation, publication and radio preparation; zero managed radio MMIO writes. Checks also exercised the ARM resident audit, 7 SD AML cases, MTCH namespace, call order through the RAM ESP, EBS/SVAM with mapped/missing/zero-VA I2C, plus touch runtime behavior. These are Unicorn/ACPICA with explicit MMIO, EFI allocation, earlier panel outcome and delay models. No QEMU, Windows login, physical panel, real WLAN association, audio frames or sound was tested. The final platform acceptance is still open.

The pack regression used a new empty GPT/ESP and neither an old nor a new WIM. Primary and backup GPT/CRC and FAT32 were checked. Every packed byte was read back by extent and the packer refused to overwrite its result. That empty test disk and image were deleted. See the private release `parts/board-handoff.json`, `parts/verification.json`, `parts/link-inputs.json`, `provenance/blank-pack.json` and `provenance/dependencies.json`.

## Reproduce from the existing R6 workspace

Run from the workspace root. Use the vendored GCC/ACPICA tools and /usr/bin/python3 with Unicorn. Use only a fresh private tmpfs directory for build files (allow about 1.5 GiB peak); coordinate available space with media. Persistent files are in a fresh private /var/tmp directory. No device or VM command appears here.

```sh
set -eu
umask 077
b="$PWD/mocha-uefi/av-pe-r6/board"
w=$(mktemp -d /dev/shm/mocha-avpe-board.XXXXXXXX)
r=$(mktemp -d /var/tmp/mocha-avpe-r6-board.XXXXXXXX)
mkdir "$w/parts" "$w/tmp"
export TMPDIR="$w/tmp" PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$PWD/mocha-uefi/.deps/sysroot/usr/lib/python3/dist-packages"
/usr/bin/strace -f -yy -s 8192 -o "$w/link.trace" -e trace=openat,execve /usr/bin/python3 -B "$b/link_board.py" "$w" "$w/parts"
/usr/bin/strace -f -yy -s 8192 -o "$w/check.trace" -e trace=openat,execve /usr/bin/python3 -B "$b/check_board.py" "$w" "$w/parts"
/usr/bin/strace -f -yy -s 8192 -o "$w/pack.trace" -e trace=openat,execve /usr/bin/python3 -B "$b/blank_pack_test.py" "$w" "$w/parts" "$w/blank-pack.json"
/usr/bin/python3 -B "$b/archive_inputs.py" "$w" "$r"
printf "Release: %s\n" "$r"
```

Generated ARM source and final ELF/binary/object intermediates, compiler command traces, source/headers/link archives and their hashes are retained. The 256 MiB media reservation in the archived ARM intermediates contains zeroes, not an operating system. Immutable reference boot images and installed system/toolchain binaries remain external, with their hashes recorded. Unique scratch paths, trace PIDs and archive metadata are not required to reproduce the published prefix/suffix hashes.
