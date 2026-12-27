#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "verdict.h"

#define WIFI_OK "WIFI PASS: board AP scan + verified local gateway echo (TX/RX)"
#define SPK_OK "SPK_RESULT rc=0 status=PASS_PHYSICAL"
static unsigned tested;
static void expect(int condition, const char *name) {
    if (!condition) { fprintf(stderr, "failed: %s\n", name); exit(1); }
    ++tested;
}
static void tail(const char *data, unsigned bytes, int clipped, unsigned cap, const char *expected) {
    char out[256] = {1, 0};
    int ok = tail_line(data, bytes, clipped, out, cap);
    expect(expected ? ok && !strcmp(out,expected) : !ok, "terminal record");
}
#define T(s,clipped,cap,expected) tail(s,sizeof(s)-1,clipped,cap,expected)
int main(void) {
    static const struct { int speaker; unsigned code; const char *line; enum av_state result; } cases[] = {
        {0,0,WIFI_OK,AV_PASS},{0,1,WIFI_OK,AV_UNTESTABLE},{0,2,WIFI_OK,AV_UNTESTABLE},
        {0,0,"WIFI PASS: ",AV_UNTESTABLE},{0,0,"WIFI PASS: cached",AV_UNTESTABLE},
        {0,0,WIFI_OK " (simulated)",AV_UNTESTABLE},{0,0," " WIFI_OK,AV_UNTESTABLE},
        {0,1,"WIFI FAIL: no verified gateway reply",AV_FAIL},{0,0,"WIFI FAIL: no route",AV_UNTESTABLE},
        {0,2,"WIFI UNTESTABLE: no WLAN interface",AV_UNTESTABLE},{0,0,SPK_OK,AV_UNTESTABLE},
        {1,0,SPK_OK,AV_PASS},{1,1,SPK_OK,AV_UNTESTABLE},{1,16,SPK_OK,AV_UNTESTABLE},
        {1,11,"SPK_RESULT rc=11 status=TARGET_NOT_READY",AV_FAIL},
        {1,15,"SPK_RESULT rc=15 status=PLAYBACK_FAILED",AV_FAIL},
        {1,16,"SPK_RESULT rc=16 status=NOT_CONFIRMED",AV_UNTESTABLE},
        {1,12,"SPK_RESULT rc=12 status=STACK_UNAVAILABLE",AV_UNTESTABLE},
        {1,13,"SPK_RESULT rc=13 status=NO_BOUND_ENDPOINT",AV_UNTESTABLE},
        {1,0,WIFI_OK,AV_UNTESTABLE},{1,0,SPK_OK " ",AV_UNTESTABLE}
    };
    for (unsigned i=0;i<sizeof(cases)/sizeof(*cases);++i)
        expect(classify(cases[i].speaker,cases[i].code,cases[i].line)==cases[i].result,cases[i].line);
    T(WIFI_OK "\r\n",0,256,WIFI_OK); T("old log\r\n" SPK_OK "\n",1,256,SPK_OK);
    T(WIFI_OK "\nnew failure\r\n",0,256,"new failure"); T(SPK_OK "\n",1,256,NULL);
    T(SPK_OK,0,256,NULL); T(SPK_OK "\r",0,256,NULL); T(SPK_OK "\n\n",0,256,NULL);
    T("",0,256,NULL); T("\r\n",0,256,NULL); T("abc\r\r\n",0,256,NULL);
    T("a\0b\n",0,256,NULL); T("a\tb\n",0,256,NULL); T("\x7f\n",0,256,NULL);
    T("abc\n",0,3,NULL); T("abc\n",0,4,"abc"); T("x\n",0,0,NULL);
    for (int load=0;load<=1;++load) for (int wifi=0;wifi<=AV_UNTESTABLE;++wifi)
        for (int spk=0;spk<=AV_UNTESTABLE;++spk)
            expect(eligible(load,(enum av_state)wifi,(enum av_state)spk)==(load && wifi==AV_PASS && spk==AV_PASS),"all gates");
    printf("%u host verdict checks passed; not a board test.\n",tested);
    return 0;
}
