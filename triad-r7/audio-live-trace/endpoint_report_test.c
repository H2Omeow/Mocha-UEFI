/* Host-only. The ID below is synthetic. The state and error-50 sequence follow
 * the photographed channel query and the packaged reader's full native replay. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "endpoint_report.h"

#define ID "{0.0.0.00000000}.{12345678-89aB-4CdE-8123-456789abCDef}"
#define INSTANCE "  target.instance=ACPI\\MOCH0002\\0\r\n"
#define VERSION "  target.version=0.2.0.0\r\n"
#define CONFIG "target.cfgret=0 flags=0x00000008 problem=0\r\n"
#define BOARD INSTANCE VERSION CONFIG
#define ID_LINE "  board_render_id=" ID "\r\n"
#define PUBLIC "public_GetState=0x00000004\r\n"
#define RAW "registry_DeviceState=0x00000004\r\n"
#define START BOARD ID_LINE PUBLIC RAW
#define SOURCE "source=LOCAL_CHANNEL Audio/Operational\r\n"
#define RUNNING "EventLog service state=4\r\n"
#define ENABLED "channel_enabled=1\r\n"
#define ABSENT "channel_file=ABSENT win32=2\r\n"
#define CHANNEL SOURCE RUNNING ENABLED ABSENT
#define QUERY50 "EvtQuery Audio/Operational error=50\r\n"
#define COUNTS(scanned,matched,shown) " scanned=" #scanned " matched=" #matched " shown=" #shown " (newest first)\r\n"
#define SUMMARY(result,s,m,n) "event65=" #result COUNTS(s,m,n)
#define NATIVE20 "AUSTATE SNAPSHOT_ONLY rc=20\r\n"
#define NATIVE21 "AUSTATE INCOMPLETE rc=21\r\n"
#define LAUNCH20 "\r\n[triad] native_exit=20\r\n"
#define LAUNCH21 "\r\n[triad] native_exit=21\r\n"
#define TAIL20 NATIVE20 LAUNCH20
#define TAIL21 NATIVE21 LAUNCH21
#define RECORD "record=0x0000000289abcdef UTC_FILETIME=0x01dae3f4a17328cb NewState=0x00000004\r\n"

static const char error50[] = START CHANNEL QUERY50 BOARD SUMMARY(QUERY_FAILED,0,0,0) TAIL21;
static const char empty[] = START BOARD SUMMARY(SCANNED,0,0,0) TAIL20;
static unsigned checks;
_Static_assert(sizeof(ID) == 56, "fixture ID length including NUL");

static void check(const void *data, size_t n, const char *want, int line)
{
    static const char zeros[56];
    char guarded[58];
    memset(guarded, '!', sizeof(guarded));
    int got = ml_report_endpoint(data, n, guarded + 1);
    if (got != (want != NULL) || memcmp(guarded + 1, want ? want : zeros, 56) ||
        guarded[0] != '!' || guarded[57] != '!') {
        fprintf(stderr, "line %d, case %u, %zu bytes: expected %d, got %d\n", line, checks + 1, n, want != NULL, got);
        exit(1);
    }
    ++checks;
}
#define CHECK(data,n,want) check(data,n,want,__LINE__)

static void splice(const char *base, size_t at, size_t drop, const char *insert, size_t add,
                   const char *want, int line)
{
    char buf[4096];
    size_t size = strlen(base);
    assert(at <= size && drop <= size - at && size - drop + add <= sizeof(buf));
    memcpy(buf, base, at);
    memcpy(buf + at, insert, add);
    memcpy(buf + at + add, base + at + drop, size - at - drop);
    check(buf, size - drop + add, want, line);
}

static void replace(const char *base, const char *from, const char *to, const char *want, int line)
{
    const char *p = strstr(base, from);
    assert(p);
    splice(base, (size_t)(p - base), strlen(from), to, strlen(to), want, line);
}
#define REPLACE(base,from,to,want) replace(base,from,to,want,__LINE__)

static void check_history(const char *history, const char *summary, const char *tail, const char *want, int line)
{
    char buf[4096];
    int n = snprintf(buf, sizeof(buf), "%s%s%s%s%s", START, history, BOARD, summary, tail);
    assert(n > 0 && (size_t)n < sizeof(buf));
    check(buf, (size_t)n, want, line);
}
#define HISTORY(detail,summary,tail,want) check_history(detail,summary,tail,want,__LINE__)

static void native_reports(void)
{
    CHECK(error50, sizeof(error50) - 1, ID);
    CHECK(empty, sizeof(empty) - 1, ID);
    HISTORY(CHANNEL, SUMMARY(SCANNED,0,0,0), TAIL20, ID);
    HISTORY(CHANNEL RECORD, SUMMARY(SCANNED,1,1,1), TAIL20, ID);
    HISTORY(RECORD "EvtNext error=1460\r\n", SUMMARY(NEXT_FAILED,1,1,1), TAIL21, ID);
    HISTORY("EvtRender error=122 bytes=16448\r\n", SUMMARY(RENDER_FAILED,1,0,0), TAIL21, ID);
    HISTORY("", SUMMARY(INVALID_RECORD,0,0,0), TAIL21, ID);
    HISTORY(RECORD, SUMMARY(INVALID_RECORD,2,1,1), TAIL21, ID);
    HISTORY("", SUMMARY(SCAN_LIMIT,128,0,0), TAIL21, ID);
    HISTORY("EvtQuery RAM EVTX error=50\r\n", SUMMARY(QUERY_FAILED,0,0,0), TAIL21, ID);
    HISTORY("RAM EVTX attributes error=2\r\n", SUMMARY(FILE_UNAVAILABLE,0,0,0), TAIL21, ID);
    HISTORY(SOURCE "EventLog service state=1\r\n", SUMMARY(EVENTLOG_UNAVAILABLE,0,0,0), TAIL21, ID);
    HISTORY("history.endpointId=" ID "\r\n", SUMMARY(SCANNED,0,0,0), TAIL20, ID);
    HISTORY("metadata=  board_render_id={0.0.0.00000000}.{aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee}\r\n",
            SUMMARY(SCANNED,0,0,0), TAIL20, ID);
}

static void identity_and_states(void)
{
    REPLACE(empty, INSTANCE, "  target.instance=AcPi\\mOcH0002\\0\r\n", ID);
    REPLACE(empty, CONFIG, "target.cfgret=0 flags=0x018000ca problem=0\r\n", ID);
    REPLACE(empty, "0x00000008 problem=0\r\nevent65", "0x018000ca problem=0\r\nevent65", ID);
    REPLACE(empty, INSTANCE, "  target.instance=ACPI\\MOCH0002\\1\r\n", NULL);
    REPLACE(empty, VERSION, "  target.version=0.2.0.1\r\n", NULL);
    REPLACE(empty, CONFIG, "target.cfgret=1 flags=0x00000008 problem=0\r\n", NULL);
    REPLACE(empty, CONFIG, "target.cfgret=0 flags=0x0000000G problem=0\r\n", NULL);
    REPLACE(empty, CONFIG, "target.cfgret=0 flags=0x00000408 problem=0\r\n", NULL);
    REPLACE(empty, "problem=0\r\nevent65", "problem=1\r\nevent65", NULL);
    REPLACE(empty, "0x00000008 problem=0\r\nevent65", "0x00000000 problem=0\r\nevent65", NULL);
    REPLACE(empty, ID_LINE, "board_render_id=" ID "\r\n", NULL);
    REPLACE(empty, ID_LINE, "   board_render_id=" ID "\r\n", NULL);
    REPLACE(empty, ID_LINE, "  opaque_endpoint_id=" ID "\r\n", NULL);
    REPLACE(empty, ID_LINE, "  target.instance=" ID "\r\n", NULL);
    REPLACE(empty, ID_LINE, "ETW endpointId=  board_render_id=" ID "\r\n", NULL);
    REPLACE(empty, ID_LINE, "  board_render_id=NA (display limit/type)\r\n", NULL);
    REPLACE(empty, ID_LINE, "  board_render_id=" ID "x\r\n", NULL);
    REPLACE(empty, ID_LINE, "  board_render_id=" ID " \r\n", NULL);
    REPLACE(empty, "{0.0.0.00000000}", "{0.0.1.00000000}", NULL);
    REPLACE(empty, "CDef}", "CDe}", NULL);
    REPLACE(empty, "CDef}", "CD...}", NULL);
    REPLACE(empty, "CDef}", "CDe\\}", NULL);
    size_t at = (size_t)(strstr(empty, ID) - empty);
    for (size_t i = 0; i < sizeof(ID) - 1; ++i) splice(empty, at + i, 1, "!", 1, NULL, __LINE__);

    REPLACE(empty, PUBLIC, "public_GetState=0x00000001\r\n", ID);
    REPLACE(empty, PUBLIC, "public_GetState=0x00000002\r\n", ID);
    REPLACE(empty, PUBLIC, "public_GetState=0x00000008\r\n", ID);
    REPLACE(empty, PUBLIC, "public_GetState=0x00000003\r\n", NULL);
    REPLACE(empty, PUBLIC, "public_GetState=0x4\r\n", NULL);
    REPLACE(empty, RAW, "registry_DeviceState=0xe0000004\r\n", ID);
    REPLACE(empty, RAW, "registry_DeviceState=" ID "\r\n", NULL);
    static const char *const raw_errors[] = {
        "OPEN_KEY win32=5 type=0 bytes=0", "QUERY_VALUE_INFO win32=2 type=0 bytes=0",
        "WRONG_TYPE win32=0 type=3 bytes=8", "WRONG_SIZE win32=0 type=4 bytes=8",
        "READ_VALUE win32=5 type=4 bytes=4", "METADATA_CHANGED win32=0 type=3 bytes=4"
    };
    for (size_t i = 0; i < sizeof(raw_errors) / sizeof(raw_errors[0]); ++i) {
        char raw[100];
        snprintf(raw, sizeof(raw), "registry_DeviceState=%s\r\n", raw_errors[i]);
        REPLACE(empty, RAW, raw, ID);
    }
    REPLACE(empty, RAW, "registry_DeviceState=OPEN_KEY win32=4294967296 type=0 bytes=0\r\n", NULL);
    REPLACE(empty, RAW, "registry_DeviceState=READ_VALUE win32=5 type=3 bytes=\r\n", NULL);
    REPLACE(empty, RAW, "registry_DeviceState=ID_NOT_LOCAL_RENDER_15035 win32=0 type=0 bytes=0\r\n", NULL);
}

static void framing(void)
{
    /* Remove and duplicate each whole line, including either board check, the
     * ID/state lines, the post-check summary, the blank line and both footers. */
    for (const char *p = empty; *p;) {
        const char *end = strstr(p, "\r\n");
        assert(end);
        size_t at = (size_t)(p - empty), n = (size_t)(end + 2 - p);
        splice(empty, at, n, "", 0, NULL, __LINE__);
        splice(empty, at, 0, p, n, NULL, __LINE__);
        p = end + 2;
    }
    REPLACE(empty, ID_LINE PUBLIC, PUBLIC ID_LINE, NULL);
    REPLACE(empty, PUBLIC RAW, RAW PUBLIC, NULL);
    REPLACE(empty, RAW BOARD, BOARD RAW, NULL);
    REPLACE(empty, BOARD SUMMARY(SCANNED,0,0,0), SUMMARY(SCANNED,0,0,0) BOARD, NULL);
    REPLACE(empty, ID_LINE, "event65=" ID "\r\n", NULL);
    REPLACE(empty, ID_LINE, "topology=\r\n +=" ID "\r\n", NULL);
    REPLACE(empty, ID_LINE, "", NULL);
    REPLACE(error50, QUERY50, ID_LINE, NULL);
    REPLACE(error50, QUERY50, " board_render_id=" ID "\r\n", NULL);
    REPLACE(error50, QUERY50, "\tBOARD_RENDER_ID=" ID "\r\n", NULL);
    REPLACE(error50, QUERY50, "\t[triad] native_exit=21\r\n", NULL);
    REPLACE(error50, QUERY50, "Report truncated.\r\n", NULL);
    REPLACE(error50, QUERY50, "Board endpoint or state changed or could not be rechecked. History discarded.\r\n", NULL);
    REPLACE(error50, QUERY50, "history=unterminated", NULL);
    REPLACE(error50, QUERY50, "ok\nnot a line\r\n", NULL);
    REPLACE(error50, QUERY50, "ok\rbad\r\n", NULL);
    REPLACE(error50, QUERY50, "\r\n", NULL);
    REPLACE(error50, QUERY50, TAIL20, NULL);
    REPLACE(error50, "QUERY_FAILED scanned=", "CROPPED scanned=", NULL);
    REPLACE(error50, " scanned=0", " scanned=", NULL);
    REPLACE(error50, " shown=0", " shown=4294967296", NULL);
    REPLACE(error50, " (newest first)", "", NULL);
    REPLACE(empty, TAIL20, NATIVE20 LAUNCH21, NULL);
    REPLACE(error50, TAIL21, NATIVE21 LAUNCH20, NULL);
    REPLACE(empty, TAIL20, TAIL21, NULL);
    REPLACE(error50, TAIL21, TAIL20, NULL);
    REPLACE(error50, TAIL21, NATIVE21, NULL);
    REPLACE(error50, TAIL21, LAUNCH21, NULL);
    REPLACE(error50, TAIL21, "AUSTATE REFUSED rc=22\r\n\r\n[triad] native_exit=22\r\n", NULL);
    REPLACE(error50, TAIL21, "AUSTATE TIMEOUT rc=23\r\n\r\n[triad] native_exit=23\r\n", NULL);
    REPLACE(error50, TAIL21, TAIL21 "extra\r\n", NULL);
    static const char refused[] = "Board endpoint or state changed or could not be rechecked. History discarded.\r\n"
                                  "AUSTATE REFUSED rc=22\r\n\r\n[triad] native_exit=22\r\n";
    static const char timeout[] = "20 s timeout; history discarded.\r\nAUSTATE TIMEOUT rc=23\r\n\r\n[triad] native_exit=23\r\n";
    static const char no_worker[] = "Worker unavailable; no history.\r\n" TAIL21;
    CHECK(refused, sizeof(refused) - 1, NULL);
    CHECK(timeout, sizeof(timeout) - 1, NULL);
    CHECK(no_worker, sizeof(no_worker) - 1, NULL);
}

