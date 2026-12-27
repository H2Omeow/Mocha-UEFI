/* A software SD host controller with a BCM4354 behind it, and a router (../wifi-connect/access_point.c). For tests only, never for a release.
 *
 * ../wifi-connect/chip_model.c with what the tablet showed on 2026-12-26: function 1, taken back without a clock request, does not get ready
 * again. New too: a search that is broken off (command 50), the radio off and on (3 and 2), a late word of the end of a connection.
 *
 * router.py compiles it as a library of the computer (MODEL_SELFTEST) and lets the driver's portable code run against it. Without
 * MODEL_SELFTEST it defines the register accessors that the host driver otherwise takes from sdport.sys: linked with the unchanged objects
 * of the host driver, Windows, sdport.sys, sdbus.sys and our three drivers run for real in QEMU and only the chip is made up
 * (../wifi-start-fix/chain_test.py; for this step study/scripts). A thread then copies the counters and the log to HKLM\SYSTEM\MochaChipModel.
 * The chip follows wifi/model.py; what is known from the board is R4 (b0ffff00), CCCR 0 (0x43) and the identity 02d0:4354.
 * It is strict where the real parts may be: every broken rule is counted, logged and answered with an error.
 *
 * MODEL_FW_BYTES, MODEL_FW_HASH: length and FNV-1a of the firmware inside the F1 driver; the chip only runs that.
 * AP_PMK: the key of the made-up network with a password. MODEL_GROUP_TKIP: its router is in WPA/WPA2 mixed mode.
 * MODEL_NO_JOIN: a firmware without the variable "join". MODEL_LINK_ONLY: one that tells success by the link event alone.
 * MODEL_SLOW_CLOCK: once switched off, the clocks stay away for so many milliseconds. MODEL_CLOCK_STAYS: the card information can
 * always be read; on the board it cannot. MODEL_WAKES: a sleeping chip wakes up after so many requests; without it, never.
 * MODEL_LATE_END: so many ms after a disconnection the firmware tells its end (0xffffffff: never); else 20. MODEL_NO_RESTRICT: a firmware that does not know the two switches for frames without encryption.
 */
#ifdef MODEL_SELFTEST
typedef unsigned int ULONG; typedef unsigned short USHORT; typedef unsigned char UCHAR, BOOLEAN; typedef void *PVOID; typedef unsigned char KIRQL;
#define VOID void
#define TRUE 1
#define FALSE 0
#define MODEL_API __attribute__((visibility("default")))
MODEL_API ULONG model_ms;                /* the test's own clock */
static ULONG milliseconds(void) { return model_ms; }
static ULONG ticks(void) { return 0; }
static ULONG frequency(void) { return 0; }
static ULONG processor(void) { return 0; }
static ULONG interrupt(void) { return 0; }
static KIRQL enter(void) { return 0; }
static void leave(KIRQL old) { (void)old; }
static void line(void) { }
#else
#include <ntifs.h>
#include <sdport.h>
#define MODEL_API
static volatile ULONG *gic;             /* the interrupt distributor of QEMU's virt machine */
static volatile LONG guard;
static ULONG milliseconds(void) { return (ULONG)(KeQueryInterruptTime() / 10000); }
static ULONG ticks(void) { return (ULONG)KeQueryPerformanceCounter(NULL).QuadPart; }
static ULONG frequency(void) { LARGE_INTEGER hz; KeQueryPerformanceCounter(&hz); return hz.LowPart; }
static ULONG processor(void) { return KeGetCurrentProcessorNumber(); }
static ULONG interrupt(void)            /* target processors << 8, 4 enabled, 2 active, 1 pending */
{
    ULONG bit = 1u << 14;
    return !gic ? 0 : (gic[0x82c / 4] >> 16 & 255) << 8 | (gic[0x104 / 4] & bit ? 4 : 0) | (gic[0x304 / 4] & bit ? 2 : 0) | (gic[0x204 / 4] & bit ? 1 : 0);
}
static KIRQL enter(void) { KIRQL old; KeRaiseIrql(HIGH_LEVEL, &old); while (InterlockedExchange(&guard, 1)) YieldProcessor(); return old; }
static void leave(KIRQL old) { InterlockedExchange(&guard, 0); KeLowerIrql(old); }
static void line(void) { if (gic) WRITE_REGISTER_ULONG((PULONG)&gic[0x204 / 4], 1u << 14); }     /* interrupt 46, as in SDC1.asl */
#endif

enum { CC = 0x18000000, CPU = 0x18001000, SDIO = 0x18002000, RADIO = 0x18003000, EROM = 0x18100000, WRAP = 0x18101000,
       TCM = 0x180000, TCM_BYTES = 786432, LOG = 6000, STEPS = 40, FRAMES = 8, FRAME = 2048, PARENT_KHZ = 48000 };
/* log types, and the rules that can be broken */
enum { SAY_COMMAND = 1, SAY_BROKEN, SAY_HOST, SAY_CARD, SAY_FIRMWARE, SAY_STEP, SAY_AP };
enum { ISSUED = 1, SEEN, CLEARED, ANSWER, EVENTS, LINE };
enum { PARTIAL_COMMAND = 1, STILL_BUSY, NO_CLOCK, TOO_FAST, WIDTH, BYTE_MODE, BLOCK_SIZE, NOT_READY, WINDOW, BAD_FRAME, DATA_PORT,
       OTHER_FIRMWARE, OTHER_ADDRESS, RECOVERY, MODE_BITS, NOT_JOINED, OTHER_ELEMENTS, OTHER_KEY };

