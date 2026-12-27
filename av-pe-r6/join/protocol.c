#include "protocol.h"

static const wchar_t alphabet[] = L"23456789ABCDEFGHJKLMNPQRSTUVWXYZ";
static const wchar_t prefix[] = L"MOCHA-";
_Static_assert(sizeof(alphabet) / sizeof(*alphabet) == 33, "unbiased five-bit symbols");

void burn(void *ptr, size_t n) {
    volatile uint8_t *p = ptr;
    while (n--) *p++ = 0;
}

void make_ticket(Ticket *t, const uint8_t seed[SEED_LEN]) {
    size_t i, k = 0;
    for (i=0; i<6; ++i) t->ssid[i] = prefix[i];
    for (i=0; i<10; ++i) t->ssid[6+i] = alphabet[seed[i] & 31];
    t->ssid[SSID_LEN] = 0;
    for (i=0; i<16; ++i) {
        if (i && i % 4 == 0) t->key[k++] = L'-';
        t->key[k++] = alphabet[seed[10+i] & 31];
    }
    t->key[k] = 0;
}

static int symbol(wchar_t c) {
    for (size_t i=0; alphabet[i]; ++i) if (c == alphabet[i]) return 1;
    return 0;
}

static int valid_ticket(const Ticket *t) {
    if (!t || t->ssid[SSID_LEN] || t->key[KEY_LEN]) return 0;
    for (size_t i=0; i<SSID_LEN; ++i)
        if (i<6 ? t->ssid[i] != prefix[i] : !symbol(t->ssid[i])) return 0;
    for (size_t i=0; i<KEY_LEN; ++i)
        if (i % 5 == 4 ? t->key[i] != L'-' : !symbol(t->key[i])) return 0;
    return 1;
}

int make_profile(wchar_t *xml, size_t cap, const Ticket *t) {
    if (!xml || !cap) return 0;
    xml[0] = 0;
    if (!valid_ticket(t)) return 0;
    /* Only the internally generated XML-safe alphabet enters this profile. */
    const wchar_t *parts[] = {
        L"<WLANProfile xmlns='http://www.microsoft.com/networking/WLAN/profile/v1'><name>",
        t->ssid, L"</name><SSIDConfig><SSID><name>", t->ssid,
        L"</name></SSID><nonBroadcast>false</nonBroadcast></SSIDConfig>"
        L"<connectionType>ESS</connectionType><connectionMode>manual</connectionMode>"
        L"<MSM><security><authEncryption><authentication>WPA2PSK</authentication>"
        L"<encryption>AES</encryption><useOneX>false</useOneX></authEncryption>"
        L"<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>",
        t->key, L"</keyMaterial></sharedKey></security></MSM></WLANProfile>"
    };
    size_t used = 0;
    for (size_t i=0; i<sizeof(parts)/sizeof(*parts); ++i) {
        for (const wchar_t *p=parts[i]; *p; ++p) {
            if (used == cap-1) { burn(xml, cap*sizeof(*xml)); return 0; }
            xml[used++] = *p;
        }
    }
    xml[used] = 0;
    return 1;
}

int ssid_matches(const uint8_t *bytes, size_t n, const Ticket *t) {
    if (!bytes || !t || n != SSID_LEN) return 0;
    for (size_t i=0; i<n; ++i) if (bytes[i] != t->ssid[i]) return 0;
    return 1;
}

static wchar_t upper(wchar_t c) { return c >= L'a' && c <= L'z' ? c-32 : c; }

int hardware_match(const wchar_t *list, size_t units, const wchar_t *want) {
    if (!list || !want || !*want || units < 2 || list[units-1] || list[units-2]) return -1;
    int hit = 0;
    for (size_t i=0; i<units-1;) {
        if (!list[i]) return (!i && units==2) ? 0 : -1;
        size_t n=0;
        while (want[n] && list[i] && upper(list[i]) == upper(want[n])) { ++n; ++i; }
        if (!want[n] && !list[i]) hit = 1;
        while (list[i]) ++i;
        ++i;
    }
    return hit;
}

static void hex(wchar_t *s, uint32_t v, unsigned int width) {
    const wchar_t digits[] = L"0123456789ABCDEF";
    while (width) { s[--width] = digits[v & 15]; v >>= 4; }
}

int guid_matches(const wchar_t *reg, size_t units, uint32_t a, uint16_t b,
                 uint16_t c, const uint8_t d[8]) {
    if (!reg || !d || units!=39 || reg[38]) return 0;
    unsigned int nonzero = a | b | c;
    wchar_t expected[] = L"{00000000-0000-0000-0000-000000000000}";
    hex(expected+1,a,8); hex(expected+10,b,4); hex(expected+15,c,4);
    for (size_t i=0; i<8; ++i) {
        hex(expected+(i<2 ? 20+2*i : 25+2*(i-2)), d[i], 2);
        nonzero |= d[i];
    }
    if (!nonzero) return 0;
    for (size_t i=0; i<38; ++i) if (upper(reg[i]) != expected[i]) return 0;
    return 1;
}
