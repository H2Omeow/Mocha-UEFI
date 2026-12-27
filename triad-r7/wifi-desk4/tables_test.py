#!/usr/bin/python3 -B
"""Ask Windows 15035 itself, in QEMU, whether it takes the table wifi.c adds. Host only.

Two QEMU-only U-Boot images boot a private copy of the original 15035 ARM32 PE on ../qemu-halext-timer/run.py's
machine, side by side:
  with     that folder's firmware source snapshot with wifi.c, unchanged, behind its own table publisher
  without  that folder's firmware as it is (fw-ctl)
The guest then lists the ACPI tables Windows keeps in its registry and the devices its ACPI driver made of them.

Not the board: in the first image the PMIC is three bytes of memory, the WLAN power-up and the probe only return
invented results, and the three register pages the new device names are reserved RAM, prepared so that its power
method has nothing to switch. The root it extends has other tables than the board's.
--write creates tables-test.json once; --verify runs again and compares. About three minutes.
"""
import argparse
import concurrent.futures
import importlib.util
import json
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
sys.path.insert(0, str(TRIAD / 'qemu-halext-timer'))
import build_fw                                                 # noqa: E402
import run as lab                                               # noqa: E402
_spec = importlib.util.spec_from_file_location('mocha_wifi_desk4_build', HERE / 'build.py')
desk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(desk)

LAB = lab.HERE
SNAPSHOT = ROOT / 'build/win15035-qemu/firmware-src/cmd/mocha_winacpi.c'
RESULT = HERE / 'tables-test.json'
need, em = lab.need, desk.em
INPUTS = (SNAPSHOT, LAB / 'fw-ctl/u-boot.bin', LAB / 'build_fw.py', LAB / 'run.py', LAB / 'qemu-system-arm')
START = {em.PAD: 0xa8, em.KG: 0x04, em.KGA: 0x00}
RAM_PAGES = (0x60006000, 0x6000d000, 0x700b0000)
GUEST = r'''@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :off
cd /d "%D%\"
ver > INFO.TXT
reg query HKLM\HARDWARE\ACPI /s >> INFO.TXT 2>&1
reg query HKLM\SYSTEM\CurrentControlSet\Enum\ACPI /s >> INFO.TXT 2>&1
echo FINISHED>DONE.TXT
:off
wpeutil shutdown
'''
STUBS = r'''
#undef winprobe_install_acpi
/* ---- QEMU only from here on: stand-ins for hardware this machine does not have ---- */
#include <dm.h>
#include <linux/string.h>
#define __real_winprobe_install_acpi	qemu_real
#define uclass_get_device_by_name	qemu_by_name
#define pmic_reg_read			qemu_pmic_read
#define pmic_reg_write			qemu_pmic_write
efi_status_t qemu_real(struct winprobe_acpi *acpi, struct efi_event **timer_event, bool usb_ready)
{
	return qemu_publisher(acpi, timer_event);
}
static u8 qemu_regs[3] = { @START@ };
static u8 *qemu_reg(uint reg)
{
	return &qemu_regs[reg == 0xfb ? 0 : reg == 0xd4 ? 1 : 2];
}
int qemu_pmic_read(struct udevice *dev, uint reg)
{
	return *qemu_reg(reg);
}
int qemu_pmic_write(struct udevice *dev, uint reg, uint value)
{
	*qemu_reg(reg) = value;
	return 0;
}
int qemu_by_name(enum uclass_id id, const char *name, struct udevice **out)
{
	*out = (void *)4;
	return strcmp(name, "tps65913@58");
}
@HEADER@
int mocha_wifi_prepare(wifi_delay delay_us)
{
	return WIFI_OK;
}
int mocha_wifi_probe(wifi_delay delay_us, struct mocha_wifi_probe_result *r)
{
	memset(r, 0, sizeof(*r));
	delay_us(1000);
	r->step = 6;
	r->manufacturer = 0x02d0;	/* invented, as in ../../wifi-board/verify.py */
	r->product = 0xbeef;
	return WIFI_OK;
}
@AML@
/* ---- wifi.c, unchanged but for the two includes above ---- */
@WIFI@
/* ---- */
efi_status_t winprobe_install_acpi(struct winprobe_acpi *acpi, struct efi_event **timer_event)
{
	static const u32 page[] = { @PAGES@ };

	for (int i = 0; i < ARRAY_SIZE(page); i++) {
		if (efi_add_memory_map(page[i], EFI_PAGE_SIZE, EFI_RESERVED_MEMORY_TYPE) != EFI_SUCCESS)
			return EFI_OUT_OF_RESOURCES;
		memset((void *)(ulong)page[i], 0, EFI_PAGE_SIZE);
	}
	*(vu_long *)0x6000d52c = 0x80;	/* WLAN power reads as on */
	return __wrap_winprobe_install_acpi(acpi, timer_event, false);
}
'''


