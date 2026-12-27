#!/usr/bin/python3 -B
"""Field launcher for the desktop firmware with the WLAN step (README.md): one `fastboot boot`, never flash.

--check   host only: image, packing receipt and link receipt match their pins; the image is not a held
          image (the two hashes here and every hash in ../EXPERIMENT-HOLDS.md) and not the image in use now.
          Does not run fastboot and does not touch any USB device.
--boot    ONLY after the owner has said "可以开始本次测试" in chat for THIS test (every earlier consent is
          used up). Requires --tf-inserted (the operator confirmed the Windows TF card is IN the slot: this
          firmware starts Windows from it), --cold-start (fastboot was entered from power-off with the key
          combination, not by a restart or `adb reboot bootloader`) and --unplugged (charger and cable were off from
          before the power-off until fastboot was on the screen). Without a real power-off the touch supply can be left
          on at another voltage, and the firmware stops before the WLAN step: 2026-12-25 01:00, README.md section 7.
          Checks, in order: exactly one device in fastboot mode, the serial, product Mocha, the recorded
          bootloader version, the download limit; rechecks the image hash and the serial right before
          sending; then runs `fastboot -s <serial> boot <image>` once. No retry, no flash, erase or oem
          command. Writes a create-only receipt next to the other field receipts in triad-r7/.

The device steps are those of ../cpu-freq-1020-2/fieldboot.py (2026-12-22 01:41); only the image, its receipts and
the texts and the confirmation --unplugged differ.

This image is an ACTIVE experiment. It does all that the image in use does: it starts CPU1-3, tests and releases the
top of RAM, sets the CPU to 1020 MHz and starts the INSTALLED Windows, which writes to the card. New: before
Windows starts it sets three PMIC registers (two 32 kHz outputs and the pin of one of them, as the stock kernel
does), powers the WLAN module off and on twice, reads its identity and leaves the result on the screen for 5 s.
The card is not changed for this test. Its WLAN drivers are the old ones, which Windows refuses to load: a device
with a warning sign in Device Manager is expected, and no Wi-Fi. Since 2026-12-25 15:21 the card has other drivers:
the launcher for that is ../wifi-card-1/fieldboot.py, which uses this file; --boot is refused here.
Pass: the last line on the screen says "chip 02d0:4354 answered, handed to Windows", and Windows is as before:
about 1.02 GHz, 4 CPUs, about 1.94 GB, touch works.
Other numbers, or "no chip identity": photograph all lines; Windows is used as before; no driver is changed yet.
Stop conditions: "MTCH platform unavailable" (as on 2026-12-25 01:00: the WLAN step did not run), the lines stay for more than a minute, the Windows logo for more than 5 minutes, a stop screen, a
reset, a black screen, or the case getting clearly hot: one photo, then hold power. Afterwards: a normal start as
the recovery check (menu, then Android); if it does not start, flash nothing.
"""
import argparse
import datetime as dt
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
ROOT = TRI.parent
OUT = ROOT / 'build/windows-triad-r7/tf-ap-desk4-wifi-1'
IMAGE = OUT / 'mocha-tf-ap-desk4-wifi-1.img'
IMAGE_BYTES = 1335296
RAMBOOT_SHA = '6c6d7b35a9779efab57ef0eac50639117e8121de0c0f1b6f2901a8b60f1ff7e7'
PINS = {
    IMAGE: 'd12bf10d7f2e3181216768f7f9163bb0c82f4ce3bebf16dbc636d7b564bf94d1',
    OUT / 'verification.json': '0150d08f2f51e9ac607bc9d3a0044002b63a2be98cc5b66f8eb78ed4d0464b77',
    OUT / 'firmware.nm': 'a8b7c1fba5fcfbb4ccc1a28f554d6af22269f8bc99946b8a6bc3148c8e701eec',
    HERE / 'receipt.json': '91b8085ea807877ec07782153e1c9ce16153bf0ce222a8b375f20f547cdde2fb',
    HERE / 'pack.py': '5e7fecfc2da2eb1e9062365951229e8b669ff8a465b1629097d9991c0e6bc2e2',
    HERE / 'wifi.c': '53d0e2396cbdeecc2953d789014efdd1b15f39aef637757557d85ad51a036d52',
    TRI / 'EXPERIMENT-HOLDS.md': 'e0f0b2567e7ac744abc382cc20c817c542fdb85f7905388c16ad4815b6011380',
    ROOT / 'desktop-boot/ramboot.py': RAMBOOT_SHA,     # fastboot helpers come from there
}
CARD_RECEIPT = TRI / '2026-12-21T171904+0800-card-halext-apply.json'
CARD_RECEIPT_SHA = 'd79ada946e55341950d521ce4d472206732c7c852fdba3e891ff9bb2a95effcd'
# What a later test with the same image says about the card and what it looks for (../wifi-card-1/fieldboot.py sets them).
CARD_SAYS = 'HalExtTegra2.dll and key since 2026-12-21 17:19; not changed for this test'
CARD_SINCE = []         # receipts of later card writes: (path, sha256)
NAME = 'ap-desk4-wifi-1'
GOAL = ('A photo of the five lines (MWF ..., WLAN: ...) that stay 5 seconds before the Windows logo: does the chip answer, '
        'and with which numbers. Then Windows as before: CPU speed (about 1.02 GHz), CPU count (4), memory (about 1.94 GB), '
        'touch. Criteria: wifi-desk4/README.md.')
