#!/usr/bin/python3 -B
"""Field launcher for the sixth version of the merged boot image (README.md): one `fastboot boot`, never flash.
From ../boot-merge-4/fieldboot.py.

--check   host only: image, packing receipt and link receipts match their pins; the image is not a held image (the
          two hashes here and every hash in ../EXPERIMENT-HOLDS.md) and none of the earlier images listed here.
          Does not run fastboot and does not touch any USB device.
--boot --test NAME
          ONLY after the owner has said "可以开始本次测试" in chat for THIS test (every earlier consent is used up).
          Always requires --tf-inserted: the operator confirmed the Windows TF card is IN the slot. And
            windows, volume-up --cold-start: fastboot was entered from power-off with the key combination, not by a restart
                               or adb; --unplugged: charger and cable were off from before the power-off until fastboot
                               was on the screen.
            volume-up          --holding-volume-up as well: volume up is being held now.
            restart            --from-windows INSTEAD of these two: Windows was restarted from Start, there was no
                               power-off since, and volume down was held until fastboot came up.
            restart            --cores-without-power-off as well: the owner agreed in chat that this test starts the
                               other three cores on a board that was not powered off, as on 2026-12-24 15:58 and later.
          Checks, in order: exactly one device in fastboot mode, serial YOUR_SERIAL, product Mocha, the recorded
          bootloader version, the download limit; rechecks the image hash and the serial right before sending; then
          runs `fastboot -s YOUR_SERIAL boot <image>` once. No retry, no flash, erase or oem command. Writes a
          create-only receipt next to the other field receipts in triad-r7/.

The image is started from RAM and holds the owner's Android kernel and RAM disk; it stays outside the project (pack.py).

THE BOOT PARTITION HOLDS THE FOURTH VERSION (since 2026-12-24 22:15), so every reset goes to that one, and it takes the note:
  * the menu of the sixth version that counts down to zero resets the board, and the FOURTH version starts Android. That is no
    test of the way to Android of the sixth one; volume-up is
  * a restart of Windows without a key ends in Windows started by the fourth version, without the WLAN step. Nothing is lost:
    restart Windows again and hold the key. Entering fastboot by adb is no way round: the note is gone by then

What this version changes: the panel is put to sleep before every reset and power-off and before the screen is started, and the WLAN step
of ../wifi-desk4 runs on the way to Windows. Ghosts that are there already fade only with time: that they are still there is no failure.

  windows    volume down twice (the first press only stops the countdown), then power. Pass: a clean menu, 第 11 版; then five lines
             "MWF ..." for five seconds, the last one "WLAN: chip 02d0:4354 answered, handed to Windows"; the Windows desktop with 4
             CPUs, about 1.02 GHz, about 1.94 GB and touch; Wi-Fi connects by itself.
             This is an ACTIVE AP-START experiment that starts the INSTALLED Windows on the TF card: one registered
             call; only if the trampoline is intact and the call returned 0 are CPU1, CPU2 and CPU3 powered; the CPU
             PLL goes from 696 to 1020 MHz only if nine checks hold; the running desktop writes to the card. No
             thermal protection.
             Windows was cut off without a shutdown the last time: it may check the card first. Let it finish.
             Fail: nothing on the screen for 30 seconds after sending: the new start-up hangs. Or no desktop, no touch, no
             Wi-Fi though the last line says "handed to Windows", or fewer CPUs.
             Not passed, but no harm: the last line says "NOT handed to Windows" or "no chip identity". Take a photo.
             Afterwards: restart Windows from Start and hold volume down for the test restart. The screen goes black first, then the
             logo comes.
  restart    touch no key after sending. Pass: no menu; the "MWF" lines; the Windows desktop comes up by itself, again with 4 CPUs,
             touch and Wi-Fi. The panel, the WLAN module and the other cores were not powered off before it: that is what this
             test is for. The same AP-start experiment as above.
             Fail: the menu appears (touch nothing, it goes on to Android by itself); a stop screen; no touch; no Wi-Fi; no desktop.
             Afterwards: shut Windows down from Start, no key. The tablet goes dark and the logo does not come back (the test shutdown).
  volume-up  volume up is held from before the command is sent until Android's boot animation. Pass: no menu, no second logo,
             Android starts and works as always, its Wi-Fi too: its kernel ran from behind THIS firmware.
             No result: the menu appears. The key was not seen; without a key the fourth version starts Android in the end.
             Fail: the screen stays black or on the logo for three minutes.

Stop conditions: a garbled screen, a stop screen, the Windows logo for more than 5 minutes (10 if Windows checks the card), the same
screen for more than 30 seconds before the Windows logo, one restart after the other, or the case getting clearly hot: one photo, then
hold power. Afterwards: boot normally (the fourth version's menu, then Android) as the recovery check; if Android does not come up,
flash nothing but the restore of ../boot-merge-4/README.md, with consent.
"""
import argparse, datetime as dt, hashlib, importlib.util, json, re, subprocess, sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
ROOT = TRI.parent
M2DIR = TRI / 'boot-merge-2'
M3DIR = TRI / 'boot-merge-3'
M4DIR = TRI / 'boot-merge-4'
M5DIR = TRI / 'boot-merge-5'
WLANDIR = TRI / 'wifi-desk4'
IMAGE = Path.home() / 'mocha-merged-boot/mocha-tf-ap-desk4-merge-6.img'         # outside the project
PROOF = ROOT / 'build/windows-triad-r7/tf-ap-desk4-merge-6/verification.json'
IMAGE_BYTES = 9951232
PINS = {
    IMAGE: 'f001dbf18b322713d11f57d32f17e8a83a72ff48753457b3bd4b5bdb723bdbab',
    PROOF: 'ff740bf5199ecd6a399455eef744553ef52eeab9e3ec17d4b056b93f083ab3d3',
    HERE / 'pack.py': '8096bea36cbed4bf50e431d4b8399144a7ed38f81c4917dd4d998bf52a542fbd',
    HERE / 'receipt.json': '3cb2be35467d252beef40f61f8f61c77f3531bcac241346b21be749f21e61f81',
    HERE / 'android.json': '9020540d597fefa6d94a7a7f5b352f91a3a2d3598186e9483885f0d5202001d7',
    HERE / 'build.py': 'bb254051f9524ac0c17c42e75582243d8ab52c9dc811d93214330960ef0c41d2',
    M5DIR / 'receipt.json': '166db44cb860ce0a6685aa29984792b649c351befbccf808cf2c1e48c26f46ab',
    M5DIR / 'panel.c': '129ae33c6e53a199fd36cba2735936b6596eb7e6968064fab68587571990dfae',
    M5DIR / 'panel_off.h': '7399acb95ad79682607c61c095854d44cc4c2381104e913d87db10f63d5c55fc',
    M5DIR / 'menu.patch': 'd4578654b9ac43ffc5d483b72e8de68ff161c92ca4c15907f92bd4cc03f461f5',
    M5DIR / 'sleep.patch': 'dc5bb5e5e17dd0c3f915d3c92ca3a991c7fc1dec80e4bbd7780c310719d5574b',
    WLANDIR / 'receipt.json': '91b8085ea807877ec07782153e1c9ce16153bf0ce222a8b375f20f547cdde2fb',
    WLANDIR / 'wifi.c': '53d0e2396cbdeecc2953d789014efdd1b15f39aef637757557d85ad51a036d52',
    M4DIR / 'screen.py': 'dadf5cb8d6949f26ed0184feb02030e192d9777d7041f0919593a3d37dd10d5b',
    M4DIR / 'display.patch': 'c2b537a4a04ccc30b2bc45d6cfd32c49ca93aecaf0fd858c4ea86583603bd453',
    M3DIR / 'reset.c': 'feaba1f96fe243be23262c812dd734754d557b4421929df7e18712ec0fc21953',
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
EARLIER = {'8266664223d8269b41379493d89e23d8d308f63e3593f7dc1a81e97826a087c4',   # fourth version, ran 12-24 21:44 and later, in the boot partition
           'd12bf10d7f2e3181216768f7f9163bb0c82f4ce3bebf16dbc636d7b564bf94d1',   # desktop firmware with the WLAN step, no menu, ran 12-25 01:00 and later
           '8b7b2ae89765fbf22c75f949a1163d425e223cc6a5c75b7334b7851d731527bd',   # third version, ran 12-24 18:28 and later
           '249a26edb9ef67f0ffa5efd052b5258a84690481f773c4ca25eef8e6c10e885c',   # second version of the merged image, ran 12-24 15:46 and later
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
CHIP = '02d0:4354'
GOALS = {
    'windows': 'Volume down twice (the first press only stops the countdown), power: a clean menu (第 11 版), five "MWF" lines ending in "WLAN: chip '
               + CHIP + ' answered, handed to Windows", the Windows desktop with 4 CPUs, about 1.02 GHz, about 1.94 GB, touch and Wi-Fi.',
    'restart': 'No key touched after sending: no menu, the "MWF" lines, the Windows desktop comes up by itself, again with 4 CPUs, touch and Wi-Fi. '
               'If the menu appears: touch nothing.',
    'volume-up': 'Volume up held from before the command until Android\'s boot animation: no menu, no second logo, Android starts '
                 'from behind this firmware and works as always, its Wi-Fi too.'}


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
    need(proof['sha256'] == PINS[IMAGE] and proof['bytes'] == IMAGE_BYTES and proof['format'] == 'mocha-tf-ap-desk4-merge-6' and
         proof['image'] == IMAGE.name and proof['acpi_root'] == ['FACP', 'APIC', 'CSRT', 'SSDT'] and not proof['gtdt_published'] and
         proof['firmware_block_write_erase_return_zero'] and proof['power_only_if_iram_intact_and_r0_zero'] and
         proof['not_a_held_image'] and proof['not_an_earlier_image'] and set(proof['earlier_images']) == EARLIER and
         proof['link_receipt_sha256'] == PINS[HERE / 'receipt.json'] and proof['android_receipt_sha256'] == PINS[HERE / 'android.json'],
         'packing receipt does not describe this image')
    link, android = json.loads((HERE / 'receipt.json').read_text()), json.loads((HERE / 'android.json').read_text())
    fq = json.loads((TRI / 'cpu-freq-1020-2/receipt.json').read_text())
    need(link['link']['raw_sha256'] == proof['raw_sha256'] == android['firmware']['raw_sha256'] and
         link['link']['added_to_baseline'] == ['start.o', 'menu.o', 'panel_off.o', *(f'{n} of ../wifi-desk4' for n in ('wifi.c', 'mocha_wifi.c', 'probe.c'))] and
         set(link['link']['replaced']) == {'sd-windows.o', 'reset.o', 'mocha_touch_map.o', 'sharp-lq079l1sx01.o', 'dsi.o'} and
         link['card']['same_object_as_boot_merge'] is True and sorted(link['fifth_version']['same_objects']) == ['card', 'links', 'map', 'panel', 'panel_off', 'reset', 'start'] and
         {'panel', 'display', 'decision', 'menu', 'windows_ends', 'main_loop'} <= set(link['fifth_version']['results_equal_on_this_link']) and
         link['display']['this_version']['breaks'] == [] and proof['version_shown'] == 11 and
         link['wlan']['fifth_version_without_them'] == link['fifth_version']['raw_sha256'] == proof['fifth_version']['raw_sha256'] and
         link['wlan']['objects'] == proof['wlan']['objects'] == json.loads((WLANDIR / 'receipt.json').read_text())['link']['added_to_baseline'] and
         link['link']['wrapped'] == ['save_boot_params_ret', 'efi_gop_register', 'efi_runtime_detach', 'winprobe_install_acpi'] and link['baseline']['freq_results_equal_on_this_link'] is True and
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
         {proof[v]['image_sha256'] for v in ('first_version', 'second_version', 'third_version', 'fourth_version', 'wlan_firmware')} < EARLIER, 'the reset service differs')
    need(fq['link']['added_to_baseline'] == ['cpufreq.o'] and
         proof['top_of_ram']['still_reserved_above'] == '0xfd300000' and
         proof['cpu_frequency']['to_hz'] == fq['cpufreq']['to_hz'] == 1020000000 and
         proof['cpu_frequency']['nothing_written_unless_nine_checks_hold'], 'the baseline differs')
    need(CARD_RECEIPT.is_file() and sha(CARD_RECEIPT) == CARD_RECEIPT_SHA, 'card receipt missing or changed')
    card = json.loads(CARD_RECEIPT.read_text())
    need(card['action'] == 'apply' and card['readback_after_unmount'] and card['after']['extension_file']['sha256'].startswith('9235e4b3') and
         all(v['key'] for v in card['after']['extension_database'].values()), 'the card receipt is not a completed apply')


def later_writes():
    """Receipts of what was written to the card after that one, whoever wrote it."""
    found = sorted(p for p in TRI.glob('2026-*-card-*.json') if p.name > CARD_RECEIPT.name)
    return [dict(receipt=p.name, receipt_sha256=sha(p)) for p in found]


def fastboot_serials(rb):
    rows = [line.split() for line in rb.query('devices').splitlines()]
    return [r[0] for r in rows if len(r) >= 2 and r[1] == 'fastboot']


def boot(test):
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
                       original_tf='Operator confirmed the Windows TF card (what was written to it: see card) is IN the slot for this boot.',
                       entry='Operator confirmed Windows was restarted from Start and volume down was held until fastboot came up, without a power-off.'
                             if test == 'restart' else 'Operator confirmed fastboot was entered from power-off with the key combination, charger and cable '
                             'unplugged from before the power-off until fastboot was on the screen.',
                       boot_partition='holds the fourth version of the merged image since 2026-12-24 22:15',
                       cores='The owner agreed in chat that this test starts CPU1-3 without a power-off before it.' if test == 'restart' else
                             'started after a power-off' if test == 'windows' else 'none is started besides CPU0',
                       keys='Operator confirmed volume up is being held.' if test == 'volume-up' else 'none asked for while sending'),
        host_image=dict(path='~/' + str(IMAGE.relative_to(Path.home())), bytes=IMAGE_BYTES, sha256=PINS[IMAGE],
                        media_audit='../' + str(PROOF.relative_to(ROOT)), media_audit_sha256=PINS[PROOF],
                        link_receipt='boot-merge-6/receipt.json', link_receipt_sha256=PINS[HERE / 'receipt.json']),
        action=dict(command=f'fastboot -s {SERIAL} boot <verified host image>', host_invocations=1, exit_code=code, timed_out=timed_out,
                    observed_lines=output.strip().splitlines(), sending_acknowledged=status['sending_okay'],
                    booting_acknowledged=status['booting_okay']),
        card=dict(receipt=CARD_RECEIPT.name, receipt_sha256=CARD_RECEIPT_SHA, later_writes=later_writes()),
        field_observation=dict(goal=GOALS[test] + ' Criteria: boot-merge-6/README.md.', capture='operator', status='awaiting report', verdict=None))
    name = TRI / (start.strftime('%Y-%m-%dT%H%M%S%z') + f'-ap-desk4-merge-6-{test}-boot.json')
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
    ap.add_argument('--tf-inserted', action='store_true', help='operator confirmed: the Windows TF card is in the slot')
    ap.add_argument('--cold-start', action='store_true', help='operator confirmed: fastboot entered from power-off with the key combination')
    ap.add_argument('--unplugged', action='store_true',
                    help='operator confirmed: charger and cable were unplugged from before the power-off until fastboot was on the screen')
    ap.add_argument('--from-windows', action='store_true',
                    help='operator confirmed: Windows was restarted from Start, no power-off since, volume down was held until fastboot came up')
    ap.add_argument('--holding-volume-up', action='store_true', help='operator confirmed: volume up is being held now')
    ap.add_argument('--cores-without-power-off', action='store_true',
                    help='the owner agreed in chat: this test starts the other cores on a board that was not powered off')
    args = ap.parse_args()
    host_check()
    if args.check:
        print(f'host check OK: {IMAGE}, {IMAGE_BYTES} bytes, sha256 {PINS[IMAGE]}')
        print('no device was queried')
        return
    need(args.test, 'say which test this is (--test)')
    need(args.tf_inserted, 'confirm that the Windows TF card is in the slot (--tf-inserted)')
    if args.test == 'restart':
        need(args.from_windows and not args.cold_start and not args.unplugged,
             'the test restart needs the note of Windows, so no power-off since: --from-windows, and neither --cold-start nor --unplugged')
    else:
        need(args.cold_start and not args.from_windows, 'confirm that fastboot was entered from power-off, not by adb (--cold-start)')
        need(args.unplugged, 'confirm that charger and cable were off until fastboot was on the screen (--unplugged)')
    need(args.holding_volume_up == (args.test == 'volume-up'), '--holding-volume-up belongs to the test volume-up, and only to it')
    need(args.cores_without_power_off == (args.test == 'restart'), '--cores-without-power-off belongs to the test restart, and only to it')
    boot(args.test)


if __name__ == '__main__':
    main()