static struct {
    ULONG size, commands, direct, extended, blocks, to_card, from_card, unanswered, broken, first_broken, first_value, khz, four_bit,
          boots, firmware_hash, nvram_bytes, f2_ready, requests, replies, resets, recoveries, searches, longest, late, ticks, used,
          joins, short_values, handshakes, wrong_code, keys, early, sent, arps, leases, pings, names, blank, late_clock, looked4, found4, looked6, found6,
          aborts, ups, downs, wakes, taken_back;
} count;
static struct { ULONG what, a, b, c; } journal[LOG];
static struct { ULONG at, what, value; } last[STEPS];                   /* the latest steps of the host driver, kept until Windows gives up a request */
static ULONG steps;
static struct { ULONG at, value; } word[256];
static ULONG words, recent[16], recently, bulk;
static struct {
    UCHAR reg[0x200], fifo[512], card[0x1400], f1[0x100], ram[TCM_BYTES], out[4096], mac[6], mask[16], multi[4];
    ULONG status, reply, fill, at;                                      /* interrupt status, response, bytes in and position within the FIFO */
    ULONG fn, address, write, size, block, moved;                       /* the CMD53 under way; size 0: none */
    BOOLEAN selected, running;
    struct { ULONG bytes; UCHAR data[FRAME]; } frame[FRAMES];
    ULONG head, frames, offset; UCHAR seq, expect;
    BOOLEAN asleep;                                                     /* nobody asks for a clock */
    BOOLEAN down, leaving; ULONG end_due; UCHAR left[6];                /* the radio is off; the end of a connection is still to be told */
    ULONG search, due, tag; BOOLEAN wanted[2];                          /* a search for networks: next step, its time, the number the driver gave it */
} m;
#ifndef MODEL_GROUP_TKIP
#define MODEL_GROUP_TKIP 0
#endif
/* what a search finds; the information elements are those of a WPA2 and of an open network */
static const struct { UCHAR name[16], channel, open; USHORT spec; short dbm; UCHAR address[6]; } net[2] = {
    {"Mocha test 2.4", 6, 0, 0x1006, -47, {2, 0x4d, 0x4f, 0x43, 0x48, 1}}, {"Mocha test 5", 36, 1, 0xd024, -61, {2, 0x4d, 0x4f, 0x43, 0x48, 2}}};
static const UCHAR channels[] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 36, 40, 44, 48, 149, 153, 157, 161, 165};

static ULONG le(const UCHAR *p, ULONG n) { ULONG v = 0; while (n--) v = v << 8 | p[n]; return v; }
static void put(UCHAR *p, ULONG v, ULONG n) { while (n--) { *p++ = (UCHAR)v; v >>= 8; } }
static void move(UCHAR *to, const UCHAR *from, ULONG n) { while (n--) *to++ = *from++; }
static void clear(UCHAR *p, ULONG n) { while (n--) *(volatile UCHAR *)p++ = 0; }
static void say(ULONG type, ULONG a, ULONG b, ULONG c)
{
    if (count.used >= (type == SAY_STEP ? LOG : LOG - 3 * STEPS)) return;
    journal[count.used].what = type << 24 | (milliseconds() & 0xffffff);
    journal[count.used].a = a; journal[count.used].b = b; journal[count.used++].c = c;
}
static void did(ULONG what, ULONG value) { ULONG i = steps++ % STEPS; last[i].at = ticks(); last[i].what = processor() << 8 | what; last[i].value = value; }
static void tell(void)                  /* what led to this */
{
    ULONG i;
    for (i = steps < STEPS ? 0 : steps - STEPS; i < steps; ++i) say(SAY_STEP, last[i % STEPS].what, last[i % STEPS].value, last[i % STEPS].at);
}
static void broken(ULONG rule, ULONG value)
{
    if (!count.broken++) { count.first_broken = rule; count.first_value = value; }
    say(SAY_BROKEN, rule, value, le(m.reg + 8, 4));
}

/* ---- controller: status and interrupt ---- */
static void set(ULONG bits)             /* a disabled status bit never shows up */
{
    m.status |= bits & le(m.reg + 0x34, 4);
    if (m.status >> 16) m.status |= 0x8000;
    if (m.status & le(m.reg + 0x38, 4)) line();
}
static ULONG khz(void)
{
    ULONG clock = le(m.reg + 0x2c, 2), divisor = clock >> 8 | (clock & 0xc0) << 2;
    return (clock & 5) != 5 ? 0 : divisor ? PARENT_KHZ / (2 * divisor) : PARENT_KHZ;
}

