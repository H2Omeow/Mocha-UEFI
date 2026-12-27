#!/usr/bin/env python3
"""Exercise the actual F1 ARMNT miniport as an NDIS 6.30 Native Wi-Fi caller."""
import sys
sys.dont_write_bytecode = True

import argparse
from hashlib import sha256
import hmac
from importlib.metadata import version
import json
import struct
from pathlib import Path
import tempfile
from armnt import HANDLE, MODEL_MAC, Miniport, model, p32, u32
from wdk_abi import OUT, PACKAGE, ROOT, load

AP, SSID = model.AP, model.SSID
REMOTE = bytes.fromhex('0a2132435465')
VENDOR = bytes.fromhex('dd0602112271a9c4')
SNAP = bytes.fromhex('aaaa03000000')


def require(value, message):
    if not value:
        raise AssertionError(message)


def key_pdu(info, nonce, data=b'', kck=None):
    # WPA2 EAPOL-Key with a fixed replay counter; the test owns the supplicant and authenticator fixtures.
    body = struct.pack('>BHHQ', 2, info, 16, 7) + nonce + bytes(16 + 8 + 8 + 16) + struct.pack('>H', len(data)) + data
    pdu = bytearray(struct.pack('>BBH', 2, 3, len(body)) + body)
    if kck is not None:
        pdu[81:97] = hmac.digest(kck, pdu, 'sha1')[:16]
    return bytes(pdu)