SERIAL, PRODUCT = 'YOUR_SERIAL', 'Mocha'
BOOTLOADER = 'tegra-19r15.1-android-4.4-98-gbf89846'
HELD = {'d99bde1c65a0ee6c12fe3a846c27fc406b0e19f13cd9271096fbe8025196919e',
        '443166a374c471af0ff0f60fa7c9b061aa3e3308fe1197839c624fe1ddc365fb'}
IN_USE = 'e0d66e761545f0e574ddcbf373a26512e845e28fed1e1ac2c1d0005cd66b9f7a'    # ../cpu-freq-1020-2, ran since 12-22 01:41


def need(ok, message):
    if not ok:
        raise SystemExit('STOP: ' + message)


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def host_check():
    for path, pin in PINS.items():
        need(path.is_file() and not path.is_symlink(), f'missing regular file {path}')
        need(pin is not None and sha(path) == pin, f'{path.name} does not match its pin')
    need(IMAGE_BYTES is not None and IMAGE.stat().st_size == IMAGE_BYTES, 'image size')
    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRI / 'EXPERIMENT-HOLDS.md').read_text()))
    need(HELD <= holds and PINS[IMAGE] not in HELD | holds | {IN_USE}, 'held image or the image in use')
    proof = json.loads((OUT / 'verification.json').read_text())
    old, kept = proof['against_the_image_in_use'], proof['as_the_image_in_use']
    need(proof['sha256'] == PINS[IMAGE] and proof['bytes'] == IMAGE_BYTES and proof['format'] == 'mocha-tf-ap-desk4-wifi-1'
         and proof['not_a_held_image'] and proof['not_an_earlier_image'] and proof['link_receipt_sha256'] == PINS[HERE / 'receipt.json']
         and old['sha256'] == IN_USE and old['header_equal_but_the_length'] and old['device_tree_equal']
         and old['firmware_differences'] == ['_image_copy_end_ofs', '_rel_dyn_end_ofs', '_rel_dyn_start_ofs', 'start_windows']
         and kept['firmware_block_write_erase_return_zero'] and kept['cpu_hz'] == 1020000000,
         'packing receipt does not describe this image')
    link = json.loads((HERE / 'receipt.json').read_text())
    need(link['link']['raw_sha256'] == proof['raw_sha256'] and link['link']['symbols_lost'] == []
         and link['link']['whole_image_compared'] == old['firmware_word_by_word']
         and link['baseline']['freq_results_equal_on_this_link'] is True
         and link['sources']['triad-r7/wifi-desk4/wifi.c'] == PINS[HERE / 'wifi.c'],
         'link receipt is for another link')
    need(CARD_RECEIPT.is_file() and sha(CARD_RECEIPT) == CARD_RECEIPT_SHA, 'card receipt missing or changed')
    card = json.loads(CARD_RECEIPT.read_text())
    need(card['action'] == 'apply' and card['readback_after_unmount'] and
         card['after']['extension_file']['sha256'].startswith('9235e4b3') and
         all(v['key'] for v in card['after']['extension_database'].values()), 'the card receipt is not a completed apply')
    for path, pin in CARD_SINCE:
        need(path.is_file() and sha(path) == pin, f'card receipt {path.name} missing or changed')
    return dict(path=str(IMAGE.relative_to(ROOT)), bytes=IMAGE_BYTES, sha256=PINS[IMAGE],
                build_receipt_sha256=PINS[OUT / 'verification.json'], link_receipt_sha256=PINS[HERE / 'receipt.json'])


def ramboot():
    return load('mocha_ramboot_helpers', ROOT / 'desktop-boot/ramboot.py')


def fastboot_serials(rb):
    rows = [line.split() for line in rb.query('devices').splitlines()]
    return [r[0] for r in rows if len(r) >= 2 and r[1] == 'fastboot']