static void limits(void)
{
    /* Each counted prefix ends at the actual array boundary; ASan can catch
     * any lookahead, including a CR whose LF lies just outside the input. */
    unsigned char edge[sizeof(error50) - 1];
    for (size_t n = 0; n <= sizeof(edge); ++n) {
        unsigned char *p = edge + sizeof(edge) - n;
        memcpy(p, error50, n);
        CHECK(p, n, n == sizeof(edge) ? ID : NULL);
    }
    for (size_t i = 0; i < sizeof(edge); ++i) {
        unsigned char saved = edge[i];
        edge[i] = 0;
        CHECK(edge, sizeof(edge), NULL);
        edge[i] = saved;
    }
    size_t at = (size_t)(strstr(error50, QUERY50) - error50);
    for (unsigned c = 1; c < 256; ++c) {
        if (c == '\t' || (c >= 32 && c < 127)) continue;
        char bad = (char)c;
        splice(error50, at + 1, 1, &bad, 1, NULL, __LINE__);
    }
    CHECK(NULL, 0, NULL);
    CHECK(NULL, sizeof(edge), NULL);
    CHECK(edge, SIZE_MAX, NULL);
    CHECK(error50, sizeof(error50), NULL); /* A trailing NUL is outside state_count. */
    assert(!ml_report_endpoint(edge, sizeof(edge), NULL));

    /* Exercise the exact launcher size ceiling with one opaque history line. */
    static char maximum[384u * 1024u + 128u + sizeof(LAUNCH21)];
    size_t limit = sizeof(maximum) - 1, prefix = sizeof(START) - 1;
    size_t suffix = strlen(empty) - prefix;
    memcpy(maximum, empty, prefix);
    memset(maximum + prefix, 'x', limit - prefix - suffix - 2);
    memcpy(maximum + limit - suffix - 2, "\r\n", 2);
    memcpy(maximum + limit - suffix, empty + prefix, suffix);
    CHECK(maximum, limit, ID);
    CHECK(maximum, limit + 1, NULL);
    CHECK((const unsigned char *)"", limit + 1, NULL);
}

int main(void)
{
    native_reports();
    identity_and_states();
    framing();
    limits();
    printf("PASS: %u host AUSTATE endpoint checks\n", checks);
    return 0;
}
