#!/usr/bin/python3 -B
"""Field launcher for the third version of the merged boot image (README.md): one `fastboot boot`, never flash.
From ../boot-merge-2/fieldboot.py.

--check   host only: image, packing receipt and link receipts match their pins; the image is not a held image (the
          two hashes here and every hash in ../EXPERIMENT-HOLDS.md) and none of the earlier images listed here.
          Does not run fastboot and does not touch any USB device.
--boot --test NAME
          ONLY after the owner has said "可以开始本次测试" in chat for THIS test (every earlier consent is used up).
          Always requires --tf-inserted: the operator confirmed the changed Windows TF card is IN the slot (GPU tests
          run with the card OUT, so ask). And
            windows, default   --cold-start: fastboot was entered from power-off with the key combination.
            restart            --from-windows keys|adb INSTEAD: Windows was restarted from Start, and there was no power-off
                               since. keys: volume down was held until fastboot came up. adb: the key was missed, the
                               tablet's Android came up, and fastboot was entered by `adb reboot bootloader`, sent with
                               the owner's consent.
            note               --from-menu keys|adb INSTEAD: the menu of the test default went on to Android, and there was no
                               power-off since. keys and adb as above.
            restart            --cores-without-power-off as well: the owner agreed in chat that this test starts the
                               other three cores on a board that was not powered off, as on 2026-12-24 15:58.
          Checks, in order: exactly one device in fastboot mode, serial YOUR_SERIAL, product Mocha, the recorded
          bootloader version, the download limit; rechecks the image hash and the serial right before sending; then
          runs `fastboot -s YOUR_SERIAL boot <image>` once. No retry, no flash, erase or oem command. Writes a
          create-only receipt next to the other field receipts in triad-r7/.

The image is started from RAM. The boot partition keeps the owner's own Android, so every reset leads back to it: for the
tests restart and note the image is sent again, and finds the note that Windows or the menu has left in the registers.
The image holds the owner's Android kernel and RAM disk and stays outside the project (pack.py).

Five tests. Four are a boot of their own, each with its own consent; for shutdown nothing is sent. This is another firmware than
the second version, so what passed there is done again. windows, restart, shutdown can follow each other without a power-off,
and so can default and note:

  windows    volume down twice (the first press only stops the countdown), then power. Pass: the Windows desktop as with
             the first two versions: 4 CPUs, about 1.02 GHz, about 1.94 GB, touch. New on this way: Windows gets one more
             run-time page in its memory map, the I2C controller of the power chip.
             This is an ACTIVE AP-START experiment that starts the INSTALLED Windows on the TF card: one registered
             call; only if the trampoline is intact and the call returned 0 are CPU1, CPU2 and CPU3 powered; the CPU
             PLL goes from 696 to 1020 MHz only if nine checks hold; the running desktop writes to the card. No
             thermal protection.
             Fail: no desktop, or anything the first two versions did not do.
             Afterwards: restart Windows from Start and hold volume down for the test restart.
  restart    touch no key after sending. Pass: no menu; the Windows desktop comes up by itself, again with 4 CPUs, about
             1.02 GHz, about 1.94 GB and touch. The same AP-start experiment as above, without a power-off before it.
             Not passed, though it works: only 1 CPU. Then CPU1-3 were still powered after the reset and the firmware
             left them alone (MAL_ALREADY_ON in ../cpu-ap-launch/ap-launch.c). Flash nothing; change the firmware first.
             Fail: the menu appears, with or without a red line (touch nothing, it goes on to Android by itself); a stop
             screen; no touch; no desktop.
  shutdown   NOT SENT BY THIS SCRIPT. In the Windows that the image has started: Start, shut down, cable in, hold no key. Pass:
             the screen goes dark, the boot loader's logo does not come back, nothing new shows on the host's USB for a
             minute; after that a press of 3 to 5 s on the power key starts the tablet's Android as always.
             Not passed: the logo comes and Android starts by itself. Then the power chip did not switch off and the reset of
             the second version was taken; with consent for a read-only look over adb, scratch 115 says why (README.md).
             Do not switch the tablet off before that.
             Fail: dark, and the power key does nothing. As on 2026-12-24 16:02: note whether the backlight is on, hold power
             for 20 s, let go, wait 5 s, hold it for 3 to 5 s.
  default    touch no key. The menu counts down, the boot loader's logo comes once more, the tablet's own Android starts, as it did
             with the second version on 2026-12-24 15:46. This start is only there to leave the note for the next test.
  note       right after default, without a power-off: touch no key after sending. Pass: no menu; Android starts directly and
             works as always. Its kernel then ran from behind THIS firmware, as it will in every default start once the image
             is in the boot partition. The first version passed this test, but since then the code that reads the note has
             changed, and Android's kernel has moved from 0x80b6e000 to 0x80b71000. The second version did not run it.
             Fail: the menu appears (touch nothing, it goes on to Android by itself), or the screen stays black or on the logo
             for three minutes.

Stop conditions: a garbled screen, a stop screen, the Windows logo for more than 5 minutes, the same screen for more than
30 seconds before the Windows logo, one restart after the other, or the case getting clearly hot: one photo, then hold
power. Afterwards: boot Android normally as the recovery check; if it does not boot, flash nothing.
"""
import argparse, datetime as dt, hashlib, importlib.util, json, re, subprocess, sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
ROOT = TRI.parent
M2DIR = TRI / 'boot-merge-2'
IMAGE = Path.home() / 'mocha-merged-boot/mocha-tf-ap-desk4-merge-3.img'         # outside the project
PROOF = ROOT / 'build/windows-triad-r7/tf-ap-desk4-merge-3/verification.json'
IMAGE_BYTES = 9938944
PINS = {
    IMAGE: '8b7b2ae89765fbf22c75f949a1163d425e223cc6a5c75b7334b7851d731527bd',
    PROOF: '028376cfcb780367b42f6d2ac2bd0371d10f0a7592b526769a869435cbcb83b8',
    HERE / 'pack.py': '01f308ac6bf452c725d271007ca9e653b30e3aa172ebbda96f1b962d4b2bd57a',
    HERE / 'receipt.json': '876f5b5aad2ec95d64b6a9bc396a16362ac42c1ad2891066360f1f8e64f755a9',
    HERE / 'android.json': '79bc39fabfc9b3ee3576a7f49469c43d90c7dc15fc6cb41ce9587bae5f5989df',
    HERE / 'build.py': '72f7f11f8c780bc85e1cd5e5795ecec6e9ad78eb5c83ba49de37915a70ba11a8',
    HERE / 'reset.c': 'feaba1f96fe243be23262c812dd734754d557b4421929df7e18712ec0fc21953',
    M2DIR / 'start.c': '7a9a91b786a807c56d073479c0d47e1416c7b9671f0ad0bbcd5afa988f9a255c',
    M2DIR / 'menu.c': '223998bc3d13b36f10a684de9d4d2eedba489f0df3d63078fc885872e9b8890c',
    M2DIR / 'merge.h': 'c5fd07358f566d25ac707a93d2e27da101fb149e1f7ecdb56741e8cf805aa545',
    TRI / 'cpu-freq-1020-2/receipt.json': '8a664eea19834428b027955c2141945d1ac100efa0dfd2dd155f28a0bbf05ce3',
    TRI / 'EXPERIMENT-HOLDS.md': 'e0f0b2567e7ac744abc382cc20c817c542fdb85f7905388c16ad4815b6011380',
    ROOT / 'desktop-boot/ramboot.py': '6c6d7b35a9779efab57ef0eac50639117e8121de0c0f1b6f2901a8b60f1ff7e7',     # fastboot helpers
}
CARD_RECEIPT = TRI / '2026-12-21T171904+0800-card-halext-apply.json'
CARD_RECEIPT_SHA = 'd79ada946e55341950d521ce4d472206732c7c852fdba3e891ff9bb2a95effcd'
SERIAL, PRODUCT = 'YOUR_SERIAL', 'Mocha'
BOOTLOADER = 'tegra-19r15.1-android-4.4-98-gbf89846'
HELD = {'d99bde1c65a0ee6c12fe3a846c27fc406b0e19f13cd9271096fbe8025196919e',
        '443166a374c471af0ff0f60fa7c9b061aa3e3308fe1197839c624fe1ddc365fb'}
