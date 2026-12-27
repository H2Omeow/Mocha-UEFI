#!/usr/bin/env python3
"""Drive the registered F1 callbacks and worker through late F2 arrival and power transitions."""
import json
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
import wdk_abi
from armnt import Card, Miniport, MODEL_MAC, p32
from ndis_regression import AP, REMOTE, SNAP, Net, require
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0


class PowerMiniport(Miniport):
    def __init__(self, abi):
        super().__init__(abi)
        receipt = json.loads((wdk_abi.PACKAGE / 'build.json').read_text())
        self.file_offset = receipt['model_layout']['MW_WIN_BUS.f2_file']
        self.available = False
        self.file = None
        self.bus = None
        self.opens = []
        self.releases = []
        self.cards = []
        self.wait_period = None

    def dispatch(self, cpu, pc, size, unused):
        name = self.stubs[pc]
        if name == 'NdisMRegisterMiniportDriver':
            self.handlers['PauseHandler'] = self.field(self.arg(3), 'NDIS_MINIPORT_DRIVER_CHARACTERISTICS', 'PauseHandler')
        elif name == 'open_model_bus':
            require(self.file is None, 'F2 file already referenced')
            self.opens.append((self.card.ms, self.available))
            if not self.available:
                cpu.reg_write(UC_ARM_REG_R0, self.k['STATUS_DEVICE_NOT_READY'])
                cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))
                return
            # Reloading the embedded firmware resets the chip FIFO and sequence numbers.
            elapsed = self.card.ms
            self.card = Card()
            self.card.ms = elapsed
            self.cards.append(self.card)
            self.file, self.bus = self.alloc(32), self.arg(0)
            self.put32(self.bus + self.file_offset, self.file)
        elif name == 'ObfDereferenceObject':
            require(self.file is not None and self.arg(0) == self.file, 'F2 released wrong file')
            require(not self.card.enabled, 'F2 released before stopping device functions')
            self.releases.append(self.file)
            self.file = None
            cpu.reg_write(UC_ARM_REG_R0, 0)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))
            return
        elif name == 'KeWaitForSingleObject':
            timeout = self.arg(4)
            self.wait_period = struct.unpack('<q', self.read(timeout, 8))[0] if timeout else None
        super().dispatch(cpu, pc, size, unused)

    def pause(self):
        self.start(self.handlers['PauseHandler'], [self.adapter, self.alloc(64)])
        drained = self.wait
        require(drained and not self.signaled[drained], 'pause did not wait for worker drain')
        caller = self.u.context_save()
        self.pump()
        require(self.signaled[drained], 'worker did not drain during pause')
        self.u.context_restore(caller)
        require(self.run() == 0, 'pause handler failed')

    def restart(self):
        require(self.start(self.handlers['RestartHandler'], [self.adapter, self.alloc(64)]) == 0, 'restart failed')
        self.pump()


