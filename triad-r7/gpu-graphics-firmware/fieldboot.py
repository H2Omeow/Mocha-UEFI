#!/usr/bin/python3 -B
"""Field launcher for the GK20A graphics firmware probe image: one `fastboot boot`, never flash.

THE IMAGE WRITES POWER STATE (GPU rail, clamp, reset), THE STOCK PRIV RING RESET,
THE STOCK FIRST GPU CLOCK SETTING (252 MHz), THE STOCK FIFO RESET AND ENABLE, THE
STOCK SETUP OF THE WAY TO THE MEMORY AND 1 MB OF RAM, SWITCHES THE GRAPHICS UNIT ON,
STORES NVIDIA'S FIRMWARE INTO ITS TWO PROCESSORS, STARTS THEM AND ASKS THREE QUESTIONS
(see README.md). From the start on they run on their own; only the power-off stops
them. The probe then shuts the FIFO down, switches the PLL off, restores the power
state, compares the 1 MB and stays on its result screen. It does not start Windows.
The image holds NVIDIA's firmware: it must not leave this computer except to this
tablet's RAM.

--check   host only: image, build receipt, link receipt and packed replay
          receipt match their pins. Does not run fastboot and does not touch
          any USB device.
--boot    ONLY after the owner has said "可以开始本次测试" in chat for this test.
          Requires --tf-removed (the operator confirmed the original TF card is
          out and the slot is empty). Checks, in order: exactly one device in
          fastboot mode, the serial, product Mocha, the recorded bootloader
          version, the download limit; rechecks the serial right before
          sending; then runs `fastboot -s <serial> boot <image>` once.
          No retry. Writes a create-only receipt in triad-r7/.

The device steps are those of ../gpu-copy-engine/fieldboot.py, which ran once
on 2026-12-24; only the image, its receipts and the receipt name differ.
"""
import argparse
import datetime as dt
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
ROOT = TRI.parent
OUT = ROOT / 'build/windows-triad-r7/ram-gpu-graphics-firmware-1'
IMAGE = OUT / 'mocha-triad-gpu-graphics-firmware-1.img'
IMAGE_BYTES = 269561856
RAMBOOT_SHA = '6c6d7b35a9779efab57ef0eac50639117e8121de0c0f1b6f2901a8b60f1ff7e7'
PINS = {
    IMAGE: 'bf0fb5576053b644d0d44b0813aae2ddd9b4b2e694e9b85ec418f106b46d0421',
    OUT / 'verification.json': '58c472608e94b57b4c53cf0036217d8c339741bf70bd9270d36c455ff5a6b988',
    OUT / 'firmware.nm': 'dd7b4d67ea4b997be958d0d215ac3940cbaf086d23030b2fa263046897a2599f',
    HERE / 'replay.json': '898e832ee42038371b36c9559d3b198713be95038cad4faef1783fb2f80709ba',
    HERE / 'receipt.json': '5e3c00c5d9aa35dc901c94cbf6e17faba126556f44c2b6fdd6bf8c191527cf1e',
    ROOT / 'desktop-boot/ramboot.py': RAMBOOT_SHA,     # fastboot helpers come from there
}
SERIAL, PRODUCT = 'YOUR_SERIAL', 'Mocha'
BOOTLOADER = 'tegra-19r15.1-android-4.4-98-gbf89846'
HELD = {'d99bde1c65a0ee6c12fe3a846c27fc406b0e19f13cd9271096fbe8025196919e',
        '443166a374c471af0ff0f60fa7c9b061aa3e3308fe1197839c624fe1ddc365fb'}


def need(ok, message):
    if not ok:
        raise SystemExit('STOP: ' + message)


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def host_check():
    for path, pin in PINS.items():
        need(path.is_file() and not path.is_symlink(), f'missing regular file {path}')
        need(sha(path) == pin, f'{path.name} does not match its pin')
    need(IMAGE.stat().st_size == IMAGE_BYTES, 'image size')
    need(PINS[IMAGE] not in HELD, 'held image')
    proof = json.loads((OUT / 'verification.json').read_text())
    need(proof['sha256'] == PINS[IMAGE] and proof['bytes'] == IMAGE_BYTES and not proof['ap_launch_linked']
         and not proof['mp_query_linked'] and proof['physical_block_write_erase_return_zero']
         and proof['starts_windows'] is False and proof['format'] == 'mocha-gpu-graphics-firmware-image-1'
         and proof['ram_block']['release_linked'] is False
         and proof['nvidia_firmware']['words_sha256'] == json.loads((HERE / 'receipt.json').read_text())['firmware']['words_sha256']
         and proof['link_receipt_sha256'] == PINS[HERE / 'receipt.json'],
         'build receipt does not describe this probe image')
    replay = json.loads((HERE / 'replay.json').read_text())
    need(replay['image']['sha256'] == PINS[IMAGE] and replay['equal_to_link_receipt'],
         'replay receipt is for another image')
    return dict(path=str(IMAGE.relative_to(ROOT)), bytes=IMAGE_BYTES, sha256=PINS[IMAGE],
                build_receipt_sha256=PINS[OUT / 'verification.json'],
                replay_receipt_sha256=PINS[HERE / 'replay.json'])


def ramboot():
    spec = importlib.util.spec_from_file_location('mocha_ramboot_helpers', ROOT / 'desktop-boot/ramboot.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
                       original_tf='Operator confirmed original Windows TF removed and slot empty for this boot.'),
        host_image=dict(path='../' + image['path'], bytes=image['bytes'], sha256=image['sha256'],
                        media_audit='../' + str((OUT / 'verification.json').relative_to(ROOT)),
                        media_audit_sha256=image['build_receipt_sha256'],
                        replay='gpu-graphics-firmware/replay.json', replay_sha256=image['replay_receipt_sha256']),
        action=dict(command=f'fastboot -s {SERIAL} boot <verified host image>', host_invocations=1,
                    exit_code=code, timed_out=timed_out, observed_lines=output.strip().splitlines(),
                    sending_acknowledged=status['sending_okay'], booting_acknowledged=status['booting_okay']),
        field_observation=dict(goal='Photograph the probe screen down to the end sum line; then hold POWER to switch off. '
                                    'If it stops after "C6" in the pll line, or in any fifo, mem, window, graphics, prepare, firmware, '
                                    'start, look or off line, the GPU clock is running: photograph it and hold POWER at once. If the '
                                    'screen breaks up or the tablet restarts by itself: hold POWER, no second try.',
                               capture='operator photo', status='awaiting photo', last_line=None,
                               transcription=None, decode=None))
    name = TRI / (start.strftime('%Y-%m-%dT%H%M%S%z') + '-gpu-graphics-firmware-1-boot.json')
    with name.open('x') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print(output.strip())
    print('receipt', name.relative_to(ROOT))
    need(not timed_out and code == 0 and status['acknowledged'], 'fastboot did not acknowledge; look at the screen')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--boot', action='store_true')
    ap.add_argument('--tf-removed', action='store_true', help='operator confirmed: original TF out, slot empty')
    args = ap.parse_args()
    image = host_check()
    if args.check:
        print('host check OK: %s, %d bytes, sha256 %s' % (image['path'], image['bytes'], image['sha256']))
        print('no device was queried')
        return
    need(args.tf_removed, 'confirm that the original TF card is out (--tf-removed)')
    boot(image)


if __name__ == '__main__':
    main()
