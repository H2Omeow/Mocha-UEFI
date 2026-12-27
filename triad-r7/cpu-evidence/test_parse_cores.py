"""Host-only synthetic byte fixtures. Neither fixture is a captured device log."""
import contextlib
import io
import itertools
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import parse_cores as parser


# Literal examples derived independently from the C writers. The addresses are invented.
FOUR = """probe=MochaCompute/2 build=15035 arch=5 mode=cores
cpu.arch=5 active_logical=4 groups=1 native_count=4
cpu.process_mask=0x0000000f system_mask=0x0000000f
cpu.core[0].group=0 mask=0x00000001
cpu.core[1].group=0 mask=0x00000002
cpu.core[2].group=0 mask=0x00000004
cpu.core[3].group=0 mask=0x00000008
cpu.windows_core_records=4 logical_in_records=4
madt.gicc_count=4 enabled=4
madt.gicc[0].uid=0 flags=0x00000001 park_version=1 mailbox=0x00000000a2480000
madt.gicc[1].uid=1 flags=0x00000001 park_version=1 mailbox=0x00000000a2481000
madt.gicc[2].uid=2 flags=0x00000001 park_version=1 mailbox=0x00000000a2482000
madt.gicc[3].uid=3 flags=0x00000001 park_version=1 mailbox=0x00000000a2483000
cpu.schedule.request=0 before=0:0 after=0:0 checksum=0x9c693a41 ok=1
cpu.schedule.request=1 before=0:1 after=0:1 checksum=0x9c693a41 ok=1
cpu.schedule.request=2 before=0:2 after=0:2 checksum=0x9c693a41 ok=1
cpu.schedule.request=3 before=0:3 after=0:3 checksum=0x9c693a41 ok=1
cpu.scheduled_logical=4 all_windows_active=yes
probe.exit=0

[triad] native_exit=0""".split("\n")

ONE = """probe=MochaCompute/2 build=15035 arch=5 mode=cores
cpu.arch=5 active_logical=1 groups=1 native_count=1
cpu.process_mask=0x00000001 system_mask=0x00000001
cpu.core[0].group=0 mask=0x00000001
cpu.windows_core_records=1 logical_in_records=1
madt.gicc_count=1 enabled=1
madt.gicc[0].uid=0 flags=0x00000001 park_version=1 mailbox=0x000000008acf0000
cpu.schedule.request=0 before=0:0 after=0:0 checksum=0x9c693a41 ok=1
cpu.scheduled_logical=1 all_windows_active=yes
probe.exit=0

[triad] native_exit=0""".split("\n")


def pack(rows):
    return ("\r\n".join(rows) + "\r\n").encode("ascii")


def with_pages(rows, base):
    rows = rows.copy()
    for uid, i in enumerate(i for i, row in enumerate(rows) if " mailbox=" in row):
        rows[i] = rows[i].split(" mailbox=")[0] + f" mailbox=0x{base + 4096 * uid:016x}"
    return rows


