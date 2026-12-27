"""chip.py of wifi-start-fix for the chip with an access point."""
import ctypes as C, hashlib, struct, subprocess, sys
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path('<workspace>/mocha-uefi'); HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'triad-r7/wifi-start-fix'))
import chip                                                                       # noqa: E402
PASSWORD, NAME, LOG = b'mocha-test-only', b'Mocha test 2.4', 6000
PMK = hashlib.pbkdf2_hmac('sha1', PASSWORD, NAME, 4096, 32)
chip.HERE = HERE
chip.COUNT += 'joins short_values handshakes wrong_code keys early sent arps leases pings names blank late_clock looked4 found4 looked6 found6'.split()
chip.RULES.update({16: 'not joined', 17: 'other elements', 18: 'other key'})
AP = {1: 'join: network {a}, result {b}', 2: 'join answered', 3: 'message 1 sent', 4: 'message 2: info {a:#06x}, code right {b}', 5: 'message 3 sent', 6: 'message 4: info {a:#06x}, code right {b}',
      7: 'pairwise key {a} set right, counter given {b}', 8: 'group key {a} set right, counter given {b}', 9: 'frame {a:#010x}, {b} bytes', 10: 'address asked, kind {a}, to all {b}', 11: 'ping of {a} bytes answered',
      12: 'left from state {a}, why {b}', 13: 'command {name} refused, {signed}', 14: 'frame too early: {a:#06x}, {b} bytes', 15: 'gave up at message {a}, reason {b}', 16: 'looks for the tablet, IPv{a}; found so far {b}', 17: 'tablet answers, IPv{a}'}
plain_decode, plain_defines = chip.decode, chip.defines
def decode(count, journal):
    count = count.ljust(4 * len(chip.COUNT), b'\0')
    values, lines = plain_decode(count, journal)
    for i, line in enumerate(lines):
        what, a, b, c = struct.unpack_from('<4I', journal, 16 * i)
        if what >> 24 == 7: line[1] = 'AP ' + AP[a].format(a=b, b=c, name=struct.pack('<I', b).decode('ascii', 'replace'), signed=c - (c >> 31 << 32))
    return values, lines
chip.decode = decode
chip.defines = lambda code: [*plain_defines(code), '-DAP_PMK={' + ','.join(map(str, PMK)) + '}', *EXTRA]
EXTRA = []
chip.Host.counters = lambda self: decode(C.string_at(self.lib.model_count(), 4 * len(chip.COUNT)), C.string_at(self.lib.model_journal(), LOG * 16))