/* ---- chip: backplane ---- */
static ULONG *cell(ULONG at)
{
    ULONG i;
    for (i = 0; i < words; ++i) if (word[i].at == at) return &word[i].value;
    if (words == 256) { broken(WINDOW, at); return &word[255].value; }
    word[words].at = at; word[words].value = 0; return &word[words++].value;
}
static void queue(ULONG channel, const UCHAR *head, ULONG n, const UCHAR *body, ULONG bytes)
{
    ULONG k = (m.head + m.frames) % FRAMES, size = 12 + n + bytes; UCHAR *p = m.frame[k].data;
    if (m.frames == FRAMES || size > FRAME) { broken(BAD_FRAME, size); return; }
    clear(p, FRAME); put(p, size | ~size << 16, 4); p[4] = m.seq++; p[5] = (UCHAR)channel; p[7] = 12; p[9] = (UCHAR)(m.expect + 16);
    move(p + 12, head, n); move(p + 12 + n, body, bytes);
    m.frame[k].bytes = size; m.frames++; count.replies++; *cell(SDIO + 0x20) |= 0x40;
}
static BOOLEAN named(const UCHAR *p, const char *name) { while (*name) if (*p++ != (UCHAR)*name++) return FALSE; return !*p; }
static void same_address(void)          /* the driver must use the address it put into the uploaded settings */
{
    static const char key[] = "macaddr=", hex[] = "0123456789abcdef"; ULONG at, i;
    for (at = TCM_BYTES - count.nvram_bytes; at < TCM_BYTES - 25; ++at) {
        for (i = 0; i < 8 && m.ram[at + i] == (UCHAR)key[i]; ++i) ;
        if (i == 8) break;
    }
    for (i = 0; i < 12; ++i)
        if (m.ram[at + 8 + i / 2 * 3 + i % 2] != (UCHAR)hex[m.mac[i / 2] >> (i % 2 ? 0 : 4) & 15]) { broken(OTHER_ADDRESS, i); return; }
}
#include "../wifi-connect/access_point.c"
#ifndef MODEL_LATE_END
#define MODEL_LATE_END 20
#endif
static void later(void)                 /* a search takes its time: each network by itself, then the end */
{
    static const UCHAR slow[] = {1, 8, 0x82, 0x84, 0x8b, 0x96, 0x0c, 0x12, 0x18, 0x24, 3, 1, 6}, fast[] = {1, 8, 0x8c, 0x12, 0x98, 0x24, 0xb0, 0x48, 0x60, 0x6c};
    UCHAR result[12 + 128 + 128], *p = result + 12, *ie = p + 128; ULONG i = m.search - 1, n;
    if (m.leaving && MODEL_LATE_END != 0xffffffffu && milliseconds() - m.end_due <= 0x7fffffff) { m.leaving = FALSE; event(16, 0, 3, 0, m.left, 0, 0); }
    if (!m.search || milliseconds() - m.due > 0x7fffffff) return;
    clear(result, sizeof(result)); put(result + 4, 109, 4); put(result + 8, m.tag, 2);
    if (i == 2) { m.search = 0; count.searches++; put(result, 12, 4); event(69, 0, 0, 0, m.mac, result, 12); return; }
    m.search++; m.due += 200;
    if (!m.wanted[i]) return;
    for (n = 0; net[i].name[n]; ++n) ;
    ie[0] = 0; ie[1] = (UCHAR)n; move(ie + 2, net[i].name, n); ie += 2 + n;
    if (net[i].open) { move(ie, fast, sizeof(fast)); ie += sizeof(fast); } else { move(ie, slow, sizeof(slow)); ie += sizeof(slow); move(ie, offer, sizeof(offer)); ie += sizeof(offer); }
    put(result, (ULONG)(ie - result), 4); put(result + 10, 1, 2);
    put(p, 109, 4); put(p + 4, (ULONG)(ie - p), 4); move(p + 8, net[i].address, 6); put(p + 14, 100, 2); put(p + 16, net[i].open ? 0x401 : 0x411, 2);
    p[18] = (UCHAR)n; move(p + 19, net[i].name, n); put(p + 72, net[i].spec, 2); p[76] = 1; put(p + 78, (USHORT)net[i].dbm, 2); p[88] = net[i].channel;
    put(p + 116, 128, 2); put(p + 120, (ULONG)(ie - p) - 128, 4);
    event(69, 8, 0, 0, m.mac, result, (ULONG)(ie - result));
}
static void search(const UCHAR *p, ULONG n)        /* version 1, start; the channels asked for, none: all */
{
    ULONG i, k, listed = n < 72 ? 0 : le(p + 68, 2);
    if (n < 72 + 2 * listed || le(p, 4) != 1 || le(p + 4, 2) != 1 || !le(p + 6, 2) || m.search) { broken(BAD_FRAME, listed); return; }
    m.search = 1; m.due = milliseconds() + 300; m.tag = le(p + 6, 2);
    for (i = 0; i < 2; ++i) for (m.wanted[i] = !listed, k = 0; k < listed; ++k) if (le(p + 72 + 2 * k, 2) == net[i].spec) m.wanted[i] = TRUE;
}
static ULONG break_off(const UCHAR *p, ULONG n)        /* wl_cfg80211_scan_abort(): the parameters of a search on one channel, -1 */
{
    UCHAR end[12]; ULONG i;
    for (i = 0; i < 36 && !p[i]; ++i) ;
    if (n != 66 || i < 36 || !same(p + 36, everybody, 6) || le(p + 42, 2) != 2 || le(p + 44, 4) != 1 || le(p + 48, 4) != ~0u || le(p + 52, 4) != ~0u ||
        le(p + 56, 4) != 10 || le(p + 60, 4) != 1 || le(p + 64, 2) != 0xffff) { broken(BAD_FRAME, n); return (ULONG)-14; }
    if (m.search) { clear(end, 12); put(end, 12, 4); put(end + 4, 109, 4); put(end + 8, m.tag, 2); m.search = 0; count.aborts++; event(69, 4, 0, 0, m.mac, end, 12); }
    return 0;
}
static ULONG elements(UCHAR *out, BOOLEAN asked)       /* of the association request or answer */
{
    UCHAR *p = out; ULONG n;
    if (asked) { for (n = 0; net[ap.net].name[n]; ++n) ; *p++ = 0; *p++ = (UCHAR)n; move(p, net[ap.net].name, n); p += n; }
    move(p, rates, sizeof(rates)); p += sizeof(rates);
    if (asked) { move(p, ap.element, ap.elements); p += ap.elements; }
    return (ULONG)(p - out);
}
static void request(const UCHAR *p, ULONG n)       /* BCDC: command, length, flags, status, data */
{
    static const char *const whole[] = {"allmulti", "roam_off", "sup_wpa", "bus:txglom", "wpa_auth", "wsec_restrict", "rx_unencrypted_eapol"};
    ULONG command = le(p, 4), i, k, bytes = 0, error = 0; const UCHAR *data = p + 16, *value; UCHAR head[16]; static UCHAR answer[160];
    if (n < 16) { broken(BAD_FRAME, n); return; }
    count.requests++; n -= 16;
    if (command == 262 || command == 263) {
        for (i = 0; i < n && data[i]; ++i) ;
        if (i == n) { broken(BAD_FRAME, command); return; }
        say(SAY_FIRMWARE, command, le(data, i < 4 ? i : 4), i > 4 ? le(data + 4, i < 8 ? i - 4 : 4) : 0);
        value = data + i + 1; n -= i + 1;
        for (k = 0; k < 7 && !named(data, whole[k]); ++k) ;
#ifdef MODEL_NO_RESTRICT
        if (k == 5 || k == 6) error = (ULONG)-23;                       /* unknown */
#endif
        if (command == 263 && k < 7 && n < 4 && !error) { error = (ULONG)-14; count.short_values++; }    /* bcmutils.c: "all integers are int32 sized args" */
        if (command == 263 && m.down && (named(data, "join") || named(data, "escan") || named(data, "wsec_key"))) error = (ULONG)-4;       /* BCME_NOTUP */
        if (command == 263 && named(data, "join") && !error) error = join_there(value, n);
        if (error) told(AP_REFUSED, le(data, 4), error);
        else if (command == 263) {
            if (named(data, "cur_etheraddr") && n >= 6) { move(m.mac, value, 6); same_address(); }
            if (named(data, "event_msgs") && n >= 16) move(m.mask, value, 16);
            if (k == 0) move(m.multi, value, 4);
            if (k == 4) ap.wpa_auth = le(value, 4);
            if (k == 5) ap.restrict_plain = le(value, 4);
            if (k == 6) ap.eapol_plain = le(value, 4);
            if (named(data, "escan")) search(value, n);
            if (named(data, "wpaie") && n <= sizeof(ap.element)) { move(ap.element, value, n); ap.elements = n; }
            if (named(data, "wsec_key")) set_key(value, n);
        } else if (named(data, "cur_etheraddr")) move(answer, m.mac, bytes = 6);
        else if (named(data, "event_msgs")) move(answer, m.mask, bytes = 16);
        else if (k == 0) move(answer, m.multi, bytes = 4);
        else if (k == 5) put(answer, ap.restrict_plain, bytes = 4);
        else if (k == 6) put(answer, ap.eapol_plain, bytes = 4);
        else if (named(data, "assoc_req_ies")) bytes = elements(answer, TRUE);
        else if (named(data, "assoc_resp_ies")) bytes = elements(answer, FALSE);
        else if (named(data, "assoc_info")) {                           /* lengths with the fixed fields, flags, then these fields */
            clear(answer, bytes = 28); put(answer, 4 + elements(answer + 32, TRUE), 4); put(answer + 4, 6 + elements(answer + 32, FALSE), 4);
            put(answer + 12, 0x411, 2); put(answer + 14, 10, 2); put(answer + 22, 0x411, 2); put(answer + 26, 0xc001, 2);
        }
    } else {
        say(SAY_FIRMWARE, command, n >= 4 ? le(data, 4) : 0, 0);
        if (command == 22) ap.auth = le(data, 4);
        if (command == 134) ap.wsec = le(data, 4);
#ifndef MODEL_NO_JOIN
        if (command == 26) broken(BAD_FRAME, command);                  /* the stock driver takes this way only when "join" is refused */
#endif
        if (m.down && (command == 26 || command == 50 || command == 52)) error = (ULONG)-4;
        else if (command == 26) error = join(data, n);
        else if (command == 50) error = break_off(data, n);
        else if (command == 52) {
            if (n != 12 || le(data, 4) != 3) broken(BAD_FRAME, n);
            if (ap.state != APART) { m.leaving = TRUE; m.end_due = milliseconds() + MODEL_LATE_END; move(m.left, net[ap.net].address, 6); }
            apart(4);
        } else if (command == 2) { m.down = FALSE; count.ups++; }
        else if (command == 3) { m.down = TRUE; m.search = 0; count.downs++; apart(4); }
        if (error) told(AP_REFUSED, command, error);
    }
    if (command == 1) put(answer, 2, bytes = 4);                        /* channel numbers are written as in 802.11ac chips */
    if (command == 217) { for (i = 0; i < sizeof(channels); ++i) put(answer + 4 + 4 * i, channels[i], 4); put(answer, i, 4); bytes = 4 + 4 * i; }
    put(head, command, 4); put(head + 4, bytes, 4); move(head + 8, p + 8, 4); head[8] |= error != 0; put(head + 12, error, 4);
    queue(0, head, 16, answer, bytes);
}
static void boot(void)
{
    ULONG hash = 2166136261u, i, token = le(m.ram + TCM_BYTES - 4, 4);
    for (i = 0; i < MODEL_FW_BYTES; ++i) hash = (hash ^ m.ram[i]) * 16777619u;
    m.expect = 255; m.seq = 0; m.head = m.frames = m.offset = m.search = 0; m.down = TRUE; m.leaving = FALSE;        /* the firmware knows nothing of an earlier run */
    clear(m.mac, 6); clear(m.mask, 16); clear(m.multi, 4); clear((UCHAR *)&ap, sizeof(ap));
    count.boots++; count.firmware_hash = hash; count.nvram_bytes = (token ^ token >> 16) << 16 == 0xffff0000u ? (token & 0xffff) * 4 + 4 : 0;
    m.running = hash == MODEL_FW_HASH && count.nvram_bytes && *cell(0) == le(m.ram, 4);
    if (!m.running) broken(OTHER_FIRMWARE, hash);
    say(SAY_CARD, 5, hash, count.nvram_bytes);
}
static ULONG window(void) { return m.f1[0x0a] << 8 & 0x8000 | m.f1[0x0b] << 16 | (ULONG)m.f1[0x0c] << 24; }
static UCHAR *tcm(ULONG at, ULONG n) { return at >= TCM && at - TCM <= TCM_BYTES - n ? m.ram + (at - TCM) : 0; }
static void store(ULONG at, ULONG value)
{
    if (at == SDIO + 0x20) *cell(at) &= ~value;                         /* write 1 to clear */
    else *cell(at) = value;
    if (at == SDIO + 0x40 && value & 1) broken(RECOVERY, value);        /* the driver lost a frame */
    if (at == WRAP + 0x408 && (value & 0x23) == 1 && !(*cell(WRAP + 0x800) & 1)) boot();       /* clock on, not gated, not halted, not in reset */
}

