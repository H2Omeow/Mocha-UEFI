#!/usr/bin/env python3
"""In-memory negative controls for the narrow decoder; bypass file digests."""
import struct
import unittest

from verify import HERE, validate


def replace_once(data, old, new):
    if len(old) != len(new) or data.count(old) != 1:
        raise ValueError("negative control no longer identifies exactly one field")
    return data.replace(old, new, 1)


class DecoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vs = (HERE / "MochaVS.cso").read_bytes()
        cls.ps = (HERE / "MochaPS.cso").read_bytes()

    def test_stage(self):
        data = replace_once(self.ps, b"SHDR" + struct.pack("<II", 56, 0x40),
                            b"SHDR" + struct.pack("<II", 56, 0x10040))
        with self.assertRaisesRegex(ValueError, "wrong shader stage"):
            validate(data, "MochaPS")

    def test_semantic(self):
        data = replace_once(self.vs, b"SV_VertexID", b"SV_VertexIZ")
        with self.assertRaisesRegex(ValueError, "wrong shader signatures"):
            validate(data, "MochaVS")

    def test_vs_selected_x(self):
        # Change only the MOVC true immediate for i == 1, from int 3 to int 4.
        data = replace_once(self.vs, struct.pack("<II", 0x4001, 3),
                            struct.pack("<II", 0x4001, 4))
        with self.assertRaisesRegex(ValueError, "wrong clip-space position for vertex ID 1"):
            validate(data, "MochaVS")

    def test_ps_color(self):
        # Red -> green. Container, signature, declaration and opcodes stay intact.
        one = 0x3f800000
        data = replace_once(self.ps, struct.pack("<5I", 0x4002, one, 0, 0, one),
                            struct.pack("<5I", 0x4002, 0, one, 0, one))
        with self.assertRaisesRegex(ValueError, "PS did not write opaque red"):
            validate(data, "MochaPS")


if __name__ == "__main__":
    unittest.main()
