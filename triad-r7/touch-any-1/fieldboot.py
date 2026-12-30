#!/usr/bin/python3 -B
"""Field launcher for the desktop firmware that starts with any touch chip (README.md): one `fastboot boot`, never flash.

--check   host only: image, packing receipt and link receipt match their pins; the image is not a held image and not an earlier one.
          Does not run fastboot and does not touch any USB device.
--boot    ONLY after the owner has said "可以开始本次测试" in chat for THIS test. Requires --tf-inserted, --cold-start and --unplugged, with
          the meaning they have in ../wifi-desk4/fieldboot.py. First it reads this computer's USB log (../wifi-card-2/entry_check.py) and
          refuses if the tablet did not come into fastboot just now, after a power-off. Then the device steps of
          ../wifi-desk4/fieldboot.py: one device, its serial, product, boot loader version, download limit, the hash of the image
          once more, and `fastboot -s <serial> boot <image>` once. No retry, no flash, erase or oem command. Writes a create-only receipt.

This image is an ACTIVE experiment in everything ../boot-logo-2 does: it starts CPU1-3, tests and releases the top of RAM, sets the CPU
to 1020 MHz, sets three PMIC registers for the WLAN clock, reads the identity of the WLAN chip and starts the INSTALLED Windows, which
writes to the card. New is how the touch chip is looked for, and that the start goes on without one.
Pass on this tablet (1664T): one more line "MTCH chip: Atmel maXTouch a4/04 at 4a", then logo and desktop as before, and touch works.
Fail: "MTCH The touch chip was not recognised" (photo; the start goes on without touch), no start, or touch that does not work in Windows.
What happens with the other two chips is not tested by this start.
Stop conditions: "MTCH platform unavailable", the logo for more than 5 minutes, a stop screen, a restart loop, a black screen without a
desktop for 5 minutes, or the case getting clearly hot: one photo, then hold power. Then a normal start as the recovery check (menu, then
Android); if it does not start, flash nothing.
"""
import argparse, datetime as dt, importlib.util, json, re, subprocess, sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
ROOT = TRI.parent
OUT = ROOT / 'build/windows-triad-r7/tf-ap-desk4-touch-any-1'
IMAGE = OUT / 'mocha-tf-ap-desk4-touch-any-1.img'
IMAGE_BYTES = 1099776
LAST = '53ebbead68fe5ef6197d1194dc3ad73b7228f342832655eeb4c71cf71150354f'
PINS = {
    IMAGE: '775b0daf3f6bf519739a1058300359e72edcd1a36239b1e7575b51d8d56a89f1',
    OUT / 'verification.json': 'd4b7595d6a08fc692b973ca8384d890086f152b1fcd05ec682437a0704caa121',
    OUT / 'firmware.nm': 'f169eeda8067fe980d6ff9c1cf02a8028d7ae7f4e1fb2f2be271ef7dd2f87df2',
    HERE / 'receipt.json': '3680242120ec2eba161f0099f369fdb869f6687c443d260a446e3e46957c42ce', HERE / 'pack.py': 'd899673bfdd3aedc89e5de184468354d258470fbd322e617cf9b9bf5f468ad0b',
    TRI / 'keys-card-2/fieldboot.py': 'ad79cc9a4e752392fb458ebf47d4e0c0e004003af377e23b6dceb655e57b283d', TRI / 'wifi-desk4/fieldboot.py': '0e4aeaab11c21872ebd1d5376942b59bf898712f03a0a5f38e4730591c334acb', TRI / 'wifi-card-2/entry_check.py': 'd429a2ce82648de4cb7fafece8ca8843801ba571ed34c4fe0569352f6b161341',
    TRI / 'EXPERIMENT-HOLDS.md': 'e0f0b2567e7ac744abc382cc20c817c542fdb85f7905388c16ad4815b6011380',
    ROOT / 'desktop-boot/ramboot.py': '6c6d7b35a9779efab57ef0eac50639117e8121de0c0f1b6f2901a8b60f1ff7e7',     # fastboot helpers
}
GOAL = 'The touch chip of this tablet is recognized as before, one line names it; then the desktop as always, with touch. Criteria: touch-any-1/README.md.'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


keys = load('mocha_keys_card_2_fieldboot', TRI / 'keys-card-2/fieldboot.py')
desk, entry = keys.desk, keys.entry
need, sha = desk.need, desk.sha


def host_check():
    for path, pin in PINS.items():
        need(path.is_file() and not path.is_symlink() and sha(path) == pin, f'{path.name} is missing or does not match its pin')
    need(IMAGE.stat().st_size == IMAGE_BYTES, 'image size')
    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRI / 'EXPERIMENT-HOLDS.md').read_text()))
    need(desk.HELD <= holds and PINS[IMAGE] not in desk.HELD | holds | {LAST, desk.IN_USE}, 'held image or an earlier image')
    proof, link = json.loads((OUT / 'verification.json').read_text()), json.loads((HERE / 'receipt.json').read_text())
    old, kept = proof['against_the_image_before'], proof['as_the_image_before']
    need(proof['format'] == 'mocha-tf-ap-desk4-touch-any-1' and proof['sha256'] == PINS[IMAGE] and proof['bytes'] == IMAGE_BYTES and
         proof['not_a_held_image'] and proof['not_an_earlier_image'] and proof['link_receipt_sha256'] == PINS[HERE / 'receipt.json'] and
         old['sha256'] == LAST and old['header_equal_but_the_length'] and old['device_tree_equal'] and
         set(old['objects_before_and_now']) == {'decoder', 'packet', 'publisher'} and
         proof['in_emulation_from_the_packed_bytes']['touch']['1664T']['result'] == 'recognised' and
         kept['firmware_block_write_erase_return_zero'] and kept['cpu_hz'] == 1020000000 and link['link']['raw_sha256'] == proof['raw_sha256'],
         'the receipts do not describe this image')


