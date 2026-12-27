/* An access point for the made-up chip, included by chip_model.c: WPA2-Personal with CCMP, WPA/WPA2 mixed mode (MODEL_GROUP_TKIP), or open, and behind it a small
 * network 192.168.49.0/24 whose only other member, .1, lends addresses (DHCP) and answers ARP, ping and name queries.
 * After IEEE 802.11i, RFC 3394, 2131 and 792. AP_PMK: the key made of the made-up password and the network's name. */
enum { APART, JOINING, FIRST, ASKED, THIRD, TOGETHER };
enum { AP_JOIN = 1, AP_ANSWER, AP_FIRST, AP_SECOND, AP_THIRD, AP_FOURTH, AP_PAIR_KEY, AP_GROUP_KEY, AP_DATA, AP_LEASE, AP_PING, AP_LEFT, AP_REFUSED, AP_EARLY, AP_GAVE_UP, AP_LOOKS, AP_FOUND };
/* what the tablet has to ask for, and what the network offers */
#if MODEL_GROUP_TKIP
enum { GROUP = 2, GROUP_BYTES = 32, WSEC = 6 };
static const UCHAR offer[] = {48, 24, 1, 0, 0, 0x0f, 0xac, 2, 2, 0, 0, 0x0f, 0xac, 2, 0, 0x0f, 0xac, 4, 1, 0, 0, 0x0f, 0xac, 2, 0, 0,
                              221, 26, 0, 0x50, 0xf2, 1, 1, 0, 0, 0x50, 0xf2, 2, 2, 0, 0, 0x50, 0xf2, 2, 0, 0x50, 0xf2, 4, 1, 0, 0, 0x50, 0xf2, 2};
#else
enum { GROUP = 4, GROUP_BYTES = 16, WSEC = 4 };
static const UCHAR offer[] = {48, 20, 1, 0, 0, 0x0f, 0xac, 4, 1, 0, 0, 0x0f, 0xac, 4, 1, 0, 0, 0x0f, 0xac, 2, 0, 0};
#endif
static const UCHAR wpa2[22] = {48, 20, 1, 0, 0, 0x0f, 0xac, GROUP, 1, 0, 0, 0x0f, 0xac, 4, 1, 0, 0, 0x0f, 0xac, 2, 0, 0}, rates[] = {1, 8, 0x82, 0x84, 0x8b, 0x96, 0x0c, 0x12, 0x18, 0x24},
    pmk[32] = AP_PMK, everybody[6] = {255, 255, 255, 255, 255, 255}, server[4] = {192, 168, 49, 1}, lent[4] = {192, 168, 49, 50}, gateway[6] = {2, 0x4d, 0x4f, 0x43, 0x48, 0xfe}, sequence[6] = {0x57, 0x1c, 3, 0, 0, 0};
static struct {
    ULONG state, due, tries, net, result, auth, wsec, wpa_auth, elements, restrict_plain, eapol_plain, data;
    ULONG look, looks; UCHAR six[16]; BOOLEAN knows_six;
    UCHAR element[64], anonce[32], snonce[32], key[48], group[GROUP_BYTES], counter; BOOLEAN pair, grouped;
} ap;
static UCHAR sbox[256], packet[1536];

static ULONG be(const UCHAR *p, ULONG n) { ULONG v = 0; while (n--) v = v << 8 | *p++; return v; }
static void big(UCHAR *p, ULONG v, ULONG n) { while (n--) { p[n] = (UCHAR)v; v >>= 8; } }
static BOOLEAN same(const UCHAR *a, const UCHAR *b, ULONG n) { while (n--) if (*a++ != *b++) return FALSE; return TRUE; }
static void told(ULONG what, ULONG a, ULONG b) { say(SAY_AP, what, a, b); }

