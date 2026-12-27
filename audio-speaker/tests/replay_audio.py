#!/usr/bin/env python3
"""Replay the pinned Windows 15035 ARMNT speaker driver. Run with python3 -B."""
import io
import json
from hashlib import sha256
from pathlib import Path
import platform
import struct
import sys
import subprocess
import wave

sys.dont_write_bytecode = True
import pefile
import unicorn
from arm_audio_host import ArmAudio, COMMON, PE_HASH, MAP_HASH
from speaker_model import (APB, CAR, CHANNEL, DAP, DMA_BUS, ENABLE, GLOBAL, GPIO_N, GPIO_W,
                           I2S, LEFT, PMC, REGIONS, RIGHT, ROUTE, RT)

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / 'build/windows-avwifi-15035'
AUDIO = BUILD / 'audio'
REF = AUDIO / 'ref'
N = 3 * 1024  # stereo frames, three 4096-byte notification intervals
STATUS = {'bad_irq': 0xc0000182, 'bus_owned': 0x80000011, 'dma_owned': 0x80000011,
          'apbif_owned': 0x80000011, 'i2s_owned': 0x80000011, 'wrong_revision': 0xc0000059,
          'right_nack': 0xc000000e, 'stalled': 0xc00000b5}
AUDIO_REGIONS = (PMC, DAP, GPIO_N, GPIO_W, CHANNEL, APB, GLOBAL, ROUTE, I2S)


def ok(got, expected=0):
    assert got == expected, f'NTSTATUS {got:#010x}, expected {expected:#010x}'


def pcm(i):
    # Independent patterns confined to opposite signed half-ranges; wrap errors change both hashes.
    return (1 + (i * 109 + 7) % 30011, -(1 + (i * 251 + 11) % 31013))


def invoke(h, obj, name, *args):
    # ARM32 portcls.h IMiniportWaveRT and IMiniportWaveRTStreamNotification ABI.
    slots = {'?GetDescription@Wave@@': 3, '?DataRangeIntersection@Wave@@': 4, '?NewStream@Wave@@': 6,
             '?QueryInterface@Stream@@': 0, '?SetFormat@Stream@@': 3, '?SetState@Stream@@': 4,
             '?GetPosition@Stream@@': 5, '?AllocateBufferWithNotification@Stream@@': 11,
             '?FreeBufferWithNotification@Stream@@': 12, '?RegisterNotificationEvent@Stream@@': 13,
             '?UnregisterNotificationEvent@Stream@@': 14}
    method = h.get(h.get(obj) + 4 * slots[name])
    assert method == h.sym(name) | 1, ('wrong COM slot', name)
    return h.call(method, obj, *args)


def open_stream(h, scenario):
    driver = h.alloc(256)
    ok(h.call(h.entry, driver, h.alloc(8)))
    assert h.get(h.sym('__security_cookie_complement')) == 0xffffffff ^ h.get(h.sym('__security_cookie'))
    ok(h.call(h.add_device, driver, h.pdo))
    result = h.call(h.start_device, h.fdo, h.irp, h.resource_obj)
    if scenario == 'bad_irq':
        ok(result, STATUS[scenario]); assert not h.mapped and not h.isr and not h.pools
        return None
    ok(result)
    assert len(h.mapped) == len(REGIONS) and h.isr and set(h.ports) == {'Wave', 'Topology'}
    wave = h.methods[h.ports['Wave']]
    fmt, outs = h.alloc(128), h.alloc(32)
    ok(invoke(h, wave, '?GetDescription@Wave@@', outs))
    desc = h.get(outs)
    assert h.get(desc + 12) == 2  # PCFILTER_DESCRIPTOR.PinCount
    pin = h.get(desc + 16)        # Pins[0], KS render input
    assert h.get(pin + 32) == 1 and h.get(pin + 40) == 1
    dr = h.get(h.get(pin + 36))   # PCPIN_DESCRIPTOR.KsPinDescriptor.DataRanges[0]
    assert dr == h.sym('?pcmRange@@')
    ok(invoke(h, wave, '?DataRangeIntersection@Wave@@', 0, dr, dr, 128, fmt, outs))
    assert h.get(outs) == h.get(fmt) and (h.get(fmt+66,2), h.get(fmt+68), h.get(fmt+78,2)) == (2,48000,16)
    h.put(fmt+68, 44100); h.put(fmt+72, 44100 * 4)
    ok(invoke(h, wave, '?NewStream@Wave@@', outs, 0, 0, 0, fmt), 0xc0000272)
    h.put(fmt+68, 48000); h.put(fmt+72, 48000 * 4)
    ok(invoke(h, wave, '?NewStream@Wave@@', outs, 0, 0, 0, fmt))
    stream = h.get(outs)
    ok(invoke(h, wave, '?NewStream@Wave@@', outs, 0, 0, 0, fmt), 0x80000011)
    ok(invoke(h, stream, '?QueryInterface@Stream@@', h.sym('IID_IMiniportWaveRTStreamNotification'), outs))
    assert h.get(outs) == stream
    assert h.call(h.get(h.get(stream) + 8), stream) == 1  # balance QueryInterface
    ok(invoke(h, stream, '?SetFormat@Stream@@', fmt))
    ok(invoke(h, stream, '?SetState@Stream@@', 3), 0xc0000184)  # RUN before MDL
    ok(invoke(h, stream, '?AllocateBufferWithNotification@Stream@@', 3, 4*N, outs, outs+4, outs+8, outs+12))
    assert [h.get(outs + i*4) for i in range(4)] == [h.mdl, 4*N, 0, 0]
    h.uc.mem_write(COMMON, b''.join(struct.pack('<hh', *pcm(i)) for i in range(N)))
    ok(invoke(h, stream, '?RegisterNotificationEvent@Stream@@', h.notification))
    ok(invoke(h, stream, '?SetState@Stream@@', 1)); ok(invoke(h, stream, '?SetState@Stream@@', 2))
    return stream


