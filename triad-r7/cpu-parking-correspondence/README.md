# Which parked CPU does Windows select?

A Windows processor slot is an index, not a CPU identity. The held R7 startup code also assumes that the interrupt-controller CPU interface number is the low byte of MPIDR. We tested those assumptions separately. The runs below use host memory only. The [tablet record](<../2026-12-02-passive-pe1-run2.json>) still shows one enabled GICC and successful CPU0 work; it does not contain a CPU1-3 entry or an interface number for them.

## Held R7 entry

The [legacy check](<check.py>) executes the linked AP entry and its copied parking stub for each of CPU1-3, stopping before the first WFI. It passes the resulting trace bytes to the original C witness predicate, compiled for the host. With simulated banked interface numbers (1, 2, 3) and then (3, 1, 2), the code produces identical PARK records: it uses Aff0 as the interface number and never reads the banked GIC target. The predicate accepts both triples, but rejects a control with the CPU1 record removed. This is a limit of the predicate, not evidence that the tablet uses a rotated mapping. [Six runs and recorded rows](<receipt.json>).

## Isolated resident and Windows 15035

The [paired check](<resident_pair.py>) uses a different, [separately linked AP resident](<../cpu-handoff/README.md>) that assumes an owner has already started the core. In nine modeled entries, a matching identity or rotated descriptor reaches its private ready state after a simulated owner interrupt. With the rotated bank and the stale identity descriptor, all three cores stop after the banked-target read, before writing even the first receipt word. No board startup, interrupt delivery or cache coherence is tested.

For a separate check, the stock ARM32 HAL walks four in-memory variants of the held board's MADT. Its selector runs on the filled rows and stops **before** copying a processor context. A host check compares enabled rows with the three ready records by UID, MPIDR affinity, interface and parking page. Addresses and interface numbers below are test inputs, not physical observations.

| Input to the HAL | Paired result |
| --- | --- |
| Matching rotated interfaces and noncontiguous pages | All three secondary rows match their own ready records. |
| Stale interfaces, correct pages | All three rows select a page, but each row's interface differs from its resident's. |
| Correct interfaces, parking pages rotated among APs | All three rows select a page, but none points to its own resident's page. |
| UID 1 disabled | Slots 1 and 2 select UIDs 2 and 3. Those two rows match; there is no third secondary pair. |

[Paired results: nine entries, four tables and twenty slot selections](<resident-pair.json>). These checks do not change the publisher, build a RAM image or identify the board owner. A future four-core candidate needs evidence that the actual owner has placed each of CPU1-3 at the declared physical page with the corresponding banked interface. Final acceptance is successful Windows work bound to each of CPU0-3, not four rows or three similar traces.

## Reproduce on the host

From the Mocha project root, with the retained inputs and system Python:

```sh
/usr/bin/python3 -B triad-r7/cpu-parking-correspondence/check.py --verify
/usr/bin/python3 -B triad-r7/cpu-parking-correspondence/resident_pair.py --verify
```
