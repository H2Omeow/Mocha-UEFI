/* SdhciEmmc.sys: the internal storage (eMMC) behind a controller that keeps to the SD Host Controller standard.
 *
 * This version only reads. core.c lets a short list of commands through to the chip, none of them changes what is stored, and there is no code here that could
 * send data to the chip. sdport.sys of Windows owns the device, the order of the commands and the identification of the chip. */
#include "emmc.h"

/* Blocks of one command, blocks of one pass in a DPC, and how long a pass waits for the next block. The port of 15035 never looks at the number of blocks that
 * a miniport can do. It tells the disk 1 MiB, so requests of that size do come. */
enum { MOST_BLOCKS = 2048, PASS_BLOCKS = 8, NEXT_BLOCK_US = 10 };
enum { COUNTS_BYTES = 0x400000 };                                   /* a chip with so many sectors or less wants the byte in a command, not the sector */
enum { ASK_AGAIN = 20, SEND_AGAIN = 3 };                            /* so often the chip is asked in one go whether it is awake, and a command without a good answer is sent again */
enum { SAFE_KHZ = 24000, CRC_LIMIT = 3 };                           /* the clock after so many errors on the way */
enum { PATIENCE_MS = 1000, PATIENCE_DATA_MS = 10000, TOO_LATE_MS = 100 };           /* so long the port waits for a request (0x2bb2 in sdport.sys), see mine() */
enum { PORT_SLOT = 0x94, PORT_TIMER = 0xa8, PORT_TIMER_DPC = 0xd8, SLOT_NO_TIMERS = 0xae0, IS_TIMER = 8, IS_DPC = 0x13 };   /* where the port of 15035 keeps the timer of a request */
enum { ANSWER_NONE = 0, ANSWER_R1 = 0x1a, ANSWER_R1B = 0x1b, ANSWER_R2 = 0x09, ANSWER_R3 = 0x02, WITH_DATA = 0x20, ABORT = 0xc0 };

C_ASSERT(sizeof(SDPORT_INITIALIZATION_DATA) == 0x4c);
C_ASSERT(FIELD_OFFSET(SDPORT_REQUEST, Command) == 8);
C_ASSERT(FIELD_OFFSET(SDPORT_REQUEST, RequiredEvents) == 0x50);
C_ASSERT(FIELD_OFFSET(SDPORT_REQUEST, Status) == 0x54);

static ULONG read32(EmmcSlot *s, ULONG r) { return SdPortReadRegisterUlong(s->base, r); }
static USHORT read16(EmmcSlot *s, ULONG r) { return SdPortReadRegisterUshort(s->base, r); }
static UCHAR read8(EmmcSlot *s, ULONG r) { return SdPortReadRegisterUchar(s->base, r); }
static VOID write32(EmmcSlot *s, ULONG r, ULONG v) { SdPortWriteRegisterUlong(s->base, r, v); }
static VOID write16(EmmcSlot *s, ULONG r, USHORT v) { SdPortWriteRegisterUshort(s->base, r, v); }
static VOID write8(EmmcSlot *s, ULONG r, UCHAR v) { SdPortWriteRegisterUchar(s->base, r, v); }

static NTSTATUS error_status(ULONG errors)
{
    if (errors & (SDPORT_ERROR_CMD_TIMEOUT | SDPORT_ERROR_DATA_TIMEOUT)) return STATUS_IO_TIMEOUT;
    if (errors & (SDPORT_ERROR_CMD_CRC_ERROR | SDPORT_ERROR_DATA_CRC_ERROR)) return STATUS_CRC_ERROR;
    if (errors & (SDPORT_ERROR_CMD_END_BIT_ERROR | SDPORT_ERROR_DATA_END_BIT_ERROR)) return STATUS_DEVICE_DATA_ERROR;
    if (errors & SDPORT_ERROR_CMD_INDEX_ERROR) return STATUS_DEVICE_PROTOCOL_ERROR;
    if (errors & SDPORT_ERROR_BUS_POWER_ERROR) return STATUS_DEVICE_POWER_FAILURE;
    return STATUS_IO_DEVICE_ERROR;
}

/* One block out of the controller. There is one word behind every read of the same address. */
static VOID take_block(EmmcSlot *s, PUCHAR to)
{
    const volatile ULONG *port = (const volatile ULONG *)(s->base + R_DATA);
    ULONG i, word;
    if (!((ULONG_PTR)to & 3)) for (i = 0; i < SECTOR / 4; ++i) ((PULONG)to)[i] = *port;
    else for (i = 0; i < SECTOR; i += 4) { word = *port; RtlCopyMemory(to + i, &word, 4); }
    KeMemoryBarrier();
}

/* ---- commands that the driver sends by itself, without the interrupt ---- */

static NTSTATUS wait_for(EmmcSlot *s, ULONG event, ULONG us)
{
    ULONG seen, waited;
    for (waited = 0; ; waited += 10) {
        seen = read32(s, R_EVENTS);
        if (seen & (EVENT_ERROR | ERRORS_USED << 16)) return error_status(seen >> 16);
        if (seen & event) { write32(s, R_EVENTS, event); return STATUS_SUCCESS; }
        if (waited >= us) return STATUS_IO_TIMEOUT;
        KeStallExecutionProcessor(10);
    }
}

static VOID reset_lines(EmmcSlot *s, UCHAR lines)
{
    ULONG i;
    write8(s, R_RESET, lines);
    for (i = 0; i < 1000 && read8(s, R_RESET) & lines; ++i) KeStallExecutionProcessor(10);
}

