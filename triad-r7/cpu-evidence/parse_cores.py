"""Classify the bytes of one R7 CORES.TXT. No hardware/provenance decision."""
import argparse
import json
import os
import re
import stat
from pathlib import Path


WORK = "four_target_specific_workloads"
FOUR = "four_core_transcript"
ONE = "single_core_transcript"
INCOMPLETE = "incomplete_transcript"
INVALID = "out_of_contract_transcript"
INPUT_ERROR = "input_error"
MAX_BYTES = 4096  # Both complete, fixed writer forms are smaller.
PAGE = 4096
DRAM_START = 0x80000000
RESERVED_TOP = 0xF1F00000  # First byte of the board's top reservation.


class Rejection(Exception):
    def __init__(self, status, reason, line=None):
        super().__init__(reason)
        self.result = {"status": status, "reason": reason}
        if line is not None:
            self.result["line"] = line


class Records:
    """Consume complete native lines once, in order, never searching ahead."""

    def __init__(self, data):
        if len(data) > MAX_BYTES:
            raise Rejection(INVALID, "input exceeds the fixed report size limit")
        self.lines = data.split(b"\r\n")
        for n, line in enumerate(self.lines, start=1):
            # A final partial CRLF is a truncation, not a complete terminator.
            tail = line.removesuffix(b"\r") if n == len(self.lines) else line
            if not re.fullmatch(rb"[ -~]*", tail):
                raise Rejection(INVALID, "expected printable ASCII and native CRLF only", n)
        if not data.endswith(b"\r\n"):
            raise Rejection(INCOMPLETE, "missing final native CRLF", len(self.lines))
        self.lines.pop()  # Discard the split sentinel only; keep the wrapper's empty record.
        self.line = 0

    def read(self, expected):
        if self.line == len(self.lines):
            raise Rejection(INCOMPLETE, "missing " + expected, self.line + 1)
        self.line += 1
        return self.lines[self.line - 1].decode("ascii")

    def expect(self, literal):
        name = repr(literal) if literal else "the empty line before the triad trailer"
        if self.read(name) != literal:
            raise Rejection(INVALID, "expected " + name, self.line)

    def match(self, pattern, name):
        row = re.fullmatch(pattern, self.read(name))
        if row is None:
            raise Rejection(INVALID, "expected " + name, self.line)
        return row

    def end(self):
        if self.line != len(self.lines):
            raise Rejection(INVALID, "extra record after the native trailer", self.line + 1)


def _add_core(rows, masks, bit, active):
    if bit == 0 or bit & (bit - 1) or bit & ~active or bit in masks:
        raise Rejection(INVALID, "core mask must be one distinct active bit", rows.line)
    masks.append(bit)


def _add_page(rows, pages, addr):
    # R7 reserves four consecutive pages even when publishing CPU0 alone.
    if not pages and (addr % PAGE or not DRAM_START <= addr <= RESERVED_TOP - 4 * PAGE):
        raise Rejection(INVALID, "parking block unaligned or outside usable board DRAM", rows.line)
    if pages and addr != pages[0] + len(pages) * PAGE:
        raise Rejection(INVALID, "mailbox is not the R7 page for its UID", rows.line)
    pages.append(addr)


def _legacy_evidence(rows):
    rows.expect("probe=MochaCompute/2 build=15035 arch=5 mode=cores")
    arch = rows.match(r"cpu\.arch=5 active_logical=([14]) groups=1 native_count=\1",
                      "ARM32, one group and matching active/native counts of 1 or 4")
    count = int(arch[1])
    mask = (1 << count) - 1
    rows.expect(f"cpu.process_mask=0x{mask:08x} system_mask=0x{mask:08x}")

    core_masks = []
    for i in range(count):
        row = rows.match(rf"cpu\.core\[{i}\]\.group=0 mask=0x([0-9a-f]{{8}})",
                         f"Windows core record {i} in group 0")
        _add_core(rows, core_masks, int(row[1], 16), mask)
    rows.expect(f"cpu.windows_core_records={count} logical_in_records={count}")

    rows.expect(f"madt.gicc_count={count} enabled={count}")
    pages = []
    for uid in range(count):
        row = rows.match(rf"madt\.gicc\[{uid}\]\.uid={uid} flags=0x00000001 "
                         r"park_version=1 mailbox=0x([0-9a-f]{16})",
                         f"enabled R7 GICC {uid} with matching UID and parking v1")
        _add_page(rows, pages, int(row[1], 16))

    for cpu in range(count):
        rows.expect(f"cpu.schedule.request={cpu} before=0:{cpu} after=0:{cpu} "
                    "checksum=0x9c693a41 ok=1")
    rows.expect(f"cpu.scheduled_logical={count} all_windows_active=yes")
    rows.expect("probe.exit=0")
    rows.expect("")
    rows.expect("[triad] native_exit=0")
    rows.end()
    return {"status": FOUR if count == 4 else ONE, "work_evidence": "legacy_shared_checksum",
            "active_logical": count, "native_count": count, "groups": 1,
            "process_mask": mask, "system_mask": mask, "windows_core_masks": core_masks,
            "gicc_uids": list(range(count)), "gicc_mailboxes": [f"0x{a:016x}" for a in pages],
            "scheduled_cpus": list(range(count)), "probe_exit": 0, "native_exit": 0}