def boot(image):
    rb = ramboot()
    start = dt.datetime.now().astimezone()
    serials = fastboot_serials(rb)
    need(serials == [SERIAL], f'expected only {SERIAL} in fastboot mode, found {serials}')
    product = rb.variable(SERIAL, 'product')
    need(product == PRODUCT, f'product {product}')
    bootloader = rb.variable(SERIAL, 'version-bootloader')
    need(bootloader == BOOTLOADER, f'bootloader {bootloader}')
    limit = int(rb.variable(SERIAL, 'max-download-size'), 0)
    need(limit >= IMAGE_BYTES, f'download limit {limit}')
    need(sha(IMAGE) == image['sha256'], 'image changed after the host check')
    need(fastboot_serials(rb) == [SERIAL], 'device list changed right before sending')
    command = ['fastboot', '-s', SERIAL, 'boot', str(IMAGE)]
    try:
        r = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
        output, code, timed_out = r.stdout or '', r.returncode, False
    except subprocess.TimeoutExpired as exc:
        output = exc.output.decode(errors='replace') if isinstance(exc.output, bytes) else (exc.output or '')
        code, timed_out = None, True
    status = rb.transfer_status(output)
    end = dt.datetime.now().astimezone()
    receipt = dict(
        kind='physical-fastboot-ram-boot-acknowledgement',
        host_start=start.isoformat(timespec='seconds'), host_end=end.isoformat(timespec='seconds'),
        preflight=dict(serial=SERIAL, product=product, bootloader=bootloader, fastboot_targets=1,
                       max_download_bytes=limit, same_serial_rechecked_immediately_before_send=True,
                       original_tf=f'Operator confirmed the Windows TF card ({CARD_SAYS}) is IN the slot for this boot.',
                       entry='Operator confirmed fastboot was entered from power-off with the key combination, charger and '
                             'cable unplugged from before the power-off until fastboot was on the screen.'),
        host_image=dict(path='../' + image['path'], bytes=image['bytes'], sha256=image['sha256'],
                        media_audit='../' + str((OUT / 'verification.json').relative_to(ROOT)),
                        media_audit_sha256=image['build_receipt_sha256'],
                        link_receipt='wifi-desk4/receipt.json', link_receipt_sha256=image['link_receipt_sha256']),
        action=dict(command=f'fastboot -s {SERIAL} boot <verified host image>', host_invocations=1,
                    exit_code=code, timed_out=timed_out, observed_lines=output.strip().splitlines(),
                    sending_acknowledged=status['sending_okay'], booting_acknowledged=status['booting_okay']),
        card=dict(receipt=CARD_RECEIPT.name, receipt_sha256=CARD_RECEIPT_SHA,
                  later_writes=[dict(receipt=p.name, receipt_sha256=h) for p, h in CARD_SINCE]),
        field_observation=dict(goal=GOAL, capture='operator photo', status='awaiting photo', last_line=None,
                               transcription=None, verdict=None))
    name = TRI / (start.strftime('%Y-%m-%dT%H%M%S%z') + '-' + NAME + '-boot.json')
    with name.open('x') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print(output.strip())
    print('receipt', name.relative_to(ROOT))
    need(not timed_out and code == 0 and status['acknowledged'], 'fastboot did not acknowledge; look at the screen')


def main(text=__doc__):
    ap = argparse.ArgumentParser(description=text, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--boot', action='store_true')
    ap.add_argument('--tf-inserted', action='store_true', help='operator confirmed: the Windows TF card is in the slot')
    ap.add_argument('--unplugged', action='store_true',
                    help='operator confirmed: no charger and no cable from before the power-off until fastboot')
    ap.add_argument('--cold-start', action='store_true',
                    help='operator confirmed: fastboot entered from power-off with the key combination')
    args = ap.parse_args()
    image = host_check()
    if args.check:
        print('host check OK: %s, %d bytes, sha256 %s' % (image['path'], image['bytes'], image['sha256']))
        print('no device was queried')
        return
    need(CARD_SINCE or not list(TRI.glob('*-card-wifi-*.json')), 'the card has other drivers now: use the launcher of that step')
    need(args.tf_inserted, 'confirm that the Windows TF card is in the slot (--tf-inserted)')
    need(args.cold_start, 'confirm that fastboot was entered from power-off, not by a restart or adb (--cold-start)')
    need(args.unplugged, 'confirm that charger and cable were off until fastboot was on the screen (--unplugged)')
    boot(image)


if __name__ == '__main__':
    main()