/* to: one block, or NULL for a command without data. The port has nothing on its way when this is called. */
static NTSTATUS command_now(EmmcSlot *s, ULONG index, ULONG argument, ULONG flags, PUCHAR to)
{
    ULONG signals = read32(s, R_SIGNALS_ON), events = read32(s, R_EVENTS_ON);
    NTSTATUS status;

    s->polling = TRUE;
    KeMemoryBarrier();
    write32(s, R_SIGNALS_ON, 0);
    write32(s, R_EVENTS_ON, EVENTS_USED | ERRORS_USED << 16);
    write32(s, R_EVENTS, MAXULONG);
    if (to) write32(s, R_BLOCKS, 1 << 16 | SECTOR);
    write32(s, R_ARGUMENT, argument);
    write32(s, R_COMMAND, (index << 8 | flags | (to ? WITH_DATA : 0)) << 16 | (to ? MODE_READ : 0));
    status = wait_for(s, EVENT_ANSWERED, 10000);
    if (NT_SUCCESS(status) && to) {
        if (emmc_status_errors(read32(s, R_RESPONSE))) status = STATUS_IO_DEVICE_ERROR;
        else status = wait_for(s, EVENT_READ_READY, 300000);
        if (NT_SUCCESS(status)) {
            take_block(s, to);
            status = wait_for(s, EVENT_DONE, 10000);
        }
    }
    if (!NT_SUCCESS(status)) reset_lines(s, RESET_COMMAND | RESET_LINES);
    write32(s, R_EVENTS, MAXULONG);
    write32(s, R_EVENTS_ON, events);
    write32(s, R_SIGNALS_ON, signals);
    KeMemoryBarrier();
    s->polling = FALSE;
    return status;
}

/* ---- the partition table ---- */

static NTSTATUS sector_now(EmmcSlot *s, ULONG sector, PUCHAR to)
{
    NTSTATUS status = STATUS_SUCCESS;
    ULONG i;
    for (i = 0; i < 3; ++i) if (NT_SUCCESS(status = command_now(s, 17, sector, ANSWER_R1, to))) break;
    if (!NT_SUCCESS(status)) { s->notes.look_sector = sector; s->notes.look_status = status; }
    return status;
}

/* Windows looks for the partition table at the beginning. If there is none, but one where Android keeps it, Windows gets to see one made from it.
 * If the hardware description says where Android keeps it, the storage is that of an Android device, and Windows gets to see a table without drive letters
 * even if there is one at the beginning, which is what Android itself takes first. The tablet has one there, and with it Windows offered to format everything. */
static ULONG look(EmmcSlot *s)
{
    EmmcView *v = &s->view;
    EmmcTable t;
    ULONG n, i, place, result = LOOK_NONE, usual;

    /* The view is not in use yet, so its sectors can take what is read. */
    if (!NT_SUCCESS(sector_now(s, 0, v->first)) || !NT_SUCCESS(sector_now(s, 1, v->front))) return LOOK_UNREADABLE;
    usual = emmc_usual(v->first, v->front, s->size.sectors);
    if (usual && s->settings.table <= 1) return LOOK_USUAL;
    for (n = 0; (place = usual ? !n : emmc_place(&s->settings, &s->size, n)) != 0; ++n) {
        if (!NT_SUCCESS(sector_now(s, place, v->back))) { result = LOOK_UNREADABLE; continue; }
        if (emmc_table(v->back, place, s->size.sectors, &t) != TABLE_OK) continue;
        for (i = 0; i < emmc_table_sectors(&t); ++i) if (!NT_SUCCESS(sector_now(s, t.entries + i, v->entries + i * SECTOR))) break;
        if (i < emmc_table_sectors(&t)) { result = LOOK_UNREADABLE; continue; }
        if (emmc_view(v, &t, place, s->size.sectors)) return LOOK_VIEW;
        result = LOOK_UNFIT;
    }
    return usual ? LOOK_USUAL : result;
}

static VOID look_once(EmmcSlot *s)
{
    if (s->looked || s->size.sectors <= COUNTS_BYTES || KeGetCurrentIrql() != PASSIVE_LEVEL) return;
    s->looked = TRUE;
    s->notes.look = look(s);
    s->notes.found = s->view.found;
    s->notes.shown = s->view.shown;
    s->notes.left_out = s->view.left_out;
    s->notes.shortened = s->view.shortened;
}

/* ---- what the port wants from the bus ---- */

static NTSTATUS set_clock(EmmcSlot *s, ULONG khz)
{
    ULONG most = s->settings.max_khz, i;
    USHORT bits;

    if (s->notes.slower && (!most || most > SAFE_KHZ)) most = SAFE_KHZ;
    write16(s, R_CLOCK, 0);
    s->wanted_khz = khz;
    if (!khz) return STATUS_SUCCESS;
    if (!emmc_divider(s->base_hz, emmc_speed(khz, s->fast, most), s->wide, &bits)) return STATUS_NOT_SUPPORTED;
    bits |= CLOCK_RUN;
    write16(s, R_CLOCK, bits);
    for (i = 0; !(read16(s, R_CLOCK) & CLOCK_STABLE); ++i) {
        if (i == 100) { write16(s, R_CLOCK, 0); return STATUS_IO_TIMEOUT; }
        SdPortWait(100);
    }
    write16(s, R_CLOCK, bits | CLOCK_OUT);
    SdPortWait(1000);
    return STATUS_SUCCESS;
}

static NTSTATUS set_power(EmmcSlot *s, BOOLEAN on)
{
    /* The port always asks for 3.3 V. What the chip gets is up to the board, the controller only has to be told something that it knows. */
    UCHAR power = !on ? 0 : POWER_ON | (s->can & CAN_33 ? POWER_33 : s->can & CAN_30 ? POWER_30 : POWER_18);
    write8(s, R_POWER, power);
    SdPortWait(10000);
    return (read8(s, R_POWER) & 0x0f) == power ? STATUS_SUCCESS : STATUS_DEVICE_POWER_FAILURE;
}

static NTSTATUS set_width(EmmcSlot *s, ULONG width)
{
    UCHAR host;
    if (width != 1 && width != 4 && width != 8) return STATUS_NOT_SUPPORTED;
    /* For its bus test the port switches only the controller. Here the chip answers a question about its status instead, see send(), and nothing is switched. */
    if (width != s->chip_width) return STATUS_SUCCESS;
    host = read8(s, R_HOST) & ~(HOST_4 | HOST_8);
    if (width == 4) host |= HOST_4;
    if (width == 8) host |= HOST_8;
    write8(s, R_HOST, host);
    if (width != 1) look_once(s);
    return STATUS_SUCCESS;
}