def firmware_source(aml):
    text = '#define winprobe_install_acpi qemu_publisher\n' + SNAPSHOT.read_text()
    wifi = (HERE / 'wifi.c').read_text()
    for line in ('#include "mocha_wifi.h"\n', '#include "sdc1.h"'):
        need(wifi.count(line) == 1, 'include in wifi.c: ' + line.strip())
        wifi = wifi.replace(line, '')
    fill = dict(START=', '.join(hex(START[r]) for r in em.ORDER), HEADER=(desk.WIFI / 'mocha_wifi.h').read_text(), WIFI=wifi,
                AML='static const unsigned char sdc1_ssdt[] = { ' + ', '.join(map(hex, aml)) + ' };',
                PAGES=', '.join(map(hex, RAM_PAGES)))
    for name, value in fill.items():
        need(STUBS.count(f'@{name}@') == 1, name)
    return text + re.sub(r'@([A-Z]+)@', lambda m: fill[m[1]], STUBS)


def registry(lines):
    """{key: {value name: (type, data)}} from reg query's output."""
    out, key = {}, None
    for line in lines:
        if line.startswith('HKEY_LOCAL_MACHINE\\'):
            key = out.setdefault(line.strip()[len('HKEY_LOCAL_MACHINE\\'):], {})
        elif key is not None and (m := re.fullmatch(r'    (.+?)    (REG_\w+)    ?(.*)', line.rstrip('\r'))):
            key[m[1]] = (m[2], m[3])
    return out


def resources(raw):
    """CM_RESOURCE_LIST with one full descriptor, as PnP stores what the firmware gave the device."""
    lists, _interface, _bus, _version, _revision, count = struct.unpack_from('<IIIHHI', raw)
    need(lists == 1 and len(raw) == 20 + 16 * count, 'resource list')
    out = []
    for i in range(count):
        kind, share, flags, a, b, c = struct.unpack_from('<BBHIII', raw, 20 + 16 * i)
        need(kind in (2, 3) and share == 1, 'resource kind or sharing')
        out.append(dict(interrupt=b, level_triggered=not flags & 1) if kind == 2 else dict(memory=hex(a | b << 32), bytes=c))
    return out


def answers(seen, aml):
    reg = registry(seen['info'])
    prefix = 'HARDWARE\\ACPI\\'
    tables = {}
    for key, values in reg.items():
        if key.startswith(prefix):
            for name, (kind, data) in values.items():
                if kind == 'REG_BINARY' and name == '00000000':
                    tables[key[len(prefix):]] = data
    enum = 'SYSTEM\\CurrentControlSet\\Enum\\ACPI\\'
    devices = sorted({k[len(enum):] for k in reg if k.startswith(enum) and k[len(enum):].count('\\') == 1})
    ours = [k for k in tables if '\\MOCHWIFI\\' in k]
    node = {}
    if (key := enum + 'MOCH0001\\1') in reg:
        kind, data = reg[key + '\\LogConf']['BootConfig']
        need(kind == 'REG_RESOURCE_LIST', 'BootConfig')
        node = dict(hardware_ids=reg[key]['HardwareID'][1].split('\\0'), resources=resources(bytes.fromhex(data)),
                    acpi_path=bytes.fromhex(reg[key + '\\Properties\\{540b947e-8b40-45bc-a8a2-6a0b894cbda2}\\000A']['(Default)'][1])
                    .decode('utf-16le').strip('\0'))
    return dict(tables=sorted(tables), devices=devices, our_table=[dict(key=k, same_bytes=bytes.fromhex(tables[k]) == aml) for k in ours],
                our_device=node)