def boot():
    against, seen = entry.ask()
    print('\n'.join('  ' + x for x in seen))
    if against:
        raise SystemExit('没有发送，平板什么都没收到。原因: ' + '；'.join(keys.in_chinese(x) for x in against) + keys.AGAIN)
    rb, start = desk.ramboot(), dt.datetime.now().astimezone()
    serials = desk.fastboot_serials(rb)
    need(serials == [desk.SERIAL], f'expected only this tablet in fastboot mode, found {len(serials)}')
    product, bootloader = rb.variable(desk.SERIAL, 'product'), rb.variable(desk.SERIAL, 'version-bootloader')
    need((product, bootloader) == (desk.PRODUCT, desk.BOOTLOADER), f'product {product}, boot loader {bootloader}')
    limit = int(rb.variable(desk.SERIAL, 'max-download-size'), 0)
    need(limit >= IMAGE_BYTES, f'download limit {limit}')
    need(sha(IMAGE) == PINS[IMAGE] and desk.fastboot_serials(rb) == [desk.SERIAL], 'the image or the list of devices changed right before sending')
    print('正在发送，约十几秒，不要动线……', flush=True)
    try:
        r = subprocess.run(['fastboot', '-s', desk.SERIAL, 'boot', str(IMAGE)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
        output, code, timed_out = r.stdout or '', r.returncode, False
    except subprocess.TimeoutExpired as exc:
        output = exc.output.decode(errors='replace') if isinstance(exc.output, bytes) else (exc.output or '')
        code, timed_out = None, True
    status, end = rb.transfer_status(output), dt.datetime.now().astimezone()
    cards = sorted([*TRI.glob('2*-card-*.json'), *ROOT.glob('zh-cn/console/2*-card-*.json')], key=lambda p: p.name)
    receipt = dict(
        kind='physical-fastboot-ram-boot-acknowledgement', host_start=start.isoformat(timespec='seconds'), host_end=end.isoformat(timespec='seconds'),
        preflight=dict(serial=desk.SERIAL, product=product, bootloader=bootloader, fastboot_targets=1, max_download_bytes=limit,
                       same_serial_rechecked_immediately_before_send=True, original_tf='Operator confirmed the Windows TF card is IN the slot for this boot.',
                       entry='Operator confirmed fastboot was entered from power-off with the key combination, charger and cable unplugged from before '
                             'the power-off until fastboot was on the screen.', usb_log=seen),
        host_image=dict(path=str(IMAGE.relative_to(ROOT)), bytes=IMAGE_BYTES, sha256=PINS[IMAGE], media_audit_sha256=PINS[OUT / 'verification.json'],
                        link_receipt='touch-any-1/receipt.json', link_receipt_sha256=PINS[HERE / 'receipt.json']),
        action=dict(command=f'fastboot -s {desk.SERIAL} boot <verified host image>', host_invocations=1, exit_code=code, timed_out=timed_out,
                    observed_lines=output.strip().splitlines(), sending_acknowledged=status['sending_okay'], booting_acknowledged=status['booting_okay']),
        card=dict(writes_with_a_receipt=[dict(receipt=str(p.relative_to(ROOT)), receipt_sha256=sha(p)) for p in cards]),
        field_observation=dict(goal=GOAL, capture='operator', status='awaiting report', verdict=None))
    name = TRI / (start.strftime('%Y-%m-%dT%H%M%S%z') + '-ap-desk4-touch-any-1-boot.json')
    with name.open('x') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print('receipt', name.relative_to(ROOT))
    need(not timed_out and code == 0 and status['acknowledged'], 'fastboot did not acknowledge; look at the screen')
    print('发送成功。平板现在会启动 Windows，线可以留着。')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--boot', action='store_true')
    ap.add_argument('--tf-inserted', action='store_true', help='operator confirmed: the Windows TF card is in the slot')
    ap.add_argument('--unplugged', action='store_true', help='operator confirmed: no charger and no cable from before the power-off until fastboot')
    ap.add_argument('--cold-start', action='store_true', help='operator confirmed: fastboot entered from power-off with the key combination')
    args = ap.parse_args()
    host_check()
    if args.check:
        print(f'host check OK: {IMAGE.relative_to(ROOT)}, {IMAGE_BYTES} bytes, sha256 {PINS[IMAGE]}\nno device was queried')
        return
    need(args.tf_inserted and args.cold_start and args.unplugged, 'confirm --tf-inserted, --cold-start and --unplugged')
    boot()


if __name__ == '__main__':
    main()
