/* One invocation in the guarded RAM-PE launcher, on its main thread. */
#ifdef ML_MONITOR_TEST
#include "monitor_test_win.h"
#else
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <evntrace.h>
#include <evntcons.h>
_Static_assert(sizeof(void *) == 4 && sizeof(WCHAR) == 2 && sizeof(TRACEHANDLE) == 8,
               "ARM32 Windows ETW ABI required");
_Static_assert(sizeof(EVENT_HEADER) == 80 && sizeof(EVENT_HEADER_EXTENDED_DATA_ITEM) == 16,
               "unexpected ETW record ABI");
#endif
#include <stddef.h>
#include <stdint.h>

extern void ml_line(const char *s); /* synchronous; one complete ASCII line including CRLF */
void ml_begin(void);
void ml_finish(void);

#ifdef MOCHA_ENDPOINT_JOIN
#include "endpoint_report.h"
/* The launcher owns these verified bytes until this synchronous call returns. */
extern int ml_board_report(const unsigned char **bytes, unsigned *length);
static char render_id[56];
#endif

#ifndef EVENT_HEADER_EXT_TYPE_EVENT_SCHEMA_TL
#define EVENT_HEADER_EXT_TYPE_EVENT_SCHEMA_TL 0x000b /* evntcons.h, missing from older MinGW */
#endif
#define ML_KEYWORD UINT64_C(0x0000400000000000)
#define ML_FILE_MB 6u
#define NEL(a) (sizeof(a) / sizeof((a)[0]))

static const GUID provider = {0x0e7e8596, 0xd648, 0x5c94,
                              {0xad,0xbd,0x3d,0x78,0x0f,0xaa,0x58,0xe8}};
static WCHAR file_name[] = L"X:\\MochaTriad\\Logs\\SPKLIVE.ETL";
static const char digits[] = "0123456789ABCDEF";
static WCHAR name[64];
static struct {
    EVENT_TRACE_PROPERTIES p;
    WCHAR logger[1025];
    WCHAR file[1025];
} prop;
static EVENT_TRACE_LOGFILEW log_file;
static TRACEHANDLE owner;
static HANDLE root_guard, logs_guard, new_file;
static enum { FRESH, ATTEMPTED, OWNED, DONE } phase;
static struct {
    uint32_t provider, board, unjoined, bad, other, detailed_bad;
#ifdef MOCHA_ENDPOINT_JOIN
    uint32_t board_failures, first_board_failure;
#endif
} count;

