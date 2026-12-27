#!/usr/bin/env python3
"""Read-only, offline verification of two pinned Mocha R6 firmware images."""
import hashlib
import json
import mmap
from pathlib import Path
import re
import struct
import uuid

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / 'build/windows-touch-15035-0.2.1.0-r6'
OEM = ROOT / 'build/windows-avwifi-15035/wifi-board'
K = ROOT / '.deps/mocha-touch-kernel-temp/arch/arm/mach-tegra'
U = ROOT / 'build/u-boot-src'
ORIG = ROOT / '.deps/sources/u-boot-2025.10'
STAGED = ROOT / 'build/touch-pe-native-r6-0ly23cfw/stage-r6/src/lib/efi_loader/efi_setup.c'
GOP = uuid.UUID('9042a9de-23dc-4a38-96fb-7aded080516a').bytes_le
MP = uuid.UUID('3fdda605-a76e-4f46-ad29-12f4531b3d08').bytes_le
IMAGES = {'desktop': 'c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c',
          'board': 'b89e6d015c1087e8614abe8317c105366a0b28f9cad2b7dca8bdb24157bb62fa'}
MP_NAMES = re.compile(rb'3fdda605|efi_?mp_?services|mp_?services_?protocol|startup_?this_?ap|startup_?all_?aps|get_?number_?of_?processors', re.I)


def need(ok, what):
    if not ok:
        raise ValueError(what)


def rel(p):
    return p.relative_to(ROOT).as_posix()


def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def j(p):
    return json.loads(p.read_bytes())


def dt_summary(data):
    magic, total, off, strings, _, _, _, _, ns, nb = struct.unpack_from('>10I', data)
    need(magic == 0xd00dfeed and total == len(data) and strings + ns <= total and off + nb <= total, 'invalid FDT header')
    limit, nodes, stack = off + nb, {}, []
    while off + 4 <= limit:
        token, = struct.unpack_from('>I', data, off)
        off += 4
        if token == 1:
            end = data.index(b'\0', off, limit)
            stack.append(data[off:end].decode('ascii'))
            path = '/'.join(stack) or '/'
            nodes[path] = {}
            off = (end + 4) & ~3
        elif token == 2:
            stack.pop()
        elif token == 3:
            length, index = struct.unpack_from('>II', data, off)
            off += 8
            end = data.index(b'\0', strings + index, strings + ns)
            name = data[strings+index:end].decode('ascii')
            nodes['/'.join(stack) or '/'][name] = data[off:off+length]
            off = (off + length + 3) & ~3
        elif token == 9:
            need(not stack, 'open FDT node')
            break
        else:
            need(token == 4, 'unexpected FDT token')
    def words(val):
        return val.rstrip(b'\0').decode('ascii').split('\0') if val else []
    return {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': total,
            'root_compatible': words(nodes['/'].get('compatible')), 'model': words(nodes['/'].get('model')),
            'board_ids': words(nodes['/'].get('nvidia,boardids')),
            'chosen_properties': sorted(nodes.get('/chosen', {})), 'has_cpus': '/cpus' in nodes,
            'cpu_nodes': {p: int.from_bytes(v['reg'], 'big') for p,v in nodes.items() if p.startswith('/cpus/') and v.get('device_type') == b'cpu\0'},
            'explicit_enable_or_release_properties': sorted([p,k] for p,v in nodes.items() for k in ('enable-method','cpu-release-addr') if k in v),
            'psci_compatible_nodes': sorted(p for p,v in nodes.items() if any(x.startswith('arm,psci') for x in words(v.get('compatible')))),
            'firmware_nodes': sorted(p for p in nodes if p == '/firmware' or p.startswith('/firmware/'))}


