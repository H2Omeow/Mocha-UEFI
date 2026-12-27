#!/usr/bin/env python3
"""Replay both ZIP members; by default compare fresh results to the checked-in report."""
import sys
sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
import platform
import tempfile
import pefile
import unicorn
from inputs import HERE, PREVIOUS, ROOT, load, digest
from scenarios import execute

REPORT = HERE / 'report.json'


def build():
    with tempfile.TemporaryDirectory(dir=HERE, prefix='work-') as td:
        work = Path(td)
        images, f2_abi, f1_abi, original, identity = load(work)
        cases = execute(images, f2_abi, f1_abi, original, work)
    summaries = {}
    for name, c in cases.items():
        qs = c['requests']
        summaries[name] = {
            'f1_internal_irps': len(qs), 'f1_completions': c['f1_entry_hits']['complete'],
            'f2_registered_dispatch_hits': c['f2_invocations']['F2Control'],
            'f2_lower_commands_during_handoffs': sum(q['f2_lower_commands'] for q in qs),
            'f2_cmd53_during_handoffs': sum(len(q['cmd53']) for q in qs),
            'ndis_indications': c['f1_kernel_ddis'].get('NdisMIndicateReceiveNetBufferLists', 0),
            'in_use_after_close': sum(c['unreleased'].values()),
        }
    # Hash the code actually used, not a package copy of a previous run's output.
    code = [HERE / n for n in ('run.py', 'inputs.py', 'boundary.py', 'scenarios.py')]
    code += [PREVIOUS / n for n in ('image.py', 'layout.py', 'machine.py', 'sd_bus.py', 'caller.py')]
    code += [ROOT / n for n in ('wifi-ndis/model.py', 'wifi/build_paths.py')]
    return {
        'schema': 'mocha/r6/f1-f2-signed-integration/v1', 'passed': True,
        'target': identity['target'], 'inputs': identity,
        'runtime': {'python': platform.python_version(), 'unicorn': unicorn.__version__, 'pefile': pefile.__version__},
        'replay_source_sha256': {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in code},
        'method': {
            'execution': 'Two Unicorn Thumb CPUs at their respective preferred PE bases. Both map the exact same host-backed F1 kernel data and stack; no request or payload marshaling.',
            'f1': 'Reuse original Model loader, approved link map, allocator and call; no original internal function hooks. Signed F1 opens and pairs the device, installs transport and receive callbacks, and builds the IRP in its own code.',
            'f2': 'Reuse f2-signed-replay Machine/Caller lifecycle and Card SD boundary. F2 entry and Add register the public interface and internal default sequential-queue callback. The model routes the F1-built IRP to that pointer; Caller.request/control are not used.',
            'os': 'I/O manager consumes the next IRP stack location, WDF wraps that same IRP. Immediate completion with STATUS_PENDING is modeled. Signed F1 completion must signal its event; F1 then waits, reads IoStatus and frees its IRP.',
            'sd': 'Model F1 backplane window and interrupt read/write-one-to-clear, and F2 synthetic CCCR/CIS/FIFO, R5 and transfer Information. Validate actual guest command descriptors, MDLs and byte/block mode.',
            'evidence': 'Per-IRP F1 changed fields use the preceding executed instruction (zero-to-zero writes are not inferred). F2 guest stores give distinct output bytes and writer PCs; host SD writes target only the private lower bounce buffer. Callback/return RVAs carry Thumb bit; instruction/store RVAs do not.',
            'seeding': 'After real F1 discovery/open and F2 enable: seed post-association/authorized station and FullMAC credit, synthetic SD core, MAC/BSSID and channel. Attach callbacks with signed StaCallbacks; all application and FIFO bytes are fixed synthetic fixtures.',
        },
        'not_tested': [
            'No real device, VM, Windows loader, live NDIS/KMDF/SD stack, RF, original card or firmware execution, boot, association, key exchange, or network traffic.',
            'No F1 DriverEntry/miniport registration, NDIS send-work scheduling, live NdisMSendNetBufferListsComplete, IRQ delivery/timer, system power races, user-mode interface, or station reinitialization.',
            'Serial synchronous fixtures only; late completion, cancellation races/timeouts, resource starvation, multiple adapters and suspend/resume are not claims of this run.',
            'The observed referenced resources exclude opaque framework/fixture handles and the monotonic model arena. A released card retaining an IOEx bit is not evidence of physical disable.',
            'No signing, signature verification, catalog/INF changes, vulnerability research or malformed request generation. Identity is by exact ZIP/SYS hashes and approved member evidence, not installation/trust acceptance.',
        ],
        'summary': {'case_count': len(cases), 'f1_internal_irps': sum(x['f1_internal_irps'] for x in summaries.values()), 'cases': summaries},
        'cases': cases,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group()
    group.add_argument('--check', action='store_true', help='rerun and byte-compare report.json (default)')
    group.add_argument('--write-report', action='store_true', help="rerun and replace this directory's report.json only")
    args = ap.parse_args()
    if not __debug__:
        ap.error('run without -O: the original F1 Model uses assertions')
    report = build()
    blob = (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()
    if args.write_report:
        REPORT.write_bytes(blob)
        mode = 'wrote'
    elif not REPORT.is_file() or REPORT.read_bytes() != blob:
        raise SystemExit('All path assertions passed, but report.json is missing or differs from this run. Verify input/runtime/replay hashes before regenerating.')
    else:
        mode = 'matched'
    print(f"PASS: {report['summary']['case_count']} cases, {report['summary']['f1_internal_irps']} signed F1 internal IRPs; {mode} report.json SHA-256 {digest(blob)}")


if __name__ == '__main__':
    main()
