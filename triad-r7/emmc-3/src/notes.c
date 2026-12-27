/* The record in the registry, so that a start on the tablet can be read afterwards on the computer. */
#include "emmc.h"

enum { TICK_MS = 2000, OFTEN = 30, SELDOM = 30 };     /* after so many writes, only every so many ticks */

VOID emmc_notes_write(EmmcSlot *s, BOOLEAN flush)
{
    UNICODE_STRING name = RTL_CONSTANT_STRING(L"EmmcNotes");
    HANDLE key;
    KIRQL irql;

    KeAcquireSpinLock(&s->lock, &irql);
    s->notes.ms = (u32)((KeQueryInterruptTime() - s->since) / 10000);
    s->notes.khz = s->wanted_khz;
    s->notes.chip_width = s->chip_width;
    s->copy = s->notes;
    KeReleaseSpinLock(&s->lock, irql);
    if (!NT_SUCCESS(IoOpenDeviceRegistryKey(s->board, PLUGPLAY_REGKEY_DEVICE, KEY_SET_VALUE, &key))) return;
    (VOID)ZwSetValueKey(key, &name, 0, REG_BINARY, &s->copy, sizeof(s->copy));
    if (flush) (VOID)ZwFlushKey(key);
    ZwClose(key);
}

static VOID thread(PVOID context)
{
    EmmcSlot *s = context;
    LARGE_INTEGER tick;
    ULONG seen = 0, ticks = 0, writes = 0;

    tick.QuadPart = -10000LL * TICK_MS;
    while (KeWaitForSingleObject(&s->stop, Executive, KernelMode, FALSE, &tick) == STATUS_TIMEOUT) {
        ++ticks;
        if (s->notes.commands == seen || (writes >= OFTEN && ticks < SELDOM)) continue;
        seen = s->notes.commands;
        ticks = 0;
        ++writes;
        emmc_notes_write(s, FALSE);
    }
    emmc_notes_write(s, FALSE);
    PsTerminateSystemThread(STATUS_SUCCESS);
}

VOID emmc_notes_start(EmmcSlot *s)
{
    OBJECT_ATTRIBUTES attributes;

    KeInitializeEvent(&s->stop, NotificationEvent, FALSE);
    InitializeObjectAttributes(&attributes, NULL, OBJ_KERNEL_HANDLE, NULL, NULL);
    if (!NT_SUCCESS(PsCreateSystemThread(&s->thread, SYNCHRONIZE, &attributes, NULL, NULL, thread, s))) s->thread = NULL;
}

VOID emmc_notes_stop(EmmcSlot *s)
{
    if (!s->thread) return;
    KeSetEvent(&s->stop, IO_NO_INCREMENT, FALSE);
    (VOID)ZwWaitForSingleObject(s->thread, FALSE, NULL);
    ZwClose(s->thread);
    s->thread = NULL;
}