def audit_image(kind, meta, shared_dt, acceptance, pe_layout):
    img, nm = RELEASE/meta['file'], RELEASE/meta['symbols']
    nmsha = digest(nm)
    need(nmsha == meta['symbols_sha256'], 'nm differs from release')
    syms = {b[2]: int(b[0],16) for s in nm.read_text().splitlines() if len(b := s.split()) == 3}
    base, page = int(meta['entry'], 16), int(meta['file_code_offset'], 16)
    begin, end = page, page + meta['linked_bytes']
    need(base == syms['_start'] and base + meta['linked_bytes'] == syms['_image_binary_end'], 'link span')
    spans = [(begin, end)]
    if kind == 'board':
        a, b = pe_layout['disk_offset'], pe_layout['suffix_offset']
        need(b-a == pe_layout['disk_bytes'] and begin < a < b < end, 'PE RAM disk bounds')
        spans = [(begin,a), (b,end)]
    def pos(s):
        return page + syms[s] - base
    def sites(buf, sig):
        hits = []
        for a,b in spans:
            while (i := buf.find(sig,a,b)) >= 0:
                hits.append(i)
                a = i + 1
        return hits
    with img.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        sha = hashlib.sha256(data).hexdigest()
        need(sha == IMAGES[kind] == meta['image_sha256'] == acceptance['sha256'] and len(data) == meta['bytes'], 'image differs from release')
        need(data[:8] == b'ANDROID!' and struct.unpack_from('<I',data,36)[0] == page, 'Android wrapper')
        def u32(o):
            return struct.unpack_from('<I',data,o)[0]
        def bl(src, delta, dst):
            op = u32(pos(src) + delta)
            imm = op & 0xffffff
            if imm & 0x800000:
                imm -= 1 << 24
            need(op >> 24 == 0xeb and syms[src]+delta+8+imm*4 == syms[dst], f'{src}+{delta:#x} BL {dst}')
            return [f'{src}+{delta:#x}',dst]
        def literal(delta, name):
            need(u32(pos('efi_gop_register') + delta) == syms[name], 'GOP literal: ' + name)
        efi, g = pos('efi_boot_services'), pos('efi_gop_register')
        need(data[efi:efi+8] == b'BOOTSERV' and u32(efi+12) == 200, 'EFI_BOOT_SERVICES')
        need(u32(efi+24+37*4) == syms['efi_locate_protocol'], 'LocateProtocol slot')
        calls = [bl('efi_init_obj_list',0x128,'efi_gop_register'), bl('efi_gop_register',0x1d8,'efi_add_protocol'), bl('efi_gop_register',0x1f0,'efi_add_protocol')]
        if kind == 'desktop':
            calls.insert(0,bl('start_windows',0x34,'efi_init_obj_list'))
        for d,name in [(0x22c,'gop_query_mode'), (0x230,'gop_set_mode'), (0x234,'gop_blt'), (0x238,'efi_guid_device_path'), (0x23c,'efi_gop_guid')]:
            literal(d,name)
        # R1 <- [PC+0x4c] (GOP GUID); R2 <- &gopobj->ops immediately before the second installation.
        need(u32(g+0x1e8) == 0xe59f104c and 0x1e8+8+0x4c == 0x23c and u32(g+0x1ec) == 0xe2842018, 'GOP protocol/interface arguments')
        gh, mh = sites(data,GOP), sites(data,MP)
        need(pos('efi_gop_guid') in gh and not mh, 'protocol GUID scan')
        v = pos('version_string')
        version_bytes, terminator, _ = data[v:v+150].partition(b'\0')
        need(terminator, 'version terminator')
        version = version_bytes.decode('ascii')
        need(version.startswith('U-Boot 2025.10'), 'release version')
        need(meta['dtb_offset'] == end, 'appended DT location')
        dt = data[end:end+meta['dtb_bytes']]
        need(dt == shared_dt and hashlib.sha256(dt).hexdigest() == meta['dtb_sha256'], 'release DTB')
        mp_symbols = [s for s in syms if MP_NAMES.search(s.encode())]
        need(not mp_symbols, 'MP services symbol match')
        return {'image':rel(img),'whole_sha256':sha,'bytes':len(data),'nm':rel(nm),'nm_sha256':nmsha,
                'version':version,'scanned_linked_file_spans_half_open':spans,'boot_services_va':hex(syms['efi_boot_services']),
                'boot_services_revision':hex(u32(efi+8)), 'boot_services_header_size':u32(efi+12),'LocateProtocol_slot_offset':'0xac',
                'LocateProtocol_pointer':hex(u32(efi+0xac)),'checked_calls':calls,'gop_guid_va':hex(syms['efi_gop_guid']),
                'gop_method_literals':{s:hex(syms[s]) for s in ('gop_query_mode','gop_set_mode','gop_blt')},
                'GOP_guid_file_offsets':gh,'MP_guid_file_offsets':mh,'MP_symbol_matches':mp_symbols,'appended_dtb_offset':end}


