# R6 Wi-Fi checker: per-instance PnP details

Standalone source variant of the frozen ARM32 15035 `WIFICHECK.EXE`, in the same repository. No driver, image or field-GUI change is required to build this file. The original PE does not include this variant: the added lines cannot be recovered from an old run. This is an observer, not a repair.

## Additional stdout

For every present device instance whose hardware ID exactly matches the existing host/F1/F2 check, the variant makes one best-effort write to stdout. No instance IDs, GUIDs, SSIDs, BSSIDs, network addresses, or keys are included. A role can be absent or can appear multiple times. Do not infer uniqueness from an earlier matching line; use the legacy count lines. Synthetic example (not a board result):

```text
PNP F1 flags=0x00000400 problem=10 status=0xc0000001
```

- Role: `HOST`, `F1` or `F2`. Flags are the raw 32-bit CM status flags in lowercase hexadecimal; problem is the unsigned decimal CM problem number. If the CM call failed, both are `NA`, even if the caller buffer contains nonzero data.
- `status` is the independent `DEVPKEY_Device_ProblemStatus` property, not a Win32 error or a CM code. A value requires a successful read with type `DEVPROP_TYPE_NTSTATUS` and exactly four bytes; otherwise `status=NA`. An observed `0x00000000` differs from `NA`. A CM failure does not invalidate a properly returned property, and a nonzero property does not change the verdict.
- The binding gate's actual CM sample is reused. If a class/service mismatch prevented the original CM call, an observational call is made only after the original result is fixed. The property is a separate read, not an atomic pair with CM and not a driver-stage traceback. The helper preserves the caller's last-error and does not modify the original stdout failure gate.
- Original outputs, verdict line and exit-code rules remain in force. A write failure confined to the optional record cannot turn a legacy result into a new result. Preserve the full tool stdout when available, not just the last GUI line. No new result is written to storage by this code.

## Reproduce offline

From the `mocha-uefi` repository root, with the existing pinned SDK, 15035 PE archive, LLVM tools, wimlib, pefile and Unicorn test dependencies:

```sh
TMPDIR=/dev/shm /usr/bin/python3 -B av-pe-r6/wifi-details/build.py
TMPDIR=/dev/shm /usr/bin/python3 -B av-pe-r6/wifi-details/test.py
```

Both independent link passes build under `/dev/shm`. Persistent results are restricted to this directory: `WIFICHECK.EXE`, `build.json` and `tests.json`. Build target is ARMNT Thumb/PE32 console, 14,336 bytes, SHA-256 `4351623ae6db440c529f38aada7be9bc69fe0b60d281c0de2bf2cf18c278eff7`. No static dependency on the optional property export or WLAN API was added. The build script uses this directory's own checker sources; the differential test reads the original executable and receipt without writing there.

37 paired entry-point fixtures executed both linked binaries with the same modeled system APIs; every original stdout byte (after removing the additional lines) and exit code matched. Coverage includes CM failure, bad class/service, optional export unavailable, absent/wrong-size/wrong-type property, zero and `0xffffffff` values, duplicate exact IDs, missing/nonmatching IDs, multiple problems and failed stdout. The 18 original negative cases plus 12 route-peer and 15 echo-parser cases also passed. No simulated end-to-end PASS, VM, physical device, firmware or RF test.