static NTSTATUS set_speed(EmmcSlot *s, SDPORT_BUS_SPEED speed)
{
    UCHAR host = read8(s, R_HOST) & ~HOST_HIGH_SPEED;
    if (speed != SdBusSpeedNormal && speed != SdBusSpeedHigh) return STATUS_NOT_SUPPORTED;
    s->fast = speed == SdBusSpeedHigh;
    if (s->fast && !(s->settings.chip->flags & CHIP_NO_HIGH_SPEED_BIT)) host |= HOST_HIGH_SPEED;
    write8(s, R_HOST, host);
    return STATUS_SUCCESS;
}

/* What a full reset takes away. */
static VOID prepare(EmmcSlot *s)
{
    ULONG v;
    write8(s, R_HOST, read8(s, R_HOST) & ~(HOST_4 | HOST_8 | HOST_DMA | HOST_HIGH_SPEED));
    write8(s, R_TIMEOUT, 0x0e);
    s->fast = FALSE;
    if (s->settings.chip->flags & CHIP_TEGRA_DELAYS) {
        v = read32(s, R_TEGRA_CLOCK);
        if (s->settings.tap != NOT_SET) v = (v & ~0x00ff0000UL) | s->settings.tap << 16;
        if (s->settings.trim != NOT_SET) v = (v & ~0x1f000000UL) | s->settings.trim << 24;
        write32(s, R_TEGRA_CLOCK, v);
    }
}

/* ---- requests of the port ---- */

/* Whether the driver may give a request back. The port starts a timer for each one before the driver gets it (0x2bf2 and 0x314c in sdport.sys), and finishes the
 * request by itself when the time is up. It does not look whether the request has been given back already: an end that waits for its DPC, or an error whose
 * recovery waits for a thread (0x2d0c), is then finished twice, which is a blue screen. So the driver stops the timer first, and only one side can win that:
 * if it does not run any more, the request belongs to the port. The next phase of a transfer gets a new timer. */
static BOOLEAN mine(EmmcSlot *s, PSDPORT_REQUEST r)
{
    PKTIMER timer = (PKTIMER)((PUCHAR)r + PORT_TIMER);
    PKDPC dpc = (PKDPC)((PUCHAR)r + PORT_TIMER_DPC);
    ULONG patience = r->Command.TransferType > SdTransferTypeNone ? PATIENCE_DATA_MS : PATIENCE_MS;
    if (r->Status == STATUS_IO_TIMEOUT) return FALSE;
    if (timer->Header.Type == IS_TIMER && dpc->Type == IS_DPC && dpc->DeferredContext == r) {
        PUCHAR slot = *(PUCHAR *)((PUCHAR)r + PORT_SLOT);
        if (slot && slot[SLOT_NO_TIMERS]) return TRUE;      /* the port has not started any (0x315a) */
        return KeCancelTimer(timer);
    }
    /* The port of another Windows, perhaps. What comes close to the end is left to its timer. */
    return KeQueryInterruptTime() - s->began < (patience - TOO_LATE_MS) * 10000ULL;
}

/* The caller holds the lock. A request is given back exactly once: see ../../sd-reset-fix. */
static VOID finish(EmmcSlot *s, PSDPORT_REQUEST r, NTSTATUS status, KIRQL irql)
{
    BOOLEAN give = mine(s, r);
    if (!give) status = STATUS_IO_TIMEOUT;
    if (s->transfer == r && (!s->left || (!NT_SUCCESS(status) && status != STATUS_MORE_PROCESSING_REQUIRED))) {
        s->transfer = NULL;
        s->left = 0;
        s->early = 0;
        if (NT_SUCCESS(status)) s->open = FALSE;
    }
    if (s->line && status != STATUS_MORE_PROCESSING_REQUIRED) s->line->status = status;
    if (!NT_SUCCESS(status) && status != STATUS_MORE_PROCESSING_REQUIRED) { ++s->notes.errors; s->notes.last_error = status; }
    r->RequiredEvents = 0;
    r->Status = status;
    s->active = NULL;
    KeReleaseSpinLock(&s->lock, irql);
    if (give) SdPortCompleteRequest(r, status);
}

/* A read of many blocks has failed, and nobody tells the chip to stop then. It would not listen to the next command. */
static VOID stop_reading(EmmcSlot *s)
{
    s->open = FALSE;
    /* Perhaps it has not begun, or has come to its end. To stop is an error then. */
    if (NT_SUCCESS(command_now(s, 13, s->address, ANSWER_R1, NULL)) && (read32(s, R_RESPONSE) & R1_STATE) == R1_WAITS) return;
    ++s->notes.stops;
    (VOID)command_now(s, 12, 0, ANSWER_R1 | ABORT, NULL);
}

static NTSTATUS reset(EmmcSlot *s, SDPORT_RESET_TYPE type)
{
    UCHAR what = type == SdResetTypeAll ? RESET_ALL : type == SdResetTypeCmd ? RESET_COMMAND : RESET_COMMAND | RESET_LINES;
    PSDPORT_REQUEST active;
    NTSTATUS status;
    KIRQL irql;
    ULONG i;

    if (type != SdResetTypeAll && type != SdResetTypeCmd && type != SdResetTypeDat) return STATUS_INVALID_PARAMETER;
    KeAcquireSpinLock(&s->lock, &irql);
    if (s->resetting) { KeReleaseSpinLock(&s->lock, irql); return STATUS_DEVICE_BUSY; }
    s->resetting = TRUE;
    if (s->active && type != SdResetTypeAll) {
        /* The port has waited long enough: the answer or the end of this request never came. */
        ++s->notes.errors;
        s->notes.last_error = (u32)STATUS_IO_TIMEOUT;
        if (s->line) s->line->status = (u32)STATUS_IO_TIMEOUT;
    }
    KeReleaseSpinLock(&s->lock, irql);

    write8(s, R_RESET, what);
    for (i = 0; i < 100 && read8(s, R_RESET) & what; ++i) SdPortWait(1000);
    status = i == 100 ? STATUS_IO_TIMEOUT : STATUS_SUCCESS;
    if (type == SdResetTypeAll) { ++s->notes.resets; if (NT_SUCCESS(status)) prepare(s); }
    else ++s->notes.line_resets;
    if (type == SdResetTypeDat && s->open) stop_reading(s);
    if (type == SdResetTypeDat && !s->notes.slower && s->notes.crc_errors >= CRC_LIMIT) {
        s->notes.slower = TRUE;
        (VOID)set_clock(s, s->wanted_khz);
    }

    KeAcquireSpinLock(&s->lock, &irql);
    s->resetting = FALSE;
    active = s->active;
    s->left = 0;
    s->early = 0;
    s->trouble = NT_SUCCESS(status) ? STATUS_CANCELLED : status;
    if (type != SdResetTypeAll) {
        /* Only the error recovery of the port resets the lines, and it finishes the failed request by itself afterwards. */
        s->active = NULL;
        s->transfer = NULL;
        active = NULL;
    }
    if (active) finish(s, active, s->trouble, irql);
    else KeReleaseSpinLock(&s->lock, irql);
    return status;
}

