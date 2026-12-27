# Which text files of the project stay on this computer, and why. {pattern for the whole name: reason}; read by export.py.
COPIES = "copies of other people's sources"
STUDIES = "studies of the tablet maker's own firmware"
LEFT_OUT = {
    r'.*/(reference|references|upstream)/.*': COPIES,
    r'triad-r7/cpu-monitor-client/.*': STUDIES,
    r'triad-r7/cpu-stock-(monitor|release|selectors|vector|backend|secondary|boot-id)/.*': STUDIES,
    r'triad-r7/(cpu-owner-audit|cpu-android-smp|gpu-firmware-intake)/.*': STUDIES,
    r'triad-r7/qemu-winpe-probe/virt(-acpi-build)?\.c': COPIES,
    r'triad-r7/gpu-gpfifo/ref\.c': COPIES,
    r'(.*/)?card-\d{4}.*': 'records of the card',
    r'gpu-r6/miniport-stage1/candidate/.*': 'made by a build',
    r'triad-r7/wifi-connect/study/scripts/keep\.py': 'holds words that must stay private',
    r'github/repo/.*': 'goes to the top of the repository',
    r'x86-run/.*': 'an earlier trial, see x86run',
}
