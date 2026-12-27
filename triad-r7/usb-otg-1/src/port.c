#include "port.h"
#include "supply.h"

#define USB_BYTES 0x1000
#define USBD (1u << 22)             /* in the L registers of clock and reset */
#define WRAPPER 0x400
#define WRAPPER_NEEDS 0x10c0        /* the transceiver is on, its clock is good, and the controller has it */
#define WRAPPER_RESET 0x800
#define PORT 0x174
#define PORT_LINES 0xc00
#define PORT_DEVICE 1
#define MODE 0x1f8
#define HOST 3
#define DETECT 0x830
#define DETECT_OFF 1
#define DETECT_ON 0x0c              /* 0.6 V on D+, and a sink on D- */
#define DETECT_ALL 0x3f
#define ANSWER 0x408
#define ANSWER_YES (1u << 18)
#define SOURCE_MS 100               /* the USB standard for chargers */
#define AFTER_MS 40

static ULONG get(PUCHAR base, ULONG offset)
{
    return READ_REGISTER_ULONG((PULONG)(base + offset));
}
static VOID put(PUCHAR base, ULONG offset, ULONG value)
{
    WRITE_REGISTER_ULONG((PULONG)(base + offset), value);
}
static VOID wait_ms(LONG ms)
{
    LARGE_INTEGER wait;

    wait.QuadPart = -10000ll * ms;
    (void)KeDelayExecutionThread(KernelMode, FALSE, &wait);
}

NTSTATUS mocha_port_open(PMOCHA_PORT p, PUCHAR car)
{
    PHYSICAL_ADDRESS address;

    address.QuadPart = 0x7d000000;
    p->usb = (PUCHAR)MmMapIoSpace(address, USB_BYTES, MmNonCached);
    p->car = car;
    return p->usb ? STATUS_SUCCESS : STATUS_INSUFFICIENT_RESOURCES;
}

VOID mocha_port_close(PMOCHA_PORT p)
{
    if (p->usb) MmUnmapIoSpace(p->usb, USB_BYTES);
    p->usb = NULL;
}

/* Without the clocks an access would hang the processor. First the clock of the controller, then its wrapper, which knows about the other one. */
static BOOLEAN awake(PMOCHA_PORT p)
{
    if (!p->usb || !(get(p->car, 0x010) & USBD) || (get(p->car, 0x004) & USBD)) return FALSE;
    return (get(p->usb, WRAPPER) & (WRAPPER_NEEDS | WRAPPER_RESET)) == WRAPPER_NEEDS;
}

VOID mocha_port_words(PMOCHA_PORT p, ULONG words[PORT_WORDS])
{
    static const USHORT clocks[5] = { 0x0c0, 0x480, 0x484, 0x488, 0x52c }, registers[6] = { MODE, PORT, 0x1b4, 0x130, 0x134, DETECT };
    ULONG i;

    RtlZeroMemory(words, PORT_WORDS * sizeof(ULONG));
    if (!p->usb) return;
    words[0] = ((get(p->car, 0x010) & USBD) ? 1 : 0) | ((get(p->car, 0x004) & USBD) ? 2 : 0) | 4;
    for (i = 0; i < 5; ++i) words[1 + i] = get(p->car, clocks[i]);
    if ((words[0] & 3) != 1) return;
    words[6] = get(p->usb, WRAPPER);
    if (!awake(p)) return;
    for (i = 0; i < 6; ++i) words[7 + i] = get(p->usb, registers[i]);
}

UCHAR mocha_port_look(PMOCHA_PORT p)
{
    ULONG before, answer;

    if (!awake(p) || (get(p->usb, MODE) & 3) != HOST) return PORT_UNKNOWN;
    if (get(p->usb, PORT) & (PORT_LINES | PORT_DEVICE)) return PORT_DIVIDER;
    before = get(p->usb, DETECT);
    put(p->usb, DETECT, (before & ~DETECT_ALL) | DETECT_ON);
    wait_ms(SOURCE_MS);
    answer = awake(p) ? get(p->usb, ANSWER) : 0;
    if (awake(p)) put(p->usb, DETECT, (before & ~DETECT_ON) | DETECT_OFF);
    wait_ms(AFTER_MS);
    return (answer & ANSWER_YES) ? PORT_CHARGER : PORT_COMPUTER;
}