def amp_state(h):
    return {hex(a): {'sys_ctrl': hex(t.reg[9]), 'audio_ctr': hex(t.reg[6]), 'i2sreg': hex(t.reg[4]),
                     'output_enabled_unmuted': t.output, 'power_down': bool(t.reg[9] & 1)}
            for a,t in h.hw.bus.amps.items()}


def profile_trace(h):
    # Input-independent oracle: compare wire bytes against the pinned vendor blobs.
    patch_records = []
    for name in ('tfa9890_boot.patch', 'tfa9890_rom.patch'):
        data = (REF / name).read_bytes(); pos, records = 6, []
        while pos < len(data):
            length = int.from_bytes(data[pos:pos+2], 'little'); pos += 2
            assert 2 <= length <= len(data) - pos
            records.append(data[pos:pos+length]); pos += length
        patch_records.append(records)
    report = {}
    for addr, side in ((LEFT,'left'), (RIGHT,'right')):
        t = h.hw.bus.amps[addr]
        files = {(0x81,6): side+'.speaker', (0x81,0xe): 'config',
                 (0x81,0xd): side+'_music.preset', (0x82,0): side+'_music.eq'}
        hashes = {}
        for key, suffix in files.items():
            filename = ('tfa9890.' if suffix == 'config' else 'tfa9890_') + suffix
            expected = (REF/filename).read_bytes()
            assert t.params[key] == expected, (side, 'DSP parameter programmed from PE', filename)
            hashes[filename] = sha256(t.params[key]).hexdigest()
        assert t.uploads == list(files), (side, 'RPC verification missing', t.uploads)
        pos = 0
        for patch in patch_records:
            pos = next(i for i in range(pos,len(t.writes)) if t.writes[i:i+len(patch)] == patch) + len(patch)
        report[hex(addr)] = {'revision': hex(t.revision), 'patch_messages': list(map(len, patch_records)),
                             'verified_rpc_sha256': hashes, 'channel_selection': (t.reg[4] >> 3) & 3}
    return report


def position(h, stream, out, check=True):
    ok(invoke(h, stream, '?GetPosition@Stream@@', out))
    result = [h.get(out,8), h.get(out+8,8)]
    if check:
        assert result == [4*len(h.hw.serial) % (4*N), (len(h.hw.apb_bytes) + 16) % (4*N)], ('cursor', result)
    return result


def shutdown_trace(events):
    clock_off, = [index for index, addr, event in events if addr == RT and event == 'serial_clock_off']
    trace = {}
    for addr in (LEFT, RIGHT):
        writes = [index for index, device, event in events if device == addr and event == 'power_down_write']
        write = writes[-1]
        read = next(index for index, device, event in events if device == addr and event == 'power_down_read' and index > write)
        assert write < read < clock_off, 'RT clock stopped before both TFA power-down readbacks'
        trace[hex(addr)] = {'power_down_write_packet': write, 'power_down_read_packet': read}
    trace['rt_serial_clock_off_packet'] = clock_off
    return trace