def main():
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    wdk_abi.CONSTANTS.extend('STATUS_DEVICE_NOT_READY OID_PNP_SET_POWER NdisDeviceStateD0 NdisDeviceStateD3 OID_DOT11_NIC_POWER_STATE OID_DOT11_HARDWARE_PHY_STATE NDIS_STATUS_DOT11_PHY_STATE_CHANGED NDIS_STATUS_ADAPTER_NOT_READY NDIS_STATUS_DOT11_POWER_STATE_INVALID NDIS_STATUS_PAUSED'.split())
    wdk_abi.FIELDS['DOT11_PHY_STATE_PARAMETERS'] = 'bHardwarePhyState bSoftwarePhyState'
    m = PowerMiniport(wdk_abi.load()).initialize()
    net, k = Net(m), m.k
    checks = []
    off, on = bytes([0]), bytes([1])
    hardware = lambda: net.query('DOT11_HARDWARE_PHY_STATE', 1)
    software = lambda: net.query('DOT11_NIC_POWER_STATE', 1)
    def radio_states():
        return [(body[k['DOT11_PHY_STATE_PARAMETERS.bHardwarePhyState']], body[k['DOT11_PHY_STATE_PARAMETERS.bSoftwarePhyState']])
                for code, _, body in m.events if code == k['NDIS_STATUS_DOT11_PHY_STATE_CHANGED']]
    def scan_finished(request_id, status):
        matching = [(rid, body) for code, rid, body in m.events if code == k['NDIS_STATUS_DOT11_SCAN_CONFIRM'] and rid == request_id]
        require(matching == [(request_id, p32(k['NDIS_STATUS_' + status]))], 'scan completion identity and status')
    def finish_scan():
        m.card.scan_report()
        m.pump()
        scan_finished(net.request_id, 'SUCCESS')
        result, _, _ = net.enum_bss(4096)
        require(net.field(result, 'DOT11_BYTE_ARRAY', 'uNumOfBytes') > 0, 'completed scan missing BSS')
    def confirm_close():
        require(m.file is None and m.word(m.bus + m.file_offset) == 0 and not m.card.enabled, 'F2 remains referenced')
    def start_late():
        attempts = len(m.opens)
        m.available = True
        m.card.ms += 999
        m.pump()
        require(len(m.opens) == attempts, 'F2 retry did not observe backoff')
        m.card.ms += 1
        m.pump()
        require(len(m.opens) == attempts + 1 and m.card.enabled == {1, 2} and m.card.mac == MODEL_MAC, 'late F2 boot')
        require(radio_states()[-1] == (1, 1), 'radio became ready without a positive indication')

    require(len(m.opens) == 1 and not m.opens[0][1] and m.file is None, 'F1 initialization waited for F2')
    require(hardware() == off and software() == on and not m.card.d52 and not m.card.d53, 'announced hardware before F2')
    require(net.query('GEN_MEDIA_CONNECT_STATUS', 4) == p32(k['NdisMediaStateDisconnected']), 'announced initial link')
    net.oid('DOT11_SCAN_REQUEST', net.scan_input())
    scan_id = net.request_id
    require(not m.events and m.wait_period is not None and m.wait_period < 0, 'queued first scan or automatic wake timer missing')
    start_late()
    require(m.card.scanid != 0 and hardware() == on, 'first queued scan did not start automatically')
    m.card.scan_report()
    m.pump()
    scan_finished(scan_id, 'SUCCESS')
    checks.append('F1 initializes disconnected without F2; first scan completes from real firmware model result after timed retry')

    net.boot()
    net.configure()
    net.connect()
    net.key()
    net.port(True)
    eth = REMOTE + MODEL_MAC + bytes.fromhex('0800') + bytes(range(46))
    incoming = MODEL_MAC + REMOTE + bytes.fromhex('0806') + bytes(range(46, 92))
    net.send(eth)
    net.receive(incoming, True)
    # Submit a real NBL to the registered send handler, without scheduling the worker yet.
    wlan = bytes([8, 1, 0, 0]) + AP + MODEL_MAC + REMOTE + bytes(2) + SNAP + eth[12:]
    pending = m.nbl(m.mdi(m.alloc(len(wlan), wlan), len(wlan)), 0, len(wlan))
    tx_count, wire_count = len(m.tx), len(m.card.net)
    m.start(m.handlers['SendNetBufferListsHandler'], [m.adapter, pending, 0, 0])
    require(len(m.tx) == tx_count, 'send completed before pause test')
    m.pause()
    require(m.tx[tx_count:] == [(pending, k['NDIS_STATUS_PAUSED'])] and len(m.card.net) == wire_count,
            'worker did not return the already queued NBL exactly once before pause finished')
    net.send(eth, want='PAUSED')
    net.oid('PNP_SET_POWER', p32(k['NdisDeviceStateD3']))
    confirm_close()
    require(len(m.releases) == 1, 'D3 failed to release exactly one F2 reference')
    require(net.query('GEN_MEDIA_CONNECT_STATUS', 4) == p32(k['NdisMediaStateDisconnected']), 'stale association after D3')
    net.oid('DOT11_SCAN_REQUEST', net.scan_input(), want='DOT11_POWER_STATE_INVALID')
    checks.append('registered pause drains NBLs; D3 disconnects, stops both functions, drops F2 reference and rejects scans')

    m.available = False
    net.oid('PNP_SET_POWER', p32(k['NdisDeviceStateD0']))
    require(hardware() == off and radio_states()[-1] == (0, 1), 'resume used stale hardware state')
    m.restart()
    net.oid('DOT11_SCAN_REQUEST', net.scan_input())
    start_late()
    finish_scan()
    require(len(m.cards) == 2 and len(m.releases) == 1, 'D0 failed to reopen a new F2 file')
    m.card.assoc_request = m.cards[0].assoc_request
    m.card.assoc_response = m.cards[0].assoc_response
    net.connect()
    net.send(eth, want='INVALID_DATA')
    net.receive(incoming, False)
    net.key()
    net.key(pairwise=False)
    net.port(True)
    net.send(eth)
    net.receive(incoming, True)
    checks.append('D0 with missing sibling reports radio off; late F2 reloads firmware, scans, reassociates and exchanges data after new keys')

    net.oid('DOT11_SCAN_REQUEST', net.scan_input())
    scan_id = net.request_id
    net.oid('DOT11_NIC_POWER_STATE', off)
    scan_finished(scan_id, 'REQUEST_ABORTED')
    confirm_close()
    require(software() == off and len(m.releases) == 2, 'software off retained resources')
    net.oid('DOT11_SCAN_REQUEST', net.scan_input(), want='DOT11_POWER_STATE_INVALID')
    m.available = False
    net.oid('DOT11_NIC_POWER_STATE', on)
    net.oid('DOT11_SCAN_REQUEST', net.scan_input())
    scan_id = net.request_id
    m.card.ms += 31001
    m.pump()
    scan_finished(scan_id, 'ADAPTER_NOT_READY')
    net.oid('DOT11_SCAN_REQUEST', net.scan_input())
    start_late()
    finish_scan()
    net.oid('DOT11_NIC_POWER_STATE', off)
    confirm_close()
    require(len(m.releases) == len(set(m.releases)) == len(m.cards) == 3, 'lifecycle leaked or double-released F2')
    checks.append('software radio-off aborts an in-flight scan; a missing-F2 scan expires, and the following request resumes normally')

    # Backend failure (firmware PSM watchdog event): release F2, report the hardware radio off, reload after 2, 4, 8 s.
    def fail_backend():
        released = len(m.releases)
        m.card.notify(41, 1)
        m.pump()
        confirm_close()
        require(len(m.releases) == released + 1 and hardware() == off and radio_states()[-1] == (0, 1),
                'backend failure kept F2 or the hardware radio state')
    def restarts_after(ms):
        started = len(m.cards)
        m.card.ms += ms - 1
        m.pump()
        require(len(m.cards) == started, f'automatic restart ignored the {ms} ms backoff')
        m.card.ms += 1
        m.pump()
        require(len(m.cards) == started + 1 and m.card.enabled == {1, 2} and hardware() == on and radio_states()[-1] == (1, 1),
                f'no automatic restart after {ms} ms')
    m.available = True
    net.oid('DOT11_NIC_POWER_STATE', on)
    m.pump()
    require(hardware() == on and len(m.cards) == 4, 'software radio-on did not reload firmware')
    for ms in (2000, 4000, 8000):
        fail_backend()
        restarts_after(ms)
    net.oid('DOT11_SCAN_REQUEST', net.scan_input())
    finish_scan()
    fail_backend()
    started = len(m.cards)
    m.card.ms += 60000
    m.pump()
    require(len(m.cards) == started and hardware() == off, 'restarted a fourth time without an association')
    net.oid('DOT11_NIC_POWER_STATE', off)
    net.oid('DOT11_NIC_POWER_STATE', on)
    m.pump()
    require(len(m.cards) == started + 1 and hardware() == on, 'software radio toggle did not restart after three automatic restarts')
    net.oid('DOT11_SCAN_REQUEST', net.scan_input())
    finish_scan()
    m.card.assoc_request = m.cards[0].assoc_request
    m.card.assoc_response = m.cards[0].assoc_response
    net.connect()
    fail_backend()
    require(net.query('GEN_MEDIA_CONNECT_STATUS', 4) == p32(k['NdisMediaStateDisconnected']), 'stale association after backend failure')
    restarts_after(2000)
    net.oid('DOT11_NIC_POWER_STATE', off)
    confirm_close()
    require(len(m.releases) == len(set(m.releases)) == len(m.cards) == 9, 'automatic restarts leaked or double-released F2')
    checks.append('firmware failure releases F2 and reports the radio off; reloads after 2, 4 and 8 s, then waits for a software toggle; an association re-arms it')
    report = dict(result='pass', sys_sha256=m.digest, map_sha256=m.map_digest, backend_sha256=m.backend_digest,
                  boundary='actual ARMNT callbacks, worker, FullMAC, stock image, mw_win_close; modeled kernel, F2 open and SDIO card',
                  physical_hardware_tested=False, windows_15035_executed=False, checks=checks, bus_open_attempts=m.opens,
                  firmware_starts=len(m.cards), distinct_f2_references_released=len(set(m.releases)),
                  bidirectional_data_before_and_after_d3=True, queued_tx_completed_on_pause=True,
                  firmware_downloads_cmd52_cmd53=[[c.d52, c.d53] for c in m.cards], radio_indications=radio_states())
    with tempfile.NamedTemporaryFile('w', dir=wdk_abi.OUT, prefix='power-', suffix='.json', delete=False) as tmp:
        json.dump(report, tmp, indent=2)
        tmp.write('\n')
    Path(tmp.name).replace(wdk_abi.OUT / 'power-armnt.json')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