def one(args):
    name, work, image, fw, aml = args
    folder, out = work / name, work / name / 'out'
    folder.mkdir()
    out.mkdir()
    shutil.copyfile(image, folder / 'private.raw')
    seen = lab.guest(folder, folder / 'private.raw', fw, 1, False, 420, out)
    need(seen['done'] == 'FINISHED', f"{name}: guest did not finish: {seen['end']}")
    serial = (out / 'serial.log').read_bytes().decode('ascii', errors='replace').replace('\r', '')
    lines = [x for x in serial.split('\n') if x.startswith(('MWF ', 'WLAN: '))]
    return dict(answers(seen, aml), firmware_text=lines), seen['info']


def test(work):
    aml = (desk.WIFI_OUT / 'SDC1.aml').read_bytes()
    source = firmware_source(aml)
    build_fw.HERE = work                                        # its output and logs go here, not into its folder
    lab.GUEST = GUEST
    (work / 'pe').mkdir()
    with concurrent.futures.ThreadPoolExecutor(2) as both:      # two trees of other programs that share nothing
        firmware, pe = both.submit(build_fw.build, work, 'wifi', source), both.submit(lab.prepare, work / 'pe', False)
        built, (image, _) = firmware.result(), pe.result()
    raw = (work / 'fw-wifi/u-boot.bin').read_bytes()
    need(raw.count(aml) == 1, 'the table is not in the firmware once')
    jobs = [('with', work, image, work / 'fw-wifi/u-boot.bin', aml), ('without', work, image, LAB / 'fw-ctl/u-boot.bin', aml)]
    with concurrent.futures.ProcessPoolExecutor(2) as pool:
        (new, info), (old, old_info) = pool.map(one, jobs)
    r = dict.fromkeys(em.probe.NAMES[1:], 0) | dict(step=6, manufacturer=0x2d0, product=0xbeef)
    clk = [x for reg in em.ORDER for x in (START[reg], START[reg] & ~em.WANT[reg][0] | em.WANT[reg][1])]
    text = em.screen(0, clk, 0, r, 1000, 1).splitlines()
    checks = {
        'firmware printed what wifi.c must print': new['firmware_text'] == text,
        'Windows keeps the new table, byte for byte': [t['same_bytes'] for t in new['our_table']] == [True],
        'Windows made one device of it': [d for d in new['devices'] if d.startswith('MOCH0001')] == ['MOCH0001\\1'] and
                                         new['our_device']['acpi_path'] == '\\_SB.SDC1' and
                                         'ACPI\\MOCH0001' in new['our_device']['hardware_ids'],
        'with the registers and the interrupt meant for it': new['our_device']['resources'] ==
                                                             [dict(memory='0x700b0000', bytes=512), dict(interrupt=46, level_triggered=True)],
        'every table of the old firmware is still there': set(old['tables']) <= set(new['tables']),
        'nothing else is new': len(new['tables']) == len(old['tables']) + 1 and
                               [d for d in new['devices'] if d not in old['devices']] == ['MOCH0001\\1'],
        'every device of the old firmware is still there': set(old['devices']) <= set(new['devices']),
        'the old firmware shows none of it': not old['our_table'] and not old['our_device'] and not old['firmware_text']}
    return dict(label='离线 / QEMU', guest='Microsoft 15035 ARM32 PE, boot.wim index 2', pe_sha256=lab.PE_SHA,
                sources={str(p.relative_to(ROOT)): desk.sha(p)
                         for p in (Path(__file__).resolve(), HERE / 'wifi.c', HERE / 'emulate.py', *INPUTS)},
                firmware_source_sha256=built['acpi_source_sha256'], checks=checks, with_new_code=new, without=old), (info, old_info)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--try', dest='trial', type=Path, metavar='FILE', help='run, save the result and the guest text there')
    args = ap.parse_args()
    if args.write:
        need(not RESULT.exists(), 'tables-test.json exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-wifi-tables-') as tmp:
        result, info = test(Path(tmp))
    if args.trial:
        args.trial.write_text(json.dumps(dict(result, info=info), indent=1, ensure_ascii=False))
    print(json.dumps(result['checks'], indent=1, ensure_ascii=False))
    need(all(result['checks'].values()), 'not as expected')
    if args.write:
        RESULT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    elif args.verify:
        need(json.loads(RESULT.read_text()) == result, 'tables-test.json differs from this run')
    print('OK')


if __name__ == '__main__':
    main()