static VOID send_again(EmmcSlot *s, PSDPORT_REQUEST r)
{
    r->RequiredEvents = s->events;
    write32(s, R_ARGUMENT, s->argument);
    write32(s, R_COMMAND, s->command);
}

/* Without a good answer to one of these the port gives up: at the start there is no disk then, and after a rest it is gone. The chip does not mind hearing
 * them twice. */
static BOOLEAN can_be_repeated(EmmcSlot *s)
{
    ULONG index = s->command >> 24;
    return (index == 1 || index == 6 || index == 9 || index == 10 || index == 13 || index == 16) && s->repeats < SEND_AGAIN;
}

static NTSTATUS send(EmmcSlot *s, PSDPORT_REQUEST r)
{
    PSDPORT_COMMAND c = &r->Command;
    BOOLEAN data = r->Type == SdRequestTypeCommandWithTransfer;
    ULONG index = c->Index, argument = c->Argument, flags, mode = 0, busy = STATE_COMMAND, i;
    EmmcCommand asked = {0};
    EmmcNoteCommand *line;
    int gate;

    asked.index = c->Index;
    asked.app = c->Class == SdCommandClassApp;
    asked.data = data;
    asked.write = data && c->TransferDirection != SdTransferDirectionRead;
    asked.size = c->BlockSize;
    asked.blocks = c->BlockCount;
    asked.argument = argument;
    gate = emmc_gate(&asked);

    i = s->notes.commands++;
    s->line = line = i < NOTE_FIRST ? &s->notes.first[i] : &s->notes.last[(i - NOTE_FIRST) % NOTE_LAST];
    RtlZeroMemory(line, sizeof(*line));
    line->index = c->Index;
    line->gate = (u8)(gate | (data ? 0x80 : 0));
    line->blocks = data ? c->BlockCount : 0;
    line->argument = argument;
    line->status = STATUS_PENDING;
    line->ms = (u32)((KeQueryInterruptTime() - s->since) / 10000);

    switch (gate) {
    case GATE_SEND: break;
    case GATE_STATUS:
        /* Finished right away, this would make the port wait for the wrong thing (0x2c9c in sdport.sys). So the chip gets a question that changes nothing. */
        if (!s->address) return STATUS_DEVICE_NOT_READY;
        index = 13;
        argument = s->address;
        break;
    case GATE_SILENT: ++s->notes.silent; return STATUS_IO_TIMEOUT;
    case GATE_WRITE: ++s->notes.writes_refused; return STATUS_MEDIA_WRITE_PROTECTED;
    default: ++s->notes.refused; return STATUS_NOT_SUPPORTED;
    }
    switch (c->ResponseType) {
    case SdResponseTypeNone: flags = ANSWER_NONE; break;
    case SdResponseTypeR1: case SdResponseTypeR6: flags = ANSWER_R1; break;
    case SdResponseTypeR1B: flags = ANSWER_R1B; break;
    case SdResponseTypeR2: flags = ANSWER_R2; break;
    case SdResponseTypeR3: flags = ANSWER_R3; break;
    default: return STATUS_INVALID_PARAMETER;
    }
    if (gate == GATE_STATUS) flags = ANSWER_R1;
    else if (c->Type == SdCommandTypeAbort) flags |= ABORT;
    else if (c->Type != SdCommandTypeUndefined) return STATUS_INVALID_PARAMETER;
    if (data) {
        if (c->TransferMethod != SdTransferMethodPio || c->UseAutoCmd23 || !c->DataBuffer || !c->BlockSize || !c->BlockCount || c->BlockCount > MOST_BLOCKS ||
            (c->TransferType == SdTransferTypeSingleBlock && c->BlockCount != 1)) return STATUS_INVALID_PARAMETER;
        if (gate == GATE_SEND) {
            /* The port does not know the end of the disk, and the chip would send less than the controller waits for. */
            if (index != 8 && s->size.sectors > COUNTS_BYTES && (argument >= s->size.sectors || c->BlockCount > s->size.sectors - argument)) return STATUS_NONEXISTENT_SECTOR;
            flags |= WITH_DATA;
            mode = MODE_READ;
            if (c->TransferType != SdTransferTypeSingleBlock) mode |= MODE_MANY | MODE_COUNT;
            if (index == 18 && c->UseAutoCmd12 && c->TransferType != SdTransferTypeMultiBlockNoStop) mode |= MODE_STOP;
        }
    }
    if (index != 12 && ((flags & WITH_DATA) || (flags & 3) == 3)) busy |= STATE_LINES;
    for (i = 0; read32(s, R_STATE) & busy; ++i) {
        if (i == 100) return STATUS_DEVICE_BUSY;
        KeStallExecutionProcessor(10);
    }

    s->early = 0;
    s->repeats = 0;
    r->Status = STATUS_SUCCESS;
    r->RequiredEvents = EVENT_ANSWERED;
    if ((flags & 3) == 3) r->RequiredEvents |= EVENT_DONE;
    if (data) {
        s->transfer = r;
        s->trouble = STATUS_SUCCESS;
        s->left = c->BlockCount;
        s->stand_in = gate == GATE_STATUS;
        s->sector = index == 17 || index == 18 ? argument : MAXULONG;
    }
    if (flags & WITH_DATA) {
        r->RequiredEvents |= EVENT_READ_READY;
        if (index == 18) s->open = TRUE;
        write32(s, R_BLOCKS, (ULONG)c->BlockCount << 16 | c->BlockSize);
    }
    s->argument = argument;
    s->command = (index << 8 | flags) << 16 | mode;
    s->events = r->RequiredEvents;
    send_again(s, r);
    return STATUS_PENDING;
}