EARLIER = {'249a26edb9ef67f0ffa5efd052b5258a84690481f773c4ca25eef8e6c10e885c',   # second version of the merged image, ran 12-24 15:46 and later
           '6b792d2f9ff163fa5ae0f80ef195db33ed2d530ec5df1d20288455034b636efa',   # first version of the merged image, ran 12-23 23:57 and later
           'f7569fcde137d95333d4e665161c79394eaa4dc5470d82c719bee03ab2f8b6d2',   # read-only handoff probe, ran 12-23 14:22
           '0f563f2dad7946652629aff42dff3908f2f041ed81ff35282bf21e65870096e3',   # baseline plus the boot menu, ran 12-22
           'e0d66e761545f0e574ddcbf373a26512e845e28fed1e1ac2c1d0005cd66b9f7a',   # 1020 MHz, 4 CPUs, 1.94 GB, ran 12-22
           '97b78adf3cf5690f27a2fdf14946046edd8dce244b569b6cd69e45cdb9ea2767',   # release version 2: 4 CPUs and 1.94 GB, ran 12-22 01:04
           'c1e8ffde7ed7b69e549dba3bff12d22e9958d61fb05b3ba8d7b6308fdf128264',   # 1020 MHz on release version 1, never booted
           '480597d4905f9a61ddaf41540ef295b62dbe70d88097f86e344d336b636e39b0',   # the read-only probe, ran 12-21 23:17
           '8337a01b7a4b223178ec4743631b98d49749adcaff9b37d9ac3c0022936de613',   # plus top-of-RAM release, ran 12-21 22:37
           'b9475682318c882ca4dcb4841512e3fdff9eb3db9293cfee29e600695fce4cab',   # four CPUs and board reset, ran 12-21
           '3e8f5c7e5bdd7aeb92811a9d36a62da40ec067dc05a8a84d179368ee38183fd2',   # four-CPU desktop firmware, ran 12-21 17:36
           'c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c',   # R6 desktop firmware (one CPU)
           'f980543895c5d02653fce636310deec4ae6bd3937ff2feebc952afc85a502ee9',   # first desktop firmware
           'd449f7109f570d54d76557357c2a8b518cdde951a507281a2eb0faf19fbccc3e',   # four-CPU RAM PE, ran 12-21 16:45
           'a0b5958580b4d3e3a1a34e3aa09261859625eb7d9304b271fd5d885c4b849ab4',   # one CPU, Tegra timer, ran 12-21 00:15
           '976cf5e65876b7c05099a902d304f4570aa40220d0d882bff5434c2e5c4c49fb'}   # CPU1-3 test, ran 12-20 20:07
