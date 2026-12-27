#!/usr/bin/python3
"""Offline build and checks for the Android kexec launcher (PLAN.md phase 1).

No tablet I/O and no network. Builds the ARM helper and the APK from the local
Android SDK/NDK, runs the helper's logic against fake /proc and /sys trees
(host build, and an ARM build under qemu-arm-static), checks the allow-list
policy and the firmware entry of every allowed image, and rejects mutations.
v2: CPU1-3 offline through cpuquiet's per-CPU "active" files, --cpu-probe,
SD-card presence/mount checks, and the R6 desktop firmware on the allow-list.
v3: for the CPU step the Tegra cpuquiet driver is enabled with LP switching off,
the rollback waits for the cores before restoring both, and CPU0 must be on the
G cluster where /sys/kernel/cluster/active exists.

  --write   build into build/android-kexec/ and write receipt.json (only if absent)
  --verify  rebuild in a temporary directory and compare with both
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TRIAD = HERE.parent
OUT = ROOT / 'build/android-kexec'
KEY = OUT / 'key/mocha-kexec-local.p12'
KEY_PASS = 'mocha-kexec-local'
RECEIPT = HERE / 'receipt.json'
SRC = HERE / 'helper/mocha_kexec.c'
MANIFEST = HERE / 'app/AndroidManifest.xml'
JAVA = HERE / 'app/src/org/mocha/kexec/MainActivity.java'
FIELD0 = HERE / 'field-0.json'
FIELD1 = HERE / 'field-1.json'
FIELD2 = HERE / 'field-2.json'
HOLDS = TRIAD / 'EXPERIMENT-HOLDS.md'
SDK = Path.home() / 'Android/Sdk'
NDK = SDK / 'ndk/27.2.12479018/toolchains/llvm/prebuilt/linux-x86_64'
BT = SDK / 'build-tools/36.0.0'
ANDROID_JAR = SDK / 'platforms/android-34/android.jar'
SYSROOT = ROOT / '.deps/sysroot/usr'
ENV = dict(os.environ, LC_ALL='C.UTF-8', LD_LIBRARY_PATH=f'{SYSROOT}/lib/x86_64-linux-gnu:{SYSROOT}/lib')
IMAGE = ROOT / 'build/windows-triad-r7/ram-passive-audio-live-1/mocha-triad-passive-audio-live-1.img'
IMAGE_SHA = '95a10beb0191a88a612728b3847c22c90784f9a116efc8ad4de3fa10cf305d89'
IMAGE_KERNEL = 0x101083d5
R6_DIR = ROOT / 'build/windows-touch-15035-0.2.1.0-r6'
R6 = R6_DIR / 'desktop/mocha-tf-r6.img'
R6_SHA = 'c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c'
R6_KERNEL = 0x141dc5
R6_ACCEPT = R6_DIR / 'physical-acceptance.json'
CANDIDATE4 = ROOT / 'build/windows-triad-r7/ram-passive-cpu-madt-candidate-4'
LOAD = 0x80A00000
PAGE = 4096
BOOT_PAGE = 2048
DISK_OFFSET = 972800  # firmware prefix ends here in the RAM image (verification.json layout)
APP_DIR = '/data/media/0/Download/Mocha-kexec/'
# App order: R6 first (default choice), then the RAM image.
APP_IMAGES = [
    (R6, 'TF 卡上的 Windows（R6 固件）',
     '需要插着已装好 Windows 的 TF 卡，并先在“设置 → 存储”里把它弹出（卡留在槽里）。'),
    (IMAGE, '内存 WinPE（audio-live-1）', '需要先取出 TF 卡。'),
]
SPL_MARKER = 0x13578642  # U-Boot UBOOT_NOT_LOADED_FROM_SPL (include/spl.h)

ARM_CFLAGS = ['--target=armv7a-linux-androideabi28', '-static', '-fno-emulated-tls', '-O2', '-std=gnu11',
              '-Wall', '-Wextra', '-Werror', '-Wl,--build-id=none', '-s']
HOST_CFLAGS = ['-O2', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-DMK_HOST_TEST']
UNSHARE = ['unshare', '--user', '--map-root-user', '--pid', '--fork', '--mount-proc']
SYS_PATHS = {
    '/sys/kernel/kexec_loaded', '/proc/iomem', '/proc/cmdline', '/proc/meminfo',
    '/sys/devices/system/cpu/online', '/sys/devices/system/cpu/cpu%d/online',
    '/sys/devices/system/cpu/cpuquiet', '/sys/devices/system/cpu/cpuquiet/current_governor',
    '/sys/devices/system/cpu/cpuquiet/available_governors',
    '/sys/devices/system/cpu/cpu%d/cpuquiet/active', '/proc/mounts', '/mnt/media_rw/',
    '/sys/devices/system/cpu/cpuquiet/tegra_cpuquiet/enable', '/sys/devices/system/cpu/cpuquiet/tegra_cpuquiet/no_lp',
    '/sys/kernel/cluster/active',
    '/sys/block/mmcblk%d/device/type',
    '/data/media/0/Download/Mocha-kexec', '/storage/emulated/0/Download/Mocha-kexec',
    '/sdcard/Download/Mocha-kexec',
}
CPU = '/sys/devices/system/cpu'
GOV = CPU + '/cpuquiet/current_governor'
TEN = CPU + '/cpuquiet/tegra_cpuquiet/enable'
NOLP = CPU + '/cpuquiet/tegra_cpuquiet/no_lp'
CLUSTER = '/sys/kernel/cluster/active'


def active(n):
    return f'{CPU}/cpu{n}/cpuquiet/active'


MOUNTS_ANDROID = ('rootfs / rootfs ro,seclabel 0 0\n'
                  '/dev/block/platform/sdhci-tegra.3/by-name/APP /system ext4 ro,seclabel,relatime 0 0\n'
                  '/dev/block/platform/sdhci-tegra.3/by-name/UDA /data ext4 rw,seclabel,nosuid,nodev 0 0\n'
                  '/data/media /mnt/runtime/default/emulated sdcardfs rw,nosuid,nodev,noexec 0 0\n'
                  '/data/media /storage/emulated sdcardfs rw,nosuid,nodev,noexec 0 0\n')
MOUNT_SD = '/dev/block/vold/public:179,129 /mnt/media_rw/1234-ABCD vfat rw,dirsync,nosuid,nodev,noexec 0 0\n'
SD_PRESENT = {'/sys/block/mmcblk1/device/type': 'SD\n'}


def require(cond, msg):
    if not cond:
        raise SystemExit('check failed: ' + msg)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 22), b''):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, **kw):
    kw.setdefault('env', ENV)
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if r.returncode:
        raise SystemExit(f'command failed ({r.returncode}): {" ".join(map(str, cmd))}\n{r.stdout}{r.stderr}')
    return r.stdout


# ---------------------------------------------------------------- synthetic test images

def stream(seed, n):
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hashlib.sha256(seed + i.to_bytes(4, 'little')).digest()
        i += 1
    return bytes(out[:n])


def android_v0(kernel, *, magic=b'ANDROID!', ramdisk=0, page=BOOT_PAGE, version=0, extra=b''):
    h = bytearray(BOOT_PAGE)
    h[:8] = magic
    struct.pack_into('<9I', h, 8, len(kernel), 0x10008000, ramdisk, 0x12000000, 0, 0x10f00000,
                     0x10000100, page, version)
    return bytes(h) + kernel + b'\0' * (-len(kernel) % BOOT_PAGE) + extra


GOOD_KERNEL = stream(b'mk-good', 0x12345)
SD_KERNEL = stream(b'mk-sd', 0x5432)
SYNTH = {
    # name: (bytes, allow-list kernel_bytes, needs SD card)
    'mk-good.img': (android_v0(GOOD_KERNEL), 0x12345, False),
    'mk-sd.img': (android_v0(SD_KERNEL), 0x5432, True),
    'mk-bad-magic.img': (android_v0(stream(b'm1', 0x3000), magic=b'ANDROID?'), 0x3000, False),
    'mk-bad-ramdisk.img': (android_v0(stream(b'm2', 0x3000), ramdisk=1), 0x3000, False),
    'mk-bad-page.img': (android_v0(stream(b'm3', 0x3000), page=4096), 0x3000, False),
    'mk-bad-kernel-len.img': (android_v0(stream(b'm4', 0x3000)), 0x2fff, False),
    'mk-bad-file-len.img': (android_v0(stream(b'm5', 0x3000), extra=b'\0' * BOOT_PAGE), 0x3000, False),
}


def test_entry_macro():
    items = [f'{{"{n}","{sha(b)}",{len(b)}ULL,0x{k:x}UL,{"SD_PRESENT" if sd else "SD_ABSENT"}}}'
             for n, (b, k, sd) in SYNTH.items()]
    return '-DMK_TEST_ENTRY=' + ','.join(items)


# ---------------------------------------------------------------- builds

def build_helpers(work, src=SRC):
    """Device binary, ARM test binary (qemu) and host test binary."""
    clang = NDK / 'bin/clang'
    dev, arm_t, host_t = work / 'mocha-kexec', work / 'mk-arm-test', work / 'mk-host-test'
    run([clang, *ARM_CFLAGS, '-o', dev, src])
    run([clang, *[f for f in ARM_CFLAGS if f not in ('-static', '-s') and not f.startswith('-Wl,')],
         '-c', '-o', work / 'mocha-kexec.o', src])
    run([clang, *ARM_CFLAGS, '-DMK_HOST_TEST', test_entry_macro(), '-o', arm_t, src])
    run(['cc', *HOST_CFLAGS, test_entry_macro(), '-o', host_t, src])
    return dev, arm_t, host_t


def ensure_key():
    if KEY.exists():
        return
    KEY.parent.mkdir(parents=True, exist_ok=True)
    run(['keytool', '-genkeypair', '-noprompt', '-keystore', KEY, '-storetype', 'PKCS12',
         '-storepass', KEY_PASS, '-keypass', KEY_PASS, '-alias', 'mocha-kexec', '-keyalg', 'RSA',
         '-keysize', '3072', '-validity', '9125', '-dname', 'CN=mocha-kexec local build'])


def zip_write(z, name, data, compress=True):
    zi = zipfile.ZipInfo(name, date_time=(1981, 1, 1, 0, 0, 0))
    zi.create_system = 0
    zi.external_attr = 0o644 << 16
    zi.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    z.writestr(zi, data, compresslevel=9 if compress else None)


def jstr(t):
    require('"' not in t and '\\' not in t, 'string needs escaping: ' + t)
    return '"' + t + '"'


def build_apk(work, helper):
    helper_sha = sha_file(helper)
    src = work / 'java'
    (src / 'org/mocha/kexec').mkdir(parents=True)
    pins = src / 'org/mocha/kexec/Pins.java'
    pins.write_text('package org.mocha.kexec;\n\n'
                    '/** Generated by check.py; do not edit. */\n'
                    'final class Pins {\n'
                    f'    static final String HELPER_SHA256 = "{helper_sha}";\n'
                    f'    static final String[] IMAGES = {{{", ".join(jstr(p.name) for p, _, _ in APP_IMAGES)}}};\n'
                    f'    static final String[] LABELS = {{{", ".join(jstr(l) for _, l, _ in APP_IMAGES)}}};\n'
                    f'    static final String[] HINTS = {{{", ".join(jstr(h) for _, _, h in APP_IMAGES)}}};\n'
                    '    private Pins() {}\n}\n', encoding='utf-8')
    shutil.copyfile(JAVA, src / 'org/mocha/kexec/MainActivity.java')
    classes, dex = work / 'classes', work / 'dex'
    classes.mkdir()
    dex.mkdir()
    run(['javac', '--release', '11', '-Xlint:all', '-Werror', '-encoding', 'UTF-8', '-cp', ANDROID_JAR,
         '-d', classes, src / 'org/mocha/kexec/Pins.java', src / 'org/mocha/kexec/MainActivity.java'])
    run([BT / 'd8', '--release', '--min-api', '28', '--lib', ANDROID_JAR, '--output', dex,
         *sorted(classes.rglob('*.class'))])
    base = work / 'base.apk'
    run([BT / 'aapt2', 'link', '-o', base, '--manifest', MANIFEST, '-I', ANDROID_JAR])
    unsigned = work / 'unsigned.apk'
    with zipfile.ZipFile(base) as zb, zipfile.ZipFile(unsigned, 'w') as z:
        names = sorted(zb.namelist())
        require(set(names) <= {'AndroidManifest.xml', 'resources.arsc'}, 'unexpected aapt2 output ' + str(names))
        zip_write(z, 'AndroidManifest.xml', zb.read('AndroidManifest.xml'))
        if 'resources.arsc' in names:
            zip_write(z, 'resources.arsc', zb.read('resources.arsc'), compress=False)
        zip_write(z, 'classes.dex', (dex / 'classes.dex').read_bytes())
        zip_write(z, 'lib/armeabi-v7a/libmochakexec.so', helper.read_bytes())
    aligned = work / 'aligned.apk'
    run([BT / 'zipalign', '-f', '-p', '4', unsigned, aligned])
    apk = work / 'mocha-kexec.apk'
    run([BT / 'apksigner', 'sign', '--ks', KEY, '--ks-type', 'PKCS12', '--ks-pass', 'pass:' + KEY_PASS,
         '--key-pass', 'pass:' + KEY_PASS, '--min-sdk-version', '28', '--v1-signing-enabled', 'false',
         '--v2-signing-enabled', 'true', '--v3-signing-enabled', 'false', '--v4-signing-enabled', 'false',
         '--out', apk, aligned])
    return apk, dict(pins_java_sha256=sha_file(pins), classes_dex_sha256=sha_file(dex / 'classes.dex'),
                     unsigned_sha256=sha_file(unsigned))


# ---------------------------------------------------------------- fake system trees

def field0():
    return json.loads(FIELD0.read_text())['checks']


class Root:
    def __init__(self, base, name):
        self.p = base / name
        f0 = field0()
        self.files = {
            '/sys/kernel/kexec_loaded': '0\n',
            '/proc/iomem': '\n'.join(f0['iomem']['stdout']) + '\n',
            '/proc/cmdline': '\n'.join(f0['cmdline']['stdout']) + '\n',
            '/proc/meminfo': '\n'.join(f0['meminfo']['stdout']) + '\n',
            CPU + '/online': '0-3\n',
            CPU + '/cpu1/online': '1\n', CPU + '/cpu2/online': '1\n', CPU + '/cpu3/online': '1\n',
            active(1): '1\n', active(2): '1\n', active(3): '1\n',
            GOV: 'runnable\n',
            CPU + '/cpuquiet/available_governors': 'userspace balanced runnable\n',
            TEN: '0\n', NOLP: '0\n',  # field-2.json readings
            '/proc/mounts': MOUNTS_ANDROID,
            '/sys/block/mmcblk0/device/type': 'MMC\n',
        }
        self.images = {}

    def make(self):
        shutil.rmtree(self.p, ignore_errors=True)
        for k, v in self.files.items():
            if v is None:
                continue
            q = self.p / k.lstrip('/')
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_text(v)
        d = self.p / 'data/media/0/Download/Mocha-kexec'
        d.mkdir(parents=True, exist_ok=True)
        for n, v in self.images.items():
            if isinstance(v, Path):
                (d / n).symlink_to(v)
            else:
                (d / n).write_bytes(v)
        return self

    def state(self):
        out = {}
        for k in (CPU + '/online', CPU + '/cpu1/online', CPU + '/cpu2/online', CPU + '/cpu3/online',
                  active(1), active(2), active(3), GOV, TEN, NOLP, CLUSTER):
            q = self.p / k.lstrip('/')
            out[k] = q.read_text().strip() if q.exists() else None
        return out

    def trace(self):
        q = self.p / 'trace.log'
        return q.read_text().splitlines() if q.exists() else []


def invoke(binary, root, args, env=None, qemu=False):
    e = {'PATH': os.environ['PATH'], 'LC_ALL': 'C', 'MK_ROOT': str(root.p), **(env or {})}
    cmd = [*UNSHARE, 'qemu-arm-static', binary, *args] if qemu else [binary, *args]
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=e, timeout=600)
    return r.returncode, r.stdout + r.stderr


# ---------------------------------------------------------------- scenarios

def seg_lines(kernel_bytes, blob_sha):
    memsz = (kernel_bytes + PAGE - 1) // PAGE * PAGE
    return [f'kexec_load entry=0x{LOAD:08x} nr=1 flags=0',
            f'segment mem=0x{LOAD:08x} memsz=0x{memsz:08x} bufsz=0x{kernel_bytes:08x} buf_sha256={blob_sha}']


def cpu_writes(value, cpus=(3, 2, 1), cq=True):
    return [f'write {active(n) if cq else f"{CPU}/cpu{n}/online"} {value}' for n in cpus]


TEGRA_ON = [f'write {NOLP} 1', f'write {TEN} 1']
TEGRA_OFF = [f'write {TEN} 0', f'write {NOLP} 0']


def down_trace(offline=(3, 2, 1), governor=True, cq=True, tegra=TEGRA_ON):
    return ([f'write {GOV} userspace'] if governor else []) + (tegra if cq else []) + cpu_writes(0, offline, cq)


def go_trace(seg, offline=(3, 2, 1), governor=True, cq=True, tegra=TEGRA_ON):
    return [*seg, 'sync', *down_trace(offline, governor, cq, tegra), 'sync', 'reboot_kexec']


def back_trace(cpus=(3, 2, 1), unload=True, tegra=TEGRA_OFF):
    return cpu_writes(1, cpus) + tegra + [f'write {GOV} runnable'] + ([UNLOAD] if unload else [])


UNLOAD = 'kexec_load entry=0x00000000 nr=0 flags=0'
ALL_ON = {CPU + '/online': '0-3', CPU + '/cpu1/online': '1', CPU + '/cpu2/online': '1',
          CPU + '/cpu3/online': '1', active(1): '1', active(2): '1', active(3): '1', GOV: 'runnable',
          TEN: '0', NOLP: '0', CLUSTER: None}
JUMPED = {CPU + '/online': '0', CPU + '/cpu1/online': '0', CPU + '/cpu2/online': '0',
          CPU + '/cpu3/online': '0', active(1): '0', active(2): '0', active(3): '0', GOV: 'userspace',
          TEN: '1', NOLP: '1', CLUSTER: None}
NO_CQ_STATE = {GOV: None, active(1): None, active(2): None, active(3): None, TEN: None, NOLP: None}
NO_CQ_FILES = {**NO_CQ_STATE, CPU + '/cpuquiet/available_governors': None}


def real_seg(path, kernel_bytes):
    with open(path, 'rb') as f:
        f.seek(BOOT_PAGE)
        blob = f.read(kernel_bytes)
    return seg_lines(kernel_bytes, sha(blob))


def scenarios(real):
    """Each: name, root setup, args, env, rc, required output fragments, exact trace, final state."""
    good_seg = seg_lines(0x12345, sha(GOOD_KERNEL))
    sd_seg = seg_lines(0x5432, sha(SD_KERNEL))
    s = []

    def add(name, args, rc, out, trace, state, images=None, files=None, env=None, explicit=None):
        s.append(dict(name=name, args=args, rc=rc, out=out, trace=trace, state=state,
                      images=images if images is not None else {'mk-good.img': SYNTH['mk-good.img'][0]},
                      files=files or {}, env=env or {}, explicit=explicit))

    add('usage-none', [], 1, ['usage:'], [], ALL_ON)
    add('usage-unknown', ['--bogus'], 1, ['usage:'], [], ALL_ON)
    add('usage-extra', ['--check', 'x'], 1, ['usage:'], [], ALL_ON)
    add('usage-probe-image', ['--cpu-probe', '--image', 'x'], 1, ['usage:'], [], ALL_ON)
    add('check-good', ['--check'], 0, ['CHECK OK', 'allowed=mk-good.img',
        'segment_mem=0x80a00000 segment_memsz=0x00013000 segment_bufsz=0x00012345 entry=0x80a00000',
        'sd_card=absent required=absent', 'cpuquiet_governor=runnable', 'tegra_cpuquiet_enable=0 no_lp=0'], [],
        ALL_ON)
    add('load-good', ['--load'], 0, ['CHECK OK', 'LOADED'], good_seg, ALL_ON)
    add('unload', ['--unload'], 0, ['UNLOADED'], [UNLOAD], ALL_ON, images={})
    add('go-good', ['--go'], 99, ['JUMP:', 'tegra_cpuquiet no_lp=1 enable=1 (was no_lp=0 enable=0)',
        'cpu3=offline requested via cpuquiet', 'cpu_online=0', 'cluster=unknown'], go_trace(good_seg), JUMPED)
    add('go-tegra-already-on', ['--go'], 99, ['(was no_lp=1 enable=1)', 'JUMP:'], go_trace(good_seg, tegra=[]),
        JUMPED, files={TEN: '1\n', NOLP: '1\n'})
    add('go-cluster-g-lp-guard', ['--go'], 99, ['cluster=G', 'JUMP:'], go_trace(good_seg), dict(JUMPED, **{CLUSTER: 'G'}),
        files={CLUSTER: 'G\n'}, env={'MK_LP_AFTER': '1'})
    add('cluster-lp', ['--go'], 4, ['FAIL: CPU0 is not on the G cluster (cluster=LP)', 'ROLLED BACK'],
        [*good_seg, 'sync', *down_trace(), *back_trace()], dict(ALL_ON, **{CLUSTER: 'LP'}), files={CLUSTER: 'LP\n'})
    add('tegra-enable-refused', ['--go'], 4, ['FAIL: cannot write 1 to ' + TEN, 'ROLLED BACK'],
        [*good_seg, 'sync', f'write {GOV} userspace', *TEGRA_ON, *back_trace((), tegra=[f'write {NOLP} 0'])],
        ALL_ON, env={'MK_REFUSE_PATH': TEN})
    add('tegra-no-lp-refused', ['--cpu-probe'], 4, ['FAIL: cannot write 1 to ' + NOLP, 'ROLLED BACK'],
        [f'write {GOV} userspace', f'write {NOLP} 1', *back_trace((), unload=False, tegra=[])], ALL_ON, images={},
        env={'MK_REFUSE_PATH': NOLP})
    add('go-slow-cpu', ['--go'], 99, ['JUMP:', 'cpu_online=0'], go_trace(good_seg), JUMPED, env={'MK_SLOW_CPU': '1'})
    add('go-already-userspace', ['--go'], 99, ['JUMP:'], go_trace(good_seg, governor=False),
        dict(JUMPED), files={GOV: 'userspace\n'})
    add('go-cpu2-already-off', ['--go'], 99, ['JUMP:', 'cpu_online_mask=0xb'], go_trace(good_seg, (3, 1)),
        dict(JUMPED), files={CPU + '/online': '0-1,3\n', CPU + '/cpu2/online': '0\n', active(2): '0\n'})
    add('go-no-cpuquiet', ['--go'], 99, ['cpuquiet_governor=absent', 'cpu3=offline requested via hotplug', 'JUMP:'],
        go_trace(good_seg, governor=False, cq=False), dict(JUMPED, **NO_CQ_STATE), files=NO_CQ_FILES)
    add('refuse-cpu2', ['--go'], 4, ['FAIL: cpu2 could not be taken offline', 'ROLLED BACK'],
        [*good_seg, 'sync', *down_trace((3, 2)), *back_trace((3,))], ALL_ON, env={'MK_REFUSE_CPU': '2'})
    add('stuck-cpu1', ['--go'], 4, ['FAIL: CPUs other than CPU0 are still online after 5000 ms', 'ROLLED BACK'],
        [*good_seg, 'sync', *down_trace(), *back_trace()], ALL_ON, env={'MK_STUCK_CPU': '1'})
    add('kexec-load-fails', ['--go'], 3, ['FAIL: kexec_load failed'], good_seg, ALL_ON, env={'MK_FAIL_KEXEC': '1'})
    add('reboot-returns', ['--go'], 5, ['FAIL: kexec reboot returned', 'ROLLED BACK'],
        [*go_trace(good_seg), *back_trace()], ALL_ON, env={'MK_REBOOT_RETURNS': '1'})
    probe = [*down_trace(), *back_trace(unload=False)]
    add('cpu-probe', ['--cpu-probe'], 0, ['cpu_online=0', 'ROLLED BACK', 'CPU PROBE OK'], probe, ALL_ON, images={})
    add('cpu-probe-slow-wake', ['--cpu-probe'], 0, ['ROLLED BACK', 'cpu_online_mask=0xf', 'CPU PROBE OK'], probe,
        ALL_ON, images={}, env={'MK_SLOW_WAKE': '2'})
    add('cpu-probe-no-wake', ['--cpu-probe'], 6, ['rollback: CPUs not back online after 5000 ms', 'ROLLBACK INCOMPLETE'],
        probe, dict(ALL_ON, **{CPU + '/online': '0-1,3', CPU + '/cpu2/online': '0'}), images={},
        env={'MK_NO_WAKE': '2'})
    add('cpu-probe-stuck', ['--cpu-probe'], 4, ['FAIL: CPUs other than CPU0 are still online', 'ROLLED BACK'],
        probe, ALL_ON, images={}, env={'MK_STUCK_CPU': '3'})
    add('cpu-probe-refused', ['--cpu-probe'], 4, ['FAIL: cpu3 could not be taken offline', 'ROLLED BACK'],
        [*down_trace((3,)), *back_trace((), unload=False)], ALL_ON, images={}, env={'MK_REFUSE_CPU': '3'})
    add('no-image', ['--check'], 2, ['FAIL: no allow-listed image found'], [], ALL_ON, images={})
    unlisted = bytearray(SYNTH['mk-good.img'][0])
    unlisted[-1] ^= 1
    add('unlisted-image', ['--go'], 2, ['FAIL: image SHA-256 is not on the allow-list'], [], ALL_ON,
        images={'other.img': bytes(unlisted)}, explicit='other.img')
    for n, msg in (('mk-bad-magic.img', 'no Android boot header'),
                   ('mk-bad-ramdisk.img', 'unexpected Android header fields'),
                   ('mk-bad-page.img', 'unexpected Android header fields'),
                   ('mk-bad-kernel-len.img', 'kernel member length differs'),
                   ('mk-bad-file-len.img', 'file length does not match the header')):
        add('header-' + n[3:-4], ['--go'], 2, ['FAIL: ' + msg], [], ALL_ON, images={n: SYNTH[n][0]})
    add('no-kexec', ['--go'], 2, ['FAIL: kernel has no kexec'], [], ALL_ON,
        files={'/sys/kernel/kexec_loaded': None})
    iomem = '\n'.join(field0()['iomem']['stdout'])
    add('ram-too-small', ['--go'], 2, ['is not inside one System RAM range'], [], ALL_ON,
        files={'/proc/iomem': iomem.replace('80000000-fd2fffff : System RAM', '80000000-80a0ffff : System RAM')})
    add('ram-split', ['--go'], 2, ['is not inside one System RAM range'], [], ALL_ON,
        files={'/proc/iomem': iomem.replace('80000000-fd2fffff : System RAM',
                                            '80000000-80a07fff : System RAM\n80a08000-fd2fffff : System RAM')})
    cmd = ' '.join(field0()['cmdline']['stdout'])
    add('cmdline-overlap', ['--go'], 2, ['FAIL: segment overlaps reserved region test_carve=4K@0x80a12000'], [],
        ALL_ON, files={'/proc/cmdline': cmd + ' test_carve=4K@0x80a12000\n'})
    add('cmdline-adjacent', ['--check'], 0, ['CHECK OK'], [], ALL_ON,
        files={'/proc/cmdline': cmd + ' test_carve=4K@0x80a13000 below=0x1000@0x809ff000\n'})
    add('low-memory', ['--go'], 2, ['FAIL: not enough available memory'], [], ALL_ON,
        files={'/proc/meminfo': 'MemTotal: 2011692 kB\nMemAvailable: 65611 kB\n'})
    add('no-userspace-governor', ['--go'], 2, ['FAIL: cpuquiet has no userspace governor'], [], ALL_ON,
        files={CPU + '/cpuquiet/available_governors': 'balanced runnable\n'})
    add('cpu3-no-cpuquiet-control', ['--go'], 2, ['FAIL: cpu3 is online but has no hotplug control'], [],
        dict(ALL_ON, **{active(3): None}), files={active(3): None})
    add('cpu3-no-hotplug-control', ['--go'], 2, ['FAIL: cpu3 is online but has no hotplug control'], [],
        dict(ALL_ON, **NO_CQ_STATE, **{CPU + '/cpu3/online': None}), files={**NO_CQ_FILES, CPU + '/cpu3/online': None},
        env={'MK_STUCK_CPU': '3'})
    # SD card rules
    sd_img = {'mk-sd.img': SYNTH['mk-sd.img'][0]}
    add('sd-mounted', ['--go'], 2, ['FAIL: Android has external storage mounted (/mnt/media_rw/1234-ABCD)'], [],
        ALL_ON, images=sd_img, files={'/proc/mounts': MOUNTS_ANDROID + MOUNT_SD, **SD_PRESENT})
    add('sd-mounted-ram-image', ['--check'], 2, ['FAIL: Android has external storage mounted'], [], ALL_ON,
        files={'/proc/mounts': MOUNTS_ANDROID + MOUNT_SD})
    add('sd-required-missing', ['--go'], 2, ['sd_card=absent required=present', 'no SD card is present'], [],
        ALL_ON, images=sd_img)
    add('sd-must-be-removed', ['--go'], 2, ['sd_card=present required=absent', 'must run with the SD card removed'],
        [], ALL_ON, files=SD_PRESENT)
    add('sd-other-index', ['--check'], 0, ['sd_card=present required=present', 'CHECK OK'], [], ALL_ON,
        images=sd_img, files={'/sys/block/mmcblk2/device/type': 'SD\n'})
    add('sd-sdio-not-card', ['--check'], 2, ['sd_card=absent required=present'], [], ALL_ON,
        images=sd_img, files={'/sys/block/mmcblk1/device/type': 'SDIO\n'})
    add('no-mounts', ['--check'], 2, ['FAIL: cannot read /proc/mounts'], [], ALL_ON, files={'/proc/mounts': None})
    add('go-sd', ['--go'], 99, ['sd_card=present required=present', 'JUMP:'], go_trace(sd_seg), JUMPED,
        images=sd_img, files=SD_PRESENT)
    # R6 desktop firmware (small enough for every run)
    r6_seg = real_seg(R6, R6_KERNEL)
    add('check-r6', ['--check'], 0, ['CHECK OK', 'image_sha256=' + R6_SHA,
        'segment_mem=0x80a00000 segment_memsz=0x00142000 segment_bufsz=0x00141dc5 entry=0x80a00000',
        'sd_card=present required=present', 'memory_map=ok'], [], ALL_ON, images={R6.name: R6}, files=SD_PRESENT)
    add('go-r6-app-path', ['--go'], 99, ['JUMP:'], go_trace(r6_seg), JUMPED, images={R6.name: R6},
        files=SD_PRESENT, explicit=R6.name)
    add('r6-sd-removed', ['--go'], 2, ['no SD card is present'], [], ALL_ON, images={R6.name: R6})
    add('r6-sd-mounted', ['--go'], 2, ['eject the SD card in Settings first'], [], ALL_ON, images={R6.name: R6},
        files={'/proc/mounts': MOUNTS_ANDROID + MOUNT_SD, **SD_PRESENT})
    if real:
        rs = real_seg(IMAGE, IMAGE_KERNEL)
        add('check-real', ['--check'], 0, ['CHECK OK', 'image_sha256=' + IMAGE_SHA,
            'segment_mem=0x80a00000 segment_memsz=0x10109000 segment_bufsz=0x101083d5 entry=0x80a00000',
            'system_ram=0x80000000-0xfd2fffff', 'memory_map=ok'], [], ALL_ON, images={IMAGE.name: IMAGE})
        add('go-real', ['--go'], 99, ['JUMP:'], go_trace(rs), JUMPED, images={IMAGE.name: IMAGE})
        add('real-with-sd', ['--go'], 2, ['must run with the SD card removed'], [], ALL_ON,
            images={IMAGE.name: IMAGE}, files=SD_PRESENT)
    return s


def run_scenarios(binary, base, *, qemu=False, real=False):
    results = []
    for sc in scenarios(real):
        root = Root(base, sc['name'])
        root.files.update(sc['files'])
        root.images = sc['images']
        root.make()
        args = list(sc['args'])
        if sc['explicit']:
            args += ['--image', str(root.p / 'data/media/0/Download/Mocha-kexec' / sc['explicit'])]
        rc, out = invoke(binary, root, args, sc['env'], qemu=qemu)
        problems = []
        if rc != sc['rc']:
            problems.append(f'rc {rc} != {sc["rc"]}')
        problems += [f'missing output {f!r}' for f in sc['out'] if f not in out]
        if root.trace() != sc['trace']:
            problems.append(f'trace {root.trace()} != {sc["trace"]}')
        if root.state() != sc['state']:
            problems.append(f'state {root.state()} != {sc["state"]}')
        results.append(dict(name=sc['name'], rc=rc, ok=not problems, problems=problems))
        shutil.rmtree(root.p)
    return results


# ---------------------------------------------------------------- allow-list policy

def boot_records():
    recs = {}
    for p in sorted(TRIAD.glob('*-boot.json')):
        hi = json.loads(p.read_text()).get('host_image') or {}
        if hi.get('sha256') and hi.get('path'):
            recs[hi['sha256']] = dict(record=p.name, path=hi['path'], bytes=hi.get('bytes'))
    return recs


def forbidden_hashes():
    held = set(re.findall(r'`([0-9a-f]{64})`', HOLDS.read_text()))
    ap = {}
    for img in sorted((ROOT / 'build/windows-triad-r7').glob('ram-ap-*/*.img')) + sorted(CANDIDATE4.glob('*.img')):
        ap[sha_file(img)] = img.relative_to(ROOT).as_posix()
    return held, ap


def parse_list(text):
    out = []
    for line in text.splitlines():
        m = re.fullmatch(r'allow ([0-9a-f]{64}) (\S+) (\d+) 0x([0-9a-f]+) sd=(present|absent)', line)
        if m:
            out.append(dict(sha256=m[1], name=m[2], bytes=int(m[3]), kernel_bytes=int(m[4], 16), sd=m[5]))
    return out


def r6_record():
    """The R6 desktop firmware's own acceptance: fastboot boot (RAM only) into the TF card's Windows."""
    d = json.loads(R6_ACCEPT.read_text())
    o = d['original_tf_desktop']
    fb = o['firmware_boot']
    require(o['sha256'] == R6_SHA and o['bytes'] == R6.stat().st_size and o['image'] == 'desktop/' + R6.name,
            'R6 acceptance names another image')
    require(fb['transport'] == 'fastboot boot (RAM only)' and fb['exit_code'] == 0, 'R6 acceptance transport')
    return {o['sha256']: dict(record=R6_ACCEPT.relative_to(ROOT).as_posix(), path=str(R6.relative_to(ROOT)),
                              bytes=o['bytes'], date=d['date'], transport=fb['transport'],
                              user_report=o['user_report'], kind='tf-desktop')}


def policy(entries, held, ap, recs):
    problems = []
    for e in entries:
        if e['name'].startswith('mk-'):
            continue  # synthetic entries exist only in test builds
        r = recs.get(e['sha256'])
        if e['sha256'] in held:
            problems.append(e['name'] + ': held hash')
        if e['sha256'] in ap:
            problems.append(e['name'] + ': AP or candidate-4 image ' + ap[e['sha256']])
        if not r or not (r.get('kind') == 'tf-desktop' or '/ram-passive-' in r['path']):
            problems.append(e['name'] + ': no fastboot boot record of a passive image or the TF desktop firmware')
        else:
            if Path(r['path']).name != e['name'] or r['bytes'] != e['bytes']:
                problems.append(e['name'] + ': name/length differ from the boot record')
            want_sd = 'present' if r.get('kind') == 'tf-desktop' else 'absent'
            if e['sd'] != want_sd:
                problems.append(f"{e['name']}: SD rule {e['sd']}, record needs {want_sd}")
    return problems


# ---------------------------------------------------------------- firmware entry

def objdump_words(blob, start, stop, work):
    p = work / 'fw-head.bin'
    p.write_bytes(blob)
    txt = run([SYSROOT / 'bin/arm-linux-gnueabihf-objdump', '-D', '-b', 'binary', '-m', 'arm',
               f'--adjust-vma=0x{LOAD:x}', f'--start-address=0x{start:x}', f'--stop-address=0x{stop:x}', p])
    out = []
    for line in txt.splitlines():
        m = re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]{8}\s+(.*?)\s*(@.*)?$', line)
        if m:
            out.append((int(m[1], 16), re.sub(r'\s+', ' ', m[2]).strip()))
    return out


def until_bl(seq):
    out = []
    for a, i in seq:
        out.append((a, i))
        if i.startswith('bl '):
            return out
    raise SystemExit('check failed: no bl found')


def firmware_entry(work, path, fw_bytes):
    with open(path, 'rb') as f:
        f.seek(BOOT_PAGE)
        fw = f.read(fw_bytes)
    require(len(fw) == fw_bytes, 'short firmware read')
    head = fw[:0x10000]
    first = objdump_words(head, LOAD, LOAD + 4, work)
    m = re.fullmatch(r'b 0x([0-9a-f]+)', first[0][1])
    require(m, 'image does not start with a branch: ' + first[0][1])
    reset = int(m[1], 16)
    r0 = objdump_words(head, reset, reset + 4, work)
    m = re.fullmatch(r'b 0x([0-9a-f]+)', r0[0][1])
    require(m, 'reset does not branch to save_boot_params')
    sbp = int(m[1], 16)
    sbp_ins = [i for _, i in objdump_words(head, sbp, sbp + 24, work)]
    want = ['ldr r3, [pc, #16]', 'subs r0, r0, r3', 'movne r0, #1', 'ldr r3, [pc, #8]', 'strb r0, [r3]',
            f'b 0x{reset + 4:x}']
    require(sbp_ins == want, f'save_boot_params differs: {sbp_ins}')
    marker, flag = struct.unpack_from('<2I', fw, sbp + 24 - LOAD)
    require(marker == SPL_MARKER, 'save_boot_params compares r0 with something else')
    ret = until_bl(objdump_words(head, reset + 4, reset + 0x100, work))
    main = int(ret[-1][1].split()[1], 16)
    main_seq = until_bl(objdump_words(head, main, main + 0x100, work))
    regs = []
    for _, i in ret + main_seq:
        ops = i.split(None, 1)[1] if ' ' in i else ''
        regs.append(re.findall(r'\br[0-9]+\b', ops))
    require(all('r2' not in r for r in regs), 'entry path reads r2')
    first_r1 = next(r for r in regs if 'r1' in r)
    require(first_r1[0] == 'r1', 'entry path reads r1 before writing it')
    require(regs[0] and regs[0][0] == 'r0', 'entry path reads r0 before writing it')

    def words(w):
        b = struct.pack('<I', w)
        return [LOAD + o for o in range(0, len(fw) - 3, 4) if fw[o:o + 4] == b]
    require(words(flag) == [sbp + 28], 'loader flag address is referenced elsewhere')
    require(words(SPL_MARKER) == [sbp + 24], 'loader marker is referenced elsewhere')
    return dict(reset=f'0x{reset:08x}', save_boot_params=f'0x{sbp:08x}', save_boot_params_insns=sbp_ins,
                marker=f'0x{marker:08x}', flag_address=f'0x{flag:08x}', flag_literal_refs=1,
                reset_to_main=[i for _, i in ret], main=f'0x{main:08x}', main_to_first_bl=[i for _, i in main_seq],
                r0='read once and compared with the marker; kexec passes r0=0, so the flag is set to 1',
                r1='written before read', r2='never read before the first call')


# ---------------------------------------------------------------- device binary and APK checks

def elf_checks(dev, obj):
    hdr = run([NDK / 'bin/llvm-readelf', '-h', '-l', dev])
    require(re.search(r'Class:\s+ELF32', hdr) and re.search(r'Machine:\s+ARM\n', hdr), 'not an ARM32 ELF')
    require('INTERP' not in hdr and 'DYNAMIC' not in hdr, 'helper is not static')
    tls = re.search(r'\n\s+TLS\s+(\S+\s+){5}\S+\s+0x([0-9a-f]+)', hdr)
    require(tls and int(tls[2], 16) >= 32, 'TLS segment alignment below 32')
    # Path strings of our own code (the object file); the static libc brings its own.
    own = set(re.findall(rb'[\x20-\x7e]{4,}', obj.read_bytes()))
    paths = {s.decode() for s in own if re.match(rb'/(sys|proc|data|storage|sdcard|dev|mnt|system)/', s)}
    strings = set(re.findall(rb'[\x20-\x7e]{4,}', dev.read_bytes()))
    require(paths == SYS_PATHS, f'unexpected path strings: {sorted(paths ^ SYS_PATHS)}')
    banned = [b for b in (b'MK_ROOT', b'MK_REFUSE', b'MK_STUCK', b'MK_SLOW', b'MK_NO_WAKE', b'MK_LP_AFTER', b'MK_FAIL',
                          b'MK_REBOOT', b'trace.log', b'slow.cpu', b'mk-good', b'mk-sd')
              if any(b in s for s in strings)]
    require(not banned, f'test-only strings in device binary: {banned}')
    return dict(elf='ELF32 ARM, static, no PT_INTERP/PT_DYNAMIC', tls_align=int(tls[2], 16),
                path_strings=sorted(paths))


def apk_checks(apk, helper):
    badging = run([BT / 'aapt2', 'dump', 'badging', apk])
    require("package: name='org.mocha.kexec' versionCode='3' versionName='3'" in badging, 'package line')
    require("minSdkVersion:'28'" in badging and "targetSdkVersion:'28'" in badging, 'sdk levels')
    require('uses-permission' not in badging, 'APK requests permissions')
    require("native-code: 'armeabi-v7a'" in badging, 'native code ABI')
    require("launchable-activity: name='org.mocha.kexec.MainActivity'" in badging, 'launcher activity')
    with zipfile.ZipFile(apk) as z:
        names = sorted(z.namelist())
        lib = z.read('lib/armeabi-v7a/libmochakexec.so')
    require(set(names) <= {'AndroidManifest.xml', 'resources.arsc', 'classes.dex', 'lib/armeabi-v7a/libmochakexec.so'},
            f'unexpected APK entries {names}')
    require(lib == helper.read_bytes(), 'APK carries a different helper')
    ver = run([BT / 'apksigner', 'verify', '--min-sdk-version', '28', '-v', '--print-certs', apk])
    require('Verified using v2 scheme (APK Signature Scheme v2): true' in ver, 'v2 signature')
    require('Verified using v1 scheme (JAR signing): false' in ver, 'unexpected v1 signature')
    cert = re.search(r'certificate SHA-256 digest: ([0-9a-f]{64})', ver)
    require(cert, 'no signer certificate')
    return dict(entries=names, permissions=[], min_sdk=28, target_sdk=28, abi='armeabi-v7a',
                signer_cert_sha256=cert[1], schemes='v2')


# ---------------------------------------------------------------- mutations

MUTATIONS = [
    ('accept unlisted image', 'if (a == N_ALLOWED)\n\t\treturn fail(RC_CHECK, "image SHA-256 is not on the allow-list");',
     'if (a == N_ALLOWED)\n\t\ta = 0;'),
    ('skip System RAM containment', 'if (!inside)\n', 'if (0 && !inside)\n'),
    ('skip reserved-region overlap', 'if (size && addr <= hi', 'if (0 && size && addr <= hi'),
    ('jump with CPUs still online', 'return online_mask(&mask) == 0 && mask == 1;', '(void)mask;\n\treturn 1;'),
    ('no CPU rollback', 'if (rb->offlined[n]) {', 'if (0 && rb->offlined[n]) {'),
    ('no unload on rollback', 'if (rb->loaded && sys_kexec_load(0, 0, NULL) != 0)',
     'if (0 && rb->loaded && sys_kexec_load(0, 0, NULL) != 0)'),
    ('cpuquiet left automatic', 'if (strcmp(rb->governor, "userspace") != 0) {', 'if (0) {'),
    ('wrong load address', '#define LOAD_ADDR 0x80A00000UL', '#define LOAD_ADDR 0x80A08000UL'),
    ('segment not page-sized', 'pl->seg.memsz = (kernel_bytes + PAGE_BYTES - 1) & ~(PAGE_BYTES - 1);',
     'pl->seg.memsz = kernel_bytes;'),
    ('no sync before jump', 'return roll_back(&rb) ? RC_ROLLBACK : rc;\n\tsys_sync();\n',
     'return roll_back(&rb) ? RC_ROLLBACK : rc;\n'),
    ('held image on the allow-list', '#ifdef MK_TEST_ENTRY\n',
     '\t{"mocha-triad-r7-pe1.img", "d99bde1c65a0ee6c12fe3a846c27fc406b0e19f13cd9271096fbe8025196919e",'
     ' 269520896ULL, 0x1010828dUL, SD_ABSENT},\n#ifdef MK_TEST_ENTRY\n'),
    ('memory check removed', 'if (avail < pl->seg.memsz / 1024 + MEM_MARGIN_KIB)', 'if (0)'),
    ('no offline polling', 'for (i = 0; i < OFFLINE_POLLS && !only_cpu0(); i++)',
     'for (i = 0; i < 0 && !only_cpu0(); i++)'),
    ('hotplug files despite cpuquiet', 'rb->cq = exists_sys(PATH_CQ_DIR);', 'rb->cq = 0;'),
    ('probe leaves CPUs offline', 'rc = cpus_down(&rb);\n\tif (roll_back(&rb))', 'rc = cpus_down(&rb);\n\tif (0)'),
    ('mounted SD ignored', 'if (sp && strncmp(sp + 1, PATH_MEDIA_RW', 'if (0 && sp && strncmp(sp + 1, PATH_MEDIA_RW'),
    ('SD requirement ignored', 'if (pl->entry->sd == SD_PRESENT && !sd)', 'if (0)'),
    ('SD removal not required', 'if (pl->entry->sd == SD_ABSENT && sd)', 'if (0)'),
    ('R6 allowed without the SD card', '1320960ULL, 0x141dc5UL, SD_PRESENT}', '1320960ULL, 0x141dc5UL, SD_ABSENT}'),
    ('R6 kernel length off by one', '1320960ULL, 0x141dc5UL,', '1320960ULL, 0x141dc4UL,'),
    ('audio image allowed with the SD card', '269520896ULL, 0x101083d5UL, SD_ABSENT}',
     '269520896ULL, 0x101083d5UL, SD_PRESENT}'),
    ('Tegra driver left disabled',
     'if ((rc = set_knob(PATH_TEGRA_ENABLE, "1", rb->enable, sizeof rb->enable, &rb->enable_changed)) != RC_OK)\n'
     '\t\t\t\treturn rc;', ''),
    ('LP switching left allowed',
     'if ((rc = set_knob(PATH_TEGRA_NO_LP, "1", rb->no_lp, sizeof rb->no_lp, &rb->no_lp_changed)) != RC_OK)\n'
     '\t\t\t\treturn rc;', ''),
    ('rollback does not wait for the cores', 'for (i = 0; want && i < OFFLINE_POLLS && !cpus_online(want); i++)',
     'for (i = 0; want && i < 0 && !cpus_online(want); i++)'),
    ('Tegra enable not restored', 'if (rb->enable_changed && write_sys(PATH_TEGRA_ENABLE, rb->enable) != 0) {',
     'if (0) {'),
    ('no_lp not restored', 'if (rb->no_lp_changed && write_sys(PATH_TEGRA_NO_LP, rb->no_lp) != 0) {', 'if (0) {'),
    ('cluster not checked', 'if (strcmp(buf, "G") != 0)', 'if (0)'),
    ('Tegra driver switched off before the cores are back',
     '\t/* Wait for the cores before the Tegra driver is switched off again. */',
     '\tif (rb->enable_changed)\n\t\twrite_sys(PATH_TEGRA_ENABLE, rb->enable);'),
]


def mutations(work, held, ap, recs):
    text = SRC.read_text()
    out = []
    for i, (name, a, b) in enumerate(MUTATIONS):
        require(text.count(a) == 1, 'mutation anchor not unique: ' + name)
        d = work / f'mut{i}'
        d.mkdir()
        src = d / 'mocha_kexec.c'
        src.write_text(text.replace(a, b))
        exe = d / 'mk'
        run(['cc', *HOST_CFLAGS, test_entry_macro(), '-o', exe, src])
        failed = [r['name'] for r in run_scenarios(exe, d) if not r['ok']]
        r = subprocess.run([str(exe), '--list'], capture_output=True, text=True)
        if policy(parse_list(r.stdout), held, ap, recs):
            failed.append('allow-list policy')
        require(failed, 'mutation survived: ' + name)
        out.append(dict(mutation=name, caught_by=failed[:4]))
        shutil.rmtree(d)
    return out


# ---------------------------------------------------------------- main

def tool_versions():
    return dict(
        ndk=NDK.parents[3].name, clang=run([NDK / 'bin/clang', '--version']).splitlines()[0],
        build_tools=BT.name, android_jar=ANDROID_JAR.parent.name,
        javac=run(['javac', '-version']).strip(), qemu=run(['qemu-arm-static', '--version']).splitlines()[0])


def inputs():
    return {p.relative_to(ROOT).as_posix(): sha_file(p)
            for p in (SRC, MANIFEST, JAVA, FIELD0, FIELD1, FIELD2, HOLDS, R6_ACCEPT)}


def evaluate(work):
    require(sha_file(IMAGE) == IMAGE_SHA, 'allowed image changed on disk')
    require(sha_file(R6) == R6_SHA, 'R6 firmware changed on disk')
    held, ap = forbidden_hashes()
    recs = {**boot_records(), **r6_record()}
    dev, arm_t, host_t = build_helpers(work)
    listing = subprocess.run([*UNSHARE, 'qemu-arm-static', str(dev), '--list'], capture_output=True, text=True)
    require(listing.returncode == 0, 'device helper --list failed under qemu: ' + listing.stderr)
    entries = parse_list(listing.stdout)
    require([e['name'] for e in entries] == [IMAGE.name, R6.name], 'device allow-list is not exactly the two images')
    require(sorted(p.name for p, _, _ in APP_IMAGES) == sorted(e['name'] for e in entries), 'App and helper lists differ')
    problems = policy(entries, held, ap, recs)
    require(not problems, f'allow-list policy: {problems}')
    host_list = parse_list(subprocess.run([str(host_t), '--list'], capture_output=True, text=True).stdout)
    require([e for e in host_list if not e['name'].startswith('mk-')] == entries, 'host and device lists differ')

    host = run_scenarios(host_t, work / 'host', real=True)
    arm = run_scenarios(arm_t, work / 'arm', qemu=True)
    for label, res in (('host', host), ('arm', arm)):
        bad = [r for r in res if not r['ok']]
        require(not bad, f'{label} scenarios failed: {bad}')

    apk, apk_parts = build_apk(work, dev)
    return dict(
        device_helper=dict(sha256=sha_file(dev), bytes=dev.stat().st_size, list=listing.stdout.splitlines(),
                           **elf_checks(dev, work / 'mocha-kexec.o')),
        apk=dict(sha256=sha_file(apk), bytes=apk.stat().st_size, **apk_parts, **apk_checks(apk, dev)),
        allow_list=dict(entries=entries, records={IMAGE.name: recs[IMAGE_SHA], R6.name: recs[R6_SHA]},
                        held_hashes=sorted(held), excluded_images=sorted(ap.values())),
        app_images=[dict(name=p.name, label=l, hint=h, path=APP_DIR + p.name) for p, l, h in APP_IMAGES],
        scenarios=dict(host=[(r['name'], r['rc']) for r in host], arm_qemu=[(r['name'], r['rc']) for r in arm]),
        firmware_entry={IMAGE.name: firmware_entry(work, IMAGE, DISK_OFFSET - BOOT_PAGE),
                        R6.name: firmware_entry(work, R6, R6_KERNEL)},
        mutations=mutations(work, held, ap, recs),
    ), dev, apk


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--write', action='store_true')
    g.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    if args.write:
        require(not RECEIPT.exists(), 'receipt.json exists; use --verify')
        ensure_key()
    require(KEY.exists(), 'signing key missing: ' + str(KEY))
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-android-kexec-') as tmp:
        work = Path(tmp)
        result, dev, apk = evaluate(work)
        doc = dict(
            format='mocha-android-kexec/3', previous='triad-r7/android-kexec/v2/receipt.json',
            inputs=inputs(), tools=tool_versions(), images=[
                dict(path=IMAGE.relative_to(ROOT).as_posix(), sha256=IMAGE_SHA, load_addr=f'0x{LOAD:08x}',
                     kernel_bytes='0x101083d5', segment_memsz='0x10109000', sd='absent'),
                dict(path=R6.relative_to(ROOT).as_posix(), sha256=R6_SHA, load_addr=f'0x{LOAD:08x}',
                     kernel_bytes='0x00141dc5', segment_memsz='0x00142000', sd='present')],
            outputs={'build/android-kexec/mocha-kexec': result['device_helper']['sha256'],
                     'build/android-kexec/mocha-kexec.apk': result['apk']['sha256']},
            **result,
            limits=[
                'Offline only: no tablet I/O; the kexec system calls are stubs in every test build.',
                'kexec r0=0 at entry is from mainline Linux 3.10 relocate_kernel.S, not from the Smoke kernel source.',
                'Load address 0x80A00000 is inferred from the U-Boot chainload link address, not measured.',
                'The static bionic libc comes from NDK 27; its start-up on the tablet kernel 3.10 is untested.',
                'v1 on the tablet (field-1.json): the cpu2/cpu3 online files are mode 0444. v2 on the tablet '
                '(field-2.json): writing the cpuquiet active files under the userspace governor is accepted but '
                'the cores stay online; the kernel log says the Tegra cpuquiet driver is disabled '
                '(tegra_cpuquiet/enable 0). v3 enables it with no_lp 1 for the CPU step only; whether the cores '
                'then go offline, and come back after the rollback, is untested; --cpu-probe tests only that.',
                'The host model (active files act only while enable is 1; no_lp 0 lets CPU0 move to LP once '
                'alone) is an assumption, not the Tegra driver.',
                '/sys/kernel/cluster/active is read only; whether it exists on the tablet kernel is unknown, and '
                'where it is absent the G-cluster check is skipped (cluster=unknown).',
                'SD presence via /sys/block/mmcblkN/device/type and the /mnt/media_rw/ mount rule are inferred, '
                'not read on the tablet.',
                'Whether R6 U-Boot can re-initialise the SD card and the display after Android used them can '
                'only be seen on the tablet. Booting R6 starts the Windows installed on the card, which writes '
                'to the card as in any normal Windows boot.',
            ])
        if args.write:
            OUT.mkdir(parents=True, exist_ok=True)
            for src, name in ((dev, 'mocha-kexec'), (apk, 'mocha-kexec.apk')):
                dst = OUT / name
                require(not dst.exists() or sha_file(dst) == sha_file(src), f'{dst} exists with other content')
                shutil.copyfile(src, dst)
            (OUT / 'mocha-kexec').chmod(0o755)
            RECEIPT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n')
            print('wrote', RECEIPT.name, sha_file(RECEIPT))
        else:
            want = json.loads(RECEIPT.read_text())
            want.pop('tools', None)
            got = json.loads(json.dumps(doc))
            got.pop('tools', None)
            if want != got:
                diff = [k for k in set(want) | set(got) if want.get(k) != got.get(k)]
                raise SystemExit(f'check failed: receipt differs in {sorted(diff)}')
            for name, h in doc['outputs'].items():
                require(sha_file(ROOT / name) == h, name + ' differs from the rebuild')
        print(f"OK: helper {result['device_helper']['sha256'][:16]}, apk {result['apk']['sha256'][:16]}, "
              f"{len(result['scenarios']['host'])} host + {len(result['scenarios']['arm_qemu'])} ARM scenarios, "
              f"{len(result['mutations'])} mutations rejected")


if __name__ == '__main__':
    main()