/* ---- chip: functions ---- */
static void ready(void)
{
    if (!m.running || !(m.card[2] & 4) || m.card[3] & 4) return;
    if (*cell(SDIO + 0x48) != 4u << 16) { broken(BAD_FRAME, *cell(SDIO + 0x48)); return; }
    m.card[3] |= 4; count.f2_ready++; *cell(SDIO + 0x20) |= 0x80; *cell(SDIO + 0x4c) = 4u << 16 | 8; say(SAY_CARD, 6, 0, 0);
}
static ULONG slept;
static ULONG direct(ULONG argument)
{
    ULONG write = argument >> 31, fn = argument >> 28 & 7, at = argument >> 9 & 0x1ffff; UCHAR value = (UCHAR)argument;
    count.direct++;
    if (!fn) {
        if (at >= sizeof(m.card)) return 0x1100;                        /* out of range */
        if (write) {
            if (at == 6) { say(SAY_CARD, 7, value, 0); if (value & 8) { count.resets++; m.card[2] = m.card[3] = m.card[4] = 0; m.selected = FALSE; } return 0x1000 | value; }
            if (at == 3 || at == 5 || at < 2 || at > 0x3ff) return 0x1000 | value;              /* read only */
            if (m.card[at] != value) say(SAY_CARD, 1, at, value);
            m.card[at] = value;
            if (at == 2) {
                if (!(value & 2)) { count.taken_back++; if (!(m.f1[0x0e] & 0x1b)) m.asleep = TRUE; }
                m.card[3] = m.card[3] & value & 0xfe | (m.asleep ? 0 : value & 2); ready();
            }
        }
#ifndef MODEL_CLOCK_STAYS
        if (at >= 0x1000 && m.asleep) { count.blank++; return 0x10ff; }
#endif
        return 0x1000 | m.card[at];
    }
    if (fn == 1 && m.asleep && m.card[2] & 2 && !(m.card[3] & 2) && (at == 0x1001f || at == 0x1000e)) {          /* the two registers that wake it */
        if (write) m.f1[at & 0xff] = value;
        if (at == 0x1001f && write && value & 1) count.wakes++;
#ifdef MODEL_WAKES
        if (m.f1[0x0e] & 0x1b && count.wakes >= MODEL_WAKES) { m.asleep = FALSE; m.f1[0x1f] = 3; m.card[3] |= 2; }
#endif
        return 0x1000 | (m.asleep ? 0 : m.f1[at & 0xff]);
    }
    if (fn != 1 || !(m.card[3] & 2) || at >> 8 != 0x100) { broken(NOT_READY, at); return 0x1200; }
    at &= 0xff;
    if (write) m.f1[at] = value;
    if (at == 0x0e && write) { if (!(value & 0x1b) && !m.asleep) slept = milliseconds(); m.asleep = !(value & 0x1b); }
    if (at == 0x0d && write) broken(RECOVERY, value);                   /* only after a failed frame */
#ifdef MODEL_SLOW_CLOCK                                                 /* once switched off, the clocks stay away for so many milliseconds */
    if (at == 0x0e && slept && milliseconds() - slept < MODEL_SLOW_CLOCK) { count.late_clock++; return 0x1000 | m.f1[at]; }
#endif
    return 0x1000 | (UCHAR)(m.f1[at] | (at == 0x0e ? 0xc0 : 0));        /* else both clocks are there at once */
}
static void block_to_host(UCHAR *p, ULONG n)
{
    ULONG at = window() + (m.address & 0x7fff) + m.moved, left; UCHAR *ram;
    clear(p, 512);
    if (m.fn == 1) { if ((ram = tcm(at, n)) != 0) move(p, ram, n); else put(p, *cell(at), 4); return; }
    if (!m.frames || m.offset + m.moved >= m.frame[m.head].bytes) return;                       /* an empty FIFO reads as zeros */
    left = m.frame[m.head].bytes - m.offset - m.moved; move(p, m.frame[m.head].data + m.offset + m.moved, left < n ? left : n);
}
static void block_to_card(const UCHAR *p, ULONG n)
{
    ULONG at = window() + (m.address & 0x7fff) + m.moved; UCHAR *ram;
    if (m.fn == 1) { if ((ram = tcm(at, n)) != 0) move(ram, p, n); else store(at, le(p, 4)); return; }
    if (m.moved + n <= sizeof(m.out)) move(m.out + m.moved, p, n);
}
static void send(ULONG channel, const UCHAR *p, ULONG n)
{
    static ULONG given;
    if (!channel) { request(p, n); return; }
    if (channel != 2 || n < 4 || p[0] >> 4 != 2 || 4 + 4u * p[3] > n) { broken(BAD_FRAME, channel); return; }
    from_tablet(p + 4 + 4 * p[3], n - 4 - 4 * p[3]);
    if (++given % 4 == 0 && !m.frames) queue(2, 0, 0, 0, 0);            /* nothing to say, but more may be sent */
}
static void finished(void)
{
    ULONG n;
    if (m.fn == 2 && !m.write && m.frames) {
        m.offset += m.size;
        if (m.offset >= m.frame[m.head].bytes) { m.offset = 0; m.head = (m.head + 1) % FRAMES; m.frames--; }
    }
    if (m.fn == 2 && m.write) {
        n = le(m.out, 2);
        if ((n ^ le(m.out + 2, 2)) != 0xffff || n < 12 || n > m.size || m.size > sizeof(m.out) || m.out[4] != m.expect || m.out[7] < 12 || m.out[7] > n) broken(BAD_FRAME, le(m.out, 4));
        else { m.expect++; send(m.out[5] & 15, m.out + m.out[7], n - m.out[7]); }
    }
    m.size = 0; set(2);
}
static void next(void)                  /* the FIFO can take or give the next block */
{
    m.at = 0; m.fill = m.block;
    if (!m.write) block_to_host(m.fifo, m.block);
    set(m.write ? 0x10 : 0x20);
}

