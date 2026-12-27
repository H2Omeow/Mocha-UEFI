"""Fail-closed acceptance of the two RAM firmware exteriors; no target execution."""
import json
import re
import struct
import sys

from board_namespace import IASL, body
from build_firmware import DISK_SIZE, FASTBOOT_MAX_DOWNLOAD, PAGE, ROOT, USR, WRAP, digest
from build_sd_diagnostic import require, run, sha
from guard_checks import exercise
from host_gates import fill, witness

sys.path.insert(0, str(ROOT / 'windows-desktop/avwifi-board'))
from check_r6 import AUDIO_MEM, resources

GPU = 'b1eb27d826af58bc55201a698061c3aab806900ac4be76798ea5cf82a9c084fc'
R6_RAM_NO_RADIO = 'ed1aa7b1f329c4bd16636b6cd4df8bb22220eb79ea17274b38e4237945e11aa5'
REPLAY = ROOT / 'build/windows-avwifi-15035-r6-delta/signed-replay/speaker-armnt.json'


def tables(work, out, plain, candidate, base, speaker, gpu, extra, r6):
    before = fill(work, 'host-control', plain.read_text())
    after = fill(work, 'host-triad', candidate.read_text())
    require(digest(gpu) == GPU and len(speaker) == 227 and len(extra) == 94, 'Wrong table sizes or GPU')
    require(body(r6.read_bytes(), b'DSDT') == base.replace(b'XCID', b'_CID') + speaker,
            'Speaker or earlier namespace differs from R6')
    report = {}
    for n in (1, 4):
        old, new = before[n], after[n]
        ext = extra if n == 4 else b''
        require(body(old['DSDT'], b'DSDT') == base + ext and body(new['DSDT'], b'DSDT') == base + speaker + ext,
                'Only AUD0 may change in either DSDT')
        require(all(old[s] == new[s] for s in ('FACP','APIC','GTDT','SSDT')) and new['SSDT'] == gpu,
                'MADT/FADT/GTDT/GPU differ from control')
        # DSDT grows in-place; only checksum and pointer to following GPU can move in the roots.
        for sig, width in (('RSDT',4),('XSDT',8)):
            a, b = old[sig], new[sig]
            require(a[:9] == b[:9] and a[10:36+3*width] == b[10:36+3*width] and
                    int.from_bytes(b[-width:], 'little') - int.from_bytes(a[-width:], 'little') == 224,
                    'Unexpected root table change')
        file = out / f'dsdt-{n}cpu.aml'
        file.write_bytes(new['DSDT'])
        stem = work / f'acpica-{n}cpu'
        run([IASL,'-d','-p',stem,file])
        dsl = re.sub(r'//[^\n]*|/\*.*?\*/', '', stem.with_suffix('.dsl').read_text(), flags=re.S)
        devices = re.findall(r'\bDevice\s*\((\w+)\)', dsl)
        require(devices == ['CPU0','SDC3','MTCH','AUD0'] + (['CPU1','CPU2','CPU3'] if n == 4 else []) and
                dsl.count('"ACPI0007"') == n and 'Name (XCID, 0x400DD041)' in dsl and
                'Name (_HID, "MCHA0001")' in dsl, 'Touch/CPU/no-radio/SD identity changed')
        audio = resources(dsl, 'AUD0', AUDIO_MEM, 136, 'MOCH0002')
        sd = resources(dsl, 'SDC3', [(0x700b0400,0x200)], 51, 'MOCH0003')
        aud = dsl.split('Device (AUD0)', 1)[1].split('Device (', 1)[0]
        require(all(x in aud for x in ('Name (_UID, Zero)', 'Name (_STA, 0x0F)', 'Name (_CCA, Zero)')) and
                all(x not in aud for x in ('OperationRegion', 'Method (', 'Store (')), 'AUD0 gained an active owner')
        m = new['APIC']
        for i in range(n):
            pos = 44 + i*76
            require(m[pos:pos+2] == bytes([11,76]) and struct.unpack_from('<5IQQ',m,pos+4) ==
                    (i,i,1,1,176+i,0x80800000+i*4096,0x50042000) and struct.unpack_from('<Q',m,pos+68)[0] == i,
                    'GICC interface/UID, enable, PMU, MPIDR or parking address differs')
        require(m[44+n*76:46+n*76] == bytes([12,24]) and len(m) == 44+n*76+24, 'GICD/population mismatch')
        report[str(n)] = dict(devices=devices, bytes=len(new['DSDT']), dsdt_sha256=sha(file),
                              control_bytes=len(old['DSDT']), control_dsdt_sha256=digest(old['DSDT']),
                              madt_fixture_bytes=len(m), madt_fixture_sha256=digest(m), gicc_uids=list(range(n)))
    require(report['1']['dsdt_sha256'] == R6_RAM_NO_RADIO, 'Single-CPU DSDT differs from published R6 AV RAM no-radio digest')
    (out / 'gpu.aml').write_bytes(gpu)
    return dict(branches=report, speaker_resource=audio, physical_sd=sd, speaker_aml_bytes=len(speaker),
                speaker_aml_sha256=digest(speaker), cpu_extension_bytes=len(extra), cpu_extension_sha256=digest(extra),
                gpu=dict(hid='MOCH0016', mmio=[['0x57000000','0x01000000'],['0x58000000','0x01000000']],
                         gsi=[189,190], bytes=len(gpu), sha256=digest(gpu)),
                method='Production winacpi_fill/header and U-Boot table structs/checksum, native little-endian C. Synthetic physical pointers/resources; all headers/checksums/roots verified. AML independently decoded by iASL; this was not a boot.')


