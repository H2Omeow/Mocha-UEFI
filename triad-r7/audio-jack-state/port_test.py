#!/usr/bin/python3 -B
"""Run with /usr/bin/python3 -B -m unittest discover -s triad-r7/audio-jack-state -p 'port_test.py'."""
import json
import struct
import unittest
from unittest.mock import patch

from jack_port import BASIC, GET, MAX_CAPACITY, JackPort

SUCCESS, OVERFLOW, TOO_SMALL, INVALID_DEVICE_REQUEST = 0, 0x80000005, 0xc0000023, 0xc0000010
LINKS = {
    'field': ('69cf582bc674a4eb300e8fc21f48067aa5fb93f8efed364f787e62a17f78d07d',
              'ef0164fc182f95382217f6844c22687f183ddb8c97ac3d111e18409d9e565671'),
    'candidate': ('e8470763ccbbde80e55ce96f5ec24150ee2fd3b3bdf30a65901baded9ef58fb4',
                  'cc36bc26e4c807fa5bb96ed50cc9374a766f0089ba1af99ee59d7489692b7260'),
}
SPEAKER = {
    1: struct.pack('<9I',36,1,3,0,7,14,1,1,1),  # stereo, other analog, internal, integrated, connected
    2: struct.pack('<4I',16,1,0,0),              # DeviceStateInfo and JackCapabilities are both zero
}


class JackPortTest(unittest.TestCase):
    def response(self, port, pin, prop, capacity, want, verb=GET):
        before = len(port.traces)
        reply = port.query(pin,prop,capacity,verb=verb)
        self.assertEqual((reply.status,reply.returned,reply.data),want)
        t = reply.trace
        self.assertEqual((len(port.traces),t['ordinal'],t['handler_entries']), (before+1,before+1,1))
        self.assertEqual(t['major_target'],port.identity['topology_object'])
        self.assertEqual(t['item_rva'],port.identity['item_rvas'][prop-1])
        self.assertEqual((t['handler_thumb_rva'],t['property_id'],t['ks_pin'],t['verb']),
                         (port.identity['handler_thumb_rva'],prop,pin,verb))
        self.assertEqual((t['instance_hex'],t['value_pointer_null'],t['valid_bytes'],t['data_hex']),
                         (struct.pack('<II',pin,0).hex(),capacity==0,len(reply.data),reply.data.hex()))
        self.assertTrue(t['guards_intact'])
        self.assertEqual(t['wave_new_stream_entries'],0)
        json.dumps(t)
        return reply

    def test_own_map_vtable_photo_public_ids_and_no_stream(self):
        for image, hashes in LINKS.items():
            with self.subTest(image=image), JackPort(image) as p:
                ident = p.identity
                self.assertEqual((ident['sys_sha256'],ident['map_sha256']),hashes)
                self.assertEqual((ident['signed'],ident['driver_version']), (image=='field','0.2.0.0'))
                self.assertEqual(ident['physical_connection'],[['Wave',1,'Topology',0]])
                self.assertEqual(ident['registered'],['Topology','Wave'])
                self.assertEqual([(x['photo_topology'],x['public_local_id'],x['ks_pin']) for x in ident['topology_pins']],
                                 [(1,65536,0),(1,65537,1)])
                self.assertEqual(ident['get_description_entries'],2)
                self.assertEqual(ident['get_description_thumb_rva'], '0x27f1' if image=='field' else '0x2871')
                self.assertEqual(ident['wave_new_stream_thumb_rva'], '0x2861' if image=='field' else '0x28e1')
                self.assertEqual((ident['jack_set'],ident['item_flags'],ident['handler_thumb_rva']),
                                 ('4509f757-2d46-4637-8e62-ce7db944f57b',[0x201,0x201],'0x2211'))
                self.assertEqual((p.traces,p.new_stream_entries),([],0))
                json.dumps(ident)
            self.assertTrue(p.closed)
            self.assertEqual(p.new_stream_entries,0)

    def test_speaker_get_size_short_exact_and_oversized(self):
        for image in LINKS:
            with self.subTest(image=image), JackPort(image) as p:
                for prop, expected in SPEAKER.items():
                    n = len(expected)
                    probe = self.response(p,1,prop,0,(OVERFLOW,n,b''))
                    self.response(p,1,prop,n-1,(TOO_SMALL,n,b''))
                    fill = self.response(p,1,prop,probe.returned,(SUCCESS,n,expected))
                    self.response(p,1,prop,MAX_CAPACITY,(SUCCESS,n,expected))
                    if prop == 2:
                        _, count, state, caps = struct.unpack('<4I',fill.data)
                        self.assertEqual((count,state,caps & 1,caps & 2),(1,0,0,0))

    def test_bridge_get_never_has_valid_bytes(self):
        for image in LINKS:
            with self.subTest(image=image), JackPort(image) as p:
                for prop, expected in SPEAKER.items():
                    # A successful prior fill must not leak into a subsequent error.
                    self.response(p,1,prop,len(expected),(SUCCESS,len(expected),expected))
                    for n in (0,len(expected)-1,len(expected),41):
                        self.response(p,0,prop,n,(INVALID_DEVICE_REQUEST,n,b''))

    def test_basic_support_size_negotiation_and_false_bridge_advertisement(self):
        flags = struct.pack('<I',0x201)
        desc = struct.pack('<10I',0x201,40,*([0]*8))
        for image in LINKS:
            with self.subTest(image=image), JackPort(image) as p:
                for prop in (1,2):
                    for pin in (0,1):
                        for n, normal in ((0,(OVERFLOW,4,b'')),(3,(TOO_SMALL,4,b'')),(4,(0,4,flags)),
                                          (39,(0,4,flags)),(40,(0,40,desc)),(44,(0,40,desc))):
                            want = (INVALID_DEVICE_REQUEST,n,b'') if pin==0 and image=='candidate' else normal
                            self.response(p,pin,prop,n,want,BASIC)

    def test_outside_read_only_contract_is_not_dispatched(self):
        with JackPort('candidate') as p:
            for bad in ((65536,1,0,GET), (65537,1,0,GET), (-1,1,0,GET), (1,3,4,GET),
                        (1,1,-1,GET), (1,2,MAX_CAPACITY+1,GET), (1,1,4,2), (1,1,True,GET)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    p.query(*bad[:3],verb=bad[3])
            self.assertEqual(p.traces,[])
        p.close()  # idempotent; no calls after release
        with self.assertRaisesRegex(ValueError,'closed'):
            p.query(1,1,0)

    def test_missing_entry_wrong_object_and_invalid_count_are_detected(self):
        with JackPort('candidate') as p:
            # Negative harness controls only; neither the PE nor a live device is modified.
            with patch.object(p._r,'call',return_value=SUCCESS):
                with self.assertRaisesRegex(ValueError,'did not observe exactly'):
                    p.query(1,1,36)
            with patch.dict(p._r.ports['Topology'],mini=p._r.ports['Wave']['mini']):
                with self.assertRaisesRegex(ValueError,'not the same started Topology'):
                    p.query(1,1,36)
            call = p._r.call
            def wrong_count(pc, req):
                status = call(pc,req)
                p._r.w(req+28,32)  # claim fewer than the 36 genuinely written bytes
                return status
            with patch.object(p._r,'call',side_effect=wrong_count):
                with self.assertRaisesRegex(ValueError,'actual output writes disagree'):
                    p.query(1,1,36)
            self.assertEqual(p.traces,[])
            self.response(p,1,1,36,(SUCCESS,36,SPEAKER[1]))


if __name__ == '__main__':
    unittest.main()
