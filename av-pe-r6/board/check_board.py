#!/usr/bin/env python3
"""Execute final linked ARM32 paths. This is not a machine or Windows boot."""
import json
import re
from pathlib import Path
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
from link_board import av, check_r6, fw, module, require, sha
from board_checks import verify
from handoff_check import board, machine, published, virtual
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

HIDREV = 0x70000804


def panel(vm, stage=17, addr=0x20, offline=0):
    # Model the observable output of the earlier R6 panel probe, not its function.
    # Probe, seal and decoder are unmodified, and checked separately by verify().
    vm.put(vm.s['boot'], stage)
    vm.uc.mem_write(vm.s['mocha_touch_hw']+20, bytes((addr, offline)))


def disassemble(out, ready):
    nodes = av.check_namespace(out, ready)
    dsl = re.sub(r'//[^\n]*|/\*.*?\*/', '', out.with_suffix('.dsl').read_text(), flags=re.S)
    require('Name (XCID,' in dsl, 'Incorrect PE SD _CID suppression')
    audio = check_r6.resources(dsl, 'AUD0', check_r6.AUDIO_MEM, 136, 'MOCH0002')
    storage = check_r6.resources(dsl, 'SDC3', [(0x700b0400,0x200)], 51, 'MOCH0003')
    host = check_r6.resources(dsl, 'SDC1', [(0x700b0000,0x200)], 46, 'MOCH0001') if ready else None
    return dict(nodes=nodes, audio=audio, sd3=storage, wifi_host=host)


