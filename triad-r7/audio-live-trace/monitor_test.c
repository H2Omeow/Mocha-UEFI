/* Host-only parser and Win32 call/ownership tests, not a target ETW run. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define ML_MONITOR_TEST
#include "monitor.c"

#define H(x) ((HANDLE)(uintptr_t)(x))
#define OWNER UINT64_C(0x1020304050607080)
#define READER UINT64_C(0x2132435465768798)
static char out[65536]; static size_t used;
static int issued[5], start, enable, stop, opened, process, close_trace, seeded, ended;
static unsigned fail_create, redir, fail_start, fail_enable, fail_stop, fail_open, fail_process, fail_size;
static int eqw(const WCHAR *a,const WCHAR *b) { while (*a && *a==*b) {++a;++b;} return *a==*b; }
void ml_line(const char *s)
{
    size_t n=strlen(s); assert(n>=2 && n<82 && !strcmp(s+n-2,"\r\n"));
    for (size_t j=0;j<n-2;++j) assert((unsigned char)s[j]>=32 && (unsigned char)s[j]<=126);
    assert(used+n+1<sizeof(out)); memcpy(out+used,s,n+1); used+=n;
}
static void reset(void)
{
    for (size_t k=1;k<NEL(issued);++k) assert(!issued[k]);
    phase=FRESH; memset(&count,0,sizeof(count)); memset(&log_file,0,sizeof(log_file));
    used=out[0]=start=enable=stop=opened=process=close_trace=seeded=ended=0;
    fail_create=redir=fail_start=fail_enable=fail_stop=fail_open=fail_process=fail_size=0;
}
static HANDLE CreateFileW(const WCHAR *path,ULONG access,ULONG share,void *sec,ULONG how,ULONG flags,HANDLE temp)
{
    unsigned id; assert(!sec && !temp && (flags & FILE_FLAG_OPEN_REPARSE_POINT));
    if (eqw(path,L"X:\\MochaTriad")) id=1;
    else if (eqw(path,L"X:\\MochaTriad\\Logs")) id=2;
    else { assert(eqw(path,L"X:\\MochaTriad\\Logs\\SPKLIVE.ETL")); id=how==CREATE_NEW?3:4; }
    assert(!issued[id]);
    if (id<3) { assert(how==OPEN_EXISTING && access==(FILE_LIST_DIRECTORY|FILE_READ_ATTRIBUTES) &&
                       share==FILE_SHARE_READ && (flags & FILE_FLAG_BACKUP_SEMANTICS)); }
    else if (id==3) { assert(how==CREATE_NEW && access==GENERIC_READ && share==(FILE_SHARE_READ|FILE_SHARE_WRITE)); }
    else { assert(ended && how==OPEN_EXISTING && access==GENERIC_READ && share==FILE_SHARE_READ); }
    if (id>1) assert(issued[id-1]);
    if (fail_create==id) return INVALID_HANDLE_VALUE; /* includes ERROR_FILE_EXISTS */
    issued[id]=1; return H(id);
}
static int GetFileInformationByHandle(HANDLE h,BY_HANDLE_FILE_INFORMATION *i)
{
    unsigned id=(unsigned)(uintptr_t)h; assert(issued[id]); memset(i,0,sizeof(*i));
    i->nNumberOfLinks=1; i->dwFileAttributes=(id<3?FILE_ATTRIBUTE_DIRECTORY:0) | (id==redir?FILE_ATTRIBUTE_REPARSE_POINT:0);
    if (id==4) i->nFileSizeLow=fail_size?9u<<20:32768;
    return 1;
}
static int CloseHandle(HANDLE h)
{
    unsigned id=(unsigned)(uintptr_t)h; assert(id>=1 && id<=4 && issued[id]); issued[id]=0; return 1;
}
static ULONG GetLastError(void) { return 80; }
static ULONG GetCurrentProcessId(void) { return 77; }
static ULONG GetTickCount(void) { return 0x122333; }
static ULONG StartTraceW(TRACEHANDLE *h,const WCHAR *n,EVENT_TRACE_PROPERTIES *p)
{
    assert(++start==1 && issued[3] && !enable && eqw(n,L"MochaTriad-SpkLive-0000004D-00122333"));
    assert(p->Wnode.BufferSize==sizeof(prop) && p->Wnode.Flags==WNODE_FLAG_TRACED_GUID && p->Wnode.ClientContext==1);
    assert((char *)p+p->LoggerNameOffset==(char *)prop.logger && (char *)p+p->LogFileNameOffset==(char *)prop.file);
    assert(eqw(prop.file,file_name) && p->MaximumFileSize==6 && p->LogFileMode==(1|EVENT_TRACE_NO_PER_PROCESSOR_BUFFERING));
    assert(p->MinimumBuffers && p->MinimumBuffers<=p->MaximumBuffers && p->MaximumBuffers*p->BufferSize<=1024);
    *h=OWNER; return fail_start; /* deliberately supplies a nonzero handle even on failure */
}
static ULONG EnableTraceEx2(TRACEHANDLE h,const GUID *id,ULONG ctl,uint8_t level,uint64_t any,uint64_t all,ULONG timeout,void *params)
{
    static const GUID frozen={0x0e7e8596,0xd648,0x5c94,{0xad,0xbd,0x3d,0x78,0x0f,0xaa,0x58,0xe8}};
    assert(start==1 && ++enable==1 && !stop && h==OWNER && !memcmp(id,&frozen,sizeof(frozen)) && ctl==1 && level==3);
    assert(any==UINT64_C(0x0000400000000000) && !all && timeout>0 && timeout<=5000 && !params); return fail_enable;
}
static ULONG ControlTraceW(TRACEHANDLE h,const WCHAR *n,EVENT_TRACE_PROPERTIES *p,ULONG ctl)
{
    assert(enable==1 && ++stop==1 && h==OWNER && !n && ctl==EVENT_TRACE_CONTROL_STOP && issued[3]);
    assert(p->Wnode.BufferSize==sizeof(prop)); p->EventsLost=12; p->LogBuffersLost=7; p->BuffersWritten=35;
    ended=!fail_stop || fail_stop==ERROR_MORE_DATA || fail_stop==ERROR_WMI_INSTANCE_NOT_FOUND; return fail_stop;
}
static TRACEHANDLE OpenTraceW(EVENT_TRACE_LOGFILEW *l)
{
    assert(ended && ++opened==1 && issued[4] && eqw(l->LogFileName,file_name));
    assert(l->EventRecordCallback && l->ProcessTraceMode==PROCESS_TRACE_MODE_EVENT_RECORD);
    l->LogfileHeader.EventsLost=3; l->LogfileHeader.BuffersLost=4; return fail_open?INVALID_PROCESSTRACE_HANDLE:READER;
}
static ULONG CloseTrace(TRACEHANDLE h) { assert(++close_trace==1 && h==READER && process); return 0; }

