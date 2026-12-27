"""USB1.asl against the code of U-Boot that it is written after. Host only.

U-Boot's own functions (ehci-tegra.c of the pinned release, with its own headers) are compiled for this computer and run on memory at the addresses of
the tablet; the table runs in acpiexec of ACPICA, which prints every access. Both begin with the same registers, at random, and have to write the same
values in the same order. The few differences that are meant are written down in ON_PURPOSE."""
from concurrent.futures import ThreadPoolExecutor
import itertools
import random
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
UBOOT, ACPICA = ROOT / '.deps/sources/u-boot-2025.10', ROOT / '.deps/acpica/usr/bin'
CAR, USB = 0x60006000, 0x7D000000
FIELDS = dict(OSCC=CAR + 0x50, PLLU=CAR + 0xC0, PCF1=CAR + 0x484, PCF2=CAR + 0x488, PPWR=CAR + 0x52C, UCMD=USB + 0x130, USTS=USB + 0x134, TXFL=USB + 0x154, ICUS=USB + 0x15C, HSPC=USB + 0x1B4, UMOD=USB + 0x1F8, SUSP=USB + 0x400,
              VBSE=USB + 0x404, XCV0=USB + 0x808, BIA0=USB + 0x80C, HRX0=USB + 0x810, HRX1=USB + 0x814, TXC0=USB + 0x820, MSC0=USB + 0x824, MSC1=USB + 0x828, DEBN=USB + 0x82C, BATC=USB + 0x830, SPAR=USB + 0x834, XCV1=USB + 0x838, BIA1=USB + 0x83C)
OSC, PLL = 0x80000000, 0x4823C00C       # 12 MHz; as src/port.c would note it with the usual numbers: 960 / 12, enabled
# Register: bits that the table sets in another way than U-Boot. BIA0: the level for "disconnected" is 5 as in the stock kernel, U-Boot's field of two bits lets its third fall
# into the next one. SPAR: the termination comes from the fuses too, as in the stock kernel. PPWR: only the stock kernel touches it.
ON_PURPOSE = {FIELDS['BIA0']: 1 << 4, FIELDS['SPAR']: 1 << 4, FIELDS['PPWR']: 0xffffffff}
STUBS = r'''
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
typedef unsigned u32; typedef unsigned uint; typedef unsigned char u8; typedef unsigned short u16; typedef unsigned long ulong;
struct ehci_ctrl { int x; }; struct gpio_desc { int x; };
enum usb_init_type { USB_INIT_HOST, USB_INIT_DEVICE };
enum periph_id { PERIPH_ID_USBD = 22, PERIPH_ID_USB2 = 58, PERIPH_ID_USB3 = 59 };
#define CLOCK_OSC_FREQ_COUNT 16
#define ETIMEDOUT 110
#define USBMODE_CM_HC 3       /* ehci.h */
#define debug(...) do { } while (0)
static int recording;
static int in(const volatile void *p) { uintptr_t a = (uintptr_t)p; return (a >= 0x60006000 && a < 0x60007000) || (a >= 0x7d000000 && a < 0x7d001000); }
static u32 readl(const volatile void *p) { return *(const volatile u32 *)p; }
static void writel(u32 v, volatile void *p) { *(volatile u32 *)p = v; if (recording && in(p)) printf("%lx %x\n", (unsigned long)(uintptr_t)p, v); }
#define clrbits_le32(p, c) writel(readl(p) & ~(u32)(c), p)
#define setbits_le32(p, s) writel(readl(p) | (u32)(s), p)
#define clrsetbits_le32(p, c, s) writel((readl(p) & ~(u32)(c)) | (u32)(s), p)
static void udelay(int us) { printf("wait %d\n", us); }
static int clock_get_osc_freq(void) { return *(u32 *)0x60006050 >> 28; }
static void clock_enable(int id) { printf("clock %d\n", id); }
static void reset_set_enable(int id, int on) { printf("reset %d %d\n", id, on); }
static void reset_periph(int id, int us) { reset_set_enable(id, 1); udelay(us); reset_set_enable(id, 0); udelay(us); }
static int dm_gpio_is_valid(struct gpio_desc *g) { return g->x; }
'''
MAIN = r'''
int main(int argc, char **argv)
{
    static struct fdt_usb c = { .utmip_config = { .hssync_start_delay = 0, .elastic_limit = 16, .idle_wait_delay = 17, .term_range_adj = 6, .xcvr_setup_use_fuses = true, .xcvr_lsfslew = 0, .xcvr_lsrslew = 3, .xcvr_hsslew = 14,
        .hssquelch_level = 2, .hsdiscon_level = 5 }, .utmi = 1, .enabled = 1, .type = USB_CTLR_T114, .dr_mode = DR_MODE_HOST, .periph_id = PERIPH_ID_USBD };
    int i, r;
    if (mmap((void *)0x60006000, 0x1000, 3, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0) != (void *)0x60006000 || mmap((void *)0x7d000000, 0x1000, 3, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0) != (void *)0x7d000000) return 9;
    for (i = 1; i + 1 < argc; i += 2) *(u32 *)strtoul(argv[i], 0, 0) = strtoul(argv[i + 1], 0, 0);
    c.reg = (struct usb_ctlr *)0x7d000000; recording = 1; r = init_utmi_usb_controller(&c, USB_INIT_HOST); printf("result %d\n", r); return 0;
}
'''