/* ---- controller: commands and data ---- */
static ULONG extended(ULONG argument, ULONG mode)      /* the R5 answer; starts the data phase if nothing is wrong */
{
    static const ULONG most[] = {0, 64, 512}; ULONG fn = argument >> 28 & 7, n = argument & 511, blocks = argument >> 27 & 1, fast, at = argument >> 9 & 0x1ffff,
        block = le(m.reg + 4, 2) & 0xfff, times = mode & 0x20 ? le(m.reg + 6, 2) : 1, wrong = 0, length;
    count.extended++;
    if (!fn || fn > 2 || !(m.card[3] >> fn & 1)) { broken(NOT_READY, fn); return 0x1200; }
    length = le(m.card + 0x110 + 0x100 * (fn - 1), 2);
    if (!blocks && !n) n = 512;
    if (!blocks && n > most[fn]) { broken(BYTE_MODE, n); return 0x1800; }
    if (fn == 1 && (at < 0x8000 || at > 0xffff || !(argument >> 26 & 1))) { broken(WINDOW, at); return 0x1100; }
    if (fn == 2 && (at != 0x8000 || window() != CC || (argument >> 26 & 1) != argument >> 31)) { broken(WINDOW, at); return 0x1100; }
    if (blocks ? block != length || times != n || !length || length > most[fn] : block != n || times != 1) wrong = BLOCK_SIZE;
    if ((mode >> 4 & 1) == argument >> 31 || (times > 1 && (mode & 0x22) != 0x22) || mode & 0xd) wrong = MODE_BITS;
    fast = khz(); if (fast > 25000 && !(m.card[0x13] & 2)) wrong = TOO_FAST;
    if ((le(m.reg + 0x28, 1) >> 1 & 1) != ((m.card[7] & 3) == 2)) wrong = WIDTH;
    if (wrong) { broken(wrong, block << 16 | times); return ~0u; }
    m.fn = fn; m.address = at; m.write = argument >> 31; m.block = block; m.size = block * times; m.moved = 0;
    if (m.size > count.longest) count.longest = m.size;
    if (fn == 1 && ((at & 0x7fff) + m.size > 0x8000 || (!tcm(window() + (at & 0x7fff), m.size) && (m.size != 4 || at & 3)))) { broken(WINDOW, at); m.size = 0; return 0x1100; }
    return 0x1000;
}
static BOOLEAN fresh(ULONG index, ULONG argument)      /* not one of the last 16 different commands, and not the upload */
{
    ULONG key = argument ^ index * 0x9e3779b1u, i;
    if (index == 53 && (argument >> 28 & 7) == 1 && tcm(window(), 1) && ++bulk > 3) return FALSE;
    for (i = 0; i < 16; ++i) if (recent[i] == key) return FALSE;
    recent[recently++ % 16] = key; return TRUE;
}
static void command(void)
{
    ULONG mode = le(m.reg + 0x0c, 2), what = le(m.reg + 0x0e, 2), index = what >> 8 & 63, argument = le(m.reg + 8, 4), answered = 1, reply = 0, now = khz(), new = fresh(index, argument);
    count.commands++; later(); ap_later();
    if (m.size) { broken(STILL_BUSY, index); m.size = 0; }
    if (!now || !(m.reg[0x29] & 1)) { broken(NO_CLOCK, index); answered = 0; }
    else switch (index) {
    case 0: break;
    case 3: reply = 0x00010000; break;
    case 5: reply = 0xb0ffff00; break;                                  /* as read on the board */
    case 7: m.selected = argument >> 16 == 1; answered = m.selected; reply = 0x700; break;
    case 52: answered = m.selected; if (answered) reply = direct(argument); break;
    case 53: answered = m.selected; if (answered) reply = extended(argument, mode); break;
    default: answered = 0;                                              /* a chip without a memory card part stays silent */
    }
    if (new) say(SAY_COMMAND, index << 24 | what << 16 & 0xff0000 | mode, argument, !answered ? ~0u : reply == ~0u ? ~1u : reply);
    if (!answered) { count.unanswered++; set(1u << 16); return; }
    if (reply == ~0u) { m.reply = 0x1000; set(1); set(1u << 21); return; }                      /* the data arrive damaged */
    m.reply = reply; set(1);
    if ((what & 3) == 3) set(2);
#ifndef MODEL_STUCK                      /* a broken data path: commands work, but the data never move and nobody says so */
    if (m.size) next();
#endif
}
static ULONG data_in(void)
{
    ULONG v;
    if (!m.size || m.write || m.at >= m.fill) { broken(DATA_PORT, m.at); return 0; }
    v = le(m.fifo + m.at, m.at + 4 <= 512 ? 4 : 512 - m.at); m.at += 4;
    if (m.at >= m.fill) { count.blocks++; count.from_card += m.block; m.moved += m.block; if (m.moved == m.size) finished(); else next(); }
    return v;
}
static void data_out(ULONG v)
{
    if (!m.size || !m.write || m.at >= m.fill) { broken(DATA_PORT, m.at); return; }
    put(m.fifo + m.at, v, m.at + 4 <= 512 ? 4 : 512 - m.at); m.at += 4;
    if (m.at >= m.fill) { count.blocks++; count.to_card += m.block; block_to_card(m.fifo, m.block); m.moved += m.block; if (m.moved == m.size) finished(); else next(); }
}
static void reset(ULONG kind)
{
    say(SAY_HOST, 3, kind, m.size);
    if (!(kind & 1) && m.card[2]) { count.recoveries++; did(LINE, kind); tell(); }      /* Windows gave up a request while the chip was in use */
    if (kind & 1) { clear(m.reg, 0x40); m.status = 0; }                 /* the vendor registers stay */
    m.size = 0; m.status &= ~0x33u;
}
static ULONG load(ULONG at)             /* one aligned 32-bit register */
{
    switch (at) {
    case 0x10: did(ANSWER, m.reply); return m.reply;
    case 0x20: return data_in();
    case 0x24: return 0x01f70000 | (m.size ? 6 | (m.write ? 0x500 : 0xa00) : 0);                /* card there, all lines high */
    case 0x2c: return le(m.reg + at, 4) | (m.reg[at] & 1) << 1;                                 /* the clock is stable at once */
    case 0x30: did(SEEN, m.status); return m.status;
    case 0x40: return 0x01000001;                                                               /* any value the driver accepts */
    case 0xfc: return 0x03030000;
    default: return at < sizeof(m.reg) ? le(m.reg + at, 4) : 0xffffffffu;
    }
}
static void keep(ULONG at, ULONG v, ULONG n)
{
    ULONG was = khz();
    if (at + n > sizeof(m.reg)) return;
    if (at == 0x20) { data_out(v); return; }
    if (at >> 2 == 0x30 >> 2) { did(CLEARED, v); m.status &= ~(v << 8 * (at & 3)); if (!(m.status >> 16)) m.status &= ~0x8000u; set(0); return; }
    if (at == 0x2f && n == 1) { reset(v); return; }
    if (at == 0x38) did(EVENTS, m.status), did(LINE, interrupt() << 16 | (v & 0xffff));
    put(m.reg + at, v, n);
    if (at <= 0x0f && at + n > 0x0f) { if (n != 4) broken(PARTIAL_COMMAND, at); command(); did(ISSUED, le(m.reg + 8, 4)); }
    if (at >= 0x34 && at < 0x3c) { m.status &= le(m.reg + 0x34, 4) | 0x8000; set(0); }
    if (khz() != was) { count.khz = khz(); say(SAY_HOST, 1, count.khz, 0); }
    if (at == 0x28 && count.four_bit != (m.reg[at] >> 1 & 1)) { count.four_bit = m.reg[at] >> 1 & 1; say(SAY_HOST, 2, count.four_bit, 0); }
}
static void begin(void)
{
    static const ULONG core[][3] = {{0x83e, CPU, 0x18101000}, {0x829, SDIO, 0x18102000}, {0x812, RADIO, 0x18103000}};
    ULONG i, k, fn, p;
    count.size = sizeof(count); count.ticks = frequency(); aes_begin();
    *cell(CC) = 0x10014354; *cell(CC + 0xfc) = EROM; *cell(CPU + 4) = 0x66; *cell(CPU + 0x44) = 7;
    for (i = k = 0; i < 3; ++i) {
        *cell(EROM + 4 * k++) = core[i][0] << 8 | 1; *cell(EROM + 4 * k++) = (i == 1 ? 15u : 7u) << 24 | 0x4001;
        *cell(EROM + 4 * k++) = 3; *cell(EROM + 4 * k++) = core[i][1] | 5; *cell(EROM + 4 * k++) = core[i][2] | 0xc5;
    }
    *cell(EROM + 4 * k) = 15;
    m.card[0] = 0x43; m.card[1] = 3; m.card[8] = 2; m.card[0x13] = 1;
    for (fn = 0; fn < 4; ++fn) {        /* CIS: MANFID 02d0:4354, then the block size each function allows */
        static const UCHAR id[] = {0x20, 4, 0xd0, 2, 0x54, 0x43}; const ULONG size = fn == 1 ? 64 : 512;
        p = 0x1000 + 0x100 * fn; put(m.card + 0x100 * fn + 9, p, 3); move(m.card + p, id, 6); p += 6;
        m.card[p++] = 0x22;
        if (!fn) { m.card[p++] = 4; m.card[p++] = 0; put(m.card + p, size, 2); p += 2; m.card[p++] = 0x5a; }
        else { m.card[p++] = 42; m.card[p] = 1; m.card[p + 2] = 0x11; put(m.card + p + 12, size, 2); p += 42; }
        m.card[p] = 0xff;
    }
}