def main():
    bounds, hw, layout = [j(RELEASE/f) for f in ('image-bounds.json','physical-acceptance.json','pe-firmware/layout.json')]
    dtfile, factory = RELEASE/'pe-firmware/board-touch.dtb', OEM/'miui-cn-board.dtb'
    d, orig = dt_summary(dtfile.read_bytes()), dt_summary(factory.read_bytes())
    need(d['cpu_nodes'] == {f'/cpus/cpu@{i}':i for i in range(4)} and not orig['has_cpus'], 'DTB identities')
    for x in (d,orig):
        need(not x['psci_compatible_nodes'] and not x['explicit_enable_or_release_properties'], 'DT contract fields')
    provenance = j(OEM/'oem-board.json')
    need(orig['sha256'] == provenance['dtb_sha256'] and orig['bytes'] == provenance['dtb_bytes'], 'OEM provenance')
    factory_files = [(OEM/'xiaomi-mocha_user_defconfig','b2125da5d7c9947b74d3ef3f221dd83f9e36a128'),
                     (K/'board-ardbeg.c','26bf003234daf7f9c5bae71c6ba9e12e91f277f8'),
                     (K/'platsmp.c','209c92ca7bc57b398c720b213aba1c0d583888e2'),(K/'reset.c','d6ca89d99bdcecd4876175749620e083bdf1034a')]
    for p,blob in factory_files:
        v = p.read_bytes()
        need(hashlib.sha1(b'blob '+str(len(v)).encode()+b'\0'+v).hexdigest() == blob, 'MiCode git blob: '+str(p))
    dt = dtfile.read_bytes()
    results = {k:audit_image(k,bounds['images'][k],dt,hw[h],layout) for k,h in [('desktop','original_tf_desktop'),('board','ram_pe')]}
    # Search distinct MP Services identifiers, not substring "mp" (e.g. SMP/SMBIOS).
    search = []
    for root in (ORIG,U):
        bases = [root/'include',root/'lib/efi_loader',root/'arch/arm/mach-tegra',root/'board/xiaomi/mocha']
        files = sorted({p for tree in bases for p in tree.rglob('*') if p.is_file() and p.suffix in ('.h','.c','.S','.inc','.rst','.dts','.dtsi')})
        matches = [rel(p) for p in files if MP_NAMES.search(p.read_bytes())]
        need(files and not matches,'source identifier search: '+str(matches))
        search.append({'root':rel(root),'subtrees':[str(p.relative_to(root)) for p in bases],'searched_files':len(files),'matches':matches})
    config_flags = ['CONFIG_TARGET_MOCHA=y', 'CONFIG_TEXT_BASE=0x80A00000', 'CONFIG_SKIP_LOWLEVEL_INIT=y',
                    'CONFIG_TEGRA_PRAM=y', 'CONFIG_EFI_LOADER=y', 'CONFIG_VIDEO=y', '# CONFIG_MP is not set']
    factory_flags = ['CONFIG_TEGRA_USE_SECURE_KERNEL=y', 'CONFIG_SMP=y', 'CONFIG_NR_CPUS=4', '# CONFIG_ARM_PSCI is not set']
    for cfg, flags in [(ROOT/'build/mocha/.config',config_flags),(factory_files[0][0],factory_flags)]:
        need(set(flags) <= set(cfg.read_text().splitlines()), 'configuration drift: '+str(cfg))
    setup_sum = j(RELEASE/'desktop/verification.json')['touch_source_sha256']['efi_setup.c']
    need(digest(STAGED) == setup_sum and not MP_NAMES.search(STAGED.read_bytes()), 'exact staged EFI setup')
    paths = [ROOT/'Makefile',ROOT/'.deps/sources/u-boot_2025.10.orig.tar.bz2', ROOT/'build/mocha/.config', U/'doc/board/xiaomi/mocha.rst',
             STAGED,U/'lib/efi_loader/efi_gop.c',U/'lib/efi_loader/efi_boottime.c',U/'include/efi_api.h',ROOT/'windows-desktop/touch-board/build_firmware.py',
             *[RELEASE/f for f in ('image-bounds.json','physical-acceptance.json','desktop/verification.json','board/receipt.json','pe-firmware/layout.json','pe-firmware/board-handoff.json')],
             dtfile, factory,OEM/'oem-board.json',ROOT/'wifi-board/oem_board.py',ROOT/'README.md',ROOT/'mocha_probe.c',*[p for p,_ in factory_files]]
    record = {'format':'mocha-r6-offline-platform-contract-v1', 'scope':'static release originals, not a live protocol query',
              'guid_efi_byte_order':{'GOP':GOP.hex(),'PI_MP_SERVICES':MP.hex()},'release':results,'R6_dtb':d,'MIUI_factory_dtb':orig,
              'MIUI_parent_boot_img_receipt_only':{k:provenance[k] for k in ('archive','member','boot_crc32','boot_sha256','boot_bytes','dtb_offset')},
              'U-Boot_retained_base_flags':config_flags, 'MiCode_Mocha_defconfig_flags':factory_flags,
              'MP_source_identifier_search':search,'MiCode_git_commit':'79b4898e25fe3b506ff902e182b47068598c838a',
              'MiCode_git_blobs':{rel(p):b for p,b in factory_files},'source_and_receipt_sha256':{rel(p):digest(p) for p in paths}}
    print(json.dumps(record, indent=2))


if __name__ == '__main__':
    main()