def tree(dtb):
    get = USR / 'bin/fdtget'
    def cells(n,p): return [int(x,16) for x in run([get,'-t','x',dtb,n,p]).split()]
    def string(n,p): return run([get,'-t','s',dtb,n,p]).strip()
    root, sensor = '/thermal-zones', '/thermal-sensor@700e2000'
    zones = run([get,'-l',dtb,root]).split()
    require(zones == ['cpu','mem','gpu','pllx'] and cells(sensor,'reg') == [0x700e2000,4096] and
            string(sensor,'compatible') == 'nvidia,tegra124-soctherm', 'Wrong thermal controller')
    phandle, = cells(sensor,'phandle')
    for i,z in enumerate(zones):
        node = root + '/' + z
        require(cells(node,'thermal-sensors') == [phandle,i] and cells(node,'polling-delay') == [1000] and
                cells(node,'polling-delay-passive') == [1000] and not run([get,'-l',dtb,node]).strip(), 'Thermal zone changed: '+z)
    sd1, sd3, emmc = '/sdhci@700b0000', '/sdhci@700b0400', '/sdhci@700b0600'
    require(string(sd3,'status') == 'okay' and string(sd1,'status') == string(emmc,'status') == 'disabled' and
            cells(sd3,'reg') == [0x700b0400,512] and cells(sd3,'interrupts') == [0,19,4] and
            cells('/memory','reg') == [0x80000000,0x80000000], 'Storage or DRAM profile changed')
    return dict(sha256=sha(dtb), thermal=dict(controller=hex(0x700e2000),size=4096,channels=zones,
                polling_ms=1000,passive_polling_ms=1000,explicit_trip_children=False,
                runtime_temperature_or_cutoff_verified=False),sdmmc3='okay',sdmmc1='disabled',emmc='disabled')