def check(work, out):
    model = module('mocha_r6_radio_mmio', av.WIFI/'verify.py')
    symbols = board.syms(work/'firmware.elf')
    binary = work/'firmware.bin'
    active = (work/'dsdt.aml').read_bytes()
    no = (work/'dsdt-no-wifi.aml').read_bytes()
    dtb = out/'board-touch.dtb'
    fdt = dtb.read_bytes()
    def fresh():
        return machine(binary, symbols)
    positive = {}
    def record(vm, dev, log):
        # Hardware models don't call into the emulator hooks for host-side mem_write().
        for addr, size in ((model.CAR,4096), (model.GPIO,4096), (model.APB,0x4000),
                           (model.PMC & ~4095,4096), (model.SD,4096)):
            vm.uc.hook_add(UC_HOOK_MEM_WRITE, lambda uc,op,a,n,v,d: log.append(a), begin=addr,end=addr+size-1)
    for scenario,ready,addr,table in [('active',True,0x20,active),('dpd_stuck',False,0x4a,no)]:
        vm = fresh()
        dev = model.attach_mmio(vm.uc, scenario)
        dev.mmio[HIDREV] = 0x40 << 8
        panel(vm, addr=addr)
        delays, writes, hid = [], [], []
        vm.uc.hook_add(UC_HOOK_MEM_READ, lambda u,o,a,n,v,d: hid.append(a), begin=HIDREV,end=HIDREV+3)
        record(vm, dev, writes)
        vm.intercept('udelay', lambda usec,*_: delays.append(usec) or 0)
        installed, detail = published(vm, dtb, table, 'winpe')
        require(hid == [HIDREV] and writes and dev.powers == ([0,1] if ready else []) and
                delays.count(100000) == (2 if ready else 0) and not dev.commands, 'WLAN power, ID or protocol trace')
        path = out/('installed-dsdt.aml' if ready else 'installed-dsdt-no-wifi.aml')
        path.write_bytes(installed)
        dt = disassemble(path, ready)
        ref = (check_r6.BOARD / check_r6.TABLES[scenario][0]).read_bytes()
        require(len(ref) == len(installed) and [(i,x,y) for i,(x,y) in enumerate(zip(ref,installed))
                if x!=y and i!=9] == [(ref.index(b'_CID'),ord('_'),ord('X'))], 'Installed desktop delta exceeds PE XCID+checksum')
        positive[scenario] = dict(**detail, **dt, chip_hidrev_reads=len(hid), modeled_panel_i2c=hex(addr),
                                  wifi_power=dev.powers, stabilization_delays_us=[v for v in delays if v==100000],
                                  wifi_mmio_writes=len(writes), sd_commands=dict(dev.commands),
                                  compared_entire_installed_table='exact desktop except SDC3 XCID and checksum')
        print(f'{scenario}: {nodestr(dt)}; power={dev.powers}; installed={sha(path)}',flush=True)
    negative = {}
    for name,props,chip,stage,addr,offline in [
            ('wrong_model',('/', 'model','s','Not Mocha'),0x40,17,0x20,0),
            ('generic_virt',('/', 'compatible','s','linux,dummy-virt'),0x40,17,0x20,0),
            ('other_soc_profile',('/', 'compatible','s','xiaomi,mocha'),0x40,17,0x20,0),
            ('radio_not_disabled',('/sdhci@700b0000','status','s','okay'),0x40,17,0x20,0),
            ('wrong_radio_irq',('/sdhci@700b0000','interrupts','i','0','15','4'),0x40,17,0x20,0),
            ('wrong_radio_mmio',('/sdhci@700b0000','reg','x','700b0200','200'),0x40,17,0x20,0),
            ('emmc_enabled',('/sdhci@700b0600','status','s','okay'),0x40,17,0x20,0),
            ('sd3_disabled',('/sdhci@700b0400','status','s','disabled'),0x40,17,0x20,0),
            ('wrong_physical_soc',None,0x35,17,0x20,0),
            ('unsealed_panel',None,0x40,16,0x20,0),
            ('offline_panel',None,0x40,17,0x20,1),
            ('unknown_panel',None,0x40,17,0x21,0)]:
        blob = fdt
        if props:
            path = work / ('negative-'+name+'.dtb')
            path.write_bytes(fdt)
            node, key, kind, *values = props
            fw.run([fw.USR/'bin/fdtput','-t',kind,path,node,key,*values])
            blob = path.read_bytes()
        vm = fresh()
        dev = model.attach_mmio(vm.uc, 'active')
        dev.mmio[HIDREV] = chip << 8
        writes, hid, refusal = [], [], []
        record(vm, dev, writes)
        vm.uc.hook_add(UC_HOOK_MEM_READ, lambda u,o,a,n,v,d: hid.append(a),begin=HIDREV,end=HIDREV+3)
        panel(vm, stage,addr,offline)
        dt = 0x21000000
        vm.uc.mem_map(dt,0x100000)
        vm.uc.mem_write(dt,blob)
        vm.put(board.GD+8,dt)
        vm.intercept('efi_get_configuration_table',lambda *_: 0)
        vm.intercept('puts',lambda ptr,*_: refusal.append(bytes(vm.uc.mem_read(ptr,80)).split(b'\0',1)[0]) or 0)
        def forbidden(*_):
            raise ValueError('Rejected board must never reach ACPI allocation, publication or radio')
        for function in ('efi_allocate_pages','efi_install_configuration_table','mocha_wifi_prepare'):
            vm.intercept(function, forbidden)
        try:
            rv = vm.run(vm.s['winprobe_install_acpi'], (board.SCRATCH+0x4400,board.SCRATCH+0x4700,0), count=15000000)
        except Exception as exc:
            pc = vm.uc.reg_read(board.UC_ARM_REG_PC)
            raise RuntimeError(f'{name}: exception at {pc:08x}, most recent symbol {max((v[0],k) for k,v in symbols.items() if v[0]<=pc)}') from exc
        require(rv == 0x80000003 and any(b'unsupported board' in p for p in refusal) and not dev.powers and not writes
                and len(hid)==(0 if props else 1), name + ' was not rejected before radio and ACPI allocation')
        negative[name]=dict(efi_status=hex(rv), chip_reads=len(hid), managed_mmio_writes=0,
                            wifi_prepare_entered=False, acpi_pages_allocated=False, acpi_published=False)
    print(f'{len(negative)} board/silicon/panel negative cases rejected before radio writes.',flush=True)
    boot = verify(work, 'winpe', {k:v[0] for k,v in symbols.items()}, binary, active, 6)
    handoff = [virtual(fresh(), yes, zero_i2c_va=zero, revision=6) for yes,zero in ((True,False),(False,False),(True,True))]
    evidence = dict(positive=positive, negative=negative, boot=boot, virtual_handoff=handoff,
                    boundary='Final-link ARM32 Unicorn, actual DT/libfdt/board guard & ACPI installed bytes. Earlier physical panel result, HIDREV, radio registers, EFI allocators and delays modeled; no QEMU, device, Windows, power, WLAN traffic or audible sound tested.')
    fw.write_json(out/'board-handoff.json', evidence)
    print('Board firmware, ACPICA, touch runtime and EFI handoff checks passed (models only).',flush=True)


def nodestr(entry):
    return ','.join(entry['nodes'])


if __name__ == '__main__':
    work, out = (Path(p).resolve() for p in sys.argv[1:])
    require(work.is_relative_to('/dev/shm') and out.is_relative_to(work),'Private work required')
    check(work,out)