static BOOLEAN block_ready(EmmcSlot *s, ULONG us)
{
    for (;;) {
        if (read32(s, R_STATE) & STATE_READ_READY) return TRUE;
        if (!us--) return FALSE;
        KeStallExecutionProcessor(1);
    }
}

/* The next blocks of a read. The buffer of the controller is asked each time, so an event that came too early or too often does no harm. */
static NTSTATUS take(EmmcSlot *s, PSDPORT_REQUEST r)
{
    PSDPORT_COMMAND c = &r->Command;
    const u8 *shown;
    ULONG n;

    if (!NT_SUCCESS(s->trouble)) return s->trouble;
    if (!s->left || c->BlockCount != s->left || !c->DataBuffer) return STATUS_INVALID_PARAMETER;
    if (s->stand_in) {
        if (c->TransferDirection == SdTransferDirectionRead) emmc_bus_test(s->settings.width, c->DataBuffer, (ULONG)c->BlockSize * c->BlockCount);
        s->left = 0;
        return STATUS_SUCCESS;
    }
    for (n = 0; n < PASS_BLOCKS && s->left; ++n) {
        if (!block_ready(s, n ? NEXT_BLOCK_US : 0)) break;
        take_block(s, c->DataBuffer);
        ++s->notes.blocks;
        if (c->Index == 8) {
            emmc_size(c->DataBuffer, &s->size);
            s->notes.sectors = s->size.sectors;
            s->notes.revision = s->size.revision;
            s->notes.types = s->size.types;
            s->notes.boot = s->size.boot;
        } else if ((shown = emmc_view_sector(&s->view, s->sector++)) != NULL) {
            RtlCopyMemory(c->DataBuffer, shown, SECTOR);
            ++s->notes.replaced;
        }
        s->left = --c->BlockCount;
        if (s->left) c->DataBuffer += SECTOR;
    }
    if (!s->left) {
        if (s->early & EVENT_DONE) return STATUS_SUCCESS;
        r->Status = STATUS_SUCCESS;
        r->RequiredEvents = EVENT_DONE;
        return STATUS_PENDING;
    }
    /* There may be another block already. But others want this processor too, and a request should end in the DPC of the interrupt: the port goes through its
     * list there (0x4394 in sdport.sys), and would never come out if the request ended on another processor meanwhile. The controller tells about every block
     * when the one before it has been read, so that event is still to come. */
    r->Status = STATUS_MORE_PROCESSING_REQUIRED;
    r->RequiredEvents = EVENT_READ_READY;
    return STATUS_PENDING;
}

static NTSTATUS emmc_request(PVOID context, PSDPORT_REQUEST r)
{
    EmmcSlot *s = context;
    NTSTATUS status;
    KIRQL irql;

    if (!ReadAcquire(&s->ready)) {
        s->began = KeQueryInterruptTime();
        if (!mine(s, r)) return STATUS_PENDING;
        r->RequiredEvents = 0;
        r->Status = STATUS_DEVICE_NOT_READY;
        SdPortCompleteRequest(r, STATUS_DEVICE_NOT_READY);      /* no interrupt can come */
        return STATUS_PENDING;
    }
    KeAcquireSpinLock(&s->lock, &irql);
    if (s->active || (r->Type == SdRequestTypeStartTransfer ? r != s->transfer : s->transfer != NULL)) {
        KeReleaseSpinLock(&s->lock, irql);
        return STATUS_DEVICE_BUSY;
    }
    s->active = r;
    s->began = KeQueryInterruptTime();
    if (s->resetting) status = STATUS_DEVICE_NOT_READY;
    else if (r->Type == SdRequestTypeStartTransfer) status = take(s, r);
    else if (r->Type == SdRequestTypeCommandNoTransfer || r->Type == SdRequestTypeCommandWithTransfer) status = send(s, r);
    else status = STATUS_NOT_SUPPORTED;
    if (status == STATUS_PENDING) KeReleaseSpinLock(&s->lock, irql);
    else finish(s, r, status, irql);
    return STATUS_PENDING;      /* the port does not always look at this, so it hears about errors in the usual way */
}

/* A command has got its answer. What it means for the driver. */
static NTSTATUS answered(EmmcSlot *s, PSDPORT_REQUEST r)
{
    PSDPORT_COMMAND c = &r->Command;
    ULONG answer = c->ResponseType == SdResponseTypeNone || c->ResponseType == SdResponseTypeR2 ? 0 : read32(s, R_RESPONSE), width;

    if (s->line) s->line->answer = answer;
    switch (c->Index) {
    case 0: s->address = 0; s->chip_width = 1; break;
    case 3: s->address = c->Argument & 0xffff0000; break;
    case 6: if ((width = emmc_new_width(c->Argument)) != 0) s->chip_width = width; break;
    case 8: case 17: case 18: if (emmc_status_errors(answer)) return STATUS_IO_DEVICE_ERROR; break;
    }
    return STATUS_SUCCESS;
}

