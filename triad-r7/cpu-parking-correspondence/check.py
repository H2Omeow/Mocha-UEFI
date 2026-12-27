#!/usr/bin/python3 -B
"""Offline cross-check of the held R7 AP entry, its PARK trace and the 15035 HAL rows."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import stat
import struct
import sys
import tempfile

import unicorn as uc
from unicorn import arm_const as arm

HERE = Path(__file__).resolve().parent
ROOT, TRIAD = HERE.parents[1], HERE.parent
BOARD = ROOT / 'build/windows-triad-r7/board'
HAL = TRIAD / 'cpu-hal-enumeration/receipt.json'
FIELD = TRIAD / '2026-12-02-passive-pe1-run2.json'
GATE = ROOT / 'mocha_winacpi.c'
FIXTURE = ROOT / 'cpu-r6/firmware/test_ap_witness.py'
PINS = {
    BOARD / 'firmware-prefix.bin': '823f70a2f49b2e5795fbd1c22a217670f4d06c8f665919cecb0bfd2e3c7d0205',
    BOARD / 'firmware-suffix.bin': 'c3ac4b7a033f27b27b3ca65023e10fda7c0f430180fac733871feafe0dda38d2',
    BOARD / 'firmware.nm': '10691b58cd724f034d0c3953da5629c39b32d50215f7176fb9faee2d5b640482',
    HAL: '236fadf8ee83ffec627d4d93db66ba98dfdecef3a3b59aed0e3723ef93912881',
    FIELD: '7f329c6fb92065d324a86ca82147320da1354120e37c3f12a339b5d64500b39b',
    GATE: '1f5df59c5365b2374365b14504edb3386fc9860efcf4763b6f04757fc2709985',
    FIXTURE: '58d0741d31b09ec86f00bb161c99a59bc64b226b4c962532ad41683f4e93095e',
}
PAGE, TRACE, GICD, GICC = 4096, 0x91400000, 0x50041000, 0x50042000
REG = [getattr(arm, 'UC_ARM_REG_R%d' % i) for i in range(13)]
CPUS = (1, 2, 3)


def need(test, message):
    if not test:
        raise ValueError(message)


def pinned(path):
    need(stat.S_ISREG(path.lstat().st_mode), 'Not a regular host file: ' + str(path))
    data = path.read_bytes()
    need(sha256(data).hexdigest() == PINS[path], 'Input changed: ' + str(path))
    return data


def routines():
    prefix = pinned(BOARD / 'firmware-prefix.bin')
    suffix = pinned(BOARD / 'firmware-suffix.bin')
    symbols = {}
    for line in pinned(BOARD / 'firmware.nm').decode('ascii').splitlines():
        fields = line.split()
        if len(fields) == 3:
            symbols.setdefault(fields[2], []).append(int(fields[0], 16))

    def sym(name):
        need(len(symbols.get(name, ())) == 1, 'Missing/ambiguous symbol ' + name)
        return symbols[name][0]

    base, lo, hi, params = map(sym, ('_start', 'diagnostic_media', 'diagnostic_media_end', 'mocha_ap_entry_params'))
    entry, split, park, end = map(sym, ('mocha_ap_entry', 'mocha_ap_entry_text_end', 'parking_v1', 'parking_v1_end'))
    header, = struct.unpack_from('<I', prefix, 36)
    need(prefix[:8] == b'ANDROID!' and header == 2048 and len(prefix) == header + lo - base
         and hi-lo == 256 << 20 and params == hi and suffix[:12] == bytes(12), 'Unexpected packed layout')
    need(base <= entry < split == park < end <= lo and end-park <= PAGE//2, 'Unexpected code extents')
    code = prefix[header+entry-base:header+split-base]
    need(struct.unpack_from('<I', code, len(code)-4)[0] == params, 'Entry literal does not identify the parameter block')
    return entry, params, code, prefix[header+park-base:header+end-base]


def run_ap(parts, mailbox, affinity, target_iface):
    entry, params, code, park = parts
    page, trace = mailbox + affinity*PAGE, TRACE + affinity*PAGE
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
    rx, rw = uc.UC_PROT_READ | uc.UC_PROT_EXEC, uc.UC_PROT_READ | uc.UC_PROT_WRITE
    code_base = entry & -PAGE
    m.mem_map(code_base, ((entry+len(code)-code_base+PAGE-1)//PAGE)*PAGE, rx)
    m.mem_write(entry, code)
    m.mem_map(params & -PAGE, PAGE, uc.UC_PROT_READ)
    m.mem_write(params, struct.pack('<3I', mailbox, GICC, TRACE))
    m.mem_map(mailbox, 4*PAGE, rx)
    for uid in range(4):
        m.mem_write(mailbox+uid*PAGE, struct.pack('<I', 0xffffffff))
        if uid:
            m.mem_write(mailbox+uid*PAGE+0x800, park)
    m.mem_map(TRACE, 4*PAGE, rw)
    m.mem_map(GICC, PAGE, rw)
    m.mem_map(GICD, PAGE, uc.UC_PROT_READ)
    m.mem_write(GICD+0x800, bytes([1 << target_iface]))
    m.reg_write(arm.UC_ARM_REG_CPSR, 0x1d3)
    # Privileged CPU inputs and writes live only in this emulator instance.
    mpidr, midr, sctlr, actlr = (0,0,0,5), (0,0,0,0), (0,1,0,0), (0,1,0,1)
    cp = {mpidr: 0x80000000 | affinity, midr: 0x412fc0f1, sctlr: 0x00c50078, actlr: 0}
    entered, stopped, target_reads, writes, cp_writes = [], [], [], [], []

    def instruction(u, pc, size, _):
        need(size == 4 and (entry <= pc < entry+len(code)-4 or page+0x800 <= pc < page+0x800+len(park)),
             'PC outside linked entry/selected parking stub')
        if pc == page+0x800:
            entered.append([u.reg_read(r) for r in REG[:4]])
        op, = struct.unpack('<I', u.mem_read(pc, 4))
        if op == 0xe320f003:  # WFI; stop before waiting, never simulate delivery here.
            stopped.append(pc); u.emu_stop(); return
        if op & 0xff000f10 == 0xee000f10:
            key, rt = (op>>21 & 7, op>>16 & 15, op & 15, op>>5 & 7), op>>12 & 15
            need(key in cp and rt < len(REG), 'Unexpected CP15 transfer')
            if op & (1 << 20):
                u.reg_write(REG[rt], cp[key])
            else:
                need(key in (actlr, sctlr), 'Unexpected CP15 destination')
                cp[key] = u.reg_read(REG[rt]); cp_writes.append(key)
            u.reg_write(arm.UC_ARM_REG_PC, pc+4)

    def store(u, access, addr, size, val, _):
        need(size == 4 and (addr in (GICC, GICC+4, GICC+8) or trace <= addr <= trace+36),
             'Write outside simulated GICC or own trace')
        writes.append((addr, val))

    def distributor_read(u, access, addr, size, val, _):
        target_reads.append((addr, size))

    m.hook_add(uc.UC_HOOK_CODE, instruction)
    m.hook_add(uc.UC_HOOK_MEM_WRITE, store)
    m.hook_add(uc.UC_HOOK_MEM_READ, distributor_read, begin=GICD, end=GICD+PAGE-1)
    m.emu_start(entry, 0, count=180)
    need(entered == [[page, affinity, GICC, trace]] and len(stopped) == 1 and not target_reads,
         'Wrong entry arguments, stop point, or unexpected distributor read')
    need(cp_writes == [actlr, sctlr] and writes[:3] == [(GICC,1), (GICC+4,255), (GICC+8,0)],
         'Unexpected initialization in the model')
    buf = bytes(m.mem_read(trace, 40)); words = struct.unpack('<10I', buf)
    need(words[:3] == (0x4b524150, cp[mpidr], cp[midr]) and words[3] & 31 == 0x13 and
         words[4:] == (cp[sctlr], 1, 1, 1, 0, 0), 'Incomplete first PARK wait record')
    return dict(fixture_aff0=affinity, fixture_banked_iface=target_iface, parking_r1=entered[0][1],
                parking_page=entered[0][0], stub_pc=page+0x800, trace_page=entered[0][3],
                stopped_before_wfi=stopped[0], distributor_reads=target_reads, trace_hex=buf.hex()), buf


def join_rows(case, entries):
    rows, selectors = case['enumeration']['rows'], case['post_fill_selector']
    joined = []
    for ix, row in enumerate(rows):
        s = selectors[ix]
        uid = row['uid']
        need(s['index'] == ix and s['slot_byte_offset'] == ix*56 and s['result'] == 'selected_before_copy'
             and s['uid_in_selected_record'] == uid and s['copy_destination'] == row['mapped_va']+0x18
             and s['context_copied'] is False, 'Wrong HAL slot or copy boundary')
        if uid == 0:
            continue
        ap = entries[uid]
        need(row['mpidr'] == ap['fixture_aff0'] and row['parked_address'] == ap['parking_page']
             and row['interface'] == ap['parking_r1'], 'Firmware and HAL row differ')
        joined.append(dict(slot=ix, uid=uid, declared_iface=row['interface'], declared_page=row['parked_address']))
    return joined


def measure():
    hal, field = json.loads(pinned(HAL)), json.loads(pinned(FIELD))
    four, gap = [hal['cases'][k] for k in ('candidate_four', 'gap_uid1')]
    need(not hal['physical_experiment'] and hal['windows_scheduled_four'] is None and
         four['madt_sha256'] == '160d7bf1462f6af310cdb5391380004610bb778e28138448b3b7a2d7a9a190b2', 'Wrong HAL control')
    observed = field['cpu']
    need(observed['windows_active_logical'] == observed['madt_enabled'] == 1 and observed['cpu0_schedule_ok'] is True,
         'Field observation changed')
    parts = routines()
    mailbox = four['enumeration']['rows'][0]['parked_address']
    need(mailbox == 0x80800000, 'Not the board table fixture')
    source = pinned(GATE).decode('utf-8')
    pinned(FIXTURE)
    sys.path.insert(0, str(FIXTURE.parent))
    import test_ap_witness as witness
    need(Path(witness.__file__).resolve() == FIXTURE, 'Wrong witness fixture')
    groups, snapshots = {}, {}
    with tempfile.TemporaryDirectory(prefix='mocha-ap-correspondence-') as work:
        gate = witness.compile_gate(Path(work), source)
        for label, mapping in [('identity', (1,2,3)), ('rotated', (3,1,2))]:
            records, snapshot = {}, bytearray(4*PAGE)
            for uid, iface in zip(CPUS, mapping):
                facts, trace = run_ap(parts, mailbox, uid, iface)
                snapshot[uid*PAGE:uid*PAGE+len(trace)] = trace
                records[uid] = facts
            witness.check(gate, label, bytes(snapshot), 3, 0)
            joined = join_rows(four, records)
            compact = join_rows(gap, records)
            need([(s['slot'], s['uid']) for s in compact] == [(1,2), (2,3)] and
                 gap['post_fill_selector'][3]['result'] == 'no_parked_address', 'Wrong compacted row control')
            mismatch = [s['uid'] for s in joined if s['declared_iface'] != records[s['uid']]['fixture_banked_iface']]
            need(mismatch == ([] if label == 'identity' else [1,2,3]), 'Wrong banked interface comparison')
            groups[label] = dict(entries=list(records.values()), hal_slots=joined, gap_uid1_slots=compact,
                                 native_witness_accepts=True, mismatched_interfaces=mismatch)
            snapshots[label] = snapshot
        need(snapshots['identity'] == snapshots['rotated'], 'Unexpected difference in legacy witness bytes')
        missing = snapshots['rotated'][:]; missing[PAGE:PAGE+40] = bytes(40)
        witness.check(gate, 'missing CPU1', bytes(missing), 2, 5)
    return dict(schema='mocha-park-correspondence/1', input_sha256={str(k.relative_to(ROOT)):v for k,v in PINS.items()},
                host_models=groups, legacy_snapshots_identical=True, missing_cpu1_native_witness_accepts=False,
                field=dict(photo_ref=field['photo_refs']['cpu_gpu'], active_logical=observed['windows_active_logical'],
                           cpu0_scheduled=observed['cpu0_schedule_ok'], secondary_entry=None, banked_interfaces=None),
                new_physical_experiment=False, windows_booted_by_this_check=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--verify', action='store_true'); mode.add_argument('--record', action='store_true')
    args = p.parse_args()
    raw = (json.dumps(measure(), sort_keys=True, indent=2) + '\n').encode('ascii')
    path = HERE / 'receipt.json'
    if args.record:
        with path.open('xb') as f:
            f.write(raw)
    else:
        need(path.read_bytes() == raw, 'Correspondence receipt differs')
    print('6 linked AP runs; native gate accepts both mappings, rejects missing CPU1; SHA-256:', sha256(raw).hexdigest())


if __name__ == '__main__':
    main()