/* No library memset/memcmp/formatting, including on the error paths. */
static void zero(void *p, size_t n)
{
    volatile uint8_t *s = p;
    while (n--) *s++ = 0;
}
static int same(const void *a, const void *b, size_t n)
{
    const uint8_t *x = a, *y = b;
    while (n--) if (*x++ != *y++) return 0;
    return 1;
}
static void wcopy(WCHAR *d, const WCHAR *s) { while ((*d++ = *s++) != 0) {} }
static void whex(WCHAR *p, uint32_t x)
{
    for (unsigned i = 0; i < 8; ++i) p[i] = (WCHAR)digits[(x >> (28u - 4u*i)) & 15u];
}
struct line { char s[80]; unsigned n; };
static void ch(struct line *l, char c) { if (l->n < sizeof(l->s)-3) l->s[l->n++] = c; }
static void text(struct line *l, const char *s) { while (*s) ch(l, *s++); }
static void hex(struct line *l, uint32_t x)
{
    text(l, "0x");
    for (unsigned i = 0; i < 8; ++i) ch(l, digits[(x >> (28u - 4u*i)) & 15u]);
}
static void number(struct line *l, uint32_t x)
{
    char v[10]; unsigned n = 0;
    do { v[n++] = (char)('0' + x % 10); x /= 10; } while (x);
    while (n) ch(l, v[--n]);
}
static void emit(struct line *l)
{
    l->s[l->n++] = '\r'; l->s[l->n++] = '\n'; l->s[l->n] = 0;
    ml_line(l->s); l->n = 0;
}
static void status(const char *op, uint32_t code)
{
    struct line l; l.n = 0; text(&l,"ETW "); text(&l,op); text(&l," status="); hex(&l,code); emit(&l);
}
static void stats(const char *a, uint32_t x, const char *b, uint32_t y)
{
    struct line l; l.n = 0; text(&l,"ETW "); text(&l,a); number(&l,x);
    ch(&l,' '); text(&l,b); number(&l,y); emit(&l);
}
static void release(HANDLE *p)
{
    if (*p && *p != INVALID_HANDLE_VALUE && !CloseHandle(*p)) status("CloseHandle",GetLastError());
    *p = NULL;
}
static void release_path(void) { release(&new_file); release(&logs_guard); release(&root_guard); }
static int info(HANDLE h, BY_HANDLE_FILE_INFORMATION *i, int dir)
{
    if (!GetFileInformationByHandle(h,i)) { status("file information",GetLastError()); return 0; }
    if ((i->dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) ||
        !!(i->dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != dir || (!dir && i->nNumberOfLinks > 1)) {
        ml_line("ETW refused: redirected path or unexpected file type/links.\r\n"); return 0;
    }
    return 1;
}
static int lock_dir(HANDLE *out, const WCHAR *path)
{
    BY_HANDLE_FILE_INFORMATION i;
    *out = CreateFileW(path,FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES,FILE_SHARE_READ,NULL,OPEN_EXISTING,
                       FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,NULL);
    if (*out == INVALID_HANDLE_VALUE) { status("guard directory",GetLastError()); return 0; }
    return info(*out,&i,1);
}
static void props(void)
{
    zero(&prop,sizeof(prop));
    prop.p.Wnode.BufferSize = sizeof(prop);
    prop.p.Wnode.Flags = WNODE_FLAG_TRACED_GUID;
    prop.p.LoggerNameOffset = (ULONG)((uintptr_t)prop.logger - (uintptr_t)&prop);
    prop.p.LogFileNameOffset = (ULONG)((uintptr_t)prop.file - (uintptr_t)&prop);
}

void ml_begin(void)
{
    static const WCHAR prefix[] = L"MochaTriad-SpkLive-";
    BY_HANDLE_FILE_INFORMATION i;
    ULONG e;
    if (phase != FRESH) { ml_line("ETW begin ignored: one collection per launch.\r\n"); return; }
    phase = ATTEMPTED;
    ml_line("ETW BEGIN before driver/service loading; new RAM log only.\r\n");
    if (!lock_dir(&root_guard,L"X:\\MochaTriad") || !lock_dir(&logs_guard,L"X:\\MochaTriad\\Logs")) goto refused;
    /* CREATE_NEW reserves this precise leaf atomically. No delete sharing: the
       data-read (not merely attribute) access participates in share checks. The
       logger may truncate our own new file, but cannot substitute another one.
       A logger/filesystem requiring replacement fails closed. */
    new_file = CreateFileW(file_name,GENERIC_READ,FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL,CREATE_NEW,FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT,NULL);
    if (new_file == INVALID_HANDLE_VALUE) { status("CREATE_NEW SPKLIVE.ETL",GetLastError()); goto refused; }
    if (!info(new_file,&i,0)) goto refused;
    if (i.nFileSizeHigh || i.nFileSizeLow) { ml_line("ETW refused: new file not empty.\r\n"); goto refused; }
    wcopy(name,prefix);
    whex(name+NEL(prefix)-1,GetCurrentProcessId()); name[NEL(prefix)+7] = '-';
    whex(name+NEL(prefix)+8,GetTickCount()); /* static trailing NUL */
    struct line l; l.n = 0; text(&l,"ETW session=");
    for (unsigned j=0; name[j]; ++j) ch(&l,(char)name[j]);
    emit(&l); ml_line("ETW file=X:\\MochaTriad\\Logs\\SPKLIVE.ETL\r\n");
    props(); wcopy(prop.file,file_name);
    prop.p.Wnode.ClientContext = 1; /* QPC; zero Guid lets ETW assign the instance GUID */
    prop.p.BufferSize = 32; prop.p.MinimumBuffers = 4; prop.p.MaximumBuffers = 16; /* KiB, counts */
    prop.p.MaximumFileSize = ML_FILE_MB;
    prop.p.LogFileMode = EVENT_TRACE_FILE_MODE_SEQUENTIAL | EVENT_TRACE_NO_PER_PROCESSOR_BUFFERING;
    prop.p.FlushTimer = 1;
    e = StartTraceW(&owner,name,&prop.p);
    status("StartTraceW",e);
    if (e != ERROR_SUCCESS) goto refused; /* including ERROR_ALREADY_EXISTS: never attach/retry by name */
    phase = OWNED;
    e = EnableTraceEx2(owner,&provider,EVENT_CONTROL_CODE_ENABLE_PROVIDER,3,ML_KEYWORD,0,3000,NULL);
    status("EnableTraceEx2",e);
    if (!e) ml_line("ETW armed: EndpointBuilder L3 keyword=0x0000400000000000 cap=6MiB.\r\n");
    else ml_line("ETW enable not confirmed; keep normal startup, result inconclusive.\r\n");
    return;
refused:
    release_path();
    ml_line("ETW not started; existing objects left alone. Result inconclusive.\r\n");
}

struct bytes { const uint8_t *p; size_t n; };
struct field { const uint8_t *p; size_t units; };
static unsigned le16(const uint8_t *p) { return (unsigned)p[0] | ((unsigned)p[1] << 8); }
static int span_ok(const void *p, size_t n)
{
    return p && n && (uintptr_t)p <= UINTPTR_MAX - (n-1);
}
static void skip(struct bytes *b, size_t n) { b->p += n; b->n -= n; }
static int take(struct bytes *b, const void *v, size_t n)
{
    if (n > b->n || !same(b->p,v,n)) return 0;
    skip(b,n); return 1;
}
enum schema { BAD, OTHER, TARGET };
static enum schema schema(const uint8_t *p, size_t n)
{
    /* TraceLogging metadata is a USHORT byte count, varint event tags, then
       UTF-8 NUL names and type bytes. Only the measured stock schema is decoded. */
    static const char nm[] = "DeviceCreationFailure";
    static const uint8_t fields[] = "HResult\0\x87\x0f" "endpointInstanceId\0\x01"
                                    "endpointId\0\x01" "HWID\0\x01";
    struct bytes b = {p,n};
    if (!span_ok(p,n) || n < 4 || le16(p) != n) return BAD;
    skip(&b,2);
    unsigned tags = 0;
    for (;;) {
        if (!b.n || ++tags > 4) return BAD;
        uint8_t t = *b.p; skip(&b,1); if (!(t & 0x80)) break;
    }
    if (!take(&b,nm,sizeof(nm))) {
        for (size_t k=0; k<b.n; ++k) if (!b.p[k]) return k ? OTHER : BAD;
        return BAD;
    }
    return b.n == sizeof(fields)-1 && take(&b,fields,sizeof(fields)-1) ? TARGET : BAD;
}
static int get_field(struct bytes *b, struct field *f)
{
    f->p = b->p; f->units = 0;
    while (b->n >= 2) {
        unsigned w = le16(b->p); skip(b,2);
        if (!w) return 1;
        f->units++;
    }
    return 0;
}
#ifdef MOCHA_ENDPOINT_JOIN
/* Match the opaque IMMDevice ID, including all UTF-16 units, before imposing
   either display quota. The software endpoint instance and HWID are diagnostic. */
static int board_endpoint(const struct field *id)
{
    if (!render_id[0] || id->units != sizeof(render_id) - 1) return 0;
    for (size_t j = 0; j < id->units; ++j) {
        if (le16(id->p + 2*j) != (unsigned char)render_id[j]) return 0;
    }
    return 1;
}

static void identify_render_endpoint(void)
{
    const unsigned char *bytes = NULL;
    unsigned size = 0;
    render_id[0] = 0;
    if (!ml_board_report(&bytes, &size) || !ml_report_endpoint(bytes, size, render_id)) {
        ml_line("ETW same-session render ID unavailable; all records unassigned.\r\n");
        return;
    }
    struct line line;
    line.n = 0;
    text(&line, "ETW board_render_id=");
    text(&line, render_id);
    emit(&line);
}
#else
static int board_instance(const struct field *f)
{
    static const char instance[] = "ACPI\\MOCH0002\\0";
    if (f->units != sizeof(instance)-1) return 0;
    for (size_t j=0; j<f->units; ++j) if (le16(f->p+2*j) != (unsigned char)instance[j]) return 0;
    return 1;
}
#endif
static void escaped(struct line *l, unsigned w)
{
    if (w == '"' || w == '\\') { ch(l,'\\'); ch(l,(char)w); }
    else if (w >= 32 && w <= 126) ch(l,(char)w);
    else { text(l,"\\u"); for (int s=12; s>=0; s-=4) ch(l,digits[(w >> s) & 15]); }
}
static void show(const char *label, const struct field *f)
{
    struct line l; l.n=0; text(&l,"ETW   "); text(&l,label); text(&l,"=\"");
    size_t j=0;
    for (; j < f->units && j < 160; ++j) {
        if (l.n + 7 > 74) { ch(&l,'"'); emit(&l); text(&l,"ETW     +=\""); }
        escaped(&l,le16(f->p+2*j));
    }
    ch(&l,'"'); emit(&l);
    if (j < f->units) stats("display omitted UTF16 units=",(uint32_t)(f->units-j),"total=",(uint32_t)f->units);
}
static void invalid(const char *why)
{
    ++count.bad;
    if (count.detailed_bad++ < 4) {
        struct line l; l.n=0; text(&l,"ETW UNKNOWN: "); text(&l,why); emit(&l);
    }
}
static void WINAPI record(PEVENT_RECORD r)
{
    if (!r || !same(&r->EventHeader.ProviderId,&provider,sizeof(provider))) return;
    ++count.provider;
    /* ExtendedData and UserData are spans supplied by ProcessTrace for the
       duration of this callback only. Offsets in metadata/payload are never pointers. */
    unsigned nt = r->ExtendedDataCount, got = 0;
    enum schema kind = BAD;
    if (!nt || nt > 64 || !span_ok(r->ExtendedData,nt * sizeof(*r->ExtendedData))) {
        invalid("missing/invalid extended metadata"); return;
    }
    for (unsigned j=0; j<nt; ++j) {
        const EVENT_HEADER_EXTENDED_DATA_ITEM *x = &r->ExtendedData[j];
        if (x->ExtType != EVENT_HEADER_EXT_TYPE_EVENT_SCHEMA_TL) continue;
        if (++got != 1 || !x->DataPtr || x->DataPtr > UINTPTR_MAX) {
            invalid("duplicate/invalid schema reference"); return;
        }
        kind = schema((const uint8_t *)(uintptr_t)x->DataPtr,x->DataSize);
    }
    if (kind == OTHER) { ++count.other; return; }
    if (kind != TARGET) { invalid("missing, truncated or unrecognized schema"); return; }
    if (r->EventHeader.EventDescriptor.Level != 3 || !(r->EventHeader.EventDescriptor.Keyword & ML_KEYWORD)) {
        invalid("DeviceCreationFailure level/keyword mismatch"); return;
    }
    struct bytes b = {(const uint8_t *)r->UserData,r->UserDataLength};
    if (!span_ok(b.p,b.n) || b.n < 4) { invalid("missing/truncated HResult"); return; }
    uint32_t hr = le16(b.p) | ((uint32_t)le16(b.p+2) << 16); skip(&b,4);
    static const char *const labels[] = {"endpointInstanceId","endpointId","HWID"};
    struct field f[3];
    for (unsigned j=0; j<3; ++j) {
        if (!get_field(&b,&f[j])) { invalid(j==0 ? "missing/truncated endpointInstanceId" :
                                             j==1 ? "missing/truncated endpointId" : "missing/truncated HWID"); return; }
    }
    if (b.n) { invalid("extra data after HWID"); return; }
#ifdef MOCHA_ENDPOINT_JOIN
    int board = board_endpoint(&f[1]);
    if (board && (hr & UINT32_C(0x80000000))) {
        if (!count.board_failures) count.first_board_failure = hr;
        ++count.board_failures;
    }
#else
    int board = board_instance(f);
#endif
    uint32_t nth = board ? ++count.board : ++count.unjoined;
    if (nth > 4) return; /* bounded synchronous screen/log work, separate quota for board */
    struct line l; l.n=0;
    text(&l,board ? "ETW BOARD DeviceCreationFailure HR=" : "ETW PROVIDER DeviceCreationFailure HR=");
    hex(&l,hr); if (!board) text(&l," board=unknown"); emit(&l);
    for (unsigned j=0; j<3; ++j) show(labels[j],&f[j]);
}

static void read_closed(void)
{
    BY_HANDLE_FILE_INFORMATION i;
    /* No write/delete sharing on this second handle. If the writer still has
       the file open for writing, or cannot coexist with the reader, do not read. */
    HANDLE closed = CreateFileW(file_name,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,
                                FILE_FLAG_OPEN_REPARSE_POINT,NULL);
    if (closed == INVALID_HANDLE_VALUE) { status("guard closed ETL",GetLastError()); return; }
    if (!info(closed,&i,0)) goto out;
    if (i.nFileSizeHigh || !i.nFileSizeLow || i.nFileSizeLow > 8u*1024u*1024u) {
        ml_line("ETW refused: empty or out-of-bounds ETL.\r\n"); goto out;
    }
    stats("closed ETL bytes=",i.nFileSizeLow,"configured MiB=",ML_FILE_MB);
    log_file.LogFileName = file_name; log_file.ProcessTraceMode = PROCESS_TRACE_MODE_EVENT_RECORD;
    log_file.EventRecordCallback = record;
    TRACEHANDLE h = OpenTraceW(&log_file);
    if (h == INVALID_PROCESSTRACE_HANDLE) { status("OpenTraceW",GetLastError()); goto out; }
    status("OpenTraceW",ERROR_SUCCESS);
    stats("ETL eventsLost=",log_file.LogfileHeader.EventsLost,"buffersLost=",log_file.LogfileHeader.BuffersLost);
#ifdef MOCHA_ENDPOINT_JOIN
    /* The trace has stopped. The closed ETL and its parents are pinned while
       the launcher obtains the topology report and ProcessTrace scans the file. */
    identify_render_endpoint();
#endif
    ULONG e = ProcessTrace(&h,1,NULL,NULL); status("ProcessTrace",e);
    status("CloseTrace",CloseTrace(h));
out:
    release(&closed);
}

void ml_finish(void)
{
    if (phase == DONE) return;
    if (phase != OWNED) {
        phase = DONE; ml_line("ETW END: no owned session; inconclusive.\r\n"); return;
    }
    phase = DONE; /* never issue a second stop on a possibly recycled handle */
    ml_line("ETW END collection: stopping owned handle.\r\n");
    props();
    ULONG e = ControlTraceW(owner,NULL,&prop.p,EVENT_TRACE_CONTROL_STOP);
    status("ControlTraceW(STOP)",e);
    if (!e) {
        stats("eventsLost=",prop.p.EventsLost,"logBuffersLost=",prop.p.LogBuffersLost);
        stats("realTimeBuffersLost=",prop.p.RealTimeBuffersLost,"buffersWritten=",prop.p.BuffersWritten);
        read_closed();
    } else if (e == ERROR_WMI_INSTANCE_NOT_FOUND || e == ERROR_MORE_DATA) {
        ml_line("ETW session no longer active; stop loss counters unknown.\r\n"); read_closed();
    } else ml_line("ETW stop not confirmed; loss unknown; ETL not consumed.\r\n");
    release_path();
    stats("provider records=",count.provider,"other schema=",count.other);
    stats("board events=",count.board,"provider-only events=",count.unjoined);
    stats("invalid/unknown=",count.bad,"detail cap per scope=",4);
#ifdef MOCHA_ENDPOINT_JOIN
    stats("board failure HRESULTs=",count.board_failures,"board nonfailure HRESULTs=",count.board-count.board_failures);
    if (count.board_failures) {
        struct line line; line.n = 0;
        text(&line,"ETW first matched failure HR="); hex(&line,count.first_board_failure); emit(&line);
    } else ml_line("ETW no matched failure HRESULT observed; INCONCLUSIVE.\r\n");
#else
    if (!count.board) ml_line("ETW no board-attributed failure: INCONCLUSIVE, not success.\r\n");
#endif
    ml_line("ETW END reader.\r\n");
}