GOALS = {
    'windows': 'Volume down twice (the first press only stops the countdown), power: the Windows desktop with 4 CPUs, about 1.02 GHz, '
               'about 1.94 GB, touch, as with the first two versions.',
    'restart': 'No key touched after sending: no menu, the Windows desktop comes up by itself, again with 4 CPUs, about 1.02 GHz, about '
               '1.94 GB and touch. Only 1 CPU is not a pass. If the menu appears: touch nothing.',
    'default': 'No key touched: the menu counts down, the logo comes once more, the tablet\'s own Android starts. Leaves the note for the test note.',
    'note': 'No key touched after sending: no menu, Android starts directly, from behind this firmware, and works as always.'}
BEFORE = {'restart': 'Windows was restarted from Start', 'note': 'the menu of the test default went on to Android'}
WAY = {'keys': 'volume down was held until fastboot came up',
       'adb': 'the tablet\'s Android came up and fastboot was entered from it by `adb reboot bootloader`, sent with the operator\'s consent'}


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
        need(sha(path) == pin, f'{path.name} does not match its pin')
    need(IMAGE.stat().st_size == IMAGE_BYTES, 'image size')
    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRI / 'EXPERIMENT-HOLDS.md').read_text()))
    need(HELD <= holds and PINS[IMAGE] not in HELD | holds | EARLIER, 'held image or an earlier image')
    proof = json.loads(PROOF.read_text())
    need(proof['sha256'] == PINS[IMAGE] and proof['bytes'] == IMAGE_BYTES and proof['format'] == 'mocha-tf-ap-desk4-merge-3' and
         proof['image'] == IMAGE.name and proof['acpi_root'] == ['FACP', 'APIC', 'CSRT', 'SSDT'] and not proof['gtdt_published'] and
         proof['firmware_block_write_erase_return_zero'] and proof['power_only_if_iram_intact_and_r0_zero'] and
         proof['not_a_held_image'] and proof['not_an_earlier_image'] and set(proof['earlier_images']) == EARLIER and
         proof['link_receipt_sha256'] == PINS[HERE / 'receipt.json'] and proof['android_receipt_sha256'] == PINS[HERE / 'android.json'],
         'packing receipt does not describe this image')
    link, android = json.loads((HERE / 'receipt.json').read_text()), json.loads((HERE / 'android.json').read_text())
    fq = json.loads((TRI / 'cpu-freq-1020-2/receipt.json').read_text())
    need(link['link']['raw_sha256'] == proof['raw_sha256'] == android['firmware']['raw_sha256'] and
         link['link']['added_to_baseline'] == ['start.o', 'menu.o'] and
         set(link['link']['replaced']) == {'sd-windows.o', 'reset.o', 'mocha_touch_map.o'} and
         link['card']['same_object_as_boot_merge'] is True and link['second_version']['same_objects'] == ['start', 'card'] and
         link['link']['wrapped'] == ['save_boot_params_ret'] and link['baseline']['freq_results_equal_on_this_link'] is True and
         link['baseline']['raw_sha256'] == fq['link']['raw_sha256'] == proof['baseline_raw_sha256'] and
         link['menu']['default'] == 'Android' and proof['default_after_seconds'] == {'Android': 5} and
         proof['note'] == link['decision']['note'] and proof['kernel_section']['sha256'] == android['kernel_section']['sha256'] and
         android['same_registers_as_today'] is True and android['ramdisk_and_tree_untouched'] is True and
         proof['android']['all_three_unchanged'] is True and proof['android']['kernel_sha256'] == android['backup']['kernel_sha256'] and
         proof['started_in_emulation_from_the_packed_bytes']['decisions'] == {
             'nothing asked for': 'menu', 'volume up held': 'android', 'note: Windows was shut down': 'menu',
             'note: Windows was shut down, volume up held': 'android', 'note: Windows was restarted': 'menu',
             'note: Windows was restarted, volume up held': 'android'} and
         proof['header']['differs_from_the_boot_partition_only_in'] == ['kernel_size', 'id'], 'link receipts are for another link')
    ends = link['windows_ends']
    need(ends['reset_system']['calls'] == ends['reset_system']['privileged'] == [] and ends['quick_seconds'] == 300 and
         ends['quick_limit'] == proof['reset_service']['quick_restarts_in_a_row_that_end_in_the_menu'] == 3 and
         ends['power_off']['registers_of_the_chip_written'] == proof['reset_service']['registers_of_the_chip_written'] ==
         ['0x59: 0x1b, bit 7 added', '0x58: 0xa0 = 0'] and ends['power_off']['pmc_written'] is False and
         proof['reset_service']['code_same_as_baseline_image'] is False and
         {proof[v]['image_sha256'] for v in ('first_version', 'second_version')} < EARLIER, 'the reset service differs')
    need(fq['link']['added_to_baseline'] == ['cpufreq.o'] and
         proof['top_of_ram']['still_reserved_above'] == '0xfd300000' and
         proof['cpu_frequency']['to_hz'] == fq['cpufreq']['to_hz'] == 1020000000 and
         proof['cpu_frequency']['nothing_written_unless_nine_checks_hold'], 'the baseline differs')
    need(CARD_RECEIPT.is_file() and sha(CARD_RECEIPT) == CARD_RECEIPT_SHA, 'card receipt missing or changed')
    card = json.loads(CARD_RECEIPT.read_text())
    need(card['action'] == 'apply' and card['readback_after_unmount'] and card['after']['extension_file']['sha256'].startswith('9235e4b3') and
         all(v['key'] for v in card['after']['extension_database'].values()), 'the card receipt is not a completed apply')