static VOID emmc_dpc(PVOID context, PSDPORT_REQUEST r, ULONG events, ULONG errors)
{
    EmmcSlot *s = context;
    NTSTATUS status = STATUS_SUCCESS;
    KIRQL irql;

    if (!ReadAcquire(&s->ready)) return;
    KeAcquireSpinLock(&s->lock, &irql);
    if (s->resetting) { KeReleaseSpinLock(&s->lock, irql); return; }
    if (errors) {
        status = error_status(errors);
        if (errors & (SDPORT_ERROR_DATA_CRC_ERROR | SDPORT_ERROR_DATA_END_BIT_ERROR)) ++s->notes.crc_errors;
    }
    if (s->active != r) {
        /* Between two phases of a transfer. The next one has to know. */
        if (!s->active && s->transfer == r) {
            if (!NT_SUCCESS(status) && NT_SUCCESS(s->trouble)) s->trouble = status;
            s->early |= events & EVENT_DONE;
        }
        KeReleaseSpinLock(&s->lock, irql);
        return;
    }
    if (NT_SUCCESS(status) && (events & r->RequiredEvents & EVENT_ANSWERED)) {
        if (r->Command.Index == 1 && !(read32(s, R_RESPONSE) & 0x80000000) && s->repeats < ASK_AGAIN) {
            /* Still waking up. The port asks only 50 times, and the standard gives the chip a second. */
            ++s->repeats;
            ++s->notes.repeats;
            send_again(s, r);
            KeReleaseSpinLock(&s->lock, irql);
            return;
        }
        status = answered(s, r);
    } else if (!NT_SUCCESS(status) && !s->left && can_be_repeated(s)) {
        ++s->repeats;
        ++s->notes.sent_again;
        reset_lines(s, RESET_COMMAND | RESET_LINES);
        KeStallExecutionProcessor(100);         /* perhaps it has heard the command, and is busy with it */
        write32(s, R_EVENTS, MAXULONG);
        send_again(s, r);
        KeReleaseSpinLock(&s->lock, irql);
        return;
    }
    if (NT_SUCCESS(status)) {
        s->early |= events & ~r->RequiredEvents & EVENT_DONE;
        r->RequiredEvents &= ~events;
        if (r->RequiredEvents) { KeReleaseSpinLock(&s->lock, irql); return; }
        status = r->Status;
    }
    finish(s, r, status, irql);
}

static VOID emmc_response(PVOID context, PSDPORT_COMMAND c, PVOID response)
{
    EmmcSlot *s = context;
    PULONG to = response;
    ULONG n = c->ResponseType == SdResponseTypeNone ? 0 : c->ResponseType == SdResponseTypeR2 ? 4 : 1, i;
    for (i = 0; i < n; ++i) to[i] = ReadAcquire(&s->ready) ? read32(s, R_RESPONSE + 4 * i) : 0;
}

/* ---- events ---- */

static VOID emmc_toggle(PVOID context, ULONG events, BOOLEAN on)
{
    EmmcSlot *s = context;
    ULONG v;
    if (!ReadAcquire(&s->ready)) return;
    events &= EVENTS_USED;
    v = read32(s, R_EVENTS_ON) & EVENTS_USED;
    v = on ? v | events : v & ~events;
    if (v & EVENT_ERROR) v |= ERRORS_USED << 16;
    write32(s, R_EVENTS_ON, v);
    write32(s, R_SIGNALS_ON, v);
}

static VOID emmc_clear(PVOID context, ULONG events)
{
    EmmcSlot *s = context;
    if (!ReadAcquire(&s->ready)) return;
    events &= EVENTS_USED;
    if (events & EVENT_ERROR) events |= ERRORS_USED << 16;
    write32(s, R_EVENTS, events);
}

static BOOLEAN emmc_interrupt(PVOID context, PULONG events, PULONG errors, PBOOLEAN card, PBOOLEAN sdio, PBOOLEAN tuning)
{
    EmmcSlot *s = context;
    ULONG seen;
    *events = *errors = 0;
    *card = *sdio = *tuning = FALSE;
    if (!ReadAcquire(&s->ready) || s->polling) return FALSE;
    seen = read32(s, R_EVENTS);
    if (!seen || seen == MAXULONG) return FALSE;
    *events = seen & EVENTS_USED;
    *errors = seen >> 16;
    if (*events & EVENT_ERROR && !*errors) *errors = SDPORT_GENERIC_IO_ERROR;
    write32(s, R_EVENTS, seen);
    return TRUE;
}

/* ---- the slot ---- */

static NTSTATUS emmc_bus(PVOID context, PSDPORT_BUS_OPERATION op)
{
    EmmcSlot *s = context;
    if (!ReadAcquire(&s->ready)) return STATUS_DEVICE_NOT_READY;
    switch (op->Type) {
    case SdResetHw: return STATUS_SUCCESS;      /* CMD0 is enough */
    case SdResetHost: return reset(s, op->Parameters.ResetType);
    case SdSetClock: return set_clock(s, op->Parameters.FrequencyKhz);
    case SdSetVoltage: return set_power(s, op->Parameters.Voltage != SdBusVoltageOff);
    case SdSetPower: return set_power(s, op->Parameters.PowerEnabled);
    case SdSetBusWidth: return set_width(s, op->Parameters.BusWidth);
    case SdSetBusSpeed: return set_speed(s, op->Parameters.BusSpeed);
    case SdSetSignalingVoltage: return op->Parameters.SignalingVoltage == SdSignalingVoltage33 ? STATUS_SUCCESS : STATUS_NOT_SUPPORTED;    /* fixed by the board */
    case SdSetDriverType: return op->Parameters.DriverType == SdDriverTypeB ? STATUS_SUCCESS : STATUS_NOT_SUPPORTED;
    case SdSetPresetValue: return op->Parameters.PresetValueEnabled ? STATUS_NOT_SUPPORTED : STATUS_SUCCESS;
    default: return STATUS_NOT_SUPPORTED;
    }
}

static NTSTATUS emmc_slots(PSD_MINIPORT miniport, PUCHAR count)
{
    *count = miniport->ConfigurationInfo.BusType == SdBusTypeAcpi ? 1 : 0;
    return *count ? STATUS_SUCCESS : STATUS_NOT_SUPPORTED;
}

