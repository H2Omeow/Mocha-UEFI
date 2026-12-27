/* Host replay of the exact freestanding parser/renderer. No Win32 calls or board tests. */
#include "details.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
#define PNP_FAIL "WIFI FAIL: board device not started or has PnP problem"
#define SPK13 "SPK_RESULT rc=13 status=NO_BOUND_ENDPOINT"
#define CHECK(test) do { if(!(test)){fprintf(stderr,"line %d: %s\n",__LINE__,#test);exit(1);} ++checks;}while(0)
static unsigned checks;
static DtLog logdata;
static char result[DT_TEXT];
static void parse(enum dt_kind k,const char *s,unsigned n,unsigned chunk){
    DtReader r;dt_init(&logdata,k,n?DT_READY:DT_EMPTY);dt_begin(&r);
    for(unsigned i=0;i<n;){unsigned z=n-i<chunk?n-i:chunk;dt_feed(&logdata,&r,s+i,z);i+=z;}
    dt_finish(&logdata,&r);
}
#define PARSE(k,s) parse(k,s,(unsigned)strlen(s),7)
static const char *row(unsigned page,unsigned n){dt_row(&logdata,page,n,result,sizeof(result));return result;}
static void verify_no(const char *token){
    for(unsigned p=0;p<dt_pages(&logdata);++p){dt_title(&logdata,p,result,sizeof(result));CHECK(!strstr(result,token));
        dt_meta(&logdata,p,result,sizeof(result));CHECK(!strstr(result,token));
        for(unsigned r=0;r<DT_ROWS;++r)CHECK(!strstr(row(p,r),token));}
}
static void missing(void){
    const enum dt_file files[]={DT_MISSING, DT_EMPTY, DT_TOO_BIG, DT_UNREADABLE};
    const char *const tags[]={"missing","empty","not read","unreadable"};
    for(unsigned i=0;i<COUNT(files);++i){dt_init(&logdata,DT_WIFI,files[i]);dt_meta(&logdata,0,result,sizeof(result));CHECK(strstr(result,tags[i]));
        for(unsigned r=0;r<3;++r){CHECK(strstr(row(0,r),"not logged"));CHECK(!strcmp(row(1+r,1),"CM flags: not logged"));
            CHECK(!strcmp(row(1+r,2),"CM problem: not logged"));CHECK(!strcmp(row(1+r,3),"Problem status: not logged"));}
        dt_init(&logdata,DT_SPEAKER,files[i]);CHECK(!strcmp(row(0,0),"Driver version: not logged"));
        CHECK(!strcmp(row(1,0),"active_render: not logged"));CHECK(!strcmp(row(1,1),"bound_integrated_speaker: not logged"));
    }
    PARSE(DT_WIFI,PNP_FAIL "\r\n");CHECK(!strcmp(row(0,3),PNP_FAIL));
    for(unsigned r=0;r<3;++r)CHECK(strstr(row(0,r),"not logged"));
    PARSE(DT_SPEAKER,SPK13 "\r\n");CHECK(!strcmp(row(1,2),SPK13));CHECK(!logdata.n_event);
    CHECK(!logdata.active.seen&&!logdata.bound.seen);CHECK(strstr(row(2,0),"No recognised"));
}
static void wifi(void){
    const char *old="CM status flags=0x00000420\r\nCM problem=0x0000000A\r\nSDMMC1 host=0x00000001\r\n"
        "F1 miniport=0x00000001\r\nboard device not started or has PnP problem\r\nF2 transport=0x00000000\r\n" PNP_FAIL "\r\n";
    for(unsigned n=1;n<=257;n+=4){parse(DT_WIFI,old,(unsigned)strlen(old),n);
        CHECK(logdata.n_anon==1&&logdata.anon[0].flags.v==0x420&&logdata.anon[0].problem.v==10);
        for(unsigned i=0;i<3;++i)CHECK(!logdata.roles[i].flags.seen&&!logdata.roles[i].problem.seen&&!logdata.roles[i].status.seen);
        CHECK(!logdata.roles[0].reason&&logdata.roles[1].reason&&!logdata.roles[2].reason);
        CHECK(strstr(row(0,0),"present; PnP not logged"));CHECK(strstr(row(0,1),"board device not started"));CHECK(strstr(row(0,2),"absent"));
        CHECK(!strcmp(row(0,3),PNP_FAIL));CHECK(!strcmp(row(4,0),"Untagged #1   |   CM flags: 0x00000420   |   CM problem: 10"));}
    PARSE(DT_WIFI,"F1 miniport=0x00000001\nunknown\nwrong board device class\nCM status flags=0x00000010\n\nCM problem=0x00000007\n");
    CHECK(!logdata.roles[1].reason&&logdata.n_anon==2);
    CHECK(!logdata.anon[0].problem.seen&&!logdata.anon[1].flags.seen&&logdata.anon[1].problem.v==7);
    PARSE(DT_WIFI,"PNP F2 flags=0xabcdef08 problem=0 status=NA\nPNP HOST flags=NA problem=NA status=0xc0000001\n"
        "PNP F1 flags=0x00000400 problem=10 status=0xC00000a1\nPNP F2 flags=0x00000008 problem=0 status=0x00000000\n");
    CHECK(!strcmp(row(1,1),"CM flags: unavailable"));CHECK(!strcmp(row(1,2),"CM problem: unavailable"));CHECK(!strcmp(row(1,3),"Problem status: 0xC0000001"));
    CHECK(strstr(row(0,0),"PnP unavailable"));CHECK(strstr(row(0,1),"PnP problem"));CHECK(strstr(row(0,2),"started (PnP)"));
    CHECK(!strcmp(row(2,1),"CM flags: 0x00000400"));CHECK(!strcmp(row(2,2),"CM problem: 10"));CHECK(!strcmp(row(2,3),"Problem status: 0xC00000A1"));
    CHECK(strstr(row(3,1),"latest of 2"));CHECK(!strcmp(row(3,2),"CM problem: 0"));CHECK(!strcmp(row(3,3),"Problem status: 0x00000000"));
    PARSE(DT_WIFI,"PNP HOST flags=0xffffffff problem=4294967295 status=NA\nF1 miniport=0x00000002\nF2 transport=0x00000001\nboard: frozen F1/F2 started under SDMMC1\n");
    CHECK(!strcmp(row(1,2),"CM problem: 4294967295"));CHECK(!strcmp(row(1,3),"Problem status: unavailable"));CHECK(strstr(row(0,1),"multiple matches"));CHECK(strstr(row(0,2),"started (board record)"));
    const char *bad[]={"PNP TOUCH flags=0x00000008 problem=0 status=NA", "PNP F10 flags=0x00000008 problem=0 status=NA",
        "PNP F1 flags=NA problem=0 status=NA", "PNP F1 flags=0x00000000 problem=NA status=NA", "PNP F1 flags=NA problem=NA status=0x0",
        "PNP F1 flags=0x00000000 problem=4294967296 status=NA", "PNP F1 flags=0x00000000 problem=-1 status=NA",
        "PNP F1 flags=0x00000000 problem=01 status=NA", "PNP F1 flags=0x0000000g problem=1 status=NA",
        "PNP F1 flags=0x00000000 problem=0 status=NA private", "PNP F1 flags=0x00000000  problem=0 status=NA",
        "CM status flags=0x12", "CM problem=0x00000000x", "F1 miniport=0x00000001 and private", " F1 miniport=0x00000001"};
    for(unsigned i=0;i<COUNT(bad);++i){char text[180];snprintf(text,sizeof(text),"%s\n",bad[i]);PARSE(DT_WIFI,text);
        CHECK(!logdata.n_anon);for(unsigned j=0;j<3;++j)CHECK(!logdata.roles[j].samples&&!logdata.roles[j].matches.seen);}
}
static void speaker(void){
    const char *normal="target.instance=PRIVATE-CANARY\r\ntarget.version=0.2.0.0\r\ntarget.cfgret=0 flags=0xabcdef08 problem=0\r\n"
        "board endpoint lacks verifiable jack metadata\r\nboard jack is not connected internal L/R\r\nactive_render=3 bound_integrated_speaker=0\r\n" SPK13 "\r\n";
    for(unsigned size=1;size<=257;size+=4){parse(DT_SPEAKER,normal,(unsigned)strlen(normal),size);
        CHECK(!strcmp(row(0,0),"Driver version: 0.2.0.0"));CHECK(!strcmp(row(0,1),"CM query (cfgret): 0"));CHECK(!strcmp(row(0,2),"CM flags: 0xABCDEF08"));
        CHECK(!strcmp(row(0,3),"CM problem: 0"));CHECK(!strcmp(row(1,0),"active_render: 3"));CHECK(!strcmp(row(1,1),"bound_integrated_speaker: 0"));
        CHECK(!strcmp(row(1,2),SPK13));CHECK(logdata.n_event==2);CHECK(!strcmp(row(2,0),"Jack metadata unavailable"));CHECK(!strcmp(row(2,1),"Jack not connected internal L/R"));}
    PARSE(DT_SPEAKER,"target.cfgret=13 flags=0x00000000 problem=0\n");CHECK(!strcmp(row(0,1),"CM query (cfgret): 13"));
    CHECK(!strcmp(row(0,2),"CM flags: unavailable"));CHECK(!strcmp(row(0,3),"CM problem: unavailable"));
    PARSE(DT_SPEAKER,"target.version=65535.65535.65535.65535\nactive_render=256 bound_integrated_speaker=1\n");
    CHECK(!strcmp(row(0,0),"Driver version: 65535.65535.65535.65535"));CHECK(!strcmp(row(1,0),"active_render: 256"));
    const char *bad[]={"target.version=65536.0.1.1","target.version=0.2.0.0-PRIVATE-CANARY","target.version=0.2.0", "target.version=1.2.3.4.5",
        "target.cfgret=0 flags=0x0000000 problem=1", "target.cfgret=4294967296 flags=0x00000008 problem=0", "target.cfgret=0 flags=0x00000008 problem=0 extra",
        "active_render=257 bound_integrated_speaker=0", "active_render=0 bound_integrated_speaker=1", "active_render=1 bound_integrated_speaker=2",
        "EPCHK index=256 step=MATCH hr=NA","EPCHK index=-1 step=MATCH hr=NA","EPCHK index=01 step=MATCH hr=NA","EPCHK index=1 step=NO_ACTIVE hr=NA",
        "EPCHK index=0 step=PRIVATE-CANARY hr=NA","EPCHK index=0 step=MATCH_LONG hr=NA","EPCHK index=0 step=match hr=NA","EPCHK index=0 step=MATCH hr=0x1",
        "EPCHK index=0 step=MATCH hr=NA extra", "board jack is not connected internal L/R extra", "SPK_RESULT rc=13 status=PASS_PHYSICAL"};
    for(unsigned i=0;i<COUNT(bad);++i){char text[150];snprintf(text,sizeof(text),"%s\n",bad[i]);PARSE(DT_SPEAKER,text);
        CHECK(!logdata.version_seen&&!logdata.flags.seen&&!logdata.problem.seen&&!logdata.active.seen&&!logdata.n_event&&!logdata.final.label);}
    const char *tokens[]={"REBIND_BOARD","ENUMERATOR_CREATE","ENUM_ACTIVE","ACTIVE_COUNT","ACTIVE_LIMIT","NO_ACTIVE","ITEM","FORM_STORE","FORM_READ","FORM_TYPE","FORM_VALUE","TOPOLOGY_ACTIVATE","CONNECTOR_COUNT_READ","CONNECTOR_COUNT","CONNECTOR_GET","ADAPTER_ID_READ","ADAPTER_ID_NULL","ADAPTER_GET","ADAPTER_STORE","INSTANCE_READ","INSTANCE_TYPE","INSTANCE_NULL","INSTANCE_MISMATCH","PEER_GET","PART_QUERY","JACK_ACTIVATE","JACK_COUNT_READ","JACK_COUNT","JACK_READ","JACK_DISCONNECTED","JACK_LOCATION","JACK_PORT","JACK_CHANNELS","ENDPOINT_ID_READ","ENDPOINT_ID_EMPTY","REBIND_ENDPOINT","MATCH"};
    for(unsigned i=0;i<COUNT(tokens);++i){char text[100],expect[125];for(unsigned n=0;n<2;++n){const char *hr=n?"0x800700aE":"NA";
        snprintf(text,sizeof(text),"EPCHK index=%u step=%s hr=%s\r\n",i<6?0:255,tokens[i],hr);PARSE(DT_SPEAKER,text);
        snprintf(expect,sizeof(expect),"%s   |   %s   hr=%s",tokens[i],i<6?"global":"index=255",n?"0x800700AE":"unavailable");
        CHECK(logdata.n_event==1&&!strcmp(row(2,0),expect));CHECK(!logdata.active.seen&&!logdata.bound.seen);}}
}
static void privacy_bounds(void){
    static const char s[]="SSID=PRIVATE-CANARY\nkey=PRIVATE-CANARY\nWIFI FAIL: PRIVATE-CANARY\nPNP HOST flags=0x00000008 problem=0 status=NA\0PRIVATE-CANARY\n"
        "\001CM problem=0x00000009\n\377F1 miniport=0x00000001\nWIFI PASS: board AP scan + verified local gateway echo (TX/RX)\r\nPRIVATE-CANARY\r\n";
    parse(DT_WIFI,s,sizeof(s)-1,1);CHECK(!logdata.roles[0].samples&&!logdata.roles[1].matches.seen&&!logdata.n_anon&&!logdata.final.label);verify_no("PRIVATE-CANARY");
    static const char a[]="target.instance=PRIVATE-CANARY\nspeaker.endpoint=PRIVATE-CANARY\ntarget.version=0.2.0.0\0PRIVATE-CANARY\n"
        "target.version=0.2.0.0\tPRIVATE-CANARY\nEPCHK index=1 step=PRIVATE-CANARY hr=NA\n" PNP_FAIL "\n";
    parse(DT_SPEAKER,a,sizeof(a)-1,3);CHECK(!logdata.final.label&&!logdata.version_seen&&!logdata.n_event);verify_no("PRIVATE-CANARY");
    PARSE(DT_WIFI,"target.version=0.2.0.0\nEPCHK index=0 step=NO_ACTIVE hr=NA\n" SPK13 "\n");CHECK(!logdata.final.label&&!logdata.n_event&&!logdata.version_seen);
    PARSE(DT_SPEAKER,"PNP F2 flags=0x00000008 problem=0 status=NA\nCM problem=0x00000009\n");CHECK(!logdata.n_anon&&!logdata.roles[2].samples);
    PARSE(DT_WIFI,PNP_FAIL "\nF1 miniport=0x00000000");CHECK(!logdata.final.label&&logdata.incomplete&&!logdata.roles[1].matches.seen);
    dt_meta(&logdata,0,result,sizeof(result));CHECK(strstr(result,"incomplete last line"));
    char big[600];memset(big,'x',sizeof(big));strcpy(big+400,"CM problem=0x00000001\nCM problem=0x00000002\r\n");PARSE(DT_WIFI,big);
    CHECK(logdata.n_anon==1&&logdata.anon[0].problem.v==2&&!logdata.anon[0].flags.seen);
    DtReader r;dt_init(&logdata,DT_SPEAKER,DT_READY);dt_begin(&r);const char ev[]="EPCHK index=2 step=JACK_READ hr=0x80000001\n";
    for(unsigned i=0;i<DT_MAX_EVENTS+17;++i)dt_feed(&logdata,&r,ev,sizeof(ev)-1);
    dt_finish(&logdata,&r);CHECK(logdata.n_event==DT_MAX_EVENTS&&logdata.extra_event==17&&dt_pages(&logdata)==2+DT_MAX_EVENTS/DT_ROWS);
    dt_meta(&logdata,2,result,sizeof(result));CHECK(strstr(result,"omitted: 17"));CHECK(strstr(row(dt_pages(&logdata)-1,3),"0x80000001"));
    dt_init(&logdata,DT_WIFI,DT_READY);dt_begin(&r);const char cm[]="CM status flags=0x12345678\nCM problem=0x0000002A\n";
    for(unsigned i=0;i<DT_MAX_ANON+9;++i)dt_feed(&logdata,&r,cm,sizeof(cm)-1);
    dt_finish(&logdata,&r);CHECK(logdata.n_anon==DT_MAX_ANON&&logdata.extra_anon==9);dt_meta(&logdata,4,result,sizeof(result));CHECK(strstr(result,"omitted: 9"));
    CHECK(strstr(row(dt_pages(&logdata)-1,3),"CM problem: 42"));CHECK(!*row(dt_pages(&logdata),0)&&!*row(0,DT_ROWS));
    char small[10];for(unsigned cap=0;cap<=8;++cap){memset(small,'@',sizeof(small));dt_row(&logdata,4,0,small+1,cap);
        CHECK(small[0]=='@'&&small[1+cap]=='@');if(cap)CHECK(small[cap]==0);}
    const char *known[]={PNP_FAIL,SPK13,"SPK_RESULT rc=0 status=PASS_PHYSICAL","WIFI UNTESTABLE: missing WlanScan"};
    for(unsigned i=0;i<COUNT(known);++i){dt_safe_result(i==1||i==2?DT_SPEAKER:DT_WIFI,known[i],13,result,sizeof(result));CHECK(!strcmp(result,known[i]));}
    const char *unknown[]={"WIFI FAIL: PRIVATE-CANARY",PNP_FAIL " PRIVATE-CANARY",SPK13 " PRIVATE-CANARY","%ls%n PRIVATE-CANARY"};
    for(unsigned i=0;i<COUNT(unknown);++i)for(int k=DT_WIFI;k<=DT_SPEAKER;++k){dt_safe_result((enum dt_kind)k,unknown[i],4294967295u,result,sizeof(result));
        CHECK(!strcmp(result,"Unrecognised final record (process rc 4294967295)."));}
}
int main(void){missing();wifi();speaker();privacy_bounds();printf("%u host parser, renderer, privacy and missing-field checks passed.\n",checks);return 0;}
