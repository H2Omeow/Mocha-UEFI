#!/usr/bin/python3 -B
"""Compare isolated AP identity receipts with rows consumed by the stock 15035 HAL."""
import argparse
import hashlib
import json
from pathlib import Path
import stat
import struct
import sys

HERE = Path(__file__).resolve().parent
TRI, ROOT = HERE.parent, HERE.parents[1]
UNIT = ROOT / 'build/windows-triad-r7/cpu-handoff'
ENUM = TRI / 'cpu-hal-enumeration'
HAND = TRI / 'cpu-handoff'
LEGACY = '386774f97c59a4c7c9fa8e531141d356926774a8d670b51ce0f773759eb2f7a6'
UNIT_META = '2874b085ba9bdda5f767d2ea762d2afe23e66f2e3e2f10f93515bbdd93cd9df2'
ENUM_META = '236fadf8ee83ffec627d4d93db66ba98dfdecef3a3b59aed0e3723ef93912881'
CPUS = (1, 2, 3)


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def pinned(path, digest):
    need(stat.S_ISREG(path.lstat().st_mode), 'Not a regular file: ' + str(path))
    data = path.read_bytes()
    need(hashlib.sha256(data).hexdigest() == digest, 'Input changed: ' + str(path))
    return data


def resident(rt, raw, symbols, uid, descriptor, bank):
    ap = rt.AP(raw, symbols, uid, descriptor, target=1 << bank)
    if descriptor != bank:
        need(ap.run(ap.entry) == 'hold' and ap.m.reg_read(rt.REG[12]) == 7 and
             ap.m.reg_read(rt.arm.UC_ARM_REG_PC) == ap.page + symbols['mocha_late_hold'] + 8,
             'Wrong rejection stage for the interface mismatch')
        need(ap.loads.count(rt.GICD+0x800) == 1 and rt.GICC not in ap.loads and not ap.stores and
             bytes(ap.m.mem_read(ap.page, 4096)) == ap.initial, 'Mismatch produced side effects')
        return dict(aff0=uid, declared_iface=descriptor, fixture_iface=bank, stop='hold', stored_words=0)

    ap.arm()  # Checks all six writes, their order and that the rest of the page is unchanged.
    need(ap.loads.count(rt.GICD+0x800) == ap.loads.count(rt.GICC) == 1, 'Did not check bank and interface')
    armed = ap.word(ap.page + 0xf20)
    ap.qualify()  # Owner SGI supplied by this fixture, not observed on the tablet.
    ready, generation, mpidr, iface, page, wait = struct.unpack('<6I', ap.m.mem_read(ap.page+0xf20, 24))
    need((armed, ready) == (rt.ARMED, rt.READY) and generation == ap.gen and mpidr == 0x80000000 | uid
         and iface == bank and page == ap.page and wait == ap.wait, 'Unexpected qualified record')
    return dict(aff0=uid, declared_iface=descriptor, fixture_iface=bank, stop='qualified_model_wait',
                mpidr=mpidr, interface=iface, page=page, generation=generation, wait_pc=wait)


def variant(base, interfaces, pages, disabled):
    # Private copy only: preserve descriptor order, UID, MPIDR and the BSP / GICD records.
    data = bytearray(base)
    for uid in CPUS:
        off = 44 + uid * 76
        need(data[off:off+2] == bytes((11,76)) and struct.unpack_from('<III', data, off+4) == (uid,uid,1),
             'Not the held four-CPU publisher layout')
        struct.pack_into('<I', data, off+4, interfaces[uid])
        struct.pack_into('<Q', data, off+24, pages[uid])
        if uid in disabled:
            struct.pack_into('<I', data, off+12, 0)
    data[9] = 0
    data[9] = -sum(data) & 255
    return bytes(data)


def compare(raw, madt, hal, selector, qualified):
    enumeration = hal.consume(raw, madt)
    rows = enumeration['rows']
    need(enumeration['descriptor_count'] == 4 and enumeration['enabled_count'] == len(rows)
         and rows[0]['uid'] == rows[0]['interface'] == 0, 'Unexpected stock HAL enumeration')
    slots = selector.check_slots(raw, enumeration, range(5))
    joined = []
    for slot, row in enumerate(rows):
        selected = slots[slot]
        need(selected['index'] == slot and selected['slot_byte_offset'] == slot*56 and
             selected['result'] == 'selected_before_copy' and selected['copy_destination'] == row['mapped_va']+0x18
             and selected['context_copied'] is False, 'Wrong HAL selection or copy boundary')
        if slot == 0:
            continue
        # Match the stored affinity to this row, not to its compacted Windows slot.
        uid = row['uid']
        entry = qualified[uid]
        need(entry['stop'] == 'qualified_model_wait' and row['mpidr_present'] == 1 and
             row['lookup_id'] == row['interface'], 'Unexpected receipt or HAL interface semantics')
        checks = {'affinity': (entry['mpidr'] & 0xffffff) == row['mpidr'],
                  'interface': entry['interface'] == row['interface'], 'page': entry['page'] == row['parked_address']}
        joined.append(dict(slot=slot, uid=uid, row_iface=row['interface'], row_pa=row['parked_address'],
                           failures=[k for k,v in checks.items() if not v]))
    need(all(s['result'] == 'no_parked_address' for s in slots[len(rows):4]) and
         slots[4]['result'] == 'outside_capacity', 'Unexpected tail slots')
    return dict(madt_sha256=hashlib.sha256(madt).hexdigest(), rows=joined, all_secondary_pairs_match=
                len(joined) == 3 and {r['uid'] for r in joined} == set(CPUS) and not any(r['failures'] for r in joined))