def need(condition, message):
    if not condition: raise AssertionError(message)


def uboot(folder):
    """A program that begins with the registers it is given and prints what U-Boot does with them."""
    text = (UBOOT / 'drivers/usb/host/ehci-tegra.c').read_text(); begin, end = text.index('#define USB1_ADDR_MASK'), text.index('#ifdef CONFIG_USB_ULPI\n/* if board file'); need(text.count('static int init_utmi_usb_controller') == 1, 'another U-Boot')
    text = text[begin:end]; a, b = text.index('/*\n * A known hardware issue where Connect Status'), text.index('static void usbf_reset_controller'); text = text[:a] + text[b:]        # what is only for its EHCI driver
    (folder / 'u.c').write_text(STUBS + '#include <asm/arch-tegra/usb.h>\n#include <asm/arch-tegra/clk_rst.h>\n#define NV_PA_CLK_RST_BASE 0x60006000\n' + text + MAIN)
    subprocess.run(['gcc', '-O1', '-w', '-DCONFIG_TEGRA124', '-DCONFIG_USB_EHCI_TXFIFO_THRESH=0x10', '-isystem', UBOOT / 'arch/arm/include', '-o', folder / 'u', folder / 'u.c'], check=True)
    return folder / 'u'


def compiled(folder, source=HERE.parent / 'USB1.asl'):
    (folder / 'USB1.asl').write_bytes(Path(source).read_bytes()); r = subprocess.run([ACPICA / 'iasl', '-p', 'USB1', 'USB1.asl'], cwd=folder, capture_output=True, text=True); need(' 0 Errors, 0 Warnings' in r.stdout, r.stdout + r.stderr)
    return folder / 'USB1.aml'


COUNT = itertools.count()
def table(folder, aml, start, *commands):
    """Results and accesses, one list for each command. Accesses: (written, address, value)."""
    name = f'i{next(COUNT)}'; (folder / f'{name}.txt').write_text(''.join(f'\\_SB.USB1.{n} 0x{v:08X}\n' for n, v in start.items()))
    r = subprocess.run([ACPICA / 'acpiexec', '-di', '-vr', '-fi', f'{name}.txt', '-b', ';'.join(commands), aml], cwd=folder, capture_output=True, text=True, timeout=30)
    text = r.stdout.split('Initializing General Purpose Events')[1]; need('Exception' not in text and 'AE_' not in text, text[-2000:]); accesses, results, found = [], [], []
    for line in text.splitlines():
        m = re.search(r'SystemMemory (Read |Write): Val (\w+) Addr (\w+) BitWidth (\w+)', line)
        if m: need(m[4] == '20', line); accesses.append((m[1] == 'Write', int(m[3], 16), int(m[2], 16))); continue
        m = re.search(r'\[Integer\] = (\w+)', line) or re.search(r'\[Buffer\] .*= *(.*)', line)
        if m: results.append(m[1].strip()); found.append(accesses); accesses = []
    return results, found, text


def random_registers(r, good=True):
    v = {n: r.getrandbits(32) for n in FIELDS}; v['OSCC'] = OSC | r.getrandbits(26); v['PLLU'] = PLL; v['SUSP'] = v['SUSP'] & ~0xC0 | (0xC0 if good else r.choice((0, 0x40, 0x80))); return v