class TranscriptTests(unittest.TestCase):
    def reject(self, data):
        result = parser.parse_cores(data)
        self.assertIn(result["status"], (parser.INVALID, parser.INCOMPLETE), result)
        self.assertTrue(result["reason"])
        self.assertLessEqual(result.keys(), {"status", "reason", "line"})

    def mutate(self, line, old, bad_values, rows=FOUR):
        self.assertIn(old, rows[line])
        for value in bad_values:
            with self.subTest(line=line + 1, old=old, value=value):
                changed = rows.copy()
                changed[line] = changed[line].replace(old, value, 1)
                self.reject(pack(changed))

    def test_complete_shapes_and_windows_enumeration_order(self):
        for rows, n, status in ((FOUR, 4, parser.FOUR), (ONE, 1, parser.ONE)):
            result = parser.parse_cores(pack(rows))
            self.assertEqual(result["status"], status)
            self.assertEqual(result["active_logical"], n)
            self.assertEqual(result["gicc_uids"], list(range(n)))
            self.assertEqual(result["scheduled_cpus"], list(range(n)))
            self.assertEqual((result["probe_exit"], result["native_exit"]), (0, 0))
        for perm in itertools.permutations((1, 2, 4, 8)):
            rows = FOUR.copy()
            rows[3:7] = [f"cpu.core[{i}].group=0 mask=0x{bit:08x}" for i, bit in enumerate(perm)]
            result = parser.parse_cores(pack(rows))
            self.assertEqual(result["status"], parser.FOUR)
            self.assertEqual(result["windows_core_masks"], list(perm))

    def test_dynamic_parking_base_and_block_limits(self):
        for rows, status in ((FOUR, parser.FOUR), (ONE, parser.ONE)):
            for base in (0x80800000, 0xb73c1000, 0xf1efc000):
                record = parser.parse_cores(pack(with_pages(rows, base)))
                self.assertEqual(record["status"], status)
                self.assertEqual(record["gicc_mailboxes"][0], f"0x{base:016x}")
            for base in (0, 0x1000, 0x7ffff000, 0xa2480001, 0xf1efd000, 0xf1f00000,
                         0xfffff000, 0x100000000, 0x1a2480000, 0xfffffffffffff000):
                with self.subTest(base=base):
                    self.reject(pack(with_pages(rows, base)))

    def test_every_truncated_prefix_and_split_suffix(self):
        for data in map(pack, (FOUR, ONE)):
            for cut in range(len(data)):
                self.assertEqual(parser.parse_cores(data[:cut])["status"], parser.INCOMPLETE, cut)
                self.reject(data[cut + 1:])

    def test_drop_duplicate_swap_and_inject_at_every_row(self):
        for rows in (FOUR, ONE):
            for i in range(len(rows)):
                with self.subTest(i=i):
                    self.reject(pack(rows[:i] + rows[i + 1:]))
                    self.reject(pack(rows[:i] + [rows[i]] + rows[i:]))
                    self.reject(pack(rows[:i] + ["unknown=1"] + rows[i:]))
                    if i:
                        self.reject(pack(rows[:i-1] + [rows[i], rows[i-1]] + rows[i+1:]))
            self.reject(pack(rows + ["unknown=1"]))

    def test_identity_counts_and_both_affinity_masks(self):
        self.mutate(0, "MochaCompute/2", ["MochaCompute/1", "MochaCompute/20"])
        self.mutate(0, "15035", ["15036", "015035"])
        self.mutate(0, "arch=5", ["arch=0", "arch=9", "arch=12"])
        self.mutate(0, "cores", ["inventory", "draw", "CORES", "cores "])
        self.mutate(1, "arch=5", ["arch=0", "arch=9", "arch=12"])
        for key in ("active_logical", "native_count"):
            self.mutate(1, key + "=4", [key + "=" + n for n in ("0", "1", "2", "3", "5", "04")])
        self.mutate(1, "groups=1", ["groups=0", "groups=2"])
        for key in ("process_mask", "system_mask"):
            self.mutate(2, key + "=0x0000000f",
                        [key + "=" + m for m in ("0x00000000", "0x00000005", "0x0000001f", "0xf", "0x0000000F")])
        self.mutate(1, "native_count=1", ["native_count=4"], ONE)
        self.mutate(2, "system_mask=0x00000001", ["system_mask=0x0000000f"], ONE)

    def test_windows_topology_madt_and_scheduling_are_independent(self):
        self.mutate(4, "[1]", ["[0]", "[4]", "[01]"])
        self.mutate(4, "group=0", ["group=1"])
        self.mutate(4, "00000002", ["00000000", "00000001", "00000003", "00000010", "ffffffff"])
        self.mutate(7, "records=4", ["records=1", "records=3"])
        self.mutate(7, "logical_in_records=4", ["logical_in_records=1", "logical_in_records=8"])
        self.mutate(8, "count=4", ["count=0", "count=1", "count=3", "count=5"])
        self.mutate(8, "enabled=4", ["enabled=0", "enabled=1", "enabled=3", "enabled=5"])
        self.mutate(10, "[1]", ["[0]", "[4]"])
        self.mutate(10, "uid=1", ["uid=0", "uid=2", "uid=4"])
        self.mutate(10, "flags=0x00000001", ["flags=0x00000000", "flags=0x00000002", "flags=0x00000003"])
        self.mutate(10, "park_version=1", ["park_version=0", "park_version=2"])
        self.mutate(10, "0x00000000a2481000", ["0x00000000a2480000", "0x00000000a2481800", "0x00000000a2485000",
                                               "0x00000001a2481000", "0xa2481000"])
        self.mutate(14, "request=1", ["request=0", "request=4", "request=01"])
        for sample in ("before", "after"):
            self.mutate(14, sample + "=0:1", [sample + "=0:0", sample + "=1:1"])
        self.mutate(14, "0x9c693a41", ["0x9c693a40", "0x9C693A41"])
        self.mutate(14, "ok=1", ["ok=0", "ok=yes"])
        self.mutate(17, "logical=4", ["logical=1", "logical=3", "logical=5"])
        self.mutate(17, "=yes", ["=no", "=1"])
        self.reject(pack(FOUR[:8] + ONE[5:7] + FOUR[13:]))
        self.reject(pack(ONE[:5] + FOUR[8:13] + ONE[7:]))

    def test_exit_statuses_and_report_boundaries(self):
        for rows in (ONE, FOUR):
            for rc in ("1", "2", "3", "4", "64", "124", "259", "4294967295", "NA", "", "00"):
                probe, native = "probe.exit=" + rc, "[triad] native_exit=" + rc
                self.reject(pack(rows[:-3] + [probe] + rows[-2:]))
                self.reject(pack(rows[:-1] + [native]))
                self.reject(pack(rows[:-3] + [probe, "", native]))
            for trailer in ("CORES: native_exit=0", "native_exit=0", "[triad] native_exit=0 ",
                            "[Enter: more | 0 Enter: menu]", "[End of report]"):
                self.reject(pack(rows[:-1] + [trailer]))
            self.reject(pack(rows + [""]))
            self.reject(pack(["[CORES]"] + rows))
            self.reject(pack(rows).replace(b"probe.exit=0\r\n\r\n", b"probe.exit=0\r\n"))
        for left, right in itertools.product((ONE, FOUR), repeat=2):
            self.reject(pack(left) + pack(right))

    def test_error_rows_and_foreign_modes_never_supplement_evidence(self):
        for fault in ("cpu.core_query_error=122", "madt.unavailable=5 size=0", "madt.error=allocation",
                      "madt.error=unreadable_or_malformed", "cpu.schedule=not_suitable", "cpu.pin_error[0]=5",
                      "cpu.restore_error=5", "inventory.cpu=0 display=0", "CORES: wait_result=258",
                      "target=not_ARM32_Windows_10_15035", "gpu.render=yes"):
            self.reject(pack(FOUR[:8] + [fault] + FOUR[8:]))
        # An older one-core inventory is not an exercise. No photo was transcribed.
        self.reject(pack([ONE[0].replace("cores", "inventory")] + ONE[1:7] + ONE[-3:]))
        self.reject(pack(FOUR[13:]))  # Good schedule rows alone.
        self.reject(pack(FOUR[:13] + FOUR[-3:]))  # MADT and both exits alone.

    def test_encoding_controls_and_size(self):
        data = pack(FOUR)
        for bad in (b"\xef\xbb\xbf" + data, data.decode("ascii").encode("utf-16"), data.replace(b"\r\n", b"\n"),
                    data.replace(b"\r\n", b"\r"), data.replace(b"\r\n", b"\r\r\n"),
                    data.replace(b" ", b"\t", 1), data.replace(b" ", b"  ", 1), data + b"\x00",
                    data + b"x", b"x" * (parser.MAX_BYTES + 1)):
            self.reject(bad)
        with self.assertRaises(TypeError):
            parser.parse_cores([data[:5], data[5:]])