/* ---- SHA-1, HMAC, AES-128 ---- */
typedef struct { ULONG h[5], bytes; UCHAR block[64]; } Sha;
static ULONG roll(ULONG v, ULONG n) { return v << n | v >> (32 - n); }
static void sha_block(Sha *s)
{
    ULONG w[80], v[5], i, t;
    for (i = 0; i < 16; ++i) w[i] = be(s->block + 4 * i, 4);
    for (; i < 80; ++i) w[i] = roll(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
    for (i = 0; i < 5; ++i) v[i] = s->h[i];
    for (i = 0; i < 80; ++i) {
        t = i < 20 ? ((v[1] & v[2]) | (~v[1] & v[3])) + 0x5a827999u : i < 40 ? (v[1] ^ v[2] ^ v[3]) + 0x6ed9eba1u :
            i < 60 ? ((v[1] & v[2]) | (v[1] & v[3]) | (v[2] & v[3])) + 0x8f1bbcdcu : (v[1] ^ v[2] ^ v[3]) + 0xca62c1d6u;
        t += roll(v[0], 5) + v[4] + w[i]; v[4] = v[3]; v[3] = v[2]; v[2] = roll(v[1], 30); v[1] = v[0]; v[0] = t;
    }
    for (i = 0; i < 5; ++i) s->h[i] += v[i];
}
static void sha_add(Sha *s, const UCHAR *p, ULONG n) { while (n--) { s->block[s->bytes++ % 64] = *p++; if (!(s->bytes % 64)) sha_block(s); } }
static void sha_begin(Sha *s) { s->bytes = 0; s->h[0] = 0x67452301; s->h[1] = 0xefcdab89; s->h[2] = 0x98badcfe; s->h[3] = 0x10325476; s->h[4] = 0xc3d2e1f0; }
static void sha_end(Sha *s, UCHAR out[20])
{
    UCHAR length[8], fill = 0x80; ULONG i;
    clear(length, 8); big(length + 4, s->bytes * 8, 4); sha_add(s, &fill, 1); fill = 0;
    while (s->bytes % 64 != 56) sha_add(s, &fill, 1);
    sha_add(s, length, 8);
    for (i = 0; i < 5; ++i) big(out + 4 * i, s->h[i], 4);
}
static void hmac(const UCHAR *key, ULONG k, const UCHAR *p, ULONG n, UCHAR out[20])
{
    Sha s; UCHAR pad[64]; ULONG i;
    for (i = 0; i < 64; ++i) pad[i] = (UCHAR)((i < k ? key[i] : 0) ^ 0x36);
    sha_begin(&s); sha_add(&s, pad, 64); sha_add(&s, p, n); sha_end(&s, out);
    for (i = 0; i < 64; ++i) pad[i] ^= 0x36 ^ 0x5c;
    sha_begin(&s); sha_add(&s, pad, 64); sha_add(&s, out, 20); sha_end(&s, out);
}
static UCHAR twice(UCHAR v) { return (UCHAR)(v << 1 ^ (v & 0x80 ? 0x1b : 0)); }
static void aes_begin(void)             /* the substitution table from its definition */
{
    UCHAR p = 1, q = 1;
    do {
        p = (UCHAR)(p ^ twice(p)); q = (UCHAR)(q ^ q << 1); q = (UCHAR)(q ^ q << 2); q = (UCHAR)(q ^ q << 4); if (q & 0x80) q ^= 9;
        sbox[p] = (UCHAR)(q ^ (q << 1 | q >> 7) ^ (q << 2 | q >> 6) ^ (q << 3 | q >> 5) ^ (q << 4 | q >> 4) ^ 0x63);
    } while (p != 1);
    sbox[0] = 0x63;
}
static void aes(const UCHAR key[16], UCHAR b[16])
{
    UCHAR k[16], t[16], round = 1; ULONG i, r;
    move(k, key, 16);
    for (i = 0; i < 16; ++i) b[i] ^= k[i];
    for (r = 1; r <= 10; ++r) {
        for (i = 0; i < 16; ++i) t[i] = sbox[b[5 * i % 16]];
        for (i = 0; i < 16; ++i) { ULONG c = i & ~3u; b[i] = r == 10 ? t[i] : (UCHAR)(twice(t[i]) ^ twice(t[c | ((i + 1) & 3)]) ^ t[c | ((i + 1) & 3)] ^ t[c | ((i + 2) & 3)] ^ t[c | ((i + 3) & 3)]); }
        for (i = 0; i < 4; ++i) k[i] ^= sbox[k[12 + (i + 1) % 4]];
        k[0] ^= round; round = twice(round);
        for (i = 4; i < 16; ++i) k[i] ^= k[i - 4];
        for (i = 0; i < 16; ++i) b[i] ^= k[i];
    }
}
static void wrap(const UCHAR key[16], UCHAR *p, ULONG n)      /* RFC 3394; n bytes at p + 8 become n + 8 bytes at p */
{
    UCHAR b[16]; ULONG i, j, step = 0;
    for (i = 0; i < 8; ++i) p[i] = 0xa6;
    for (j = 0; j < 6; ++j) for (i = 8; i <= n; i += 8) {
        move(b, p, 8); move(b + 8, p + i, 8); aes(key, b); move(p, b, 8); move(p + i, b + 8, 8); p[7] ^= (UCHAR)++step;
    }
}

/* ---- frames to the tablet ---- */
static void event(ULONG kind, ULONG status, ULONG reason, ULONG flags, const UCHAR *peer, const UCHAR *data, ULONG bytes)      /* only if the driver asked for it */
{
    UCHAR head[76], *p = head + 4;      /* BDC header, then an Ethernet frame of Broadcom's own type */
    if (!(m.mask[kind / 8] >> kind % 8 & 1)) return;
    clear(head, sizeof(head)); head[0] = 0x20; move(p, m.mac, 6); move(p + 6, m.mac, 6); move(p + 48, peer, 6);
    p[12] = 0x88; p[13] = 0x6c; p[14] = 0x80; p[15] = 1; big(p + 16, 54 + bytes, 2); p[20] = 0x10; p[21] = 0x18; p[23] = 1; p[25] = 2;
    big(p + 26, flags, 2); big(p + 28, kind, 4); big(p + 32, status, 4); big(p + 36, reason, 4); big(p + 44, bytes, 4);
    queue(1, head, sizeof(head), data, bytes);
}
static void to_tablet(const UCHAR *to, const UCHAR *from, ULONG type, const UCHAR *data, ULONG bytes)
{
    UCHAR head[18]; clear(head, 4); head[0] = 0x20; move(head + 4, to, 6); move(head + 10, from, 6); big(head + 16, type, 2);
    queue(2, head, 18, data, bytes);
}
static void apart(ULONG why)
{
    if (ap.state != APART) told(AP_LEFT, ap.state, why);
    ap.state = APART; ap.pair = ap.grouped = FALSE; clear(ap.key, 48);
}
/* ---- the four messages ---- */
static void key_message(ULONG info, const UCHAR *nonce, const UCHAR *data, ULONG n)
{
    UCHAR *p = packet, code[20];
    clear(p, 99 + n); p[0] = 2; p[1] = 3; big(p + 2, 95 + n, 2); p[4] = 2; big(p + 5, info, 2); p[8] = 16; p[16] = ++ap.counter;
    if (info & 0x1000) move(p + 65, sequence, 6);         /* how far the numbering of the frames to everybody has come, lowest byte first */
    move(p + 17, nonce, 32); big(p + 97, n, 2); move(p + 99, data, n);
    if (info & 0x100) { hmac(ap.key, 16, p, 99 + n, code); move(p + 81, code, 16); }
    to_tablet(m.mac, net[ap.net].address, 0x888e, p, 99 + n);
}
static void third(void)                 /* our own elements and the group key, wrapped */
{
    static const UCHAR kde[] = {0xdd, 6 + GROUP_BYTES, 0, 0x0f, 0xac, 1, 1, 0}; UCHAR data[96]; ULONG n = offer[1] + 2u, all = (n + 8 + GROUP_BYTES + 7) & ~7u;
    clear(data, sizeof(data)); move(data + 8, offer, n); move(data + 8 + n, kde, 8); move(data + 16 + n, ap.group, GROUP_BYTES);
    if (n + 8 + GROUP_BYTES < all) data[16 + n + GROUP_BYTES] = 0xdd;           /* padding */
    wrap(ap.key + 16, data, all); key_message(0x13ca, ap.anonce, data, all + 8); told(AP_THIRD, ap.counter, 0);
}
static void derive(void)
{
    UCHAR seed[100], out[20]; const UCHAR *a = net[ap.net].address, *b = m.mac, *x = ap.anonce, *y = ap.snonce, *t; ULONG i;
    static const char label[] = "Pairwise key expansion";
    clear(seed, 100); for (i = 0; label[i]; ++i) seed[i] = (UCHAR)label[i];
    for (i = 0; i < 5 && a[i] == b[i]; ++i) ;
    if (a[i] > b[i]) { t = a; a = b; b = t; }
    for (i = 0; i < 31 && x[i] == y[i]; ++i) ;
    if (x[i] > y[i]) { t = x; x = y; y = t; }
    move(seed + 23, a, 6); move(seed + 29, b, 6); move(seed + 35, x, 32); move(seed + 67, y, 32);
    for (i = 0; i < 3; ++i) { seed[99] = (UCHAR)i; hmac(pmk, 32, seed, 100, out); move(ap.key + 20 * i, out, i < 2 ? 20 : 8); }
}
static void from_supplicant(const UCHAR *p, ULONG n)
{
    ULONG info = n < 99 ? 0 : be(p + 5, 2), data = n < 99 ? 0 : be(p + 97, 2); UCHAR code[20], was[16]; BOOLEAN good;
    if (n < 99 || p[1] != 3 || p[4] != 2 || be(p + 2, 2) + 4 > n || 99 + data > n || n > sizeof(packet)) { broken(BAD_FRAME, n); return; }
    n = be(p + 2, 2) + 4;               /* Ethernet may have padded it */
    if (ap.state != ASKED && ap.state != THIRD) return;
    if (p[16] != ap.counter) return;    /* an answer to an earlier try */
    if (ap.pair) { count.early++; told(AP_EARLY, 0x888e, n); return; }          /* enciphered with a key the access point does not use yet: it cannot read it */
    if (ap.state == ASKED) { move(ap.snonce, p + 17, 32); derive(); }
    move(packet, p, n); move(was, packet + 81, 16); clear(packet + 81, 16); hmac(ap.key, 16, packet, n, code); good = same(code, was, 16);
    told(ap.state == ASKED ? AP_SECOND : AP_FOURTH, info, good);
    if (!good) { count.wrong_code++; return; }          /* another password: the access point says nothing */
    if (ap.state == ASKED) {
        if ((info & 0x3f8) != 0x108 || data != ap.elements || !same(p + 99, ap.element, data)) { broken(OTHER_ELEMENTS, info << 16 | data); return; }
        third(); ap.state = THIRD; ap.tries = 0; ap.due = milliseconds() + 3000;
    } else { ap.state = TOGETHER; count.handshakes++; }
}
static void set_key(const UCHAR *p, ULONG n)            /* wsec_key: 164 bytes as in the public wlioctl.h */
{
    static const UCHAR none[6] = {0}; BOOLEAN one = n == 164 && !same(p + 156, none, 6);
    if (n != 164 || le(p, 4) > 3) { broken(BAD_FRAME, n); return; }
    if (!le(p + 4, 4)) { if (one) ap.pair = FALSE; else ap.grouped = FALSE; return; }
    if (le(p + 4, 4) != (one ? 16u : (ULONG)GROUP_BYTES) || le(p + 112, 4) != (one ? 4u : (ULONG)GROUP) || !same(p + 8, one ? ap.key + 32 : ap.group, one ? 16 : GROUP_BYTES) ||
        (one ? !same(p + 156, net[ap.net].address, 6) : le(p, 4) != 1 || !(le(p + 116, 4) & 2))) { broken(OTHER_KEY, one << 8 | le(p, 4)); return; }
    if (!one && (le(p + 132, 4) != 1 || le(p + 140, 4) != le(sequence + 2, 4) || le(p + 144, 2) != le(sequence, 2))) { broken(OTHER_KEY, le(p + 140, 4)); return; }
    if (one) ap.pair = TRUE; else ap.grouped = TRUE;
    count.keys++; told(one ? AP_PAIR_KEY : AP_GROUP_KEY, le(p, 4), le(p + 132, 4));
}
/* ---- joining ---- */
static ULONG join(const UCHAR *p, ULONG n)              /* ioctl 26; the firmware's error */
{
    ULONG i, k, length = n < 42 ? 99 : le(p, 4); BOOLEAN open;
    if (length > 32) { broken(BAD_FRAME, n); return (ULONG)-14; }
    apart(1); if (!length) return 0;
    count.joins++; ap.result = 3; ap.net = 0;           /* 3: no such network */
    for (i = 0; i < 2; ++i) {
        for (k = 0; k < length && net[i].name[k] == p[4 + k]; ++k) ;
        if (k == length && !net[i].name[k] && (same(p + 36, everybody, 6) || same(p + 36, net[i].address, 6)) &&
            (n < 50 || le(p + 44, 4) != 1 || le(p + 48, 2) == (net[i].channel > 14 ? 0xd000u : 0x1000u) + net[i].channel)) {
            open = net[i].open; ap.net = i;
            ap.result = ap.auth || ap.wsec != (open ? 0u : (ULONG)WSEC) || ap.wpa_auth != (open ? 0u : 0x80u) || ap.elements != (open ? 0u : 22u) || (!open && !same(ap.element, wpa2, 20)) ? 1 : 0;
        }
    }
    told(AP_JOIN, ap.net, ap.result); ap.state = JOINING; ap.due = milliseconds() + 100; return 0;
}
/* The variable "join", 68 bytes and a channel as in the public wlioctl.h and wl_cfg80211_connect(). */
static ULONG join_there(const UCHAR *p, ULONG n)
{
    UCHAR old[50]; ULONG one = n < 68 ? 9 : le(p + 64, 4);
    if (n != 68 + 2 * one || one > 1 || le(p + 62, 2) || p[36] != 255 || le(p + 40, 4) != (one ? 16u : ~0u) || le(p + 44, 4) != (one ? 320u : ~0u) ||
        le(p + 48, 4) != (one ? 400u : ~0u) || le(p + 52, 4) != ~0u) { broken(BAD_FRAME, n); return (ULONG)-14; }
#ifdef MODEL_NO_JOIN                                                     /* a firmware without this variable */
    return (ULONG)-23;
#endif
    move(old, p, 36); move(old + 36, p + 56, n - 56); return join(old, n - 20);
}
static void look_for_tablet(void);
static void ap_later(void)
{
    ULONG i; const UCHAR *peer = net[ap.net].address;
    if (ap.state == TOGETHER && ap.looks && milliseconds() - ap.look <= 0x7fffffff) { ap.looks--; ap.look += 2000; look_for_tablet(); }
    if (ap.state == APART || ap.state == TOGETHER || milliseconds() - ap.due > 0x7fffffff) return;
    switch (ap.state) {
    case JOINING:
#ifdef MODEL_LINK_ONLY                                                  /* a firmware that tells success by the link event alone */
        if (ap.result)
#endif
        event(0, ap.result, 0, 0, peer, 0, 0);
        if (ap.result) { apart(2); return; }
        event(16, 0, 0, 1, peer, 0, 0); told(AP_ANSWER, 0, 0); ap.tries = 0; ap.due = milliseconds() + 50;
        ap.state = net[ap.net].open ? TOGETHER : FIRST; return;
    case FIRST: case ASKED:
        if (ap.tries++ == 4) { told(AP_GAVE_UP, 1, 15); event(6, 0, 15, 0, peer, 0, 0); apart(3); return; }
        for (i = 0; i < 32; ++i) ap.anonce[i] = (UCHAR)(ticks() >> (i % 24)) ^ (UCHAR)(i * 37 + count.joins);
        for (i = 0; i < GROUP_BYTES; ++i) ap.group[i] = (UCHAR)(i * 11 + 0x5a) ^ (UCHAR)count.joins;
        key_message(0x008a, ap.anonce, 0, 0); told(AP_FIRST, ap.counter, 0); ap.state = ASKED; ap.due = milliseconds() + 3000; return;
    case THIRD:
        if (ap.tries++ == 4) { told(AP_GAVE_UP, 3, 15); event(6, 0, 15, 0, peer, 0, 0); apart(3); return; }
        third(); ap.due = milliseconds() + 3000; return;
    }
}
/* ---- the network behind it ---- */
static ULONG sum(const UCHAR *p, ULONG n, ULONG v) { ULONG i; for (i = 0; i < n; ++i) v += i & 1 ? p[i] : (ULONG)p[i] << 8; while (v >> 16) v = (v & 0xffff) + (v >> 16); return v; }
static void ip(const UCHAR *mac, const UCHAR *to, ULONG protocol, ULONG n)      /* n bytes at packet + 20 */
{
    UCHAR *p = packet; clear(p, 20); p[0] = 0x45; big(p + 2, 20 + n, 2); p[8] = 64; p[9] = (UCHAR)protocol; move(p + 12, server, 4); move(p + 16, to, 4);
    big(p + 10, ~sum(p, 20, 0), 2); to_tablet(mac, gateway, 0x800, p, 20 + n);
}
static void look_for_tablet(void)                      /* as a router does: by broadcast for IPv4, by multicast for IPv6 */
{
    UCHAR a[28], *p = packet, to[6] = {0x33, 0x33, 0xff}; ULONG v;
    clear(a, 28); a[1] = 1; a[2] = 8; a[4] = 6; a[5] = 4; a[7] = 1; move(a + 8, gateway, 6); move(a + 14, server, 4); move(a + 24, lent, 4);
    to_tablet(everybody, gateway, 0x806, a, 28); count.looked4++; told(AP_LOOKS, 4, count.found4);
    if (!ap.knows_six) return;
    move(to + 3, ap.six + 13, 3); clear(p, 72); p[0] = 0x60; p[5] = 32; p[6] = 58; p[7] = 255; p[8] = 0xfe; p[9] = 0x80; p[23] = 1;
    p[24] = 0xff; p[25] = 2; p[35] = 1; p[36] = 0xff; move(p + 37, ap.six + 13, 3); p[40] = 135; move(p + 48, ap.six, 16); p[64] = p[65] = 1; move(p + 66, gateway, 6);
    v = sum(p + 8, 32, 32 + 58); big(p + 42, ~sum(p + 40, 32, v), 2); to_tablet(to, gateway, 0x86dd, p, 72); count.looked6++; told(AP_LOOKS, 6, count.found6);
}
static void lend(const UCHAR *q, ULONG n)               /* a BOOTP request with DHCP options */
{
    static const UCHAR options[] = {54, 4, 192, 168, 49, 1, 51, 4, 0, 0, 14, 16, 1, 4, 255, 255, 255, 0, 3, 4, 192, 168, 49, 1, 6, 4, 192, 168, 49, 1, 255};
    ULONG at = 240, kind = 0; UCHAR *p = packet + 20; BOOLEAN all = n > 11 && q[10] & 0x80;
    if (n < 244 || q[0] != 1 || be(q + 236, 4) != 0x63825363) return;
    while (at + 2 < n && q[at] != 255) { if (!q[at]) { ++at; continue; } if (q[at] == 53) kind = q[at + 2]; at += 2u + q[at + 1]; }
    if (kind != 1 && kind != 3) return;
    clear(p, 308); big(p, 67, 2); big(p + 2, 68, 2); big(p + 4, 308, 2); p += 8;
    p[0] = 2; p[1] = 1; p[2] = 6; move(p + 4, q + 4, 4); move(p + 10, q + 10, 2); move(p + 16, lent, 4); move(p + 20, server, 4); move(p + 28, q + 28, 16);
    move(p + 236, q + 236, 4); p[240] = 53; p[241] = 1; p[242] = kind == 1 ? 2 : 5; move(p + 243, options, sizeof(options));
    if (kind == 3) { count.leases++; ap.look = milliseconds() + 2000; ap.looks = 5; }
    told(AP_LEASE, kind, all); ip(all ? everybody : q + 28, all ? everybody : lent, 17, 308);
}
static void from_tablet(const UCHAR *f, ULONG n)        /* an Ethernet frame */
{
    ULONG type = n < 14 ? 0 : be(f + 12, 2), head, length; const UCHAR *p = f + 14, *q; UCHAR *a = packet;
    if (n < 14 || !same(f + 6, m.mac, 6)) { broken(BAD_FRAME, n); return; }
    if (ap.state < FIRST) { broken(NOT_JOINED, type); return; }
    if (type == 0x888e) { from_supplicant(p, n - 14); return; }
    if (ap.state != TOGETHER || (!net[ap.net].open && !ap.pair)) { count.early++; told(AP_EARLY, type, n); return; }
    if (ap.data++ < 48) told(AP_DATA, type << 16 | (type == 0x800 && n > 23 ? f[23] : 0), n);
    count.sent++; n -= 14;
    if (type == 0x806 && n >= 28 && be(p + 6, 2) == 1 && same(p + 24, server, 4)) {
        move(a, p, 6); big(a + 6, 2, 2); move(a + 8, gateway, 6); move(a + 14, server, 4); move(a + 18, p + 8, 10); to_tablet(f + 6, gateway, type, a, 28); count.arps++; return;
    }
    if (type == 0x806 && n >= 28 && be(p + 6, 2) == 2 && same(p + 14, lent, 4)) { count.found4++; told(AP_FOUND, 4, 0); return; }
    if (type == 0x86dd && n >= 64 && p[6] == 58 && p[40] == 135 && p[48] == 0xfe && !be(p + 8, 4)) { move(ap.six, p + 48, 16); ap.knows_six = TRUE; return; }     /* it asks whether its own address is taken */
    if (type == 0x86dd && n >= 64 && p[6] == 58 && p[40] == 136 && same(p + 48, ap.six, 16) && same(f, gateway, 6)) { count.found6++; told(AP_FOUND, 6, 0); return; }
    if (type != 0x800 || n < 28) return;
    head = 4u * (p[0] & 15); length = be(p + 2, 2); if (length > n || length < head + 8 || length > 1500) return;
    q = p + head; n = length - head;
    if (p[9] == 17 && be(q + 2, 2) == 67) { lend(q + 8, n - 8); return; }
    if (!same(p + 16, server, 4)) return;
    if (p[9] == 1 && q[0] == 8) {
        move(a + 20, q, n); a[20] = 0; a[22] = a[23] = 0; big(a + 22, ~sum(a + 20, n, 0), 2); ip(f + 6, p + 12, 1, n); count.pings++; told(AP_PING, n, 0); return;
    }
    if (p[9] == 17 && be(q + 2, 2) == 53 && n >= 20) {   /* no such name */
        move(a + 20, q, n); move(a + 20, q + 2, 2); move(a + 22, q, 2); a[26] = a[27] = 0; a[30] = 0x81; a[31] = 0x83; ip(f + 6, p + 12, 17, n); count.names++;
    }
}