def writes_of_uboot(program, start):
    out = subprocess.run([program, *(hex(x) for n, v in start.items() for x in (FIELDS[n], v))], capture_output=True, text=True, check=True).stdout.splitlines(); events = []
    for line in out:
        w = line.split()
        if w[0] == 'clock': events.append(('clock', 1))
        elif w[0] == 'reset': events.append(('reset', int(w[2])))
        elif w[0] == 'result': need(w[1] == '0', 'U-Boot failed')
        elif w[0] != 'wait': events.append((int(w[0], 16), int(w[1], 16)))
    return events


def writes_of_table(accesses):
    switches = {(CAR + 0x320, 1 << 22): ('clock', 1), (CAR + 0x324, 1 << 22): ('clock', 0), (CAR + 0x300, 1 << 22): ('reset', 1), (CAR + 0x304, 1 << 22): ('reset', 0)}
    for w, a, v in accesses: need(a in FIELDS.values() or w and (a, v) in switches, f'{a:#x}')
    return [switches.get((a, v), (a, v)) for w, a, v in accesses if w]


def without(events, masks): return [(a, v & ~masks.get(a, 0) if not isinstance(a, str) else v) for a, v in events if masks.get(a) != 0xffffffff]
STA = 'evaluate \\_SB.USB1._STA'


def all_at_once(work, cases):
    """acpiexec spends its time waiting."""
    with ThreadPoolExecutor(10) as pool: return list(pool.map(work, cases))


def same_as_uboot(folder, seeds, source=HERE.parent / 'USB1.asl'):
    program, aml = uboot(folder), compiled(folder, source)
    def one(seed):
        start = random_registers(random.Random(seed)); theirs = writes_of_uboot(program, start); results, accesses, text = table(folder, aml, start, STA, STA); need(results == ['000000000000000F'] * 2, f'seed {seed}: {results}\n{text[-1500:]}'); need(not accesses[1], f'seed {seed}: a second question does it again')
        mine = writes_of_table(accesses[0]); a, b = without(mine, ON_PURPOSE), without(theirs, ON_PURPOSE)
        need(a == b, f'seed {seed}: ' + '; '.join(f'{x} and U-Boot {y}' for x, y in zip(a, b) if x != y)[:600] + f' ({len(a)} and {len(b)} writes)')
        end = {**{FIELDS[n]: v for n, v in start.items()}, **dict(mine)}; need(end[FIELDS['BIA0']] & 0xf | end[FIELDS['BIA0']] >> 20 & 0x10 == 0x16 and end[FIELDS['BIA0']] >> 4 & 1 == start['BIA0'] >> 4 & 1, 'levels'); need(end[FIELDS['SPAR']] & 0x18 == 0x18, 'fuses'); need(end[FIELDS['PPWR']] == start['PPWR'] & ~2 | 1, 'switch of the clock')
        return len(theirs)
    return f'{max(all_at_once(one, seeds))} writes, {len(list(seeds))} times the same'


def refuses(folder, seeds, source=HERE.parent / 'USB1.asl'):
    """Another clock, or a transceiver that does not come up: no device, and nothing is left on."""
    aml = compiled(folder, source)
    clocks = [dict(PLLU=v) for v in (0, 0x0823C00C ^ 0x20000000, PLL | 1 << 31, PLL | 1 << 20, PLL & ~0xff, PLL + 1, PLL + 0x100, 0x4803C00D, PLL & ~(1 << 21) | 1 << 24, PLL & ~(1 << 30) | 1 << 24, PLL | 1 << 29)] + [dict(OSCC=v) for v in (0, 0x50000000, 0xC0000000, 0x84000000, 0x88000000, 0x90000000)]
    def refused(bad):
        results, accesses, text = table(folder, aml, {**random_registers(random.Random(str(bad))), **bad}, STA, STA); need(results == ['0000000000000000'] * 2 and not any(w for part in accesses for w, _, _ in part), f'{bad}: {results}, {accesses}')
        need(all(a < USB for part in accesses for _, a, _ in part), f'{bad}: the controller is read without a clock')
    all_at_once(refused, clocks)
    def accepted(fine): results, *_ = table(folder, aml, {**random_registers(random.Random(str(fine))), **fine}, STA); need(results == ['000000000000000F'], f'{fine}: {results}')
    all_at_once(accepted, (dict(PLLU=PLL | 1 << 24), dict(PLLU=PLL & ~(1 << 21) & ~(1 << 30)), dict(PLLU=PLL & ~0x3ffff | 80 << 8 | 1)))
    def silent(seed):
        results, accesses, text = table(folder, aml, random_registers(random.Random(seed), False), STA, STA); need(results == ['0000000000000000'] * 2 and not accesses[1], f'{results}'); w = writes_of_table(accesses[0]); need(w[-2:] == [('reset', 1), ('clock', 0)] and 5 < sum(a == FIELDS['SUSP'] for _, a, _ in accesses[0]) < 130, f'{w[-3:]}')
        need(not any(a == FIELDS['UMOD'] for a, _ in w), 'goes on without a clock')
    all_at_once(silent, seeds)
    return f'{len(clocks)} clocks'


