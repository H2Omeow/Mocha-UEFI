/* Raw identity only; only the independently paired translated PA is mapped.
 * CarUpper is not a MOCHA_REGION: enlarging regs[] would change the ABI. */
#define CAR_BASE 0x60006000u
#define CAR_CONTROLLER_BYTES 0x1000u
enum { CarUpper = RegionCount, MapCount };
static const struct { ULONG base, bytes; } resources[MapCount] = {
    {CAR_BASE,CAR_LOW_BYTES}, {0x7000e5a8,4}, {0x70003338,0x18}, {0x700031a0,8},
    {0x6000d384,4}, {0x6000d588,4}, {0x6000d088,4}, {0x7000c000,0x90},
    {0x60020000,0x30}, {0x60021000,0x28}, {0x70300000,0x20},
    {0x70300810,4}, {0x70301000,0x68}, {CAR_BASE+CAR_HIGH_START,CAR_END-CAR_HIGH_START}
};

typedef struct { ULONGLONG start, end; } MMIO_SPAN;
typedef struct {
    MMIO_SPAN raw, translated;
    PHYSICAL_ADDRESS pa;
    ULONG mapBytes;
    ULONG index;
} MMIO_GRANT;

/* Half-open intervals in the 64-bit physical address space. Never truncate a
 * translated PA to ULONG; do not compare unrelated raw and translated PAs. */
static BOOLEAN MemorySpan(PCM_PARTIAL_RESOURCE_DESCRIPTOR d, MMIO_SPAN *s)
{
    ULONG length = d->u.Memory.Length;
    s->start = (ULONGLONG)d->u.Memory.Start.QuadPart;
    if (!length || s->start > MAXULONGLONG - length) return FALSE;
    s->end = s->start + length;
    return TRUE;
}
static BOOLEAN Intersects(MMIO_SPAN a, MMIO_SPAN b)
{
    return a.start < b.end && b.start < a.end;
}

