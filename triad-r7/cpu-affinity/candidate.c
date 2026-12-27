/* Source-only development candidate. No driver, privileged register or system writes. */
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <bcrypt.h>
#include <winternl.h>
#include <stddef.h>
#include <stdarg.h>
#include <stdio.h>

NTSYSAPI NTSTATUS NTAPI RtlGetVersion(PRTL_OSVERSIONINFOW);
static union { DWORD_PTR align; BYTE bytes[4096]; } query;
static BOOL io_failed;

static void note(const char *fmt, ...) {
    char buf[224]; DWORD done = 0; va_list args;
    va_start(args, fmt);
    int n = _vsnprintf(buf, sizeof(buf) - 2, fmt, args);
    va_end(args);
    if (n < 0 || (unsigned)n >= sizeof(buf) - 2) { io_failed = TRUE; return; }
    buf[n++] = '\r'; buf[n++] = '\n';
    if (!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), buf, n, &done, NULL) || done != (DWORD)n)
        io_failed = TRUE;
}

static DWORD u32(const BYTE *p) {
    return (DWORD)p[0] | (DWORD)p[1] << 8 | (DWORD)p[2] << 16 | (DWORD)p[3] << 24;
}

#define MOCHA_GICC_PA 0x50042000u
#define MOCHA_GICD_PA 0x50041000u

/* R7 declarations. MPIDR is the table's 64-bit field, NOT a live CPU register. */
static BOOL giccs(DWORD *parking_base) {
    BYTE *p = query.bytes; DWORD size = GetSystemFirmwareTable(0x41435049, 0x43495041, NULL, 0);
    if (size < 44 || size > sizeof(query.bytes) ||
        GetSystemFirmwareTable(0x41435049, 0x43495041, p, size) != size ||
        u32(p) != 0x43495041 || u32(p + 4) != size) return FALSE;
    BYTE sum = 0;
    for (DWORD i = 0; i < size; ++i) sum += p[i];
    if (sum) return FALSE;
    unsigned count = 0; DWORD base = 0; BOOL distributor_seen = FALSE;
    for (DWORD off = 44; off < size; ) {
        if (size - off < 2) return FALSE;
        const BYTE *g = p + off; DWORD len = g[1];
        if (len < 2 || len > size - off) return FALSE;
        if (g[0] == 11) {
            if (len < 76 || count >= 4) return FALSE;
            DWORD iface = u32(g + 4), uid = u32(g + 8), flags = u32(g + 12), ver = u32(g + 16);
            DWORD page = u32(g + 24), page_hi = u32(g + 28), lo = u32(g + 68), hi = u32(g + 72);
            DWORD bank = u32(g + 32), bank_hi = u32(g + 36);
            note("gicc[%u] uid=%lu ifnum=%lu declared_mpidr=0x%08lx%08lx flags=0x%08lx park=%lu gicc_base=0x%08lx%08lx mailbox=0x%08lx%08lx",
                 count, uid, iface, hi, lo, flags, ver, bank_hi, bank, page_hi, page);
            if (!count) base = page;
            /* The board publishes one cluster, UID/IFNUM/Aff0 = 0..3 in this order. */
            if (uid != count || iface != count || hi || lo != count || flags != 1 || ver != 1 ||
                bank_hi || bank != MOCHA_GICC_PA || page_hi || base < 0x80000000 || base > 0xf1efc000 || (base & 4095) ||
                page != base + 4096 * count) return FALSE;
            ++count;
        } else if (g[0] == 12) {
            if (distributor_seen || len != 24) return FALSE;
            DWORD id = u32(g + 4), addr = u32(g + 8), addr_hi = u32(g + 12), vector_base = u32(g + 16);
            note("gicd id=%lu version=%u base=0x%08lx%08lx vector_base=%lu",
                 id, (unsigned)g[20], addr_hi, addr, vector_base);
            if (id || addr_hi || addr != MOCHA_GICD_PA || vector_base || g[20] != 2) return FALSE;
            distributor_seen = TRUE;
        }
        off += len;
    }
    if (count != 4 || !distributor_seen) return FALSE;
    *parking_base = base;
    return TRUE;
}

static BOOL windows_cores(void) {
    DWORD size = 0;
    if (GetLogicalProcessorInformationEx(RelationProcessorCore, NULL, &size) ||
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || !size || size > sizeof(query.bytes)) return FALSE;
    DWORD capacity = size;
    if (!GetLogicalProcessorInformationEx(RelationProcessorCore, (void *)query.bytes, &size) ||
        size != capacity) return FALSE;
    unsigned count = 0; DWORD_PTR seen = 0;
    const size_t minimum = offsetof(SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX, Processor.GroupMask) + sizeof(GROUP_AFFINITY);
    for (DWORD off = 0; off < size; ) {
        if (size - off < minimum || count >= 4) return FALSE;
        const SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX *r = (const void *)(query.bytes + off);
        if (r->Size < minimum || r->Size > size - off || (r->Size & 3) ||
            r->Relationship != RelationProcessorCore || r->Processor.Flags || r->Processor.GroupCount != 1 ||
            r->Processor.GroupMask[0].Group != 0) return FALSE;
        DWORD_PTR bit = r->Processor.GroupMask[0].Mask;
        note("windows.core[%u] group=0 mask=0x%08lx", count, (DWORD)bit);
        if (!bit || (bit & (bit - 1)) || (bit & ~15u) || (seen & bit)) return FALSE;
        seen |= bit; ++count; off += r->Size;
    }
    return count == 4 && seen == 15;
}