def linked(work, control, sym, plain_parts, prefix, suffix, base, audio, gpu, extra):
    require(control.keys() == sym.keys(), 'Unexpected added/removed symbols')
    require(set('__wrap_' + k for k in WRAP) <= sym.keys() and not set(sym).intersection(
            ['mocha_wifi_prepare','legacy_card_main_loop','start_windows','start_checked_sd','probe_write']),
            'Unexpected SD/radio path')
    def at(s,p,name,n):
        i = PAGE + s[name] - s['_start']
        require(PAGE <= i < len(p) and i+n <= len(p), 'Symbol extent outside prefix: '+name)
        return p[i:i+n]
    for s, p, region in ((sym,prefix,base+audio),(control,plain_parts[0],base)):
        for name, data in (('cpu_aml',region),('cpu_extra_aml',extra),('gpu_ssdt',gpu)):
            require(at(s,p,name,len(data)) == data and p.count(data) == 1, 'Missing/duplicate array: '+name)
        for name in ('__wrap_blk_dwrite','__wrap_blk_derase'):
            require(at(s,p,name,8) == bytes.fromhex('0000a0e31eff2fe1'), name+' is not exactly return zero')
    obj = USR / 'bin/arm-linux-gnueabihf-objdump'
    def dis(elf,name): return run([obj,'--disassemble='+name,work/(elf+'.elf')])
    for elf in ('control','firmware'):
        part = dis(elf,'winprobe_install_acpi')
        require(part.count('<invalidate_dcache_range>') == 1, 'Ambiguous AP read loop')
        a, b = part.split('<invalidate_dcache_range>')
        require(re.search(r'add\s+fp, r7, #4096\b',a[-450:]) and re.search(r'add\s+fp, fp, #4096\b',b[:1600]) and
                re.search(r'cmp\s+sl, #3\b',b[:1800]), 'Linked AP gate missing page stride or all-three threshold')
        entry = dis(elf,'mocha_ap_entry')
        require(all(re.search(p,entry) for p in (r'lsl\s+r4, r1, #12',r'add\s+r0, r0, r4',r'add\s+r3, r3, r4')),
                'AP producer no longer selects page via Aff0 << 12')
    inst = dis('firmware','winprobe_install_acpi')
    require(inst.index('<tegra_get_chip>') < inst.index('<mocha_touch_platform_stage>') < inst.index('<efi_allocate_pages>') and
            all(re.search(p,inst) for p in (r'cmp\s+r0, #64',r'cmp\s+r0, #17',r'cmp\s+r3, #74',r'cmpne\s+r3, #32')),
            'Missing physical guard before ACPI allocation')
    require('0x70000000' in dis('firmware','tegra_get_chip') and '0x804' in dis('firmware','tegra_get_chip'), 'HIDREV read changed')
    end = sym['mocha_ap_entry_text_end'] - sym['mocha_ap_entry']
    park = sym['parking_v1_end'] - sym['parking_v1']
    for name,n in (('mocha_ap_entry',end),('parking_v1',park)):
        require(0 < n <= (0x400 if name == 'mocha_ap_entry' else 0x800) and
                at(sym,prefix,name,n) == at(control,plain_parts[0],name,n), 'Changed linked AP producer: '+name)
    require(at(sym,prefix,'mocha_ap_entry',end)[-4:] == struct.pack('<I',sym['mocha_ap_entry_params']) and
            sym['mocha_ap_entry_end']-sym['mocha_ap_entry_params'] == 12 and
            suffix[sym['mocha_ap_entry_params']-sym['diagnostic_media_end']:][:12] == bytes(12), 'AP parameter ABI changed')
    boot = dis('firmware','__wrap_main_loop')
    calls = [boot.index('<'+s+'>') for s in ('uclass_get_device_by_ofnode','winprobe_install_acpi','blkmap_create_ramdisk',
                                               'efi_dp_from_name','efi_load_image','efi_disk_get_device_name','do_bootefi_exec')]
    require(calls == sorted(calls) and b'/EFI/BOOT/BOOTARM.EFI\0' in prefix and b'blkmap %d:1\0' in prefix,
            'RAM-only dispatch differs')
    keys = ('_start','_end','__image_copy_end','__bss_end','winprobe_early_stack_top','diagnostic_media','diagnostic_media_end',
            'cpu_aml','cpu_extra_aml','gpu_ssdt','winprobe_install_acpi','mocha_ap_entry','mocha_ap_entry_text_end',
            'mocha_ap_entry_params','mocha_ap_entry_end','parking_v1','parking_v1_end','tegra_powergate_power_on',
            'tegra_get_chip','mocha_touch_platform_stage','__wrap_blk_dwrite','__wrap_blk_derase','__wrap_main_loop')
    return dict(identical_defined_symbol_name_set=len(sym), candidate={k:hex(sym[k]) for k in keys},
                control={k:hex(control[k]) for k in keys}, ap_reset_bytes=end, parking_code_bytes=park,
                witness_offsets=[4096,8192,12288], witness_deadline_ms=500, records_required=3,
                compiled_storage_writes_and_erases='both return zero blocks', boot='SD3 controller probe; RAM blkmap partition 1 only; no physical card required')


