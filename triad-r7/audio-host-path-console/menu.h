/* v2 console-only presentation of the immutable audio path reader. */
#include "v1-checks.h"

#define HP_NATIVE_MAX (384u * 1024u + 128u)
/* group() and the other menu actions reuse scratch. Keep the committed bytes
 * separate so another selection cannot alter what a second 9 displays. */
static BYTE hp_report[HP_NATIVE_MAX + 64u];
static DWORD hp_count;
static const char *hp_reason;
static DWORD hp_error;
static BOOL hp_has_error;

static void hp_stop(const char *reason) {
    hp_reason=reason; hp_has_error=FALSE;
}
static void hp_win32(const char *reason, DWORD error) {
    hp_reason=reason; hp_error=error; hp_has_error=TRUE;
}
static void hp_explain(void) {
    both("[9] STOP stage="); both(hp_reason ? hp_reason : "incomplete_io");
    if (hp_has_error) { char num[12]; number(hp_error,num); both(" win32="); both(num); }
    both("; no verified report.\r\n");
}

/* Only menu 9 opts into visible, bounded waits. The shared launcher still owns
 * the child process, termination, handle flags and its real exit code. */
static DWORD __stdcall hp_wait(HANDLE process, DWORD budget) {
    DWORD waited=0;
    while (waited<budget) {
        DWORD slice=budget-waited; if (slice>5000) slice=5000;
        DWORD result=WaitForSingleObject(process,slice);
        if (result==0) return 0;
        if (result!=258 /* WAIT_TIMEOUT */) {
            if (result==(DWORD)-1) hp_win32("reader_wait",GetLastError());
            else hp_stop("reader_wait");
            return result;
        }
        waited+=slice;
        if (waited<budget) status("[9] AUPATH","waited_ms",waited);
    }
    hp_stop("reader_deadline");
    return 258;
}

static void hp_capture(void) {
    LuDirs dirs;
    both("[9] Checking RAM log and reader.\r\n");
    if (!good_io) { hp_stop("session_io"); return; }
    if (!lu_dirs(&dirs)) { hp_stop("log_directories"); return; }
    HANDLE h=CreateFileW(LOGS L"AUPATH.TXT",GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ,NULL,
                         1 /* CREATE_NEW */,LU_OPEN_REPARSE|FILE_ATTRIBUTE_NORMAL,NULL);
    LuFileInfo i;
    if (h==BAD) { hp_win32("new_report",GetLastError()); goto fail; }
    if (!hp_info(h,&i) || i.sizeLow) { hp_stop("new_report_identity"); goto fail; }
    if (!group(28,1)) { hp_stop("reader_hash"); goto fail; }
    both("[9] Starting AUPATH. Reader limit 20 s; launcher wait 30 s.\r\n");
    if (!good_io) { hp_stop("session_io"); goto fail; }
    Result r=run_with_wait("AUPATH",BASE L"AUPATH.EXE",L"",30000,h,hp_wait);
    if (!SetHandleInformation(h,1,0)) { hp_win32("clear_inherit",GetLastError()); goto fail; }
    if (!r.valid) { if (!hp_reason) hp_stop("reader_launch_or_exit"); goto fail; }
    if (!good_io) { hp_stop("session_io"); goto fail; }
    if (!hp_status(r.rc)) { hp_stop("unexpected_exit"); goto fail; }
    both("[9] Checking native report.\r\n");
    if (!good_io) { hp_stop("session_io"); goto fail; }
    if (!hp_info(h,&i) || !i.sizeLow || i.sizeLow>HP_NATIVE_MAX) { hp_stop("report_identity_or_size"); goto fail; }
    if (SetFilePointer(h,0,NULL,0)!=0) { hp_win32("report_seek",GetLastError()); goto fail; }
    DWORD got=0;
    if (!lu_read_at(h,hp_report,i.sizeLow,&got) || got!=i.sizeLow) { hp_stop("report_read"); goto fail; }
    hp_report[got]=0;
    if (!hp_transcript(hp_report,got,r.rc)) { hp_stop("report_transcript"); goto fail; }
    char rc[12]; number(r.rc,rc);
    const char *fields[]={"\r\n[triad] native_exit=",rc,"\r\n"};
    DWORD end=got;
    for (unsigned j=0;j<3;++j) {
        const char *s=fields[j]; while (*s) hp_report[end++]=(BYTE)*s++;
    }
    emit(h,(const char *)hp_report+got,end-got);
    if (!good_io) { hp_stop("report_footer"); goto fail; }
    hp_count=end;
    __atomic_store_n(&hp_committed,1,__ATOMIC_RELEASE);
    /* Keep the exclusive writer and both parent directory pins through exit,
     * as in v1. Menu 7 can open the committed, read-only view. */
    return;
fail:
    if (h!=BAD) CloseHandle(h);
    lu_done(&dirs);
}

static void hp_field_run(void) {
    const char *ack=hp_used ? "[9] Same attempt (no rerun).\r\n" : "[9] Accepted: host path.\r\n";
    /* Echo before even a registry lookup. Never write a log before the guard. */
    screen(ack);
    if (!safe_pe()) { screen("[9] STOP stage=ram_guard; no report displayed.\r\n"); return; }
    put(session,ack);
    if (!hp_used && good_io) { hp_used=TRUE; hp_capture(); }
    if (!good_io || !__atomic_load_n(&hp_committed,__ATOMIC_ACQUIRE)) { hp_explain(); return; }
    both("[9] Verified report (read only; not playback):\r\n");
    HANDLE out=GetStdHandle(STD_OUTPUT_HANDLE);
    for (DWORD off=0;off<hp_count && good_io;) {
        DWORD len=hp_count-off; if (len>2048) len=2048;
        emit(out,(const char *)hp_report+off,len); off+=len;
    }
    if (!good_io) screen("[9] Console or session output incomplete.\r\n");
}