static __declspec(noinline) NTSTATUS MapResources(MOCHA_BOARD *b, PCM_RESOURCE_LIST raw, PCM_RESOURCE_LIST translated)
{
    const MMIO_SPAN carController = {CAR_BASE, CAR_BASE + CAR_CONTROLLER_BYTES};
    MMIO_GRANT grant[MapCount] = {0};
    PCM_PARTIAL_RESOURCE_LIST a, t;
    ULONG i, slot;
    BOOLEAN foundIrq = FALSE;
    if (!b || !raw || !translated || raw->Count != 1 || translated->Count != 1)
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    a = &raw->List[0].PartialResourceList;
    t = &translated->List[0].PartialResourceList;
    /* PnP supplies complete CM lists; their API does not supply buffer sizes. */
    if (a->Count != t->Count || a->Count < MapCount + 1 ||
        a->Count > (MAXULONG_PTR - (ULONG_PTR)a->PartialDescriptors) / sizeof(a->PartialDescriptors[0]) ||
        t->Count > (MAXULONG_PTR - (ULONG_PTR)t->PartialDescriptors) / sizeof(t->PartialDescriptors[0]))
        return STATUS_DEVICE_CONFIGURATION_ERROR;

    for (i = 0; i < a->Count; ++i) {
        PCM_PARTIAL_RESOURCE_DESCRIPTOR r = &a->PartialDescriptors[i], v = &t->PartialDescriptors[i];
        MMIO_SPAN bus, cpu;
        ULONG bytes;
        if (r->Type != v->Type || r->Type == CmResourceTypeMemoryLarge ||
            (r->Type == CmResourceTypeDeviceSpecific && i != a->Count - 1))
            return STATUS_DEVICE_CONFIGURATION_ERROR;
        if (r->Type == CmResourceTypeInterrupt) {
            if (foundIrq || r->u.Interrupt.Vector != 136 ||
                (v->Flags & (CM_RESOURCE_INTERRUPT_LATCHED | CM_RESOURCE_INTERRUPT_MESSAGE)))
                return STATUS_DEVICE_CONFIGURATION_ERROR;
            foundIrq = TRUE;
        }
        if (r->Type != CmResourceTypeMemory) continue;
        if (!MemorySpan(r, &bus) || !MemorySpan(v, &cpu) ||
            ((r->Flags | v->Flags) & CM_RESOURCE_MEMORY_LARGE)) return STATUS_DEVICE_CONFIGURATION_ERROR;
        for (slot = 0; slot < MapCount; ++slot) if (bus.start == resources[slot].base) break;
        if (slot == MapCount) {
            if (Intersects(bus, carController)) return STATUS_DEVICE_CONFIGURATION_ERROR;
            continue; /* Unrelated ordinary descriptors are never mapped. */
        }
        bytes = resources[slot].bytes;
        if (grant[slot].mapBytes || !cpu.start || (v->u.Memory.Start.LowPart & 3u))
            return STATUS_DEVICE_CONFIGURATION_ERROR;
        if (slot == Car || slot == CarUpper) {
            if (slot == CarUpper && r->u.Memory.Length == CAR_SPARE_END - CAR_HIGH_START)
                bytes = CAR_SPARE_END - CAR_HIGH_START;
            if (r->u.Memory.Length != bytes || v->u.Memory.Length != bytes ||
                ((r->Flags | v->Flags) & (CM_RESOURCE_MEMORY_WRITEABILITY_MASK |
                                         CM_RESOURCE_MEMORY_COMPAT_FOR_INACCESSIBLE_RANGE)))
                return STATUS_DEVICE_CONFIGURATION_ERROR;
        } else if (r->u.Memory.Length < bytes || v->u.Memory.Length < bytes) {
            return STATUS_DEVICE_CONFIGURATION_ERROR;
        }
        grant[slot].raw = bus;
        grant[slot].translated = cpu;
        grant[slot].pa = v->u.Memory.Start;
        grant[slot].mapBytes = bytes;
        grant[slot].index = i;
    }
    if (!foundIrq) return STATUS_DEVICE_CONFIGURATION_ERROR;
    for (slot = 0; slot < MapCount; ++slot)
        if (!grant[slot].mapBytes) return STATUS_DEVICE_CONFIGURATION_ERROR;

    /* Include the *advertised* tails of oversized non-CAR grants. An extra
     * memory descriptor must not alias a known grant, in either namespace. */
    for (i = 0; i < a->Count; ++i) {
        MMIO_SPAN bus, cpu;
        if (a->PartialDescriptors[i].Type != CmResourceTypeMemory) continue;
        if (!MemorySpan(&a->PartialDescriptors[i], &bus) || !MemorySpan(&t->PartialDescriptors[i], &cpu))
            return STATUS_DEVICE_CONFIGURATION_ERROR;
        for (slot = 0; slot < MapCount; ++slot)
            if (i != grant[slot].index &&
                (Intersects(bus, grant[slot].raw) || Intersects(cpu, grant[slot].translated)))
                return STATUS_DEVICE_CONFIGURATION_ERROR;
    }

    /* Commit in canonical slot order: low, high, then the original 12. From
     * here the only possible failure is mapping; BoardClose owns each success. */
    for (i = 0; i < MapCount; ++i) {
        PUCHAR mapped;
        slot = (i == 0) ? Car : ((i == 1) ? CarUpper : i - 1);
        mapped = (PUCHAR)MmMapIoSpace(grant[slot].pa, grant[slot].mapBytes, MmNonCached);
        if (!mapped) return STATUS_INSUFFICIENT_RESOURCES;
        if (slot == CarUpper) {
            b->carHigh = mapped;
            b->carHighBytes = grant[slot].mapBytes;
            b->carBytes = CAR_HIGH_START + b->carHighBytes;
        } else {
            b->regs[slot] = mapped;
        }
    }
    return STATUS_SUCCESS;
}