/* ---- what the host driver calls ---- */
MODEL_API ULONG SdPortReadRegisterUlong(PVOID base, ULONG at) { KIRQL old = enter(); ULONG v = load(at); (void)base; leave(old); return v; }
MODEL_API USHORT SdPortReadRegisterUshort(PVOID base, ULONG at) { return (USHORT)(SdPortReadRegisterUlong(base, at & ~3u) >> 8 * (at & 3)); }
MODEL_API UCHAR SdPortReadRegisterUchar(PVOID base, ULONG at) { return (UCHAR)(SdPortReadRegisterUlong(base, at & ~3u) >> 8 * (at & 3)); }
MODEL_API VOID SdPortWriteRegisterUlong(PVOID base, ULONG at, ULONG v) { KIRQL old = enter(); (void)base; keep(at, v, 4); leave(old); }
MODEL_API VOID SdPortWriteRegisterUshort(PVOID base, ULONG at, USHORT v) { KIRQL old = enter(); (void)base; keep(at, v, 2); leave(old); }
MODEL_API VOID SdPortWriteRegisterUchar(PVOID base, ULONG at, UCHAR v) { KIRQL old = enter(); (void)base; keep(at, v, 1); leave(old); }
#ifdef MODEL_SELFTEST
MODEL_API void model_begin(void) { begin(); }
MODEL_API const void *model_count(void) { return &count; }
MODEL_API const void *model_journal(void) { return journal; }
MODEL_API const UCHAR *model_ram(void) { return m.ram; }
#else
/* the driver never uses the buffer forms, but its helper library refers to them */
VOID SdPortReadRegisterBufferUlong(PVOID b, ULONG at, PULONG p, ULONG n) { while (n--) *p++ = SdPortReadRegisterUlong(b, at); }
VOID SdPortReadRegisterBufferUshort(PVOID b, ULONG at, PUSHORT p, ULONG n) { while (n--) *p++ = SdPortReadRegisterUshort(b, at); }
VOID SdPortReadRegisterBufferUchar(PVOID b, ULONG at, PUCHAR p, ULONG n) { while (n--) *p++ = SdPortReadRegisterUchar(b, at); }
VOID SdPortWriteRegisterBufferUlong(PVOID b, ULONG at, PULONG p, ULONG n) { while (n--) SdPortWriteRegisterUlong(b, at, *p++); }
VOID SdPortWriteRegisterBufferUshort(PVOID b, ULONG at, PUSHORT p, ULONG n) { while (n--) SdPortWriteRegisterUshort(b, at, *p++); }
VOID SdPortWriteRegisterBufferUchar(PVOID b, ULONG at, PUCHAR p, ULONG n) { while (n--) SdPortWriteRegisterUchar(b, at, *p++); }