class Net:
    def __init__(self, m):
        self.m, self.k = m, m.k
        self.request_id = 0x11000
        self.oid_count = 0
        self.checks = []
        self.evidence = {}

    def record(self, name):
        self.checks.append(name)

    def structure(self, name, headed=False, **fields):
        buf = bytearray(self.k[name])
        if headed:
            struct.pack_into('<BBH', buf, 0, self.k['NDIS_OBJECT_TYPE_DEFAULT'], 1, len(buf))
        for field, val in fields.items():
            off = self.k[name + '.' + field]
            data = p32(val) if isinstance(val, int) else val
            buf[off:off + len(data)] = data
        return buf

    def field(self, buf, name, field, fmt='I'):
        return struct.unpack_from('<' + fmt, buf, self.k[name + '.' + field])[0]

    def oid(self, name, data=b'', out=0, method='set', want='SUCCESS', port=0):
        m, k = self.m, self.k
        self.request_id += 1
        self.oid_count += 1
        types = {'set': 'NdisRequestSetInformation', 'query': 'NdisRequestQueryInformation', 'method': 'NdisRequestMethod'}
        request = self.structure('NDIS_OID_REQUEST', RequestType=k[types[method]], PortNumber=port, RequestId=self.request_id)
        struct.pack_into('<BBH', request, 0, k['NDIS_OBJECT_TYPE_OID_REQUEST'], 1, k['NDIS_SIZEOF_OID_REQUEST_REVISION_1'])
        length = max(len(data), out)
        canary = b'\xc4' * 16
        buf = m.alloc(length + len(canary), bytes(data).ljust(length, b'\0') + canary)
        base = k['NDIS_OID_REQUEST.DATA.QUERY_INFORMATION']
        words = [k['OID_' + name], buf, out if method == 'query' else len(data)]
        if method == 'method':
            words.append(out)
        struct.pack_into('<' + 'I' * len(words), request, base, *words)
        ptr = m.alloc(len(request), request)
        before = len(m.completed)
        status = m.start(m.handlers['OidRequestHandler'], [m.adapter, ptr])
        if status == k['NDIS_STATUS_PENDING']:
            m.pump()
            require(len(m.completed) == before + 1 and m.completed[-1][0] == ptr, f'{name} completion identity')
            status = m.completed[-1][1]
        else:
            require(port != 0 and len(m.completed) == before, f'{name} did not pend')
        accepted = (want,) if isinstance(want, str) else want
        require(status in {k['NDIS_STATUS_' + s] for s in accepted}, f'{name} {method} returned {status:#010x}, expected {want}')
        self.last_status = status
        require(m.read(buf + length, 16) == canary, f'{name} wrote beyond buffer')
        result = m.read(ptr + base, 32)
        if method == 'method':
            written, read, needed = struct.unpack_from('<III', result, 20)
        else:
            used, needed = struct.unpack_from('<II', result, 12)
            written, read = (used, 0) if method == 'query' else (0, used)
        require(written <= out and read <= len(data), f'{name} returned invalid byte counts')
        return m.read(buf, written), needed, read

    def query(self, name, n):
        return self.oid(name, out=n, method='query')[0]

    def enum_bss(self, n, want='SUCCESS'):
        return self.oid('DOT11_ENUM_BSS_LIST', self.structure('DOT11_BYTE_ARRAY', True), n, 'method', want)

    def scan_input(self, scan_type='active', phy=(), bssid=AP, directed=True, forced=False):
        t = 'DOT11_SCAN_REQUEST_V2'
        hdr = self.structure(t, dot11BSSType=self.k['dot11_BSS_type_infrastructure'], dot11BSSID=bssid,
                             dot11ScanType=self.k['dot11_scan_type_' + scan_type] | (self.k['dot11_scan_type_forced'] if forced else 0),
                             uNumOfdot11SSIDs=int(directed))
        ssid = self.structure('DOT11_SSID', uSSIDLength=len(SSID), ucSSID=SSID)
        names = (phy,) if isinstance(phy, str) else phy
        ssid = ssid if directed else b''
        struct.pack_into('<I', hdr, self.k[t + '.uNumOfPhyTypeInfos'], len(names))
        struct.pack_into('<I', hdr, self.k[t + '.uPhyTypeInfosOffset'], len(ssid))
        scan = hdr[:self.k[t + '.ucBuffer']] + ssid
        t = 'DOT11_PHY_TYPE_INFO'
        for name in names:
            scan += self.structure(t, dot11PhyType=self.k['dot11_phy_type_' + name])[:self.k[t + '.ucChannelListBuffer']]
        return scan

    def event(self, name, index=-1):
        code, rid, data = self.m.events[index]
        require(code == self.k['NDIS_STATUS_' + name], f'indication {code:#x}, expected {name}')
        return rid, data

    def counted(self, t, name, entries, count=1):
        hdr = self.structure(t, True)
        struct.pack_into('<II', hdr, self.k['DOT11_SSID_LIST.uNumOfEntries'], count, count)
        return hdr[:self.k[t + '.' + name]] + entries

    def list_oid(self, name, t, field, entries, want='SUCCESS'):
        data = self.counted(t, field, entries)
        _, _, consumed = self.oid(name, data, want=want)
        if want == 'SUCCESS':
            require(consumed == len(data), f'{name} BytesRead')

    def port(self, open_, peer=AP, want='SUCCESS'):
        self.oid('DOT11_PORT_STATE_NOTIFICATION', self.structure('DOT11_PORT_STATE_NOTIFICATION', True,
                                                                 PeerMac=peer, bOpen=bytes([open_])), want=want)

    def key(self, pairwise=True, remove=False, peer=AP, want='SUCCESS'):
        c = self.m.card
        ccmp = self.structure('DOT11_KEY_ALGO_CCMP', ucIV48Counter=c.pn, ulCCMPKeyLength=16)
        ccmp = b'' if remove else ccmp[:self.k['DOT11_KEY_ALGO_CCMP.ucCCMPKey']] + c.keybytes
        tail = dict(AlgorithmId=self.k['DOT11_CIPHER_ALGO_CCMP'], bDelete=bytes([remove]), usKeyLength=struct.pack('<H', len(ccmp)))
        if pairwise:
            t = 'DOT11_CIPHER_KEY_MAPPING_KEY_VALUE'
            hdr = self.structure(t, Direction=self.k['DOT11_DIR_BOTH'], PeerMacAddr=peer, **tail)
            value = hdr[:self.k[t + '.ucKey']] + ccmp
            hdr = self.structure('DOT11_BYTE_ARRAY', True, uNumOfBytes=len(value), uTotalNumOfBytes=len(value))
            data = hdr[:self.k['DOT11_BYTE_ARRAY.ucBuffer']] + value
            oid = 'DOT11_CIPHER_KEY_MAPPING_KEY'
        else:
            t = 'DOT11_CIPHER_DEFAULT_KEY_VALUE'
            hdr = self.structure(t, True, uKeyIndex=1, **tail)
            data = hdr[:self.k[t + '.ucKey']] + ccmp
            oid = 'DOT11_CIPHER_DEFAULT_KEY'
        count = len(c.keys)
        self.oid(oid, data, want=want)
        if want != 'SUCCESS':
            require(len(c.keys) == count, 'rejected key reached firmware')
            return
        require(len(c.keys) == count + 1, 'missing firmware key')
        key = c.keys[-1]
        require(len(key) == 164 and u32(key, 0)[0] == (0 if pairwise else 1), 'key index')
        require(key[156:162] == (peer if pairwise else bytes(6)), 'firmware key destination')
        if remove:
            require(u32(key, 4)[0] == 0 and not any(key[8:24]), 'key deletion')
        else:
            require(u32(key, 4)[0] == 16 and key[8:24] == c.keybytes and u32(key, 112)[0] == 4, 'firmware CCMP key')
            require(key[140:146] == c.pn[2:] + c.pn[:2] and u32(key, 132)[0] == 1, 'firmware receive sequence')

    def send(self, eth, *, qos=False, bssid=AP, source=None, split=None, want='SUCCESS'):
        m = self.m
        wlan = bytes([0x88 if qos else 8, 1, 0, 0]) + bssid + (source or eth[6:12]) + eth[:6] + b'\x40\x12'
        wlan += (b'\3\0' if qos else b'') + SNAP + eth[12:]
        # Nonzero MDL offset checks NET_BUFFER_DATA_LENGTH/offset, independently of the converter.
        off = 5
        head = b'\xd1' * off + wlan[:split]
        mdl = m.mdi(m.alloc(len(head), head), len(head))
        if split is not None:
            tail = wlan[split:]
            m.put32(mdl + self.k['MDL.Next'], m.mdi(m.alloc(len(tail), tail), len(tail)))
        nbl = m.nbl(mdl, off, len(wlan))
        count, sent = len(m.tx), len(m.card.net)
        m.start(m.handlers['SendNetBufferListsHandler'], [m.adapter, nbl, 0, 0])
        m.pump()
        require(m.tx[count:] == [(nbl, self.k['NDIS_STATUS_' + want])], f'TX NBL completion {m.tx[count:]} != {want}')
        require(m.card.net[sent:] == ([eth] if want == 'SUCCESS' else []), 'firmware BDC TX bytes')

    def receive(self, eth, accepted, seq=None, protected=None):
        m, k = self.m, self.k
        start = len(m.rx)
        m.card.ethernet(eth, protected)
        m.pump()
        require(len(m.rx) == start + int(accepted), f'RX {eth[:14].hex()} accepted={accepted}')
        if accepted:
            self.check_rx(eth, *m.rx[-1], seq=seq)

    def receive_after_read_error(self, eth, seq):
        # The F2 header read fails once after the card sent its 64 bytes. The linked backend aborts F2, terminates
        # the frame and sends a NAK; the next service reads the frame again. No fault and no status indication.
        m = self.m
        start, events, log = len(m.rx), len(m.events), len(m.card.buslog)
        m.card.fail_f2.append((lambda frame, offset, n: frame is not None and not offset and n == 64 and frame[5] & 15 == 2, True, -1))
        m.card.ethernet(eth)
        m.pump()
        require(len(m.rx) == start and m.card.buslog[log:] == ['read error', 'abort', 'terminate', 'nak'], f'RX read error steps {m.card.buslog[log:]}')
        m.pump()
        require(len(m.rx) == start + 1 and len(m.events) == events and not m.card.fail_f2, 'frame read again after NAKHANDLED')
        self.check_rx(eth, *m.rx[-1], seq=seq)

    def send_after_write_error(self, eth):
        # F2 write errors through the linked backend: F2 abort and write frame terminate, no fault and no status
        # indication. Ordinary Data is not written again: its NBL fails and the next one is sent. A command frame
        # is written again: the group key OID completes after one more write.
        m = self.m
        events, log, keys = len(m.events), len(m.card.buslog), len(m.card.keys)
        recover = ['write error', 'abort', 'terminate write']
        m.card.fail_tx.append((lambda msg: msg[5] & 15 == 2, False, -1))
        self.send(eth, want='FAILURE')
        require(m.card.buslog[log:] == recover and not m.card.fail_tx, f'TX write error steps {m.card.buslog[log:]}')
        self.send(eth)
        m.card.fail_tx.append((lambda msg: msg[5] & 15 == 0, False, -1))
        self.key(pairwise=False)
        require(m.card.buslog[log:] == recover * 2 and not m.card.fail_tx and len(m.card.keys) == keys + 1, f'command write error steps {m.card.buslog[log:]}')
        require(len(m.events) == events, 'write errors indicated a status')

    def check_rx(self, eth, frame, ctx, seq=None):
        seqfield = struct.unpack_from('<H', frame, 22)[0]
        require(not seqfield & 15 and (seq is None or seqfield >> 4 == seq % 4096), '802.11 RX sequence')
        expected = b'\x08\x02\0\0' + eth[:6] + AP + eth[6:12] + frame[22:24] + SNAP + eth[12:]
        require(frame == expected, 'FromDS address/SNAP/payload conversion')
        t = 'DOT11_EXTSTA_RECV_CONTEXT'
        require(struct.unpack_from('<BBH', ctx) == (self.k['NDIS_OBJECT_TYPE_DEFAULT'], 1, self.k[t]), 'RX context header')
        require(self.field(ctx, t, 'uPhyId') == 1 and self.field(ctx, t, 'uChCenterFrequency') == 5180000 and
                self.field(ctx, t, 'lRSSI', 'i') == -55 and self.field(ctx, t, 'usNumberOfMPDUsReceived', 'H') == 1, 'RX PHY metadata')

    def boot(self):
        m, k = self.m, self.k
        assert m.card.mac == MODEL_MAC
        for name in ('DOT11_CURRENT_ADDRESS', 'DOT11_PERMANENT_ADDRESS'):
            require(self.query(name, 6) == MODEL_MAC, name)
        general = m.attributes[k['NDIS_OBJECT_TYPE_MINIPORT_ADAPTER_GENERAL_ATTRIBUTES']]
        t = 'NDIS_MINIPORT_ADAPTER_GENERAL_ATTRIBUTES'
        for field in ('CurrentMacAddress', 'PermanentMacAddress'):
            require(general[k[t + '.' + field]:][:6] == MODEL_MAC, f'general {field}')
        for field, val in [('MediaType', 'NdisMediumNative802_11'), ('PhysicalMediumType', 'NdisPhysicalMediumNative802_11'), ('IfType', 'IF_TYPE_IEEE80211')]:
            require(self.field(general, t, field, 'H' if field == 'IfType' else 'I') == k[val], field)
        t = 'NDIS_MINIPORT_ADAPTER_NATIVE_802_11_ATTRIBUTES'
        native = m.attributes[k['NDIS_OBJECT_TYPE_MINIPORT_ADAPTER_NATIVE_802_11_ATTRIBUTES']]
        require(self.field(native, t, 'OpModeCapability') == k['DOT11_OPERATION_MODE_EXTENSIBLE_STATION'], 'ExtSTA capability')
        stock = ROOT / 'build/windows-avwifi-15035/wifi/stock'
        fw = (stock / 'fw_bcmdhd.bin').read_bytes()
        nv = (stock / 'nvram-reference.bin').read_bytes()
        patched = nv.replace(b'00:90:4c:16:70:01', MODEL_MAC.hex(':').encode())
        require(patched != nv and m.card.ram[-len(nv):] == patched and m.card.ram[:len(fw)] == fw, 'embedded firmware and calibrated MAC')
        self.evidence.update(station_mac=MODEL_MAC.hex(':'), bssid=AP.hex(':'), remote_msdu_peer=REMOTE.hex(':'),
                             firmware_sha256=sha256(fw).hexdigest(), firmware_loaded_bytes=len(fw))
        self.oid('DOT11_CURRENT_ADDRESS', out=6, method='query', port=1, want='INVALID_PORT')
        self.oid('DOT11_CURRENT_PACKET_FILTER', p32(k['DOT11_PACKET_TYPE_DIRECTED_DATA'] | k['DOT11_PACKET_TYPE_BROADCAST_DATA']))
        self.record('NDIS 6.30 registration and real worker boot, F1 address in attributes/OIDs/cur_etheraddr/stock NVRAM')

    def scan(self):
        m, k = self.m, self.k
        require(self.query('GEN_MEDIA_CONNECT_STATUS', 4) == p32(k['NdisMediaStateDisconnected']), 'initial media status')
        before = len(m.events)
        t = 'DOT11_PHY_TYPE_INFO'
        param_offset = k['DOT11_SCAN_REQUEST_V2.ucBuffer'] + k['DOT11_SSID']
        invalid = self.scan_input(phy='erp')
        invalid[param_offset + k[t + '.bUseParameters']] = 1
        commands = len(m.card.scan_requests)
        self.oid('DOT11_SCAN_REQUEST', invalid, want='NOT_SUPPORTED')
        malformed = self.scan_input(phy='erp')[:-1]
        self.oid('DOT11_SCAN_REQUEST', malformed, want='INVALID_DATA')
        require(len(m.card.scan_requests) == commands and len(m.events) == before, 'unsupported or truncated PHY request reached firmware')
        self.oid('DOT11_SCAN_REQUEST', self.scan_input())
        rid = self.request_id
        require(('escan', 263) in m.card.commands and m.card.scanid != 0, 'directed escan reached firmware')
        self.oid('DOT11_SCAN_REQUEST', self.scan_input(), want='MEDIA_BUSY')
        require(len(m.events) == before, 'scan completed before card result')
        m.card.notify(69, 0, body=struct.pack('<IIHH', 12, 1, m.card.scanid + 1, 0))
        m.pump()
        require(len(m.events) == before, 'stale escan generation completed scan')
        m.card.scan_report()
        m.pump()
        require(len(m.events) == before + 1 and self.event('DOT11_SCAN_CONFIRM') == (rid, p32(0)), 'scan confirmation/status/request ID')
        small, needed, _ = self.enum_bss(k['DOT11_BYTE_ARRAY'], 'BUFFER_OVERFLOW')
        require(self.field(small, 'DOT11_BYTE_ARRAY', 'uNumOfBytes') == 0, 'partial BSS entry')
        out, _, _ = self.enum_bss(needed)
        base = k['DOT11_BYTE_ARRAY.ucBuffer']
        item = out[base:]
        t = 'DOT11_BSS_ENTRY'
        require(len(out) == needed and self.field(out, 'DOT11_BYTE_ARRAY', 'uTotalNumOfBytes') == len(item), 'BSS list sizes')
        require(item[k[t + '.dot11BSSID']:][:6] == AP and item[k[t + '.ucBuffer']:] == model.BSS_IE, 'BSSID or complete IEs')
        require(self.field(item, t, 'uPhyId') == 1 and self.field(item, t, 'PhySpecificInfo.uChCenterFrequency') == 5180000 and
                self.field(item, t, 'lRSSI', 'i') == -55 and self.field(item, t, 'usBeaconPeriod', 'H') == 100 and
                self.field(item, t, 'usCapabilityInformation', 'H') == 0x411, '5 GHz BSS metadata')
        require(self.field(item, t, 'ullTimestamp', 'Q') == 0 and self.field(item, t, 'ullHostTimestamp', 'Q') > 0, 'v109 timestamp provenance')
        self.evidence.update(scan_request_id=rid, returned_ie_hex=model.BSS_IE.hex(), scan_channel=36, frequency_khz=5180000)
        self.record('directed scan, stale scan generation, overlapping scan rejection, matched completion ID, short/full BSS enumeration')

    def bss_cache(self):
        k = self.k
        out, _, _ = self.enum_bss(4096)
        pos, entries = k['DOT11_BYTE_ARRAY.ucBuffer'], {}
        require(pos + self.field(out, 'DOT11_BYTE_ARRAY', 'uNumOfBytes') == len(out), 'BSS byte count')
        t = 'DOT11_BSS_ENTRY'
        while pos < len(out):
            item = out[pos:]
            n = k[t + '.ucBuffer'] + self.field(item, t, 'uBufferLength')
            require(n <= len(item), 'truncated BSS entry')
            mac = item[k[t + '.dot11BSSID']:][:6]
            require(mac not in entries, 'duplicate cached BSSID')
            entries[mac] = dict(phy=self.field(item, t, 'uPhyId'), frequency_khz=self.field(item, t, 'PhySpecificInfo.uChCenterFrequency'),
                                rssi=self.field(item, t, 'lRSSI', 'i'), host_timestamp=self.field(item, t, 'ullHostTimestamp', 'Q'))
            pos += n
        return entries

    def request_scan(self, phys, directed=True, want='SUCCESS', scan_type='active', forced=False):
        self.oid('DOT11_SCAN_REQUEST', self.scan_input(scan_type, phys, bytes([255]) * 6, directed, forced), want=want)
        return self.request_id

    def finish_scan(self, request_id):
        self.m.card.scan_complete()
        self.m.pump()
        require(self.event('DOT11_SCAN_CONFIRM') == (request_id, p32(0)), 'scan completion ID or status')
        return self.bss_cache()

    def restricted_scan(self):
        m, card = self.m, self.m.card
        two, five = bytes.fromhex('027039241100'), AP
        data = self.evidence['scan_scope'] = dict(firmware_ioctl_version=2)
        faults = []
        # All three forms select both bands. Firmware owns the regulatory-global default.
        for name, phys, directed in [('no_phy', (), False), ('any', ('any',), True), ('both', ('erp', 'ofdm'), True)]:
            self.oid('DOT11_FLUSH_BSS_LIST')
            count = len(card.scan_requests)
            rid = self.request_scan(phys, directed)
            require(len(card.scan_requests) == count + 1, f'{name} global escan missing')
            req = card.scan_requests[-1]
            require(req['chanspecs'] == () and req['ssid'] == (SSID if directed else b''), f'{name} global escan layout')
            card.report_bss(two, 6)
            card.report_bss(five, 36)
            cache = self.finish_scan(rid)
            require(set(cache) == {two, five} and cache[two]['phy'] == 0 and cache[five]['phy'] == 1, f'{name} global cache')
            data[name] = dict(chanspec_count=0, ssid_count=int(directed), frequencies_khz=[v['frequency_khz'] for v in cache.values()])
        # The regulatory domain changes between successive scans; duplicate channels are deliberate.
        for band, allowed, foreign, local_ch, wrong_ch, withheld, legal, chanspecs in [
                ('erp', two, five, 6, 36, 13, [1, 6, 11, 36, 44, 149, 6], [0x1001, 0x1006, 0x100b]),
                ('ofdm', five, two, 36, 6, 44, [1, 11, 36, 149, 36], [0xd024, 0xd095])]:
            card.valid_channels = legal
            previous = self.bss_cache()
            card.ms += 50
            count, queries, indications = len(card.scan_requests), len(card.regulatory_queries), len(m.events)
            rid = self.request_scan(band)
            require(len(card.scan_requests) == count + 1, f'{band} scan missing on populated legal band')
            req = card.scan_requests[-1]
            require(req['ssid'] == SSID, f'{band} directed SSID position after the aligned channel vector')
            bad = bytes.fromhex('02a539aa3301')
            good = bytes.fromhex('02a539bb3302')
            forbidden = bytes.fromhex('02a539cc3303')
            conflict = bytes.fromhex('02a539dd3304')
            wrong_name = bytes.fromhex('02a539ee3305')
            stale = bytes.fromhex('02a539ff3306')
            card.report_bss(foreign, wrong_ch, -18)
            card.report_bss(bad, wrong_ch, -21)
            card.report_bss(forbidden, withheld, -22)
            card.report_bss(conflict, local_ch, -23, spec=0xd024 if band == 'erp' else 0x1006)
            card.report_bss(wrong_name, local_ch, -24, ssid=b'neighbor')
            card.report_bss(stale, local_ch, -25, scan_id=(req['sync_id'] - 1) & 65535)
            card.report_bss(allowed, local_ch, -40)
            card.report_bss(good, local_ch, -47)
            m.pump()
            require(len(m.events) == indications, f'{band} scan completed on partial result')
            during = self.bss_cache()
            after = self.finish_scan(rid)
            query_ids = card.regulatory_queries[queries:]
            # WLC_GET_VERSION may be cached across the second successful scan.
            if 217 not in query_ids or query_ids.count(217) != 1 or 1 not in card.regulatory_queries or card.regulatory_queries.index(1) > card.regulatory_queries.index(217):
                faults.append(f'{band}: expected version and per-scan lawful channel query, observed {query_ids}')
            if list(req['chanspecs']) != chanspecs:
                faults.append(f'{band}: wire chanspecs {list(req["chanspecs"])} != current legal 20 MHz {chanspecs}')
            if during != previous:
                faults.append(f'{band}: partial observation replaced the last successful scan view')
            if set(after) != {allowed, good} or after.get(allowed, {}).get('rssi') != -40 or after.get(good, {}).get('rssi') != -47:
                faults.append(f'{band}: completed scan leaked stale, wrong-band/channel/SSID/generation, or lost current observations')
            data[band] = dict(legal_channels=legal, queries=query_ids, wire_chanspecs=list(req['chanspecs']), directed_ssid=req['ssid'].decode(),
                              previous_view_preserved_during_scan=during == previous,
                              previous_foreign=previous.get(foreign), completed_foreign=after.get(foreign), foreign_new_returned=bad in after,
                              same_band_illegal_returned=forbidden in after, conflicting_control_returned=conflict in after,
                              wrong_ssid_returned=wrong_name in after, stale_generation_returned=stale in after,
                              completed_bss={mac.hex(':'): v for mac, v in after.items()})
            if band == 'erp':
                # The configured 5 GHz candidate was genuinely found by the previous full scan.
                count = card.commands.count((26, 2))
                self.connect(fail=True)
                require(card.commands.count((26, 2)) == count + 1, 'unscanned previous candidate lost after successful ERP scan')
                data['hidden_five_ghz_candidate_joined'] = True

        previous = self.bss_cache()
        raw_options = [('empty_band', [36, 44], None, None), ('empty_list', [], None, None),
                       ('query_failure', [1, 6, 36], 217, None), ('short_reply', [6], None, b'\0\0'),
                       ('bad_count', [6], None, p32(2) + p32(6)), ('oversize_count', [6], None, p32(65)),
                       ('invalid_channel', [6], None, p32(1) + p32(256))]
        for name, legal, refuse, raw in raw_options:
            card.valid_channels, card.refused_cmd, card.valid_reply = legal, refuse, raw
            count, query_start, indications = len(card.scan_requests), len(card.regulatory_queries), len(m.events)
            rid = self.request_scan('erp', want=('SUCCESS', 'FAILURE', 'NOT_SUPPORTED', 'INVALID_DATA'))
            oid_status = self.last_status
            submitted = len(card.scan_requests) != count
            if submitted:
                card.scan_complete()
                m.pump()
            completion = None
            if len(m.events) != indications:
                event_id, result = self.event('DOT11_SCAN_CONFIRM')
                require(event_id == rid and len(m.events) == indications + 1, f'{name} failed scan request ID or duplicate completion')
                completion = u32(result)[0]
            during = self.bss_cache()
            data[name] = dict(legal_channels=legal, queries=card.regulatory_queries[query_start:],
                              raw_reply_hex=raw.hex() if raw is not None else None, oid_status=oid_status,
                              submitted_escan=submitted, scan_completion=completion, previous_view_preserved=during == previous)
            if submitted or (oid_status == 0 and not completion) or during != previous:
                faults.append(f'{name}: broadened scan, returned success, or replaced last successful view')
        card.refused_cmd, card.valid_reply = None, None
        card.valid_channels = [6]
        rid = self.request_scan('erp')
        card.report_bss(two, 6)
        recovered = self.finish_scan(rid)
        require(two in recovered, 'no recovery after malformed or denied domain queries')
        self.oid('DOT11_FLUSH_BSS_LIST')
        flushed = self.bss_cache()
        before = card.commands.count((26, 2))
        self.oid('DOT11_CONNECT_REQUEST')
        _, complete = self.event('DOT11_CONNECTION_COMPLETION')
        exhausted = self.field(complete, 'DOT11_CONNECTION_COMPLETION_PARAMETERS', 'uStatus') == self.k['DOT11_CONNECTION_STATUS_CANDIDATE_LIST_EXHAUSTED']
        require(not flushed and exhausted and card.commands.count((26, 2)) == before, 'flush left a visible or hidden candidate')
        data['flush_visible_and_candidates'] = True
        rid = self.request_scan(())
        card.report_bss(two, 6)
        self.finish_scan(rid)
        card.ms += 300000
        require(not self.bss_cache(), 'expired BSS observations still enumerated')
        data['expired_cache_entries'] = 0
        require(not faults, ' | '.join(faults))
        self.record('global zero/ANY/both PHY, ERP/OFDM legal wire chanspecs, mixed/stale/illegal BSS, in-flight/failed scan view, hidden candidate, flush and expiry')

    def passive_scan(self):
        m, card = self.m, self.m.card
        card.valid_channels = [6, 36]
        evidence = self.evidence['scan_modes'] = {}
        peer24 = bytes.fromhex('025031127400')
        for mode, phys, encoded, yes, no, accept, decline, forced in [
                ('passive', 'erp', 1, 6, 36, peer24, AP, True), ('active', 'ofdm', 0, 36, 6, AP, peer24, False),
                ('auto', 'erp', 0, 6, 36, peer24, AP, False)]:
            start = len(card.scan_modes)
            rid = self.request_scan(phys, directed=False, scan_type=mode, forced=forced)
            wire = card.scan_modes[start:]
            require(wire == [('WLC_SET_PASSIVE_SCAN', encoded), ('escan', encoded)], f'{mode} firmware ioctl/scan_type {wire}')
            card.report_bss(accept, yes)
            card.report_bss(decline, no)
            cache = self.finish_scan(rid)
            require(set(cache) == {accept}, f'{mode} scope')
            evidence[mode] = dict(forced=forced, wire=wire, frequencies_khz=[v['frequency_khz'] for v in cache.values()])
        old = self.bss_cache()
        start, sent = len(card.scan_modes), len(card.scan_requests)
        card.refused_cmd = 49
        rid = self.request_scan('erp', scan_type='passive')
        card.refused_cmd = None
        event_id, value = self.event('DOT11_SCAN_CONFIRM')
        require(event_id == rid and u32(value)[0] != 0 and len(card.scan_requests) == sent, 'refused 49 must fail without escan')
        require(card.scan_modes[start:] == [('WLC_SET_PASSIVE_SCAN', 1)] and self.bss_cache() == old, 'failed mode setting altered scan view')
        evidence['denied_49'] = dict(wire=card.scan_modes[start:], scan_status=u32(value)[0], submitted_escan=False, previous_view_preserved=True)
        self.record('forced passive → active → auto, CMD49 LE32 and on-wire escan scan_type, band filter and refusal without escan')

    def legacy_scan(self):
        card = self.m.card
        evidence = self.evidence['firmware_ioctl_v1'] = {}
        for name, refusal, reply in [('refused_version', 1, None), ('short_version', None, bytes(2)), ('unknown_version', None, p32(9))]:
            card.refused_cmd, card.version_reply = refusal, reply
            queries, sent = len(card.regulatory_queries), len(card.scan_requests)
            rid = self.request_scan('erp')
            event_id, result = self.event('DOT11_SCAN_CONFIRM')
            require(event_id == rid and u32(result)[0] != 0, f'{name} reported success')
            require(card.regulatory_queries[queries:] == [1] and len(card.scan_requests) == sent, f'{name} sent regulatory query or escan')
            evidence[name] = dict(queries=[1], scan_status=u32(result)[0], submitted_escan=False)
        card.refused_cmd, card.version_reply, card.ioctl_version = None, None, 1
        card.valid_channels = [6, 36]
        for band, channel, expected in [('erp', 6, 0x2b06), ('ofdm', 36, 0x1b24)]:
            rid = self.request_scan(band, directed=False)
            require(card.scan_requests[-1]['chanspecs'] == (expected,), f'legacy {band} wire chanspec')
            card.report_bss(AP, channel)
            cache = self.finish_scan(rid)
            frequency = 2437000 if band == 'erp' else 5180000
            require(set(cache) == {AP} and cache[AP]['frequency_khz'] == frequency, f'legacy {band} BSS decoding')
            evidence[band] = dict(wire_chanspec=expected, frequency_khz=frequency)
        self.record('separate firmware boot, version refusal/short/unknown replies and legacy D11N ERP/OFDM 20 MHz encodings')

    def configure(self):
        k = self.k
        ssid = self.structure('DOT11_SSID', uSSIDLength=len(SSID), ucSSID=SSID)
        self.list_oid('DOT11_DESIRED_SSID_LIST', 'DOT11_SSID_LIST', 'SSIDs', ssid)
        self.list_oid('DOT11_DESIRED_BSSID_LIST', 'DOT11_BSSID_LIST', 'BSSIDs', AP)
        self.list_oid('DOT11_ENABLED_AUTHENTICATION_ALGORITHM', 'DOT11_AUTH_ALGORITHM_LIST', 'AlgorithmIds', p32(k['DOT11_AUTH_ALGO_RSNA_PSK']))
        # Auth/cipher OIDs arrive separately. CONNECT must decline the incomplete tuple.
        self.oid('DOT11_CONNECT_REQUEST', want='INVALID_DATA')
        for name in ('UNICAST', 'MULTICAST'):
            self.list_oid('DOT11_ENABLED_' + name + '_CIPHER_ALGORITHM', 'DOT11_CIPHER_ALGORITHM_LIST', 'AlgorithmIds', p32(k['DOT11_CIPHER_ALGO_CCMP']))
        t = 'DOT11_ASSOCIATION_PARAMS'
        assoc = self.structure(t, True, BSSID=AP, uAssocRequestIEsOffset=k[t], uAssocRequestIEsLength=len(VENDOR)) + VENDOR
        self.oid('DOT11_ASSOCIATION_PARAMS', assoc)
        self.m.card.assoc_request = bytes([0, len(SSID)]) + SSID + model.RSN + VENDOR
        self.m.card.assoc_response = bytes.fromhex('010482848b96') + model.RSN

    def connect(self, *, reassoc=False, fail=False, early=b''):
        m, k, card = self.m, self.k, self.m.card
        card.reassoc = reassoc
        first = len(m.events)
        self.oid('DOT11_CONNECT_REQUEST')
        require(len(m.events) == first + 2, 'connection prematurely completed')
        self.event('DOT11_CONNECTION_START', first)
        _, start = self.event('DOT11_ASSOCIATION_START', first + 1)
        t = 'DOT11_ASSOCIATION_START_PARAMETERS'
        require(start[k[t + '.MacAddr']:][:6] == AP and start[k[t + '.SSID'] + k['DOT11_SSID.ucSSID']:][:len(SSID)] == SSID, 'association start SSID/BSSID')
        require(('wpaie', model.RSN) in card.vars and any(key == 'vndr_ie' and val.endswith(VENDOR) for key, val in card.vars), 'RSN/vendor IEs did not reach firmware')
        require((26, 2) in card.commands, 'firmware SET_SSID missing')
        self.oid('DOT11_CONNECT_REQUEST', want='INVALID_STATE')
        card.notify(16, flags=1)
        m.pump()
        require(len(m.events) == first + 2, 'LINK alone completed association')
        count = len(m.rx)
        if early:
            card.ethernet(early)
            m.pump()
            require(len(m.rx) == count, 'EAPOL indicated before association')
        card.notify(0, 3 if fail else 0, reason=7 if fail else 0)
        m.pump()
        _, result = self.event('DOT11_ASSOCIATION_COMPLETION', first + 2)
        t = 'DOT11_ASSOCIATION_COMPLETION_PARAMETERS'
        require(result[k[t + '.MacAddr']:][:6] == AP, 'association completion peer')
        _, done = self.event('DOT11_CONNECTION_COMPLETION', first + 3)
        connection = self.field(done, 'DOT11_CONNECTION_COMPLETION_PARAMETERS', 'uStatus')
        if fail:
            require(self.field(result, t, 'uStatus') != 0 and connection == k['DOT11_CONNECTION_STATUS_FAILURE'], 'RF association refusal')
            require(len(m.rx) == count and len(m.events) == first + 4 and self.field(result, t, 'uAssocReqSize') == 0, 'failed association leaked success data')
            return
        self.event('LINK_STATE', first + 4)
        require(self.field(result, t, 'uStatus') == 0 and connection == 0, 'association status')
        require(self.field(result, t, 'bPortAuthorized', 'B') == 0, 'WPA2 starts with closed port')
        require(self.field(result, t, 'AuthAlgo') == k['DOT11_AUTH_ALGO_RSNA_PSK'] and self.field(result, t, 'UnicastCipher') ==
                self.field(result, t, 'MulticastCipher') == k['DOT11_CIPHER_ALGO_CCMP'], 'association security suites')
        require(self.field(result, t, 'bReAssocReq', 'B') == self.field(result, t, 'bReAssocResp', 'B') == int(reassoc), 'reassociation flags')
        require(self.field(result, t, 'uBeaconSize') == self.field(result, t, 'uBeaconOffset') == 0, 'unobserved beacon body')
        observed = {}
        header = struct.unpack_from('<BBH', result)
        require(header == (k['NDIS_OBJECT_TYPE_DEFAULT'], 2, k[t]), 'association header')
        spans = []
        bodies = [('ActivePhyList', p32(1))]
        if card.omit_assoc_fixed:
            for body in ('AssocReq', 'AssocResp'):
                require(self.field(result, t, 'u' + body + 'Offset') == self.field(result, t, 'u' + body + 'Size') == 0,
                        'missing fixed fields exposed a synthetic frame body')
        else:
            bodies += [('AssocReq', card.fixed_req + (card.old_ap if reassoc else b'') + card.assoc_request),
                       ('AssocResp', card.fixed_resp + card.assoc_response)]
        for body, expected in bodies:
            off, n = (self.field(result, t, 'u' + body + suffix) for suffix in ('Offset', 'Size'))
            require(off >= k[t] and off + n <= len(result) and result[off:off + n] == expected, f'complete {body} body at declared offset')
            spans.append((off, off + n))
            observed[body] = result[off:off + n].hex()
        spans.sort()
        require(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), 'overlapping association result fields')
        label = 'association_without_fixed_fields' if card.omit_assoc_fixed else ('reassociation' if reassoc else 'association')
        self.evidence[label] = observed
        if early:
            require(len(m.rx) == count + 1 and m.timeline[-1][0] == 'rx', 'early EAPOL replay')
            self.check_rx(early, *m.rx[-1], seq=0)
        info = self.query('DOT11_ENUM_ASSOCIATION_INFO', 2048)
        require(self.field(info, 'DOT11_ASSOCIATION_INFO_LIST', 'uNumOfEntries') == 1, 'associated peer missing')
        entry = info[k['DOT11_ASSOCIATION_INFO_LIST.dot11AssocInfo']:]
        for field in ('BSSID', 'PeerMacAddress'):
            require(entry[k['DOT11_ASSOCIATION_INFO_EX.' + field]:][:6] == AP, f'association info {field}')
        require(self.query('GEN_MEDIA_CONNECT_STATUS', 4) == p32(k['NdisMediaStateConnected']), 'media did not connect')

    def disconnect(self):
        m, k = self.m, self.k
        first = len(m.events)
        self.oid('DOT11_DISCONNECT_REQUEST')
        _, data = self.event('DOT11_DISASSOCIATION', first)
        require(self.field(data, 'DOT11_DISASSOCIATION_PARAMETERS', 'uReason') == k['DOT11_ASSOC_STATUS_DISASSOCIATED_BY_OS'], 'OS disassociation reason')
        _, link = self.event('LINK_STATE', first + 1)
        require(self.field(link, 'NDIS_LINK_STATE', 'MediaConnectState') == k['MediaConnectStateDisconnected'], 'media disconnect indication')
        info = self.query('DOT11_ENUM_ASSOCIATION_INFO', 2048)
        require(self.field(info, 'DOT11_ASSOCIATION_INFO_LIST', 'uNumOfEntries') == 0, 'stale associated peer')

    def traffic(self):
        # A checksum-valid ICMP Echo Request and an Ethernet-padded ARP Reply for the same LAN peers.
        local_ip, remote_ip = bytes.fromhex('c0000201'), bytes.fromhex('c0000202')
        echo = bytes.fromhex('4500002e150300004001e1c8') + local_ip + remote_ip + bytes.fromhex('0800ddf84d570001') + b'Mocha NDIS echo 01'
        arp = bytes.fromhex('0001080006040002') + REMOTE + remote_ip + MODEL_MAC + local_ip + bytes(18)
        eth = REMOTE + MODEL_MAC + b'\x08\0' + echo
        incoming = MODEL_MAC + REMOTE + b'\x08\x06' + arp
        tx_eapol = AP + MODEL_MAC + bytes.fromhex('888e02010000')  # EAPOL-Start
        rx_eapol = MODEL_MAC + AP + b'\x88\x8e' + key_pdu(0x008a, bytes(range(32)))
        self.connect(early=rx_eapol)
        self.record('firmware-confirmed association, request/response fixed fields and IEs, early EAPOL released after link indication')
        self.port(True, want='INVALID_STATE')
        self.key(peer=REMOTE, want='INVALID_DATA')
        self.send(eth, want='INVALID_DATA')
        self.receive(incoming, False)
        self.send(tx_eapol)
        # A supplicant-to-authenticator EAPOL-Key PDU crosses the same closed port as the incoming Key PDU.
        tx_key = AP + MODEL_MAC + b'\x88\x8e' + key_pdu(0x010a, bytes(range(32, 64)), model.RSN, bytes(range(16)))
        self.send(tx_key, qos=True, split=19)
        self.receive(rx_eapol, True, 1)
        self.evidence['closed_port_eapol'] = dict(tx_key_eth_hex=tx_key.hex(), rx_key_eth_hex=rx_eapol.hex(),
                                                  rx_key_dot11_hex=self.m.rx[-1][0].hex())
        self.key()
        self.key(pairwise=False)
        self.port(True, peer=REMOTE, want='INVALID_DATA')
        self.send(eth, want='INVALID_DATA')
        self.receive(incoming, False)
        self.port(True)
        self.send(eth, qos=True, split=35)
        require(self.m.fragmented_copies == 2, 'closed EAPOL and open ordinary Data were not read across both MDLs')
        self.send(eth, bssid=REMOTE, want='INVALID_DATA')
        self.send(eth, source=REMOTE, want='INVALID_DATA')
        self.receive(incoming, True, 2)
        self.receive(incoming, False, protected=False)
        self.receive(REMOTE + incoming[6:], False)
        self.receive(b'\xff' * 6 + incoming[6:], True, 3)
        self.evidence.update(tods_to_bdc_ethernet_hex=self.m.card.net[-1].hex(), fromds_rx_80211_hex=self.m.rx[-2][0].hex())
        group = bytes.fromhex('01005e251009')
        other_group = bytes.fromhex('01005e25100a')
        self.oid('DOT11_MULTICAST_LIST', group)
        self.oid('DOT11_CURRENT_PACKET_FILTER', p32(self.k['DOT11_PACKET_TYPE_DIRECTED_DATA'] | self.k['DOT11_PACKET_TYPE_MULTICAST_DATA']))
        self.receive(group + incoming[6:], True, 4)
        self.receive_after_read_error(group + incoming[6:], 5)
        self.record('F2 header read error: linked backend F2 abort, terminate and NAK; the frame indicated once after NAKHANDLED, no status indication')
        self.send_after_write_error(eth)
        self.record('F2 write errors: linked backend F2 abort and write frame terminate; the Data NBL fails with NDIS_STATUS_FAILURE and the next is sent, the group key command written again and the OID completes; no status indication')
        self.receive(other_group + incoming[6:], False)
        self.record('firmware allmulti and WPA2 plaintext filtering with NDIS multicast list and directed filter')
        self.record('WPA2 controlled-port bidirectional EAPOL/ordinary traffic, pairwise/group CCMP and PN, wrong peer, TX addresses and RX filter')
        self.key(remove=True)
        self.send(eth, want='INVALID_DATA')
        self.receive(incoming, False)
        self.send(tx_eapol)
        self.port(True, want='INVALID_STATE')
        self.key(pairwise=False, remove=True)
        self.disconnect()
        self.send(tx_eapol, want='MEDIA_DISCONNECTED')
        self.receive(rx_eapol, False)
        self.record('pairwise delete closes port, group delete, OS disconnect, empty association list and disconnected TX/RX refusal')
        self.connect(reassoc=True)
        self.disconnect()
        self.record('reassociation request carries current AP address and complete fixed fields/IEs; response and flags match firmware')
        self.m.card.omit_assoc_fixed = True
        self.connect()
        self.disconnect()
        self.m.card.omit_assoc_fixed = False
        self.record('firmware association without fixed fields exposes no synthetic request or response frame body')
        self.connect(fail=True, early=rx_eapol)
        self.oid('DOT11_FLUSH_BSS_LIST')
        before = self.m.card.commands.count((26, 2))
        self.oid('DOT11_CONNECT_REQUEST')
        _, done = self.event('DOT11_CONNECTION_COMPLETION')
        require(self.field(done, 'DOT11_CONNECTION_COMPLETION_PARAMETERS', 'uStatus') == self.k['DOT11_CONNECTION_STATUS_CANDIDATE_LIST_EXHAUSTED'] and
                self.m.card.commands.count((26, 2)) == before, 'candidate exhaustion issued a firmware join')
        self.record('firmware refusal discards early EAPOL, empty BSS cache yields candidate exhaustion without SET_SSID')