def _snapshot(rows):
    rows.expect("windows.native=4 native_mask=0x0000000f active=4 groups=1 process=0x0000000f system=0x0000000f")
    masks, pages = [], []
    for i in range(4):
        row = rows.match(rf"windows\.core\[{i}\] group=0 mask=0x([0-9a-f]{{8}})", f"Windows core {i}")
        _add_core(rows, masks, int(row[1], 16), 15)
    distributor = False
    for _ in range(5):
        line = rows.read("board interrupt controller")
        if line == "gicd id=0 version=2 base=0x0000000050041000 vector_base=0":
            if distributor:
                raise Rejection(INVALID, "duplicate board distributor", rows.line)
            distributor = True
            continue
        uid = len(pages)
        row = re.fullmatch(rf"gicc\[{uid}\] uid={uid} ifnum={uid} declared_mpidr=0x{uid:016x} "
                           r"flags=0x00000001 park=1 gicc_base=0x0000000050042000 mailbox=0x([0-9a-f]{16})", line)
        if row is None or uid >= 4:
            raise Rejection(INVALID, "expected the board CPU interface and declaration", rows.line)
        _add_page(rows, pages, int(row[1], 16))
    if not distributor or len(pages) != 4:
        raise Rejection(INVALID, "incomplete board controller observations", rows.line)
    return masks, pages


def _work_evidence(rows, native_exit):
    rows.expect("candidate=MochaCpuAffinity/5 build=15035 arch=5")
    masks, pages = _snapshot(rows)
    run_id = rows.match(r"work\.run=([0-9a-f]{16})", "the workload run ID")[1]
    base = int(run_id[:8], 16) ^ int(run_id[8:], 16)
    samples = []
    for cpu in range(4):
        seed = (base + cpu + 1) & 0xffffffff
        checksum = seed
        for _ in range(64):
            checksum = (1664525 * checksum + 1013904223) & 0xffffffff
        row = rows.match(rf"sample={cpu} run={run_id} before=0:{cpu} after=0:{cpu} on_target_steps=64 "
                         rf"seed=0x{seed:08x} checksum=0x{checksum:08x} "
                         rf"restore_previous=0x([0-9a-f]{{8}}) restore_replaced=0x{1 << cpu:08x}",
                         f"run-matched CPU{cpu} positions, seed, computed result and restore")
        previous = int(row[1], 16)
        if not 0 < previous <= 15:
            raise Rejection(INVALID, "invalid previous thread affinity", rows.line)
        samples.append(dict(cpu=cpu, seed=f"0x{seed:08x}", checksum=f"0x{checksum:08x}",
                            on_target_steps=64, restored_mask=previous))
    _, final_pages = _snapshot(rows)
    if pages != final_pages:
        raise Rejection(INVALID, "parking map changed during work", rows.line)
    rows.expect("candidate.result=four_target_specific_workloads")
    if rows.line < len(rows.lines) or native_exit is None:
        rows.expect("")
        rows.expect("[triad] native_exit=0")
    rows.end()
    return dict(status=WORK, run_id=run_id, active_logical=4, groups=1, native_count=4,
                process_mask=15, system_mask=15, native_mask=15, windows_core_masks=masks,
                gicc_uids=list(range(4)), gicc_mailboxes=[f"0x{page:016x}" for page in pages],
                scheduled_cpus=[s["cpu"] for s in samples], per_cpu_work=samples, native_exit=0)


def parse_cores(data: bytes, *, native_exit=None) -> dict:
    """Parse one immutable stdout stream, with a trailer or separately observed process exit."""
    if not isinstance(data, bytes):
        raise TypeError("parse_cores requires bytes, not decoded lines or fragments")
    try:
        rows = Records(data)
        if native_exit is not None and native_exit != 0:
            raise Rejection(INVALID, "the observed native process exit must be zero")
        if rows.lines[0].startswith(b"candidate="):
            return _work_evidence(rows, native_exit)
        return _legacy_evidence(rows)
    except Rejection as error:
        return error.result


def read_cores(path: Path, *, native_exit=None) -> dict:
    """Read one bounded regular file, with no traversal, discovery or log pairing."""
    path = Path(path)
    if path.name != "CORES.TXT":
        return {"status": INPUT_ERROR, "reason": "expected one file named CORES.TXT"}
    try:
        prior = path.lstat()
        if not stat.S_ISREG(prior.st_mode):
            raise Rejection(INPUT_ERROR, "expected a regular file, not a link or special file")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(prior, opened):
                raise Rejection(INPUT_ERROR, "input changed before reading")
            if opened.st_size > MAX_BYTES:
                raise Rejection(INVALID, "input exceeds the fixed report size limit")
            data = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (len(data) != opened.st_size or after.st_size != opened.st_size or
                    after.st_mtime_ns != opened.st_mtime_ns or after.st_ctime_ns != opened.st_ctime_ns):
                raise Rejection(INPUT_ERROR, "input changed while reading")
    except Rejection as error:
        return error.result
    except OSError as error:
        return {"status": INPUT_ERROR, "reason": "cannot read input", "errno": error.errno}
    return parse_cores(data, native_exit=native_exit)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("report", type=Path, metavar="CORES.TXT", help="one existing local native report")
    cli.add_argument("--native-exit", type=int, help="observed process exit for standalone candidate stdout")
    args = cli.parse_args(argv)
    result = read_cores(args.report, native_exit=args.native_exit)
    print(json.dumps(result, sort_keys=True))
    return {WORK: 0, FOUR: 1, ONE: 1}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