static BOOL four_visible(void) {
    SYSTEM_INFO info; GetNativeSystemInfo(&info);
    WORD groups = GetActiveProcessorGroupCount(); DWORD active = GetActiveProcessorCount(ALL_PROCESSOR_GROUPS);
    DWORD_PTR process = 0, system = 0;
    if (!GetProcessAffinityMask(GetCurrentProcess(), &process, &system)) return FALSE;
    note("windows.native=%lu native_mask=0x%08lx active=%lu groups=%u process=0x%08lx system=0x%08lx",
         info.dwNumberOfProcessors, (DWORD)info.dwActiveProcessorMask, active, (unsigned)groups,
         (DWORD)process, (DWORD)system);
    return info.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_ARM && info.dwNumberOfProcessors == 4 &&
           active == 4 && groups == 1 && process == 15 && system == 15 && info.dwActiveProcessorMask == system;
}

static BOOL workloads(void) {
    DWORD run[2];
    if (BCryptGenRandom(NULL, (PUCHAR)run, sizeof(run), BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0) {
        note("work_error=run_id"); return FALSE;
    }
    note("work.run=%08lx%08lx", run[0], run[1]);
    HANDLE self = GetCurrentThread();
    for (unsigned i = 0; i < 4; ++i) {
        DWORD_PTR bit = (DWORD_PTR)1 << i, previous = SetThreadAffinityMask(self, bit);
        if (!previous) { note("pin_error=%u", i); return FALSE; }
        PROCESSOR_NUMBER before = {0xffff, 0xff, 0}, after = {0xffff, 0xff, 0};
        GetCurrentProcessorNumberEx(&before);
        DWORD seed = (run[0] ^ run[1]) + i + 1u;
        volatile DWORD x = seed;
        unsigned on_target = 0;
        for (unsigned j = 0; j < 64; ++j) {
            PROCESSOR_NUMBER at_step = {0xffff, 0xff, 0};
            GetCurrentProcessorNumberEx(&at_step);
            if (at_step.Group == 0 && at_step.Number == i) ++on_target;
            x = x * 1664525u + 1013904223u;
        }
        GetCurrentProcessorNumberEx(&after);
        DWORD checksum = x;
        DWORD_PTR replaced = SetThreadAffinityMask(self, previous);
        note("sample=%u run=%08lx%08lx before=%u:%u after=%u:%u on_target_steps=%u seed=0x%08lx checksum=0x%08lx restore_previous=0x%08lx restore_replaced=0x%08lx",
             i, run[0], run[1], (unsigned)before.Group, (unsigned)before.Number, (unsigned)after.Group,
             (unsigned)after.Number, on_target, seed, checksum, (DWORD)previous, (DWORD)replaced);
        /* Composing the 32-bit LCG 64 times yields this affine function of its seed. */
        DWORD expected = 0x27c47101u * seed + 0x74a4c940u;
        if (replaced != bit || (previous & ~15u) || before.Group || after.Group || before.Number != i ||
            after.Number != i || on_target != 64 || checksum != expected || io_failed) return FALSE;
    }
    return TRUE;
}

int inspect_candidate(void) {
    RTL_OSVERSIONINFOW v = {0}; SYSTEM_INFO info; GetNativeSystemInfo(&info); v.dwOSVersionInfoSize = sizeof(v);
    if (RtlGetVersion(&v) != 0 || v.dwMajorVersion != 10 || v.dwBuildNumber != 15035 ||
        info.wProcessorArchitecture != PROCESSOR_ARCHITECTURE_ARM) { note("refused=target"); return 3; }
    DWORD first_base, last_base;
    note("candidate=MochaCpuAffinity/5 build=15035 arch=5");
    if (!four_visible()) { note("refused=not_four_visible"); return 2; }
    if (!windows_cores()) { note("refused=windows_core_records"); return 4; }
    if (!giccs(&first_base)) { note("refused=gicc_declarations"); return 4; }
    if (io_failed || !workloads()) { note("refused=affinity_workload_or_io"); return 4; }
    if (!four_visible() || io_failed) { note("refused=coverage_changed_or_io"); return 4; }
    if (!windows_cores() || !giccs(&last_base) || io_failed) { note("refused=topology_after_workload"); return 4; }
    /* Each validated map has page[uid] == base + 4096 * uid. */
    if (first_base != last_base) { note("refused=parking_map_changed"); return 4; }
    note("candidate.result=four_target_specific_workloads");
    return io_failed ? 4 : 0;
}

void mainCRTStartup(void) { ExitProcess(inspect_candidate()); }