static const unsigned char meta[]={0,0,0,
    'D','e','v','i','c','e','C','r','e','a','t','i','o','n','F','a','i','l','u','r','e',0,
    'H','R','e','s','u','l','t',0,0x87,15,
    'e','n','d','p','o','i','n','t','I','n','s','t','a','n','c','e','I','d',0,1,
    'e','n','d','p','o','i','n','t','I','d',0,1,'H','W','I','D',0,1};
static uint8_t metadata[sizeof(meta)+1], payload[1024];
static EVENT_RECORD event; static EVENT_HEADER_EXTENDED_DATA_ITEM ext[2];
static uint8_t *putw(uint8_t *d,const char *s)
{ do { *d++=(uint8_t)*s; *d++=0; } while (*s++); return d; }
static void seed(const char *instance,const char *endpoint,const char *hw)
{
    memset(&event,0,sizeof(event)); memset(ext,0,sizeof(ext)); memcpy(metadata+1,meta,sizeof(meta)); metadata[1]=sizeof(meta);
    ext[0].ExtType=0x0b; ext[0].DataPtr=(uintptr_t)(metadata+1); ext[0].DataSize=sizeof(meta);
    event.EventHeader.ProviderId=provider; event.EventHeader.EventDescriptor.Level=3; event.EventHeader.EventDescriptor.Keyword=ML_KEYWORD;
    event.ExtendedData=ext; event.ExtendedDataCount=1; event.UserData=payload+1; /* deliberately unaligned */
    payload[1]=0x05; payload[2]=0; payload[3]=0x07; payload[4]=0x80;
    event.UserDataLength=(uint16_t)(putw(putw(putw(payload+5,instance),endpoint),hw)-(payload+1)); seeded=1;
}
#ifdef MOCHA_ENDPOINT_JOIN
static void send_endpoint_events(void);
#endif
static ULONG ProcessTrace(TRACEHANDLE *h,ULONG n,void *from,void *to)
{
    assert(!fail_open && h[0]==READER && n==1 && !from && !to && ++process==1 && issued[4]);
#ifdef MOCHA_ENDPOINT_JOIN
    send_endpoint_events();
#else
    if (seeded) log_file.EventRecordCallback(&event);
#endif
    return fail_process;
}
static void run(void) { ml_begin(); ml_begin(); ml_finish(); ml_finish(); }
#ifdef MOCHA_ENDPOINT_JOIN
#include "endpoint_monitor_test.h"
#else
static void controller(void)
{
    reset(); seed("ACPI\\MOCH0002\\0","x\r\n\"\\","hardware"); run();
    assert(stop && close_trace && count.board==1 && !count.unjoined && strstr(out,"HR=0x80070005"));
    assert(strstr(out,"eventsLost=12 logBuffersLost=7") && strstr(out,"ETL eventsLost=3 buffersLost=4") && strstr(out,"x\\u000D\\u000A\\\"\\\\"));
    reset(); run(); assert(close_trace && strstr(out,"INCONCLUSIVE"));
    for (unsigned i=1;i<=4;++i) {
        reset(); fail_create=i; run(); assert((start!=0)==(i==4) && !opened && !process);
        reset(); redir=i; run(); assert((start!=0)==(i==4) && !opened && !process);
    }
    reset(); fail_start=183; run(); assert(!enable && !stop && !opened && strstr(out,"0x000000B7"));
    reset(); fail_enable=1460; run(); assert(stop && close_trace && strstr(out,"enable not confirmed"));
    reset(); fail_stop=5; run(); assert(stop && !opened && !process);
    reset(); fail_stop=ERROR_MORE_DATA; run(); assert(opened && close_trace && strstr(out,"counters unknown"));
    reset(); fail_stop=ERROR_WMI_INSTANCE_NOT_FOUND; run(); assert(close_trace && strstr(out,"counters unknown"));
    reset(); fail_open=1; run(); assert(opened && !process && !close_trace && strstr(out,"OpenTraceW status=0x00000050"));
    reset(); fail_process=1223; run(); assert(process && close_trace && strstr(out,"ProcessTrace status=0x000004C7"));
    reset(); fail_size=1; run(); assert(!opened && !close_trace);
    reset(); ml_finish(); ml_begin(); assert(!start);
}
static void parser(void)
{
    static const char id[]="ACPI\\MOCH0002\\0";
    reset(); seed(id,"endpoint","HW"); uint16_t len=event.UserDataLength;
    /* Allocate exactly the declared span on each call so sanitizers detect overruns. */
    for (unsigned n=0;n<len;++n) {
        uint8_t *s=malloc(n?n:1); assert(s); memcpy(s,payload+1,n); event.UserData=s; event.UserDataLength=n;
        record(&event); free(s);
    }
    assert(count.bad==len && !count.board && !count.unjoined);
    event.UserData=payload+1; event.UserDataLength=len;
    for (unsigned n=0;n<sizeof(meta);++n) {
        uint8_t *s=malloc(n?n:1); assert(s); memcpy(s,metadata+1,n); if(n>=2) s[0]=n;
        ext[0].DataPtr=(uintptr_t)s; ext[0].DataSize=n; record(&event); free(s);
    }
    assert(count.bad==len+sizeof(meta) && !count.board && !count.unjoined);
    seed(id,"endpoint","HW"); metadata[1+sizeof(meta)-1]=2; record(&event); /* wrong last input type */
    seed(id,"endpoint","HW"); metadata[1+3+sizeof("DeviceCreationFailure")+sizeof("HResult")+1]=14; record(&event); /* wrong out type */
    seed(id,"endpoint","HW"); ext[1]=ext[0]; event.ExtendedDataCount=2; record(&event);
    seed(id,"endpoint","HW"); event.ExtendedData=NULL; record(&event);
    seed(id,"endpoint","HW"); ext[0].DataPtr=0; record(&event);
    seed(id,"endpoint","HW"); event.UserData=NULL; record(&event);
    seed(id,"endpoint","HW"); event.UserDataLength++; record(&event);
    seed(id,"endpoint","HW"); event.EventHeader.EventDescriptor.Keyword=1; record(&event);
    assert(count.bad==len+sizeof(meta)+8 && !count.board && !count.unjoined);
    seed(id,"endpoint","HW"); metadata[4]='X'; record(&event); assert(count.other==1);
    seed(id,"endpoint","HW"); event.EventHeader.ProviderId.Data1++; record(&event); assert(!count.board && !count.unjoined);
    seed("",id,id); record(&event); seed("acpi\\moch0002\\0",id,id); record(&event); seed("ACPI\\MOCH0002\\01",id,id); record(&event);
    assert(!count.board && count.unjoined==3 && strstr(out,"board=unknown"));
    char v[201]; memset(v,'x',sizeof(v)-1); v[200]=0; seed(id,v,"line"); payload[5+2*(sizeof(id))+1]=0xd8;
    record(&event); assert(count.board==1 && strstr(out,"\\uD878") && strstr(out,"omitted UTF16 units=40 total=200"));
    reset(); seed("","",""); for(unsigned i=0;i<8;i++) record(&event); assert(count.unjoined==8);
    seed(id,"",""); record(&event); assert(count.board==1 && strstr(out,"ETW BOARD DeviceCreationFailure"));
}
int main(void) { controller(); parser(); puts("PASS: host ETW ownership, errors, callback bounds and attribution (mocked Win32)"); return 0; }
#endif