/* A real interrupt line stays up until its cause is cleared. Here it is only a pending bit in the distributor of QEMU,
 * and that one gets lost when Windows moves the interrupt to another processor at the wrong moment (IoSteerInterrupt).
 * So the bit is set again as long as the host driver has not read and cleared the cause. */
static KSTART_ROUTINE hold;
static VOID hold(PVOID unused)
{
    LARGE_INTEGER wait; ULONG before = 0; KIRQL old;
    UNREFERENCED_PARAMETER(unused); KeSetPriorityThread(KeGetCurrentThread(), LOW_REALTIME_PRIORITY);
    for (;;) {
        wait.QuadPart = -100000; KeDelayExecutionThread(KernelMode, FALSE, &wait);
        old = enter();
        if (!(m.status & le(m.reg + 0x38, 4))) before = 0;
        else { if (before == count.commands) count.late++; before = count.commands; line(); }       /* late: the same cause twice in a row */
        leave(old);
    }
}
static KSTART_ROUTINE report;
static VOID report(PVOID unused)        /* twice a second, if there is something new */
{
    UNICODE_STRING path = RTL_CONSTANT_STRING(L"\\Registry\\Machine\\SYSTEM\\MochaChipModel"), counters = RTL_CONSTANT_STRING(L"Count"), entries = RTL_CONSTANT_STRING(L"Log");
    OBJECT_ATTRIBUTES object; LARGE_INTEGER wait; HANDLE key; ULONG commands = 0;
    UNREFERENCED_PARAMETER(unused); InitializeObjectAttributes(&object, &path, OBJ_KERNEL_HANDLE | OBJ_CASE_INSENSITIVE, NULL, NULL);
    for (;;) {
        wait.QuadPart = -5000000; KeDelayExecutionThread(KernelMode, FALSE, &wait);
        if (commands == count.commands || !NT_SUCCESS(ZwCreateKey(&key, KEY_SET_VALUE, &object, 0, NULL, REG_OPTION_VOLATILE, NULL))) continue;
        commands = count.commands;
        ZwSetValueKey(key, &counters, 0, REG_BINARY, &count, sizeof(count)); ZwSetValueKey(key, &entries, 0, REG_BINARY, journal, count.used * sizeof(journal[0]));
        ZwClose(key);
    }
}
NTSTATUS GsDriverEntry(PVOID driver, PVOID path);
NTSTATUS ModelEntry(PVOID driver, PVOID path)   /* the entry point of the test link */
{
    PHYSICAL_ADDRESS at; HANDLE thread;
    at.QuadPart = 0x08000000; gic = MmMapIoSpace(at, 0x1000, MmNonCached);
    if (!gic) return STATUS_INSUFFICIENT_RESOURCES;
    begin(); ObReferenceObject(driver);         /* the threads stay, so the image must stay too */
    if (NT_SUCCESS(PsCreateSystemThread(&thread, SYNCHRONIZE, NULL, NULL, NULL, report, NULL))) ZwClose(thread);
    if (NT_SUCCESS(PsCreateSystemThread(&thread, SYNCHRONIZE, NULL, NULL, NULL, hold, NULL))) ZwClose(thread);
    return GsDriverEntry(driver, path);
}
#endif
