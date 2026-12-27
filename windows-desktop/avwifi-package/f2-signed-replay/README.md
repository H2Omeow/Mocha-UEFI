# Mocha R6 Wi-Fi F2: post-signing Thumb replay

**Result: 57/57 functional scenarios passed (15 positive, 42 negative).** Each scenario boots a fresh copy of the signed F2 PE. The archived [machine report](report.json) was reproduced byte-for-byte by a second complete run. This is evidence about the packaged F2 driver under a modeled bus, not a Windows installation or a radio test.

## Reproduce

From the workspace that contains the Mocha checkout:

```sh
cd mocha-uefi/windows-desktop/avwifi-package/f2-signed-replay
/usr/bin/python3 -B replay.py --check  # rerun and compare; does not change report.json
/usr/bin/python3 -B replay.py          # regenerate report.json after all checks pass
```

Use the staged tools and headers in this checkout: Python 3.12.3 with Unicorn 2.1.4, pefile 2023.2.7 and cryptography 41.0.7; clang 18.1.3, WDK 10.0.17763.0, KMDF 1.21 and osslsigncode 2.8. No downloads, VM, hardware or installed driver are used. Verification and ABI scratch files stay in this directory. A missing input, identity, ABI or expectation mismatch results in a nonzero exit; a failed generation does not replace the saved report.

## What ran

- Input: [original update ZIP](../../../build/windows-avwifi-15035-r6-delta/r6-avwifi-8e2ed51f-r1/Mocha-R6-AVWiFi-Update.zip), SHA-256 `c301e89bcdd83d74a3930d90c8d9315dd1cd55b9ce45a1a7757cd5e79b8e4886`. All 25 ZIP members are CRC-checked and hashed. The exact ZIP entry `drivers/f2/MochaSdio.sys` (0.2.0.2, 17,904 bytes, SHA-256 `d9b4b170ddf1778ae52db381bf1279eb6967327abd88be5a095f08ddd87a852e`) is the only PE executed. Neither F1 nor the rollback SYS is substituted.
- The candidate INF's version and hardware ID, candidate/rollback manifest hashes, and approved source-header identity are checked. Embedded SYS signature, signed CAT, and SYS/INF catalog membership are verified against the packaged development leaf at 2017-03-01 20:00 UTC, without installing the certificate or changing policy. This is not a statement of Microsoft production trust.
- [Layout probe](layout.py) compiles only constants, offsets and sizes from the approved F2/WDK headers for Thumb Windows. Internal IOCTL `0x222017` uses a 540-byte METHOD_NEITHER request; public `0x226000` returns an 84-byte, 21-field snapshot. [Loader](machine.py) follows callbacks registered by the real PE entry and Add. [Lower bus](sd_bus.py) handles SD requests from the linked SDK, not F2 operations. The real signed SD completion callback copies the I/O status block and signals the modeled event.
- [Cases](cases.py) check identify/parent, both accepted CIS profiles, Prepare and D0 failures, public/internal dispatch separation, length/mode/cancel gates, and enable/disable. Synthetic FIFO payloads are checked in both directions at 4, 64, 512, 1,024 and 32,768 bytes, including the CMD53 count-zero encoding for a 512-byte transfer, byte/block modes, address, direction, increment, exact payload and guard bytes. Faults include allocation, lower I/O failure/removal, R5 errors and short transfers. Failed RX leaves the caller buffer unchanged. A separate lifecycle enables, transmits, receives, disables, exits D0 and releases on one instance. A 3,000-ms virtual timeout checks rollback preserves sibling enable bits.

## Evidence and limits

| Measured across setup, exercise and teardown | Count |
| --- | ---: |
| Thumb instructions executed in the signed image | 1,615,529 |
| WDF requests completed (84 internal + 11 public) | 95 |
| CMD52 / CMD53 submitted | 4,364 / 19 |
| TX success / failed after submission | 6 / 2 (35,396 successful bytes) |
| RX success / failed after submission | 6 / 5 (34,884 successful bytes) |
| Signed SD completion invocations (including property requests) | 4,537 |

The [report](report.json) records per-case statuses, F2 results, output bytes or payload hashes, commands, virtual delays, callback RVAs, and totals. A successful WDF completion can carry a failed F2 operation; the counts distinguish these. Pre-submission rejections are not CMD53 transfers. Replay report SHA-256: `dfa4381f282db7c53b5f3bfc760f885ab1f5d449cee32292cfa285af05e71b9c`.

ExitD0, D0 reentry, Release, post-stop rejection with no bus access, and a lower device-removed status were exercised. No surprise-removal callback was registered. Physical hot-unplug, in-flight PnP races, unload, real interrupts/DMA/firmware, NDIS and over-the-air traffic remain untested. Framework scheduling, SD register state, delays, and FIFO data are models.
