/* On-demand Details 8. All report handles and process arguments stay on X:. */
#define STATE_NATIVE_MAX (384u * 1024u + 128u)
static BYTE state_report[STATE_NATIVE_MAX + 64u];
static DWORD state_count, state_error;
static const char *state_stage;
static BOOL state_used, state_has_error;

static const char *state_footer(DWORD rc) {
    switch (rc) {
    case 20: return "AUSTATE SNAPSHOT_ONLY rc=20\r\n";
    case 21: return "AUSTATE INCOMPLETE rc=21\r\n";
    case 22: return "AUSTATE REFUSED rc=22\r\n";
    case 23: return "AUSTATE TIMEOUT rc=23\r\n";
    default: return NULL;
    }
}

static BOOL state_prefix(const BYTE *data, DWORD size, const char *prefix) {
    for (DWORD i=0; prefix[i]; ++i)
        if (i>=size || data[i]!=(BYTE)prefix[i]) return FALSE;
    return TRUE;
}

/* Only the real exit code and a complete, matching native terminal line
 * commit a capture. Preserve every detail byte. A completed empty history is
 * a valid snapshot, so the launcher never requires or infers an event match. */
static BOOL state_transcript(const BYTE *data, DWORD size, DWORD rc) {
    const char *tail=state_footer(rc);
    if (!tail) return FALSE;
    DWORD n=length(tail);
    if (size<n || !state_prefix(data+size-n,n,tail)) return FALSE;
    DWORD end=size-n, line=0;
    for (DWORD i=0; i<end; ++i) {
        BYTE ch=data[i];
        if (ch=='\r') {
            if (i+1>=end || data[i+1]!='\n') return FALSE;
            DWORD len=i-line;
            if (state_prefix(data+line,len,"[triad]")) return FALSE;
            if (state_prefix(data+line,len,"AUSTATE ")) {
                for (DWORD j=line+8; j<i; ++j)
                    if (state_prefix(data+j,i-j," rc=")) return FALSE;
            }
            line=(++i)+1;
        } else if ((ch<32 && ch!='\t') || ch==127) return FALSE;
    }
    return line==end && (rc!=20 || end>0);
}

static void state_stop(const char *stage) { state_stage=stage; state_has_error=FALSE; }
static void state_win32(const char *stage, DWORD error) {
    state_stage=stage; state_error=error; state_has_error=TRUE;
}
static DWORD __stdcall state_wait(HANDLE process, DWORD budget) {
    DWORD waited=0;
    while (waited<budget) {
        DWORD slice=budget-waited; if (slice>5000) slice=5000;
        DWORD result=WaitForSingleObject(process,slice);
        if (!result) return 0;
        if (result!=258) {
            if (result==(DWORD)-1) state_win32("reader_wait",GetLastError());
            else state_stop("reader_wait");
            return result;
        }
        waited+=slice;
        if (waited<budget) status("[Details 8] AUSTATE","waited_ms",waited);
    }
    state_stop("reader_deadline");
    return 258;
}

static void state_capture(void) {
    LuDirs dirs;
    LuFileInfo info;
    both("[Details 8] Checking RAM log and reader.\r\n");
    if (!good_io) { state_stop("session_io"); return; }
    if (!lu_dirs(&dirs)) { state_stop("log_directories"); return; }
    /* Pin the checked path without share-write/delete from before the group
     * check through CreateProcessW and exit. Directory pins cover both parents. */
    HANDLE reader=CreateFileW(BASE L"AUSTATE.EXE",GENERIC_READ,FILE_SHARE_READ,NULL,
                              OPEN_EXISTING,LU_OPEN_REPARSE|FILE_ATTRIBUTE_NORMAL,NULL);
    HANDLE report=BAD;
    if (reader==BAD) { state_win32("reader_open",GetLastError()); goto done; }
    if (!hp_info(reader,&info) || !info.sizeLow || !group(29,1)) { state_stop("reader_hash"); goto done; }
    report=CreateFileW(LOGS L"AUSTATE.TXT",GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ,NULL,
                       1 /* CREATE_NEW */,LU_OPEN_REPARSE|FILE_ATTRIBUTE_NORMAL,NULL);
    if (report==BAD) { state_win32("new_report",GetLastError()); goto done; }
    if (!hp_info(report,&info) || info.sizeLow) { state_stop("new_report_identity"); goto done; }
    both("[Details 8] Starting AUSTATE. Launcher wait 30 s.\r\n");
    if (!good_io) { state_stop("session_io"); goto done; }
    Result result=run_with_wait("AUSTATE",BASE L"AUSTATE.EXE",L"",30000,report,state_wait);
    if (!SetHandleInformation(report,1,0)) { state_win32("clear_inherit",GetLastError()); goto done; }
    if (!result.valid) { if (!state_stage) state_stop("reader_launch_or_exit"); goto done; }
    if (!good_io) { state_stop("session_io"); goto done; }
    if (!state_footer(result.rc)) { state_stop("unexpected_exit"); goto done; }
    if (!hp_info(report,&info) || !info.sizeLow || info.sizeLow>STATE_NATIVE_MAX) {
        state_stop("report_identity_or_size"); goto done;
    }
    if (SetFilePointer(report,0,NULL,0)!=0) { state_win32("report_seek",GetLastError()); goto done; }
    DWORD got=0;
    if (!lu_read_at(report,state_report,info.sizeLow,&got) || got!=info.sizeLow) {
        state_stop("report_read"); goto done;
    }
    if (!state_transcript(state_report,got,result.rc)) { state_stop("report_transcript"); goto done; }
    char code[12]; number(result.rc,code);
    const char *footer[]={"\r\n[triad] native_exit=",code,"\r\n"};
    state_count=got;
    for (unsigned i=0; i<COUNT(footer); ++i)
        for (const char *s=footer[i]; *s; ++s) state_report[state_count++]=(BYTE)*s;
    emit(report,(const char *)state_report+got,state_count-got);
    if (!good_io) { state_stop("report_footer"); goto done; }
    __atomic_store_n(&state_committed,1,__ATOMIC_RELEASE);
    CloseHandle(reader);
    /* Keep the report and both directory pins until process exit for menu 7. */
    return;
done:
    if (report!=BAD) CloseHandle(report);
    if (reader!=BAD) CloseHandle(reader);
    lu_done(&dirs);
}

static void state_field_run(void) {
    const char *ack=state_used ? "[Details 8] Same attempt.\r\n" : "[Details 8] Accepted. Audio state origin.\r\n";
    screen(ack);
    if (!safe_pe()) { screen("[Details 8] STOP stage=ram_guard\r\n"); return; }
    put(session,ack);
    if (!state_used && good_io) { state_used=TRUE; state_capture(); }
    if (!good_io || !__atomic_load_n(&state_committed,__ATOMIC_ACQUIRE)) {
        both("[Details 8] STOP stage="); both(state_stage ? state_stage : "session_io");
        if (state_has_error) { char code[12]; number(state_error,code); both(" win32="); both(code); }
        both("\r\n"); return;
    }
    both("[Details 8] Verified report. Read-only audio state snapshot.\r\n");
    HANDLE out=GetStdHandle(STD_OUTPUT_HANDLE);
    for (DWORD off=0; off<state_count && good_io;) {
        DWORD chunk=state_count-off; if (chunk>2048) chunk=2048;
        emit(out,(const char *)state_report+off,chunk); off+=chunk;
    }
    if (!good_io) screen("[Details 8] Console or session output incomplete.\r\n");
}
