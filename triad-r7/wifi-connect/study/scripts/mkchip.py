"""chip_model.c of wifi-start-fix with an access point: every change is a replacement that must fit exactly once."""
from pathlib import Path
import sys
R = Path('<workspace>/mocha-uefi/triad-r7/wifi-start-fix/chip_model.c'); O = Path(__file__).with_name('chip_model.c')
s = R.read_text()
def sub(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80]); s = s.replace(a, b)
sub(' * MODEL_SELFTEST: compile as a plain library for the host.\n', ' * AP_PMK: the key of the made-up network with a password. MODEL_CLOCK_STAYS: the card information can always be read.\n'
    ' * MODEL_NO_RESTRICT: a firmware that does not know the two switches for frames without encryption.\n * MODEL_SELFTEST: compile as a plain library for the host.\n')
sub('LOG = 896,', 'LOG = 6000,')
sub('SAY_FIRMWARE, SAY_STEP };', 'SAY_FIRMWARE, SAY_STEP, SAY_AP };')
sub('RECOVERY, MODE_BITS };', 'RECOVERY, MODE_BITS, NOT_JOINED, OTHER_ELEMENTS, OTHER_KEY };')
sub('searches, longest, late, ticks, used;', 'searches, longest, late, ticks, used,\n          joins, short_values, handshakes, wrong_code, keys, early, sent, arps, leases, pings, names, blank, late_clock, looked4, found4, looked6, found6;')
a = s.index('static void found(ULONG status'); b = s.index('static void later(void)')
s = s[:a] + '#include "access_point.c"\n' + s[b:]
sub('        rsn[] = {48, 20, 1, 0, 0, 0x0f, 0xac, 4, 1, 0, 0, 0x0f, 0xac, 4, 1, 0, 0, 0x0f, 0xac, 2, 0, 0};\n', '')
sub('0x48, 0x60, 0x6c},\n', '0x48, 0x60, 0x6c};\n')
sub('move(ie, rsn, sizeof(rsn)); ie += sizeof(rsn);', 'move(ie, wpa2, sizeof(wpa2)); ie += sizeof(wpa2);')
sub('put(result, 12, 4); found(0, result, 12); return; }', 'put(result, 12, 4); event(69, 0, 0, 0, m.mac, result, 12); return; }')
sub('    found(8, result, (ULONG)(ie - result));', '    event(69, 8, 0, 0, m.mac, result, (ULONG)(ie - result));')
a = s.index('static void request(const UCHAR *p, ULONG n)'); b = s.index('static void boot(void)')
s = s[:a] + r'''static ULONG elements(UCHAR *out, BOOLEAN asked)       /* of the association request or answer */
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
        if (command == 26) error = join(data, n);
        if (command == 52) { if (ap.state != APART) event(16, 0, 3, 0, net[ap.net].address, 0, 0); apart(4); }
    }
    if (command == 1) put(answer, 2, bytes = 4);                        /* channel numbers are written as in 802.11ac chips */
    if (command == 217) { for (i = 0; i < sizeof(channels); ++i) put(answer + 4 + 4 * i, channels[i], 4); put(answer, i, 4); bytes = 4 + 4 * i; }
    put(head, command, 4); put(head + 4, bytes, 4); move(head + 8, p + 8, 4); head[8] |= error != 0; put(head + 12, error, 4);
    queue(0, head, 16, answer, bytes);
}
''' + s[b:]
sub('    clear(m.mac, 6); clear(m.mask, 16); clear(m.multi, 4);\n', '    clear(m.mac, 6); clear(m.mask, 16); clear(m.multi, 4); clear((UCHAR *)&ap, sizeof(ap));\n')
sub('    count.commands++; later();\n', '    count.commands++; later(); ap_later();\n')
sub('if (!(m.out[5] & 15)) request(m.out + m.out[7], n - m.out[7]); else say(SAY_CARD, 8, m.out[5], n); }',
    'send(m.out[5] & 15, m.out + m.out[7], n - m.out[7]); }')
sub('static void finished(void)\n', '''static void send(ULONG channel, const UCHAR *p, ULONG n)
{
    static ULONG given;
    if (!channel) { request(p, n); return; }
    if (channel != 2 || n < 4 || p[0] >> 4 != 2 || 4 + 4u * p[3] > n) { broken(BAD_FRAME, channel); return; }
    from_tablet(p + 4 + 4 * p[3], n - 4 - 4 * p[3]);
    if (++given % 4 == 0 && !m.frames) queue(2, 0, 0, 0, 0);            /* nothing to say, but more may be sent */
}
static void finished(void)
''')
# the card information needs the chip's crystal clock: there after power-on, later only as long as it is asked for (dhd_sdio.c: "Make sure ALP is available before trying to read CIS")
sub('    ULONG search, due, tag; BOOLEAN wanted[2];', '    BOOLEAN asleep;                                                     /* nobody asks for a clock */\n    ULONG search, due, tag; BOOLEAN wanted[2];')
sub('        return 0x1000 | m.card[at];\n    }\n', '''#ifndef MODEL_CLOCK_STAYS
        if (at >= 0x1000 && m.asleep) { count.blank++; return 0x10ff; }
#endif
        return 0x1000 | m.card[at];
    }
''')
sub('    if (write) m.f1[at] = value;\n', '    if (write) m.f1[at] = value;\n    if (at == 0x0e && write) { if (!(value & 0x1b) && !m.asleep) slept = milliseconds(); m.asleep = !(value & 0x1b); }\n')
sub('    return 0x1000 | (UCHAR)(m.f1[at] | (at == 0x0e ? 0xc0 : 0));        /* both clocks are always there */\n', """#ifdef MODEL_SLOW_CLOCK                                                 /* once switched off, the clocks stay away for so many milliseconds */
    if (at == 0x0e && slept && milliseconds() - slept < MODEL_SLOW_CLOCK) { count.late_clock++; return 0x1000 | m.f1[at]; }
#endif
    return 0x1000 | (UCHAR)(m.f1[at] | (at == 0x0e ? 0xc0 : 0));        /* else both clocks are there at once */
""")
sub('static ULONG direct(ULONG argument)\n{\n', 'static ULONG slept;\nstatic ULONG direct(ULONG argument)\n{\n')
sub('    count.size = sizeof(count); count.ticks = frequency();\n', '    count.size = sizeof(count); count.ticks = frequency(); aes_begin();\n')
sub('move(ie, wpa2, sizeof(wpa2)); ie += sizeof(wpa2); }', 'move(ie, wpa2, sizeof(wpa2)); if (MODEL_GROUP_TKIP) ie[7] = 2; ie += sizeof(wpa2); }')      # an older router: WPA2 with a TKIP group cipher
sub('/* what a search finds;', '#ifndef MODEL_GROUP_TKIP\n#define MODEL_GROUP_TKIP 0\n#endif\n/* what a search finds;')
O.write_text(s); print('written', len(s.splitlines()), 'lines')
