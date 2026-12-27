#!/usr/bin/python3 -B
"""Independent controls for the held jack executor; provider supplies KS replies only."""
import struct
import unittest
from typing import NamedTuple

from jack_host import JackHost


class Reply(NamedTuple):
    status: int
    returned: int
    data: bytes = b''


class Port:
    def __init__(self):
        self.entries = {1: [bytes(range(28)), bytes(range(28, 56))],
                        2: [bytes(range(8)), bytes(range(8, 16))]}
        self.calls = []
        self.probe_status, self.fill_status = 0x80000005, 0

    def query(self, pin, prop, cap, *, verb):
        self.calls.append((pin, prop, cap, verb))
        data = b''.join(self.entries[prop])
        n = 8 + len(data)
        if cap:
            return Reply(self.fill_status, n, b'' if self.fill_status else
                         struct.pack('<II', n, len(self.entries[prop])) + data)
        return Reply(self.probe_status, n)


class JackHostTests(unittest.TestCase):
    def setUp(self):
        self.port = Port()
        self.host = JackHost(self.port.query)
        self.addCleanup(self.host.close)

    def test_exact_records_count_and_range_per_interface(self):
        for p, stride, get_rva, count_rva in [(1, 28, '0xf170', '0xf1b0'), (2, 8, '0xe660', '0x40840')]:
            with self.subTest(prop=p):
                expected = list(self.port.entries[p])
                act = self.host.activate(p)
                self.assertEqual((act.hresult, act.data, act.trace['getter_entered']), (0, None, False))
                self.assertEqual(act.trace['part_calls'], ['GetLocalId', 'GetGlobalId', 'GetTopologyObject'])
                self.assertEqual(self.port.calls[-2:], [(1,p,0,1), (1,p,8+stride*2,1)])
                size, data = act.trace['io']
                self.assertEqual((size['ntstatus'], size['win32_error'], size['bytes_returned']),
                                 (0x80000005, 234, 8+stride*2))
                self.assertEqual((data['ntstatus'], data['bytes_returned']), (0, 8+stride*2))
                self.assertEqual(bytes.fromhex(size['request_hex']),
                                 bytes.fromhex('57f70945462d37468e62ce7db944f57b') + struct.pack('<4I',p,1,1,0))
                count = self.host.count(p)
                self.assertEqual((count.hresult, count.data, count.count, count.trace['rvas'], count.trace['io']),
                                 (0, None, 2, [count_rva], []))
                start = len(self.port.calls)
                self.port.entries[p][:] = [bytes([0xee])*stride]
                for i in range(2):
                    got = self.host.get(p, i)
                    self.assertEqual((got.hresult, got.data, got.trace['rvas'], got.trace['io']),
                                     (0, expected[i], [get_rva], []))
                bad = self.host.get(p, 2)
                self.assertEqual((bad.hresult, bad.data, bad.trace['getter_entered']), (0x80070057, None, True))
                self.assertEqual(len(self.port.calls), start)
                # A new object of the same IID cannot reuse the old list.
                self.assertEqual(self.host.activate(p).hresult, 0)
                self.assertEqual(self.host.count(p).count, 1)
                self.assertEqual(self.host.get(p).data, bytes([0xee])*stride)
                self.assertEqual(len(self.port.calls), start+2)
                self.assertEqual(self.host.release(p), 0)

    def test_zero_elements_and_recognition_of_zero_record(self):
        self.port.entries[2] = []
        x = self.host.get(2)
        self.assertEqual((x.hresult, x.data, x.trace['initializer_hresult'], x.trace['getter_entered']),
                         (0x80070057, None, 0, True))
        self.assertEqual((self.host.count(2).count, len(self.port.calls)), (0, 2))
        self.port.entries[2] = [bytes(8)]
        self.assertEqual(self.host.release(2), 0)
        x = self.host.get(2)
        self.assertEqual((x.hresult, x.data, x.trace['getter_entered']), (0, bytes(8), True))

    def test_unavailable_size_no_getter_or_data_then_retry(self):
        self.port.probe_status = 0xc0000010  # STATUS_INVALID_DEVICE_REQUEST
        for p in (1,2):
            x = self.host.get(p)
            self.assertEqual((x.hresult, x.data, x.trace['initializer_hresult'], x.trace['getter_entered']),
                             (0x80070001, None, 0x80070001, False))
            self.assertEqual([(i['phase'],i['win32_error'],i['bytes_returned']) for i in x.trace['io']],
                             [('size',1,0)])  # severe failure does not publish callback ValueSize
        self.port.probe_status = 0x80000005
        self.assertEqual(self.host.get(1).data, self.port.entries[1][0])

    def test_failed_data_releases_allocation_and_keeps_other_interface(self):
        self.assertEqual(self.host.activate(1).hresult, 0)
        self.port.fill_status = 0xc00000bb  # STATUS_NOT_SUPPORTED
        x = self.host.count(2)
        self.assertEqual((x.hresult, x.count, x.trace['initializer_hresult'], x.trace['count_entered']),
                         (0x80070032, None, 0x80070032, False))
        self.assertEqual((x.trace['io'][-1]['win32_error'], x.trace['io'][-1]['bytes_returned']), (50,0))
        self.assertEqual(x.trace['io'][-1]['phase'], 'data')
        self.assertIn('0x2feda', x.trace['rvas'])  # real failed-fill free
        self.assertEqual((self.host.count(1).count,self.host.get(1).data), (2,self.port.entries[1][0]))
        self.port.fill_status = 0
        self.assertEqual(self.host.get(2).data, self.port.entries[2][0])

    def test_local_id_and_pinned_image_guards(self):
        with self.assertRaisesRegex(ValueError, 'low word'):
            JackHost(self.port.query, pin=0, local_id=0x10001)
        with self.assertRaisesRegex(AssertionError, 'SHA256'):
            JackHost(self.port.query, mm=b'not the pinned image')
        bridge = JackHost(self.port.query, pin=0, local_id=0x10000)
        self.addCleanup(bridge.close)
        x = bridge.get(2)
        self.assertEqual([i['pin'] for i in x.trace['io']], [0, 0])
        self.assertIn('0x21ea4', x.trace['rvas'])
        self.assertEqual(self.port.calls, [(0,2,0,1),(0,2,24,1)])

    def test_zero_byte_size_aborts_initialization(self):
        h = JackHost(lambda *args, **kw: Reply(0,0))
        self.addCleanup(h.close)
        x = h.get(1)
        self.assertEqual((x.hresult,x.data,x.trace['getter_entered']), (0x80004005,None,False))
        self.assertEqual([i['phase'] for i in x.trace['io']], ['size'])
        self.assertIn('0x2fec2', x.trace['rvas'])


if __name__ == '__main__':
    unittest.main()