def after_a_reset(folder, source=HERE.parent / 'USB1.asl'):
    """The method that the driver of Windows calls after its reset of the controller."""
    aml = compiled(folder, source); guid = '(85 E3 2E CE E6 00 CB 48 9F 05 2E DB 92 7C 48 99)'
    # acpiexec cannot be given a buffer from the outside: a second table calls the method.
    (folder / 'c.asl').write_text('''DefinitionBlock ("", "SSDT", 2, "TEST", "CALLS", 1) { External (\\_SB.USB1._DSM, MethodObj)
  Method (\\CAL0) { Local0 = \\_SB.USB1._DSM (ToUUID ("ce2ee385-00e6-48cb-9f05-2edb927c4899"), 0, 0, 0) Return (DerefOf (Local0 [0])) }
  Method (\\CAL1) { \\_SB.USB1._DSM (ToUUID ("ce2ee385-00e6-48cb-9f05-2edb927c4899"), 0, 1, 0) Return (0x77) }
  Method (\\CAL2) { Local0 = \\_SB.USB1._DSM (ToUUID ("ce2ee385-00e6-48cb-9f05-2edb927c4898"), 0, 1, 0) Return (DerefOf (Local0 [0])) } }''')
    subprocess.run([ACPICA / 'iasl', '-p', 'c', 'c.asl'], cwd=folder, capture_output=True, check=True)
    awake = dict(SUSP=0x10C0, XCV0=0x07000320, XCV1=0x180000, UCMD=0x80000, USTS=0x1000, UMOD=0, HSPC=0xF2000001, TXFL=0x20000008)
    def call(n, **more): results, accesses, text = table(folder, 'USB1.aml', {**{f: 0 for f in FIELDS}, **awake, **more}, f'evaluate \\CAL{n}'); return results[0], [(a, v) for w, a, v in accesses[0] if w]
    original = subprocess.run
    def with_calls(args, **k): return original([*args, folder / 'c.aml'] if str(args[0]).endswith('acpiexec') else args, **k)
    subprocess.run = with_calls
    try:
        need(call(0) == ('0000000000000003', []), 'functions'); need(call(2) == ('0000000000000000', []), 'another name'); host = [(FIELDS['UMOD'], 3), (FIELDS['HSPC'], 0x02000001), (FIELDS['TXFL'], 0x00100008)]
        got = call(1); need(got == ('0000000000000077', host), f'{got}'); need(call(1, UMOD=3, HSPC=1, TXFL=0x100008)[1] == [], 'again'); need(call(1, UMOD=0x20)[1][0] == (FIELDS['UMOD'], 3), 'other bits')
        all_at_once(lambda bad: need(call(1, **bad)[1] == [], f'{bad}'), (dict(SUSP=0x1040), dict(SUSP=0x1080), dict(SUSP=0x18C0), dict(SUSP=0xC0), dict(UCMD=0x80001), dict(UCMD=0x80002), dict(XCV0=0x07004320), dict(XCV1=0x180001)))
        need(call(1, USTS=0)[1] == host[:1], 'running')
    finally: subprocess.run = original
    return 'pass'


if __name__ == '__main__':
    import tempfile
    with tempfile.TemporaryDirectory(dir='/dev/shm') as t: print(same_as_uboot(Path(t), range(20)), refuses(Path(t), range(4)), after_a_reset(Path(t)))
