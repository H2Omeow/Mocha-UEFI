/* wlanjoin: asks Windows' own WLAN service to join a made-up network, and prints everything the service says about it. QEMU guest only.
   Last letter of the command: g joins with the right password, b with a wrong one, o joins the open network, d leaves, s only tells. */
typedef unsigned short W; typedef unsigned int U; typedef unsigned char B;
#define IMPORT __declspec(dllimport)
IMPORT U WlanOpenHandle(U, void *, U *, void **); IMPORT U WlanEnumInterfaces(void *, void *, void *); IMPORT U WlanQueryInterface(void *, const void *, U, void *, U *, void *, void *);
IMPORT U WlanSetProfile(void *, const void *, U, const W *, const W *, int, void *, U *); IMPORT U WlanConnect(void *, const void *, const void *, void *); IMPORT U WlanDisconnect(void *, const void *, void *);
IMPORT U WlanRegisterNotification(void *, U, int, void *, void *, void *, U *); IMPORT U GetTickCount(void);
IMPORT W *GetCommandLineW(void); IMPORT void *GetStdHandle(U); IMPORT int WriteFile(void *, const void *, U, U *, void *); IMPORT void ExitProcess(U); IMPORT void Sleep(U);
typedef struct { B guid[16]; W text[256]; U state; } Interface;
typedef struct { U count, index; Interface at[1]; } Interfaces;
typedef struct { U source, code; B guid[16]; U bytes; B *data; } Told;
typedef struct { U mode; const W *profile; void *name, *points; U type, flags; } Ask;
typedef struct { U state, mode; W profile[256]; U length; B name[32]; U type; B address[8]; U phy, index, quality, rx, tx, secure, onex, auth, cipher; } Now;
_Static_assert(sizeof(Interface) == 532 && sizeof(Now) == 604, "as in wlanapi.h");
static char out[16384]; static volatile U n, ended, joined;
static void say(const char *s) { while (*s && n < sizeof(out)) out[n++] = *s++; }
static void number(U v) { char d[11]; U i = 10; d[10] = 0; do d[--i] = (char)('0' + v % 10); while (v /= 10); say(d + i); }
static void code(U v) { static const char x[] = "0123456789abcdef"; char d[11] = "0x"; U i; for (i = 0; i < 8; ++i) d[2 + i] = x[v >> (28 - 4 * i) & 15]; d[10] = 0; say(d); }
static void value(const char *s, U v) { say(s); number(v); }
static U at(const Told *t, U offset) { return t->bytes >= offset + 4 ? *(const U *)(t->data + offset) : 0xffffffff; }
static void heard(Told *t, void *unused)
{
    (void)unused;
    if (t->source != 8 && t->source != 16 && t->source != 32 && t->source != 4) return;
    value("TOLD t=", GetTickCount()); value(" source=", t->source); value(" code=", t->code); value(" bytes=", t->bytes);
    if (t->source == 8 && (t->code == 9 || t->code == 10 || t->code == 11 || t->code == 20 || t->code == 21)) { value(" reason=", at(t, 560)); value(" flags=", at(t, 564)); }
    if (t->source == 16 && t->bytes >= 580) value(" reason=", at(t, 576));
    say("\r\n");
    if (t->source == 8 && t->code == 10) { joined = !at(t, 560); ended = 1; }
}
static const W good[] = L"<?xml version=\"1.0\"?><WLANProfile xmlns=\"http://www.microsoft.com/networking/WLAN/profile/v1\"><name>made up</name><SSIDConfig><SSID><name>Mocha test 2.4</name></SSID></SSIDConfig>"
    L"<connectionType>ESS</connectionType><connectionMode>auto</connectionMode><MSM><security><authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption>"
    L"<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>mocha-test-only</keyMaterial></sharedKey></security></MSM></WLANProfile>",
bad[] = L"<?xml version=\"1.0\"?><WLANProfile xmlns=\"http://www.microsoft.com/networking/WLAN/profile/v1\"><name>made up wrong</name><SSIDConfig><SSID><name>Mocha test 2.4</name></SSID></SSIDConfig>"
    L"<connectionType>ESS</connectionType><connectionMode>manual</connectionMode><MSM><security><authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption>"
    L"<sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>another-password</keyMaterial></sharedKey></security></MSM></WLANProfile>",
open_[] = L"<?xml version=\"1.0\"?><WLANProfile xmlns=\"http://www.microsoft.com/networking/WLAN/profile/v1\"><name>made up open</name><SSIDConfig><SSID><name>Mocha test 5</name></SSID></SSIDConfig>"
    L"<connectionType>ESS</connectionType><connectionMode>manual</connectionMode><MSM><security><authEncryption><authentication>open</authentication><encryption>none</encryption><useOneX>false</useOneX></authEncryption></security></MSM></WLANProfile>";
void start(void)
{
    void *wlan = 0; U version = 0, i, wr, r, why = 0, kinds = 0; Interfaces *found = 0; const W *s = GetCommandLineW(); W what = 0; const void *guid;
    for (; *s; ++s) if (*s != ' ') what = *s;
    value("JOIN what=", what); value(" t=", GetTickCount()); say(" open="); code(WlanOpenHandle(2, 0, &version, &wlan)); say(" list="); code(r = WlanEnumInterfaces(wlan, 0, &found)); value(" interfaces=", r ? 0 : found->count);
    if (!r && found->count) {
        guid = found->at[0].guid; value(" state=", found->at[0].state); say(" listen="); code(WlanRegisterNotification(wlan, 0xffff, 0, (void *)heard, 0, 0, &kinds)); say("\r\n");
        if (what == 'g' || what == 'b' || what == 'o') {
            const W *xml = what == 'g' ? good : what == 'b' ? bad : open_; Ask ask = {0, what == 'g' ? L"made up" : what == 'b' ? L"made up wrong" : L"made up open", 0, 0, 1, 0};
            say("PROFILE set="); code(WlanSetProfile(wlan, guid, 0, xml, 0, 1, 0, &why)); value(" reason=", why); say("\r\n"); ended = 0;
            value("CONNECT t=", GetTickCount()); say(" asked="); code(WlanConnect(wlan, guid, &ask, 0)); say("\r\n");
            for (i = 0; i < 600 && !ended; ++i) Sleep(100);
            Sleep(1500);
        }
        if (what == 'd') { say("LEAVE asked="); code(WlanDisconnect(wlan, guid, 0)); say("\r\n"); Sleep(3000); }
        { Now *now = 0; say("NOW result="); code(r = WlanQueryInterface(wlan, guid, 7, 0, &i, &now, 0)); value(" ended=", ended); value(" joined=", joined);
          if (!r) { value(" state=", now->state); value(" secure=", now->secure); value(" auth=", now->auth); value(" cipher=", now->cipher); value(" phy=", now->phy); value(" quality=", now->quality); value(" rx=", now->rx); value(" tx=", now->tx); } }
    }
    say("\r\n"); WriteFile(GetStdHandle((U)-11), out, n, &wr, 0); ExitProcess(0);
}