def main():
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--release-zip', type=Path, help='execute the signed SYS from this release after checking all mapped sections against the linked MAP companion')
    args.add_argument('--link-dir', type=Path, default=PACKAGE, help='linked SYS, MAP and build receipt, normally the active build')
    args.add_argument('--report-name', default='ndis-regression.json', help='JSON filename within the validation directory')
    options = args.parse_args()
    if Path(options.report_name).name != options.report_name or not options.report_name.endswith('.json'):
        args.error('--report-name must be a JSON filename')
    abi = load()
    m = Miniport(abi, options.release_zip, options.link_dir).initialize()
    net = Net(m)
    boots = [net]
    failure = None
    try:
        for scenario in (net.boot, net.scan, net.configure, net.traffic, net.restricted_scan, net.passive_scan):
            scenario()
        # A fresh firmware instance exposes its version only through the genuine CMD1 response.
        legacy = Net(Miniport(abi, options.release_zip, options.link_dir).initialize())
        boots.append(legacy)
        scenario = legacy.legacy_scan
        scenario()
    except AssertionError as exc:
        import traceback
        last = traceback.extract_tb(exc.__traceback__)[-1]
        failure = f'{scenario.__name__}: {exc or last.line} ({Path(last.filename).name}:{last.lineno})'
    require(sha256((options.link_dir / 'MochaWlan.sys').read_bytes()).hexdigest() == m.digest, 'driver changed during validation')
    result = dict(result='fail' if failure else 'pass', mode='host Unicorn ARMNT execution', windows_guest_tested=False,
                  physical_hardware_tested=False, real_network_used=False,
                  executed_sys_sha256=m.release['signed_sys_sha256'] if m.release else m.digest,
                  sys_sha256=m.digest, map_sha256=m.map_digest, host_python=sys.version.split()[0],
                  unicorn_version=version('unicorn'), pefile_version=version('pefile'),
                  runner_sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in
                                 [Path(__file__).resolve(), Path(__file__).with_name('armnt.py'), Path(__file__).with_name('wdk_abi.py'), ROOT / 'wifi/model.py']},
                  backend_archive_sha256=m.backend_digest, boundary='real registered NDIS callbacks and worker; modeled kernel/NDIS services and mw_win_open with wifi/model.py Card',
                  checks=[name for boot in boots for name in boot.checks], evidence={k: v for boot in boots for k, v in boot.evidence.items()},
                  release=m.release, firmware_boots=len(boots), completed_oid_count=sum(len(b.m.completed) for b in boots),
                  oid_calls=sum(b.oid_count for b in boots), ndis_indications=sum(len(b.m.events) for b in boots),
                  send_completions=sum(len(b.m.tx) for b in boots), indicated_nbls=sum(len(b.m.rx) for b in boots),
                  fragmented_tx_copies=sum(b.m.fragmented_copies for b in boots),
                  cmd52=sum(b.m.card.d52 for b in boots), cmd53=sum(b.m.card.d53 for b in boots),
                  bdc_tx_frames=sum(len(b.m.card.net) for b in boots), firmware_key_writes=sum(len(b.m.card.keys) for b in boots))
    if failure:
        result['failed_check'] = failure
    with tempfile.NamedTemporaryFile(mode='w', dir=OUT, delete=False, prefix='result-', suffix='.json') as tmp:
        json.dump(result, tmp, indent=2)
        tmp.write('\n')
    Path(tmp.name).replace(OUT / options.report_name)
    print(json.dumps(result, indent=2))
    if failure:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