static VOID emmc_capabilities(PVOID context, PSDPORT_CAPABILITIES c)
{
    EmmcSlot *s = context;
    RtlZeroMemory(c, sizeof(*c));
    /* The port gets its requests ready for a slot that cannot be used too. */
    c->SpecVersion = 2;         /* 3.0 */
    c->MaximumOutstandingRequests = 1;
    c->MaximumBlockSize = SECTOR;
    c->MaximumBlockCount = MOST_BLOCKS;
    c->PioTransferMaxThreshold = SECTOR * MOST_BLOCKS;
    c->Flags.UsePioForRead = c->Flags.UsePioForWrite = 1;
    if (!ReadAcquire(&s->ready)) return;
    c->BaseClockFrequencyKhz = s->base_hz / 1000;
    c->Supported.BusWidth8Bit = s->settings.width == 8;
    c->Supported.HighSpeed = c->Supported.Voltage33V = c->Supported.DriverTypeB = c->Supported.AutoCmd12 = 1;
}

static BOOLEAN emmc_present(PVOID context) { return ReadAcquire(&((EmmcSlot *)context)->ready) != 0; }

static BOOLEAN emmc_protected(PVOID context)
{
    UNREFERENCED_PARAMETER(context);
    return TRUE;                /* Windows hears it from the start, and the port refuses commands that write */
}

/* The controller as it is, before anything is written to it. */
static NTSTATUS look_at_controller(EmmcSlot *s, ULONG hz)
{
    EmmcNotes *n = &s->notes;
    ULONG version;

    s->can = n->capabilities = read32(s, R_CAPABILITIES);
    n->capabilities2 = read32(s, R_CAPABILITIES2);
    n->host_version = read16(s, R_VERSION);
    n->host = read32(s, R_HOST);
    n->host2 = read16(s, R_HOST2);
    n->state = read32(s, R_STATE);
    n->clock = read32(s, R_CLOCK);
    if (s->settings.chip->flags & CHIP_TEGRA_DELAYS) { n->tegra_clock = read32(s, R_TEGRA_CLOCK); n->tegra_misc = read32(s, R_TEGRA_MISC); }
    if (s->can == MAXULONG || !(s->can & (CAN_33 | CAN_30 | CAN_18))) return STATUS_DEVICE_CONFIGURATION_ERROR;
    version = n->host_version & 0xff;
    s->wide = version >= 2;
    if (!hz) hz = s->settings.clock_hz;
    if (!hz) hz = (s->can >> 8 & (s->wide ? 0xff : 0x3f)) * 1000000;
    if (!hz) return STATUS_DEVICE_CONFIGURATION_ERROR;
    s->base_hz = n->base_hz = hz;
    if (!s->settings.width) s->settings.width = s->can & CAN_8 ? 8 : 4;
    n->width = s->settings.width;
    return STATUS_SUCCESS;
}

static NTSTATUS start(EmmcSlot *s, PVOID base, ULONG length)
{
    EmmcNotes *n = &s->notes;
    NTSTATUS status;
    ULONG hz;

    n->step = STEP_RESOURCES;
    if (!base || length < 0x100) return STATUS_DEVICE_CONFIGURATION_ERROR;
    s->base = base;
    n->step = STEP_SETTINGS;
    status = emmc_board_settings(s);
    n->chip = s->settings.chip->flags;
    n->width = s->settings.width;
    n->max_khz = s->settings.max_khz;
    n->table = s->settings.table;
    n->tap = s->settings.tap;
    n->trim = s->settings.trim;
    if (!NT_SUCCESS(status)) return status;
    if ((s->settings.chip->flags & CHIP_TEGRA_DELAYS) && length < 0x200) return STATUS_DEVICE_CONFIGURATION_ERROR;
    n->step = STEP_CLOCK;
    status = emmc_board_clock(s, &hz);
    n->base_hz = hz;
    if (!NT_SUCCESS(status)) return status;
    /* If the clock is not on after all, the next line is the last one that the processor does. The record then ends here. */
    n->step = STEP_REGISTERS;
    emmc_notes_write(s, TRUE);
    status = look_at_controller(s, hz);
    n->step = STEP_CONTROLLER;
    if (!NT_SUCCESS(status)) return status;
    write32(s, R_SIGNALS_ON, 0);
    write32(s, R_EVENTS_ON, 0);
    s->chip_width = 1;
    n->step = STEP_READY;
    return STATUS_SUCCESS;
}

static EmmcSlot *slots;
static KSPIN_LOCK slots_lock;

static VOID remember(EmmcSlot *s, PDEVICE_OBJECT device)
{
    KIRQL irql;
    KeAcquireSpinLock(&slots_lock, &irql);
    s->device = device;
    s->next = slots;
    slots = s;
    KeReleaseSpinLock(&slots_lock, irql);
}

static VOID forget(EmmcSlot *s)
{
    EmmcSlot **at;
    KIRQL irql;
    KeAcquireSpinLock(&slots_lock, &irql);
    for (at = &slots; *at && *at != s; at = &(*at)->next) ;
    if (*at) *at = s->next;
    KeReleaseSpinLock(&slots_lock, irql);
}

static EmmcSlot *slot_of(PDEVICE_OBJECT device)
{
    EmmcSlot *s;
    KIRQL irql;
    KeAcquireSpinLock(&slots_lock, &irql);
    for (s = slots; s && s->device != device; s = s->next) ;
    KeReleaseSpinLock(&slots_lock, irql);
    return s;
}

static VOID stop(EmmcSlot *s)
{
    forget(s);
    if (InterlockedExchange(&s->ready, FALSE)) {
        write32(s, R_SIGNALS_ON, 0);
        write32(s, R_EVENTS_ON, 0);
    }
    emmc_notes_stop(s);
    if (s->board) { ObDereferenceObject(s->board); s->board = NULL; }
}