def trace_success(h, stream):
    dev = h.hw; rt = dev.bus.rt; out = h.alloc(16)
    report = {'profiles': profile_trace(h), 'run': amp_state(h)}
    assert all(t.output for t in dev.bus.amps.values())
    assert [dev.bus.amps[a].reg[6] >> 8 for a in (LEFT,RIGHT)] == [24,24]  # -12 dB
    assert [dev.bus.amps[a].reg[4] >> 3 & 3 for a in (LEFT,RIGHT)] == [1,2]
    assert dev.bus.identities == [(RT,0xfe,'10ec'),(RT,0xff,'5671'),(LEFT,3,'0180'),(RIGHT,3,'0280')]
    # RT reset starts in slave mode. Verify its two nominal clocks and active stereo DAPM route.
    assert dev.bus.serial_clock() and dev.r[PMC][0] & 0xc4 == 0xc4 and dev.r[CAR][0x3ec] >> 29 == 3
    assert dev.r[CAR][0x3ec] & 0xff == 0 and dev.r[CAR][0x50] >> 28 == 0  # 13 MHz strap
    rates = dev.bus.rate(13_000_000)
    assert all(abs(r-48000) < 24 for r in rates), rates
    assert rt[0x1b] & 0x77 == 0 and rt[0x2b] & 0x5454 == 0x4444
    assert rt[0x28] & 0x7070 == 0x2020 and rt[0x2f] & 0x7300 == 0x1000 and not rt[0x1d] & 0x8080
    assert (rt[0x61] & 0xc0c0, rt[0x62] & 0x6600) == (0xc0c0,0x6600)
    report['nominal_hz'] = 48000; report['fixture_pll_lrclk_hz'] = rates
    report['pcm_routing_registers'] = {label:hex(value) for label,value in (
        ('DMA_CSR',dev.r[CHANNEL][0]), ('APB_PTR',dev.r[CHANNEL][0x18]), ('AHB_SEQ',dev.r[CHANNEL][0x14]),
        ('APB_SEQ',dev.r[CHANNEL][0x1c]), ('WCOUNT',dev.r[CHANNEL][0x20]),('APBIF_CTRL',dev.r[APB][0]),
        ('APBIF_TX_CIF',dev.r[APB][0x14]), ('I2S0_RX_SOURCE',dev.r[ROUTE][0]), ('I2S_CTRL',dev.r[I2S][0]),
        ('I2S_RX_CIF',dev.r[I2S][0x14]), ('I2S_OFFSET',dev.r[I2S][8]), ('RT_PLL1',rt[0x81]), ('RT_PLL2',rt[0x82]))}
    positions = {'after_start': position(h,stream,out)}
    start_frames = len(dev.serial)
    assert not h.irq_count and len(dev.serial) > 0 and not dev.amp_samples[LEFT]
    # Let hardware finish a period, take a cursor sample before delivery of its level IRQ.
    for _ in range(1024):
        dev.clock(1)
        if dev.eoc:
            break
    assert dev.eoc, 'no EOC within one complete period'
    positions['eoc_pending'] = position(h,stream,out)
    h.deliver(); positions['eoc_delivered'] = position(h,stream,out)
    assert positions['eoc_pending'] == positions['eoc_delivered'] and h.signals == 1
    for _ in range(6 * 1024 + 200):
        dev.clock(1); h.deliver()
    positions['after_two_wraps'] = position(h,stream,out)
    assert h.irq_count == h.dpc_count == h.signals == len(dev.finished) >= 7
    assert dev.finished == [DMA_BUS + (i % 3)*4096 for i in range(len(dev.finished))]
    ok(invoke(h, stream, '?SetState@Stream@@', 2))
    assert dev.r[CHANNEL][0xc] & ENABLE and not dev.r[I2S][0] & ENABLE
    assert all(not t.output and t.reg[6] & 0x20 and not t.reg[9] & 0x18 for t in dev.bus.amps.values())
    report['paused'] = amp_state(h)
    paused = (len(dev.apb_bytes),len(dev.serial),h.signals,position(h,stream,out))
    dev.clock(2400); h.deliver()
    assert paused == (len(dev.apb_bytes),len(dev.serial),h.signals,position(h,stream,out))
    positions['paused_for_50ms'] = paused[-1]
    ok(invoke(h, stream, '?SetState@Stream@@', 3)); assert all(t.output for t in dev.bus.amps.values())
    positions['resumed'] = position(h,stream,out)
    resume_frames = len(dev.serial)
    for _ in range(1200):
        dev.clock(1); h.deliver()
    assert all(frame == pcm(i % N) for i,frame in enumerate(dev.serial)), 'I2S slot order/content'
    expected = b''.join(struct.pack('<hh',*pcm(i % N)) for i in range(len(dev.apb_bytes)//4))
    assert expected == dev.apb_bytes, 'HAL logical addresses or FIFO contents'
    report['apbif'] = {'frames':len(expected)//4, 'sha256':sha256(dev.apb_bytes).hexdigest()}
    raw_pcm = b''.join(struct.pack('<hh', *frame) for frame in dev.serial)
    fifo_tail = b''.join(struct.pack('<hh', *frame) for frame in dev.fifo)
    assert raw_pcm + fifo_tail == dev.apb_bytes, 'ordered APBIF → I2S transfer accounting'
    report['i2s'] = {'frames': len(dev.serial), 'first_frames': dev.serial[:5],
                     'pending_fifo_frames_before_stop': len(dev.fifo), 'pcm_sha256': sha256(raw_pcm).hexdigest()}
    report['amp_input'] = {}
    enabled_frames = [*range(start_frames, paused[1]), *range(resume_frames, len(dev.serial))]
    for slot,addr in enumerate((LEFT,RIGHT)):
        samples = dev.amp_samples[addr]
        assert [i for i, _ in samples] == enabled_frames, 'missing or premature amp input'
        assert all(pcm(i % N)[slot] == v for i,v in samples)
        report['amp_input'][hex(addr)] = {'active_frames':len(samples), 'first_index':samples[0][0],
            'first_samples':[v for _,v in samples[:5]], 'sha256':sha256(b''.join(struct.pack('<h',v) for _,v in samples)).hexdigest()}
    assert h.signals == h.irq_count == h.dpc_count == len(dev.finished)
    report['completed_period_offsets'] = [p - DMA_BUS for p in dev.finished]
    report['irq_dpc_wavert_events'] = [h.irq_count,h.dpc_count,h.signals]
    begin_stop = len(dev.bus.power_events)
    ok(invoke(h, stream, '?SetState@Stream@@', 0))
    report['shutdown_i2c_order'] = shutdown_trace(dev.bus.power_events[begin_stop:])
    positions['stopped'] = position(h,stream,out,False)
    assert positions['stopped'] == [0,0] and not dev.active and not dev.bus.serial_clock()
    assert dev.r[GLOBAL][0x1c] == 0x80 and dev.r[ROUTE][0] == 2 and dev.r[I2S][8] == 0x20002
    assert not dev.r[APB][0] & ENABLE and not dev.r[I2S][0] & ENABLE
    assert all(t.reg[9] & 0x19 == 1 and t.reg[6] & 0x20 for t in dev.bus.amps.values())
    stopped = (len(dev.serial),len(dev.apb_bytes),h.signals)
    dev.clock(2400); h.deliver(); assert stopped == (len(dev.serial),len(dev.apb_bytes),h.signals)
    report['stopped'] = amp_state(h); report['cursor_bytes_play_write'] = positions
    return report, raw_pcm


def scenario(image, linkmap, name):
    h = ArmAudio(image,linkmap,name)
    stream = open_stream(h,name)
    if stream is None:
        return {'start_device_ntstatus': hex(STATUS[name]), 'mapped_windows_at_exit':len(h.mapped), 'ports':h.ports}, None
    result = invoke(h,stream,'?SetState@Stream@@',3)
    ok(result, STATUS.get(name,0))
    raw_pcm = None
    if name == 'success':
        report, raw_pcm = trace_success(h,stream)
    else:
        dev = h.hw
        assert not h.signals and not dev.apb_bytes and not dev.serial and not any(t.output for t in dev.bus.amps.values())
        out = h.alloc(16); ok(invoke(h,stream,'?GetPosition@Stream@@',out), result)
        occupied = {'dma_owned': CHANNEL, 'apbif_owned': APB, 'i2s_owned': I2S}
        if name in occupied or name == 'bus_owned':
            assert not dev.bus.headers and not any(dev.writes[i] for i in AUDIO_REGIONS)
            if name in occupied:
                assert dev.r[occupied[name]][0] == ENABLE
            else:
                assert not dev.writes
        if name == 'right_nack':
            assert dev.bus.nacks == [(RIGHT,3)] and not any(t.writes for t in dev.bus.amps.values())
        if name == 'wrong_revision':
            assert dev.bus.identities[-1] == (RIGHT,3,'0281') and not any(t.writes for t in dev.bus.amps.values())
        if name == 'stalled':
            assert h.delays[-13:] == [5]+[2]*12 and len(dev.bank_starts) == 1 and not dev.active
            assert h.hits['VerifyProgress'] and not any((sysreg & 0x19) == 0x18 for t in dev.bus.amps.values() for sysreg,_ in t.power)
            assert all(t.reg[9] & 0x19 == 1 and t.reg[6] & 0x20 for t in dev.bus.amps.values())
        report = {'dma_fetched_bytes':len(dev.apb_bytes), 'i2s_frames':len(dev.serial), 'notification_count':h.signals,
                  'nacks':dev.bus.nacks, 'amp_exit':amp_state(h), 'observed_delay_ms':h.delays,
                  'dma_csr_at_exit':hex(dev.r[CHANNEL][0]), 'audio_mmio_writes':sum(dev.writes[i] for i in AUDIO_REGIONS)}
        if name == 'stalled':
            report['shutdown_i2c_order'] = shutdown_trace(dev.bus.power_events)
        if name in occupied:
            report['owner_ctrl_at_exit'] = hex(dev.r[occupied[name]][0])
    assert not h.open_mutex and not h.locks and not h.hw.bus_owned and h.bus_releases == h.held_bus
    ok(invoke(h,stream,'?UnregisterNotificationEvent@Stream@@',h.notification))
    invoke(h,stream,'?FreeBufferWithNotification@Stream@@',h.mdl,4*N)
    assert not h.common and not h.mdl
    # Release PortCls references at modeled teardown via the real IUnknown Release slots.
    for obj in [stream,h.methods[h.ports['Wave']],h.methods[h.ports['Topology']],h.power_adapter]:
        assert h.call(h.get(h.get(obj)+8),obj) == 0
    assert not h.pools and not h.mapped and not h.isr and not h.queued
    if name == 'success':
        assert set(h.watch.values()) <= h.hits.keys(), 'missing executed ARM entry'
    report.update({'run_ntstatus':f'0x{result:08x}', 'ports':list(h.ports), 'mapped_windows':len(REGIONS),
                   'i2c_id_reads':h.hw.bus.identities, 'i2c_packet_headers':h.hw.bus.headers,
                   'event_bus_acquire_release':[h.held_bus,h.bus_releases],
                   'arm_entries':{k:{'va':f'0x{h.sym(k):08x}','hits':v} for k,v in sorted(h.hits.items())}})
    return report, raw_pcm


def main():
    if not __debug__:
        raise SystemExit('Run with assertions enabled (remove -O and PYTHONOPTIMIZE).')
    subprocess.run([sys.executable, '-B', ROOT / 'audio-speaker/profiles.py', '--check', REF], check=True)
    image = (BUILD/'audio-windows/unsigned/MochaAud.sys').read_bytes()
    linkmap = (BUILD/'audio-windows/MochaAud.map').read_bytes()
    result = {'artifact':'audio-windows/unsigned/MochaAud.sys','sha256':PE_HASH,'map_sha256':MAP_HASH,
              'model_sha256': {p.name: sha256(p.read_bytes()).hexdigest() for p in
                               (Path(__file__).with_name(n) for n in ('arm_audio_host.py','speaker_model.py','replay_audio.py'))},
              'fixture': {'ring_bytes': 4*N, 'period_bytes': 4096, 'logical_dma_base': hex(DMA_BUS),
                          'oscillator_hz': 13_000_000, 'lrclk_ticks_per_ms': 48,
                          'raw_gsi': 136, 'mapped_vector': '0x51'},
              'tools':{'python':platform.python_version(),'unicorn':unicorn.__version__,'pefile':pefile.__version__},'scenarios':{}}
    capture = None
    for name in ('success', *STATUS):
        report, raw = scenario(image, linkmap, name)
        result['scenarios'][name] = {'verdict': 'PASS', **report}
        if name == 'success':
            capture = raw
        print(name, 'PASS', flush=True)
    assert capture
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wav:
        wav.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        wav.writeframes(capture)
    wav_bytes = buf.getvalue()
    wav_path = AUDIO / 'arm-audio-i2s0.wav'
    result['i2s_capture'] = {'file': wav_path.name, 'sha256': sha256(wav_bytes).hexdigest(),
                             'channels': 2, 'sample_width_bits': 16, 'nominal_hz': 48000}
    result['scope'] = ('Executed ARMNT PE with modeled Windows/PortCls, DMA, I2C and digital routing. '
                       'Slot capture before DSP and analog output. Single-threaded, nominal LRCLK scheduling.')
    wav_path.write_bytes(wav_bytes)
    path = AUDIO / 'arm-audio-replay.json'
    path.write_text(json.dumps(result, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    print(path, wav_path, sep='\n')


if __name__ == '__main__':
    main()
