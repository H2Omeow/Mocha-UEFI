"""Native, offline fixtures for production table fill and AP witness."""
import importlib.util
import re
import subprocess
import sys

from build_firmware import SOURCE, ROOT
from build_sd_diagnostic import require


def match(text, pattern):
    found = re.search(pattern, text, re.M | re.S)
    require(found is not None, 'Missing production definition: ' + pattern)
    return found[0]


def function(text, name):
    return match(text, r'^static [^\n]*\b' + name + r'\([^;]*?^\{.*?^\}')


def record(text, name):
    return match(text, r'^struct (?:__packed )?' + name + r' \{.*?^\}(?: __packed)?;')


def native(work, name, source, flags=()):
    c = work / (name + '.c')
    c.write_text(source)
    exe = work / name
    subprocess.run(['cc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-fno-strict-aliasing', *flags, c, '-o', exe], check=True, timeout=40)
    return exe


ENV = '''
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32; typedef uint64_t u64;
typedef u32 fdt_addr_t; typedef u32 phys_addr_t;
#define __packed __attribute__((packed))
#define __aligned(n) __attribute__((aligned(n)))
#define ACPI_NAME_LEN 4
#define EFI_PAGE_SIZE 4096
#define CONFIG_MOCHA_R7 1
#define IS_ENABLED(x) 0
#define BIT(n) (1u << (n))
'''
MAIN = '''
static int emit(const void *p) {
    const struct acpi_table_header *h = p;
    return h->length <= 4096 && fwrite(p, 1, h->length, stdout) == h->length;
}
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    static struct winacpi_tables t;
    struct winacpi_resources r = { .cpu_count = (u32)atoi(argv[1]), .gicd = 0x50041000,
      .gicc = 0x50042000, .pmu_gsiv = 176, .pmu_gsiv_all = {176, 177, 178, 179},
      .timer_gsiv = {29, 30, 27, 26}, .timer_flags = {2, 2, 2, 2} };
    _Static_assert(sizeof(t) <= EFI_PAGE_SIZE && sizeof(struct acpi_table_header) == 36, "tables");
    origin = (uintptr_t)&t;
    winacpi_fill(&t, &r, 0x80800000);
    if (t.rsdp.rsdt_address != nomap_to_sysmem(&t.rsdt) || t.rsdp.xsdt_address != nomap_to_sysmem(&t.xsdt) ||
        t.rsdp.length != 36 || table_compute_checksum(&t.rsdp, 20) || table_compute_checksum(&t.rsdp, 36) ||
        t.rsdt.header.length != 52 || t.xsdt.header.length != 68 || t.fadt.dsdt != nomap_to_sysmem(&t.dsdt) ||
        t.fadt.x_dsdt != t.fadt.dsdt || t.fadt.flags != ACPI_FADT_HW_REDUCED_ACPI) return 2;
    const void *entries[] = { &t.fadt, &t.madt, &t.gtdt, t.gpu_table };
    for (unsigned i=0; i<4; ++i) if (t.rsdt.entry[i] != nomap_to_sysmem(entries[i]) ||
        t.xsdt.entry[i] != t.rsdt.entry[i]) return 3;
    return !(emit(&t.dsdt) && emit(&t.madt) && emit(&t.gtdt) && emit(t.gpu_table) &&
             emit(&t.fadt) && emit(&t.rsdt) && emit(&t.xsdt));
}
'''


def fill(work, name, text):
    require(sys.byteorder == 'little', 'Need little-endian native table fixture')
    hdr = (SOURCE / 'include/acpi/acpi_table.h').read_text()
    pp = (SOURCE / 'arch/arm/include/asm/acpi_table.h').read_text()
    defs = ['RSDP_SIG', 'OEM_ID', 'ACPI_RSDP_REV_ACPI_2_0', 'ACPI_FADT_HW_REDUCED_ACPI',
            'ACPI_FADT_REV_ACPI_5_0', 'ACPI_MADT_REV_ACPI_5_0']
    parts = [ENV, *(match(hdr, r'^#define ' + d + r'[ \t]+[^\n]+') for d in defs),
             match(pp, r'^#define ACPI_PP_VERSION[ \t]+[^\n]+')]
    for struct in ('acpi_rsdp', 'acpi_table_header', 'acpi_gen_regaddr', 'acpi_fadt', 'acpi_madt',
                   'acpi_madt_gicc', 'acpi_madt_gicd', 'acpi_gtdt'):
        parts.append(record(hdr, struct))
    for enum in ('acpi_pm_profile', 'acpi_apic_types'):
        parts.append(match(hdr, r'^enum ' + enum + r' \{.*?^\};'))
    parts += [match(hdr, r'^enum \{\n\s*ACPI_MADTF_ENABLED.*?^\};'),
              text[text.index('#define GICC_V51_SIZE'):text.index('#define GTDT_VIRTUAL_TIMER')]]
    for arr in ('cpu_aml', 'gpu_ssdt', 'cpu_extra_aml'):
        parts.append(match(text, r'^static const u8 ' + arr + r'\[\] = \{.*?^\};'))
    parts += [record(text, 'winacpi_tables'), record(text, 'winacpi_resources'),
              match((SOURCE / 'lib/tables_csum.c').read_text(), r'^u8 table_compute_checksum\(.*?^\}'),
              'static uintptr_t origin;\n#define nomap_to_sysmem(p) (0x84000000u + (u32)((uintptr_t)(p)-origin))',
              function(text, 'winacpi_header'), function(text, 'winacpi_fill'), MAIN]
    exe = native(work, name, '\n'.join(parts))
    branches = {}
    for n in (1, 4):
        blob = subprocess.check_output([exe, str(n)], timeout=3)
        tables = {}
        for sig in (b'DSDT', b'APIC', b'GTDT', b'SSDT', b'FACP', b'RSDT', b'XSDT'):
            length = int.from_bytes(blob[4:8], 'little')
            require(blob[:4] == sig and 36 <= length <= len(blob) and not (sum(blob[:length]) & 255),
                    f'{name} CPU{n} invalid {sig!r}')
            tables[sig.decode()] = blob[:length]
            blob = blob[length:]
        require(not blob, 'Unexpected extra ACPI table')
        branches[n] = tables
    return branches


def witness(work, text):
    path = ROOT / 'cpu-r6/firmware/test_ap_witness.py'
    spec = importlib.util.spec_from_file_location('ap_witness_contract', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    n = module.regression(module.compile_gate(work, text))
    require(n == 33, 'AP native regression case count changed')
    return n