def memory(work, layout, sym, dtb, old, prefix, suffix):
    n = (work/'firmware.bin').stat().st_size
    payload = n + dtb.stat().st_size
    pad = -payload % PAGE
    kernel,addr,rd,_,second,_,_,page,version = struct.unpack_from('<9I',prefix,8)
    require(prefix[:8] == b'ANDROID!' and (kernel,rd,second,page,version) == (payload,0,0,PAGE,0) and
            prefix[:8]+prefix[12:PAGE] == old[0][:8]+old[0][12:PAGE], 'Android header changed except size')
    tail = dtb.read_bytes()+bytes(pad)
    require(suffix.endswith(tail) and (len(prefix),len(suffix)) == (len(old[0]),len(old[1])) and
            len(prefix)+DISK_SIZE+len(suffix) == PAGE+payload+pad == layout['image_bytes'], 'Envelope mismatch')
    lo,hi,stack = (sym[k] for k in ('diagnostic_media','diagnostic_media_end','winprobe_early_stack_top'))
    start = sym['_start']
    require(hi-lo == DISK_SIZE and start <= stack-0x40000 < stack <= lo < hi <= sym['__image_copy_end'] and
            lo-start+PAGE == layout['disk_offset'] and start+n == sym['_end'] and
            max(start+payload,sym['__bss_end']) < 0xf1f00000 and layout['image_bytes'] <= FASTBOOT_MAX_DOWNLOAD,
            'Stack, media, BSS or reserved RAM overlap')
    return dict(load=hex(start),android_kernel_address=hex(addr), early_stack=list(map(hex,[stack-0x40000,stack])),
                ram_media_range=list(map(hex,[lo,hi])), image_copy_end=hex(sym['__image_copy_end']), bss_end=hex(sym['__bss_end']),
                kernel_and_dtb_end=hex(start+payload),top_225_mib_reserved_from='0xf1f00000',
                download_limit_bytes=FASTBOOT_MAX_DOWNLOAD,download_margin_bytes=FASTBOOT_MAX_DOWNLOAD-layout['image_bytes'],
                dtb_offset=PAGE+n,dtb_bytes=dtb.stat().st_size,padding_bytes=pad)


def validate(work,out,plain,combined,control,sym,dtb,base,audio,gpu,extra,r6,guard,old,prefix,suffix,layout):
    replay = json.loads(REPLAY.read_bytes())
    require(replay['result'] == 'pass' and replay['executed_sys_sha256'] ==
            '69cf582bc674a4eb300e8fc21f48067aa5fb93f8efed364f787e62a17f78d07d' and replay['case_count'] == 29 and
            replay['acoustic_validation'] is False and all(v['status']=='pass' for v in replay['cases'].values()),
            'Prior signed speaker host-only evidence changed')
    return dict(tables=tables(work,out,plain,combined,base,audio,gpu,extra,r6), dt=tree(dtb),
                board_guard_native_cases=exercise(work,dtb,guard), witness_native_cases=witness(work,combined.read_text()),
                linked=linked(work,control,sym,old,prefix,suffix,base,audio,gpu,extra),
                boot_memory=memory(work,layout,sym,dtb,old,prefix,suffix),
                ownership=dict(added_audio_mmio_writes=0, firmware_audio_setup=False, wifi_prepare_linked=False,
                               prior_driver=replay['executed_sys_sha256'], previous_receipt_sha256=sha(REPLAY),
                               previous_modeled_cases=29, previous_driver_not_rerun=True),
                limits='No disk built, no firmware execution, no Windows or physical test. No thermal cutoff/active CPU count/D3D/speaker endpoint/playback claim. Known Mocha only; the board guard is not authentication.')
