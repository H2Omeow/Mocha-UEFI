/* Compiled with the Win32 ETW test harness and MOCHA_ENDPOINT_JOIN. */
#define TEST_RENDER "{0.0.0.00000000}.{12345678-89ab-4cde-8123-456789abcdef}"
#define TEST_OTHER "{0.0.0.00000000}.{12345678-89ab-4cde-8123-456789abcdee}"
#define TEST_PHYSICAL "ACPI\\MOCH0002\\0"
#define TEST_SOFTWARE "SWD\\MMDEVAPI\\" TEST_RENDER
#define TEST_BOARD_GUARD \
    "  target.instance=" TEST_PHYSICAL "\r\n" \
    "  target.version=0.2.0.0\r\n" \
    "target.cfgret=0 flags=0x00000008 problem=0\r\n"

/* The commit appends the launcher's native_exit after the ARM reader footer. */
static const unsigned char verified_report[] =
    TEST_BOARD_GUARD "  board_render_id=" TEST_RENDER "\r\n"
    "public_GetState=0x00000004\r\nregistry_DeviceState=0x00000004\r\n"
    "source=LOCAL_CHANNEL Audio/Operational\r\nEventLog service state=4\r\n"
    "channel_enabled=1\r\nchannel_file=ABSENT win32=2\r\n"
    "EvtQuery Audio/Operational error=50\r\n" TEST_BOARD_GUARD
    "event65=QUERY_FAILED scanned=0 matched=0 shown=0 (newest first)\r\n"
    "AUSTATE INCOMPLETE rc=21\r\n\r\n[triad] native_exit=21\r\n";
static const unsigned char *report_input;
static unsigned report_bytes, report_calls;
static unsigned foreign_before, matching_after, nonmatching_controls, successful_before;

int ml_board_report(const unsigned char **bytes, unsigned *length)
{
    assert(ended && opened == 1 && !process && !close_trace && ++report_calls == 1);
    for (unsigned i=1; i<=4; ++i) assert(issued[i]);
    *bytes = report_input;
    *length = report_bytes;
    return report_input != NULL;
}

static void submit_event(const char *instance, const char *endpoint, const char *hwid, uint32_t hr)
{
    seed(instance,endpoint,hwid);
    for (unsigned i=0; i<4; ++i) payload[1+i]=(uint8_t)(hr >> (8*i));
    log_file.EventRecordCallback(&event);
}

static void send_endpoint_events(void)
{
    assert(report_calls == 1);
    for (unsigned i=0; i<foreign_before; ++i)
        submit_event(TEST_PHYSICAL,TEST_OTHER,TEST_RENDER,0x80070005u);
    for (unsigned i=0; i<successful_before; ++i)
        submit_event(TEST_SOFTWARE,TEST_RENDER,"audio",0);
    for (unsigned i=0; i<matching_after; ++i)
        submit_event(TEST_SOFTWARE,TEST_RENDER,"audio",0x88890004u);
    if (nonmatching_controls) {
        submit_event(TEST_RENDER,"",TEST_RENDER,0x80070005u);
        submit_event(TEST_SOFTWARE,TEST_RENDER "0",TEST_RENDER,0x80070005u);
        submit_event(TEST_PHYSICAL,"{0.0.0.00000000}.{12345678-89AB-4cde-8123-456789abcdef}","",0x80070005u);
        seed(TEST_SOFTWARE,TEST_RENDER,"audio");
        --event.UserDataLength; /* truncated third field invalidates the entire event */
        log_file.EventRecordCallback(&event);
    }
}

static void scenario(unsigned foreign, unsigned matching)
{
    reset();
    foreign_before=foreign;
    matching_after=matching;
    nonmatching_controls=0;
    successful_before=0;
    report_calls=0;
    report_input=verified_report;
    report_bytes=sizeof(verified_report)-1;
}

static unsigned occurrences(const char *needle)
{
    unsigned n=0;
    for (const char *s=out; (s=strstr(s,needle)) != NULL; s+=strlen(needle)) ++n;
    return n;
}

int main(void)
{
    scenario(4,1);
    run();
    assert(count.board==1 && count.unjoined==4 && count.provider==5 && !count.bad);
    assert(occurrences("ETW BOARD DeviceCreationFailure HR=0x88890004")==1);
    assert(strstr(out,"ETW board_render_id=" TEST_RENDER "\r\n"));
    assert(strstr(out,"board events=1 provider-only events=4"));
    assert(stop==1 && close_trace==1 && report_calls==1);

    scenario(11,7);
    nonmatching_controls=1;
    run();
    assert(count.provider==22 && count.board==7 && count.unjoined==14 && count.bad==1);
    assert(occurrences("ETW BOARD DeviceCreationFailure HR=")==4);
    assert(occurrences("ETW PROVIDER DeviceCreationFailure HR=")==4);
    assert(!strstr(out,"ETW BOARD DeviceCreationFailure HR=0x80070005"));

    scenario(0,1);
    successful_before=4;
    run();
    assert(count.board==5 && count.board_failures==1 && !count.unjoined);
    assert(occurrences("ETW BOARD DeviceCreationFailure HR=0x00000000")==4);
    assert(!strstr(out,"ETW BOARD DeviceCreationFailure HR=0x88890004"));
    assert(strstr(out,"ETW first matched failure HR=0x88890004"));
    assert(strstr(out,"board failure HRESULTs=1 board nonfailure HRESULTs=4"));
    scenario(0,1);
    report_input=NULL; report_bytes=0;
    run();
    assert(!count.board && count.unjoined==1 && strstr(out,"all records unassigned"));
    assert(!strstr(out,"ETW board_render_id=") && strstr(out,"INCONCLUSIVE"));
    scenario(0,1);
    --report_bytes;
    run();
    assert(!count.board && count.unjoined==1 && strstr(out,"all records unassigned"));

    scenario(0,0); fail_open=1; run(); assert(!report_calls && !process && !close_trace);
    scenario(0,0); fail_stop=5; run(); assert(!report_calls && !opened);
    scenario(0,0); fail_size=1; run(); assert(!report_calls && !opened);
    scenario(0,0); fail_process=1223; run(); assert(report_calls==1 && close_trace==1);
    assert(strstr(out,"ProcessTrace status=0x000004C7") && strstr(out,"INCONCLUSIVE"));
    scenario(0,0); /* also checks every guard and file handle was released */
    puts("PASS: fifth event attributed by complete render ID; wrong fields, quotas, missing reports and ETW failures checked");
    return 0;
}