def fastboot_serials(rb):
    rows = [line.split() for line in rb.query('devices').splitlines()]
    return [r[0] for r in rows if len(r) >= 2 and r[1] == 'fastboot']


def boot(test, entry):
    rb = load('mocha_ramboot_helpers', ROOT / 'desktop-boot/ramboot.py')
    start = dt.datetime.now().astimezone()
    serials = fastboot_serials(rb)
    need(serials == [SERIAL], f'expected only {SERIAL} in fastboot mode, found {serials}')
    product = rb.variable(SERIAL, 'product')
    need(product == PRODUCT, f'product {product}')
    bootloader = rb.variable(SERIAL, 'version-bootloader')
    need(bootloader == BOOTLOADER, f'bootloader {bootloader}')
    limit = int(rb.variable(SERIAL, 'max-download-size'), 0)
    need(limit >= IMAGE_BYTES, f'download limit {limit}')
    need(sha(IMAGE) == PINS[IMAGE], 'image changed after the host check')
    need(fastboot_serials(rb) == [SERIAL], 'device list changed right before sending')
    try:
        r = subprocess.run(['fastboot', '-s', SERIAL, 'boot', str(IMAGE)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
        output, code, timed_out = r.stdout or '', r.returncode, False
    except subprocess.TimeoutExpired as exc:
        output = exc.output.decode(errors='replace') if isinstance(exc.output, bytes) else (exc.output or '')
        code, timed_out = None, True
    status = rb.transfer_status(output)
    end = dt.datetime.now().astimezone()
    receipt = dict(
        kind='physical-fastboot-ram-boot-acknowledgement', test=test,
        host_start=start.isoformat(timespec='seconds'), host_end=end.isoformat(timespec='seconds'),
        preflight=dict(serial=SERIAL, product=product, bootloader=bootloader, fastboot_targets=1, max_download_bytes=limit,
                       same_serial_rechecked_immediately_before_send=True,
                       original_tf='Operator confirmed the changed Windows TF card (HalExtTegra2.dll and key added 2026-12-21 17:19, '
                                   'no new backup by the owner\'s decision) is IN the slot for this boot.',
                       entry='Operator confirmed fastboot was entered from power-off with the key combination.' if entry == 'cold' else
                             f'Operator confirmed {BEFORE[test]} and {WAY[entry]}, without a power-off.',
                       cores='The owner agreed in chat that this test starts CPU1-3 without a power-off before it.' if test == 'restart' else
                             'started after a power-off' if test == 'windows' else 'none is started besides CPU0',
                       keys='none asked for while sending'),
        host_image=dict(path='~/' + str(IMAGE.relative_to(Path.home())), bytes=IMAGE_BYTES, sha256=PINS[IMAGE],
                        media_audit='../' + str(PROOF.relative_to(ROOT)), media_audit_sha256=PINS[PROOF],
                        link_receipt='boot-merge-3/receipt.json', link_receipt_sha256=PINS[HERE / 'receipt.json']),
        action=dict(command=f'fastboot -s {SERIAL} boot <verified host image>', host_invocations=1, exit_code=code, timed_out=timed_out,
                    observed_lines=output.strip().splitlines(), sending_acknowledged=status['sending_okay'],
                    booting_acknowledged=status['booting_okay']),
        card=dict(receipt=CARD_RECEIPT.name, receipt_sha256=CARD_RECEIPT_SHA),
        field_observation=dict(goal=GOALS[test] + ' Criteria: boot-merge-3/README.md.', capture='operator', status='awaiting report', verdict=None))
    name = TRI / (start.strftime('%Y-%m-%dT%H%M%S%z') + f'-ap-desk4-merge-3-{test}-boot.json')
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
    ap.add_argument('--test', choices=GOALS)
    ap.add_argument('--tf-inserted', action='store_true', help='operator confirmed: the changed Windows TF is in the slot')
    ap.add_argument('--cold-start', action='store_true', help='operator confirmed: fastboot entered from power-off with the key combination')
    ap.add_argument('--from-windows', choices=('keys', 'adb'),
                    help='operator confirmed: Windows was restarted from Start, no power-off since, and fastboot was entered this way')
    ap.add_argument('--from-menu', choices=('keys', 'adb'),
                    help='operator confirmed: the menu went on to Android, no power-off since, and fastboot was entered this way')
    ap.add_argument('--cores-without-power-off', action='store_true',
                    help='the owner agreed in chat: this test starts the other cores on a board that was not powered off')
    args = ap.parse_args()
    host_check()
    if args.check:
        print(f'host check OK: {IMAGE}, {IMAGE_BYTES} bytes, sha256 {PINS[IMAGE]}')
        print('no device was queried')
        return
    need(args.test, 'say which test this is (--test)')
    need(args.tf_inserted, 'confirm that the changed Windows TF card is in the slot (--tf-inserted)')
    way, other = (args.from_menu, args.from_windows) if args.test == 'note' else (args.from_windows, args.from_menu)
    if args.test in BEFORE:
        need(way and not other and not args.cold_start, f'the test {args.test} needs the note left before it, so no power-off since: '
             + ('--from-menu' if args.test == 'note' else '--from-windows') + ' keys or adb, and nothing else')
    else:
        need(args.cold_start and not way and not other, 'confirm that fastboot was entered from power-off, not by adb (--cold-start)')
    need(args.cores_without_power_off == (args.test == 'restart'), '--cores-without-power-off belongs to the test restart, and only to it')
    boot(args.test, way or 'cold')


if __name__ == '__main__':
    main()
