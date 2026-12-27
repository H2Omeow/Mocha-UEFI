/* wlanlook: what Windows' own WLAN service sees through function 1. QEMU guest only.
   Prints whether the service takes the radio for on (1) or off (2), by software and by a switch on the computer, asks for a
   search, waits, and prints every network and every access point the service knows.
   wlanlook off, wlanlook on: switches the radio by software, as a user does in the settings, and nothing else. */
typedef unsigned short W; typedef unsigned int U; typedef unsigned char B;
#define IMPORT __declspec(dllimport)
IMPORT U WlanOpenHandle(U, void *, U *, void **); IMPORT U WlanEnumInterfaces(void *, void *, void *); IMPORT U WlanScan(void *, const void *, void *, void *, void *);
IMPORT U WlanGetAvailableNetworkList(void *, const void *, U, void *, void *); IMPORT U WlanGetNetworkBssList(void *, const void *, void *, U, int, void *, void *);
IMPORT U WlanQueryInterface(void *, const void *, U, void *, U *, void *, void *); IMPORT U WlanSetInterface(void *, const void *, U, U, const void *, void *);
IMPORT W *GetCommandLineW(void); IMPORT void *GetStdHandle(U); IMPORT int WriteFile(void *, const void *, U, U *, void *); IMPORT void ExitProcess(U); IMPORT void Sleep(U);
typedef struct { U length; B name[32]; } Name;
typedef struct { B guid[16]; W text[256]; U state; } Interface;
typedef struct { U count, index; Interface at[1]; } Interfaces;
typedef struct { W profile[256]; Name ssid; U type, points, connectable, reason, phys, phy[8], more, quality, secure, auth, cipher, flags, reserved; } Network;
typedef struct { U count, index; Network at[1]; } Networks;
typedef struct { Name ssid; U phy; B address[8]; U type, kind; int dbm; U quality; B allowed, pad; W beacon; unsigned long long time, host; W capability, pad2; U khz, rates; W rate[126]; U offset, size; } Point;
typedef struct { U bytes, count; Point at[1]; } Points;
typedef struct { U phy, software, hardware; } Radio;                   /* wlan_intf_opcode_radio_state is 4 */
typedef struct { U count; Radio at[64]; } Radios;
_Static_assert(sizeof(Interface) == 532 && sizeof(Network) == 628 && sizeof(Point) == 360, "as in wlanapi.h");
static char out[8192]; static U n;
static void say(const char *s) { while (*s && n < sizeof(out)) out[n++] = *s++; }
static void number(U v) { char d[11]; U i = 10; d[10] = 0; do d[--i] = (char)('0' + v % 10); while (v /= 10); say(d + i); }
static void code(U v) { static const char x[] = "0123456789abcdef"; char d[11] = "0x"; U i; for (i = 0; i < 8; ++i) d[2 + i] = x[v >> (28 - 4 * i) & 15]; d[10] = 0; say(d); }
static void name(const Name *s) { U i; for (i = 0; i < s->length && i < 32 && n < sizeof(out); ++i) out[n++] = s->name[i] == ' ' ? '_' : (char)s->name[i]; }
static void value(const char *s, U v) { say(s); number(v); }
static int told(char c) { const W *s = GetCommandLineW(); W last = 0; for (; *s; ++s) if (*s != ' ') last = *s; return last == (W)c; }  /* the last letter of the command */
void start(void)
{
    void *wlan = 0; U version = 0, i, wr, r; Interfaces *found = 0; Networks *nets = 0; Points *points = 0;
    say("WLAN open="); code(WlanOpenHandle(2, 0, &version, &wlan)); say(" list="); code(r = WlanEnumInterfaces(wlan, 0, &found));
    value(" interfaces=", r ? 0 : found->count); say("\r\n");
    if (!r && found->count && (told('f') || told('n'))) {
        U on = told('n') ? 1 : 2, bad = 0; Radios *now = 0;
        n = 0; say("AGAIN radio="); say(on == 1 ? "on" : "off"); say(" known="); code(r = WlanQueryInterface(wlan, found->at[0].guid, 4, 0, &i, &now, 0));
        for (i = 0; !r && i < now->count && i < 64; ++i) { Radio x; x.phy = now->at[i].phy; x.software = on; x.hardware = now->at[i].hardware; bad |= WlanSetInterface(wlan, found->at[0].guid, 4, sizeof(x), &x, 0); }
        say(" set="); code(bad); say("\r\n");
    } else if (!r && found->count) {
        Radios *now = 0;
        say("RADIO result="); code(r = WlanQueryInterface(wlan, found->at[0].guid, 4, 0, &i, &now, 0));
        for (i = 0; !r && i < now->count && i < 64; ++i) { value(" phy", now->at[i].phy); value("=", now->at[i].software); value("/", now->at[i].hardware); }
        say("\r\n");
        value("SEARCH state=", found->at[0].state); say(" asked="); code(WlanScan(wlan, found->at[0].guid, 0, 0, 0)); say("\r\n"); Sleep(8000);
        say("NETWORKS result="); code(r = WlanGetAvailableNetworkList(wlan, found->at[0].guid, 0, 0, &nets)); say("\r\n");
        for (i = 0; !r && i < nets->count; ++i) {
            const Network *x = &nets->at[i];
            say("NET name="); name(&x->ssid); value(" quality=", x->quality); value(" secure=", x->secure); value(" auth=", x->auth); value(" cipher=", x->cipher);
            value(" points=", x->points); value(" connectable=", x->connectable); say("\r\n");
        }
        say("POINTS result="); code(r = WlanGetNetworkBssList(wlan, found->at[0].guid, 0, 3, 0, 0, &points)); say("\r\n");
        for (i = 0; !r && i < points->count; ++i) {
            const Point *x = &points->at[i];
            say("POINT name="); name(&x->ssid); value(" khz=", x->khz); value(" dbm=-", (U)-x->dbm); value(" beacon=", x->beacon); say(" capability="); code(x->capability);
            value(" elements=", x->size); say("\r\n");
        }
    }
    WriteFile(GetStdHandle((U)-11), out, n, &wr, 0); ExitProcess(0);
}