class FileTests(unittest.TestCase):
    def test_single_file_interface_and_exit_codes(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as d:
            path = Path(d) / "CORES.TXT"
            for rows, status, rc in ((FOUR, parser.FOUR, 1), (ONE, parser.ONE, 1), (FOUR[:-1], parser.INCOMPLETE, 2)):
                data = pack(rows)
                path.write_bytes(data)
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(parser.main([str(path)]), rc)
                self.assertEqual(json.loads(stdout.getvalue())["status"], status)
                self.assertEqual(path.read_bytes(), data)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                parser.main([str(path), str(path)])
            self.assertEqual(e.exception.code, 2)

    def test_no_discovery_or_special_input(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as d:
            path = Path(d) / "CORES.TXT"
            other = Path(d) / "SESSION.TXT"
            other.write_bytes(pack(FOUR))
            self.assertEqual(parser.read_cores(path)["status"], parser.INPUT_ERROR)
            self.assertEqual(parser.read_cores(other)["status"], parser.INPUT_ERROR)
            path.mkdir()
            self.assertEqual(parser.read_cores(path)["status"], parser.INPUT_ERROR)
            path.rmdir()
            path.write_bytes(b"x" * (parser.MAX_BYTES + 1))
            self.assertEqual(parser.read_cores(path)["status"], parser.INVALID)
            path.unlink()
            if os.name == "posix":
                path.symlink_to(other)
                self.assertEqual(parser.read_cores(path)["status"], parser.INPUT_ERROR)
                path.unlink()
                os.mkfifo(path)
                with patch.object(os, "open", side_effect=AssertionError("opened FIFO")):
                    self.assertEqual(parser.read_cores(path)["status"], parser.INPUT_ERROR)


if __name__ == "__main__":
    unittest.main()