static NTSTATUS emmc_start(PVOID context, PHYSICAL_ADDRESS physical, PVOID base, ULONG length, BOOLEAN dump)
{
    EmmcSlot *s = context;
    PSD_MINIPORT miniport = CONTAINING_RECORD(context, SDPORT_SLOT_EXTENSION, PrivateExtension)->Miniport;
    NTSTATUS status;

    UNREFERENCED_PARAMETER(physical);
    if (dump || KeGetCurrentIrql() != PASSIVE_LEVEL) return STATUS_NOT_SUPPORTED;
    RtlZeroMemory(s, sizeof(*s));
    KeInitializeSpinLock(&s->lock);
    s->since = KeQueryInterruptTime();
    s->notes.version = 1;
    s->notes.bytes = sizeof(s->notes);
    if (!miniport || miniport->ConfigurationInfo.BusType != SdBusTypeAcpi || !miniport->ConfigurationInfo.DeviceObject) return STATUS_DEVICE_CONFIGURATION_ERROR;
    remember(s, miniport->ConfigurationInfo.DeviceObject);
    s->board = IoGetDeviceAttachmentBaseRef(s->device);
    if (!s->board) return STATUS_DEVICE_CONFIGURATION_ERROR;
    s->notes.status = status = start(s, base, length);
    emmc_notes_write(s, TRUE);
    if (!NT_SUCCESS(status)) return status;     /* the port does not look at it, but without "ready" nothing here touches the controller */
    emmc_notes_start(s);
    WriteRelease(&s->ready, TRUE);
    return STATUS_SUCCESS;
}

static VOID emmc_stop(PSD_MINIPORT miniport)
{
    ULONG i;
    for (i = 0; i < miniport->SlotCount && i < MAX_SD_SLOTS; ++i)
        if (miniport->SlotExtensionList[i]) stop((EmmcSlot *)miniport->SlotExtensionList[i]->PrivateExtension);
}

/* sdport.sys of 15035 cannot let a controller go. (RVAs)
 * 0x10498: It does not tell the miniport, and leaves the interrupt connected to memory that it frees.
 * 0x10572: It looks for the controller in the list of all of them, and only finds the one that was added last. For another one it goes round for ever, or it
 *          deletes a device at address 0, which is a blue screen.
 * 0xf00c:  When one miniport is unloaded, it takes down the controllers of all, also that of the card which Windows may have been started from.
 * So a controller that works cannot be disabled, uninstalled or moved while Windows runs: Windows says that it has to start anew for that. If one goes all the
 * same, because Windows could not start it or without a question, the port does not hear of it. What it keeps in memory stays there, and so does the driver. */
static PDRIVER_DISPATCH port_pnp;

/* The device that the controller sits on. NULL for the chip: it is a device of this driver too, but there is nothing below it. */
static PDEVICE_OBJECT below(PDEVICE_OBJECT device)
{
    PDEVICE_OBJECT bottom = IoGetDeviceAttachmentBaseRef(device), d = bottom;
    while (d && d != device && d->AttachedDevice != device) d = d->AttachedDevice;
    if (bottom) ObDereferenceObject(bottom);
    return d == device ? NULL : d;
}

static NTSTATUS emmc_pnp(PDEVICE_OBJECT device, PIRP irp)
{
    UCHAR minor = IoGetCurrentIrpStackLocation(irp)->MinorFunction;
    BOOLEAN question = minor == IRP_MN_QUERY_REMOVE_DEVICE || minor == IRP_MN_QUERY_STOP_DEVICE;
    EmmcSlot *s = question || minor == IRP_MN_REMOVE_DEVICE ? slot_of(device) : NULL;
    PDEVICE_OBJECT next;
    NTSTATUS status;

    if (s && question) {
        irp->IoStatus.Status = STATUS_DEVICE_BUSY;
        IoCompleteRequest(irp, IO_NO_INCREMENT);
        return STATUS_DEVICE_BUSY;
    }
    if (minor != IRP_MN_REMOVE_DEVICE || (next = below(device)) == NULL) return port_pnp(device, irp);
    if (s) stop(s);
    irp->IoStatus.Status = STATUS_SUCCESS;
    IoSkipCurrentIrpStackLocation(irp);
    status = IoCallDriver(next, irp);
    IoDetachDevice(next);
    return status;
}

static VOID emmc_nothing(PVOID context) { UNREFERENCED_PARAMETER(context); }

static NTSTATUS emmc_power(PSD_MINIPORT miniport, LPCGUID code, PVOID in, SIZE_T in_size, PVOID out, SIZE_T out_size, PSIZE_T returned)
{
    UNREFERENCED_PARAMETER(miniport); UNREFERENCED_PARAMETER(code); UNREFERENCED_PARAMETER(in); UNREFERENCED_PARAMETER(in_size);
    UNREFERENCED_PARAMETER(out); UNREFERENCED_PARAMETER(out_size);
    if (returned) *returned = 0;
    return STATUS_NOT_IMPLEMENTED;
}

NTSTATUS DriverEntry(PVOID driver, PVOID registry)
{
    SDPORT_INITIALIZATION_DATA init = {0};
    PDRIVER_DISPATCH *pnp = &((PDRIVER_OBJECT)driver)->MajorFunction[IRP_MJ_PNP];
    NTSTATUS status;

    init.StructureSize = sizeof(init);
    init.PrivateExtensionSize = sizeof(EmmcSlot);
    init.GetSlotCount = emmc_slots;
    init.GetSlotCapabilities = emmc_capabilities;
    init.Initialize = emmc_start;
    init.IssueBusOperation = emmc_bus;
    init.GetCardDetectState = emmc_present;
    init.GetWriteProtectState = emmc_protected;
    init.Interrupt = emmc_interrupt;
    init.IssueRequest = emmc_request;
    init.GetResponse = emmc_response;
    init.ToggleEvents = emmc_toggle;
    init.ClearEvents = emmc_clear;
    init.RequestDpc = emmc_dpc;
    init.SaveContext = emmc_nothing;
    init.RestoreContext = emmc_nothing;
    init.PowerControlCallback = emmc_power;
    init.Cleanup = emmc_stop;
    init.CrashdumpSupported = FALSE;
    status = SdPortInitialize(driver, registry, &init);
    if (!NT_SUCCESS(status)) return status;
    port_pnp = *pnp;
    *pnp = emmc_pnp;
    ((PDRIVER_OBJECT)driver)->DriverUnload = NULL;
    return status;
}