def measure():
    previous = json.loads(pinned(HERE/'receipt.json', LEGACY))
    meta = json.loads(pinned(UNIT/'verification.json', UNIT_META))
    enumeration = json.loads(pinned(ENUM/'receipt.json', ENUM_META))
    need(meta['board']['owner'] is None and meta['board']['resident_linked_to_board'] is False and
         meta['image_packed'] is False and meta['hardware_executed'] is False, 'Unexpected resident provenance')
    raw = pinned(UNIT/'resident.bin', meta['resident']['sha256'])
    nm = pinned(UNIT/'resident.nm', meta['artifact_sha256']['resident.nm'])
    names = [line.split() for line in nm.decode('ascii').splitlines()]
    symbols = {n:int(a,16) for a,_,n in names}
    need(len(symbols) == len(names) and symbols['resident_enter'] == meta['resident']['entry_offset'], 'Wrong resident map')
    pinned(HAND/'resident_tests.py', meta['sources_sha256']['resident_tests.py'])
    for mod in ('field_inputs', 'hal', 'selector', 'tables'):
        pinned(ENUM/(mod+'.py'), enumeration['sources_sha256'][mod+'.py'])
    sys.path[:0] = [str(HAND), str(ENUM), str(ROOT/'windows-desktop')]
    import resident_tests as rt
    import field_inputs, hal, selector, tables

    rotated = previous['host_models']['rotated']
    bank = {e['fixture_aff0']: e['fixture_banked_iface'] for e in rotated['entries']}
    identity = {r['uid']: r['declared_iface'] for r in rotated['hal_slots']}
    need(identity == {1:1,2:2,3:3} and bank == {1:3,2:1,3:2} and rotated['native_witness_accepts'] is True,
         'Legacy comparison changed')
    groups = {name: {uid: resident(rt, raw, symbols, uid, descriptor[uid], actual[uid]) for uid in CPUS}
              for name,descriptor,actual in [('identity',identity,identity), ('stale_descriptor',identity,bank),
                                             ('rotated_match',bank,bank)]}
    ready = groups['rotated_match']; pages = {uid:r['page'] for uid,r in ready.items()}
    need(len(set(pages.values())) == 3, 'Modeled parking pages alias')
    wrong_pages = {uid:pages[uid % 3 + 1] for uid in CPUS}
    hal_raw, releases = field_inputs.load()
    need(all(r['hal_sha256'] == hal.HAL_SHA256 and r['wim_index']['build'] == '15035' for r in releases.values()),
         'Wrong Windows input')
    base = tables.load_cases()['candidate_four']
    need(base.sha256 == enumeration['cases']['candidate_four']['madt_sha256'], 'Wrong held table')
    cases = {}
    for label,ifaces,addresses,disabled in [('matched',bank,pages,()), ('stale_iface',identity,pages,()),
                                            ('swapped_pages',bank,wrong_pages,()), ('gap_uid1',bank,pages,(1,))]:
        case = compare(hal_raw, variant(base.data, ifaces, addresses, disabled), hal, selector, ready)
        expected = {'stale_iface':['interface'], 'swapped_pages':['page']}.get(label, [])
        need(all(r['failures'] == expected for r in case['rows']) and
             case['all_secondary_pairs_match'] == (label == 'matched') and
             [(r['slot'],r['uid']) for r in case['rows']] == ([(1,2),(2,3)] if disabled else [(1,1),(2,2),(3,3)]),
             'Incorrect cross-check: ' + label)
        cases[label] = case
    return dict(schema='mocha-resident-hal-pair/1', legacy_receipt_sha256=LEGACY, enum_receipt_sha256=ENUM_META,
                resident_release_sha256=UNIT_META, resident_sha256=meta['resident']['sha256'], hal_sha256=hal.HAL_SHA256,
                resident_runs={k:list(v.values()) for k,v in groups.items()}, host_table_comparisons=cases,
                owner_identified=False, resident_linked_to_board=False, device_access=False, windows_booted=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--verify', action='store_true'); mode.add_argument('--record', action='store_true')
    args = parser.parse_args()
    data = (json.dumps(measure(), sort_keys=True, indent=2)+'\n').encode('ascii')
    result = HERE/'resident-pair.json'
    if args.record:
        with result.open('xb') as out:
            out.write(data)
    else:
        need(result.read_bytes() == data, 'Resident/HAL comparison differs')
    print('9 resident runs, 4 modeled MADTs, 20 HAL selections; SHA-256:', hashlib.sha256(data).hexdigest())


if __name__ == '__main__':
    main()
