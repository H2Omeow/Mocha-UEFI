/* Host Win32 boundaries. The staged production capture, writer and waiter run unchanged. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#define __stdcall
#define TRUE 1
#define FALSE 0
#define BAD (-1)
#define COUNT(x) (sizeof(x)/sizeof((x)[0]))
#define BASE L"X:\\MochaTriad\\"
#define LOGS BASE L"Logs\\"
#define GENERIC_READ 1
#define GENERIC_WRITE 2
#define FILE_SHARE_READ 8
#define OPEN_EXISTING 3
#define LU_REPARSE 0x400
#define LU_OPEN_REPARSE 0x200000
#define FILE_ATTRIBUTE_DIRECTORY 0x10
#define FILE_ATTRIBUTE_NORMAL 0x80
#define STD_OUTPUT_HANDLE ((DWORD)-11)
typedef uint32_t DWORD;
typedef unsigned UINT;
typedef uint8_t BYTE;
typedef int BOOL, HANDLE;
typedef wchar_t WCHAR;
typedef const WCHAR *LPCWSTR;
typedef struct { DWORD attributes,links,sizeLow,sizeHigh; } LuFileInfo;
typedef struct { HANDLE base,logs; } LuDirs;
typedef struct { BOOL valid; DWORD rc; BOOL fresh; } Result;
typedef struct { DWORD cb,flags; HANDLE stdInput,stdOutput,stdError; } STARTUPINFOW;
typedef struct { HANDLE thread,process; } PROCESS_INFORMATION;
static BOOL good_io=TRUE, guarded, parents, reader, report, inherit, killed;
static unsigned calls, launches, creates, waits, delays;
#define HAVE_AUDIO_HOST_PATH 1
static DWORD exit_code,error;
static HANDLE session=2;
static const char *scenario;
#define IS(name) (!strcmp(scenario,name))
#define CAP (400u*1024u)
static char console[CAP+8192], journal[8192], file[CAP+256], body[CAP];
static size_t nc,nj,nf,nb,pos;
static void append(char *dest,size_t *used,size_t cap,const void *data,size_t n) {
    assert(*used+n<cap); memcpy(dest+*used,data,n); *used+=n; dest[*used]=0;
}
static HANDLE GetStdHandle(DWORD which) { return which==STD_OUTPUT_HANDLE ? 1 : 3; }
static DWORD GetLastError(void) { return error; }
static BOOL WriteFile(HANDLE h,const char *s,DWORD size,DWORD *used,void *overlapped) {
    assert(!overlapped); *used=size;
    if (h==1) append(console,&nc,sizeof(console),s,size);
    else if (h==session) { assert(guarded); append(journal,&nj,sizeof(journal),s,size); }
    else {
        assert(h==9 && report && pos==nf);
        if (IS("footer")) { *used=0; return FALSE; }
        append(file,&nf,sizeof(file),s,size); pos=nf;
    }
    return TRUE;
}
#include "io.inc"
#include "names.inc"
static BOOL safe_pe(void) {
    assert(strstr(console,"[Details 8] Accepted.") || strstr(console,"[Details 8] Same attempt."));
    return guarded=!IS("guard");
}
static BOOL lu_dirs(LuDirs *d) {
    assert(guarded && !parents && strstr(console,"Checking RAM log"));
    if (IS("dirs")) return FALSE;
    *d=(LuDirs){10,11}; return parents=TRUE;
}
static void lu_done(LuDirs *d) { assert(parents && d->base==10 && d->logs==11); parents=FALSE; }
static HANDLE CreateFileW(LPCWSTR name,DWORD access,DWORD share,void *sa,DWORD mode,DWORD flags,void *tmpl) {
    assert(parents && !report && share==FILE_SHARE_READ && !sa && !tmpl && flags==(LU_OPEN_REPARSE|FILE_ATTRIBUTE_NORMAL));
    if (!wcscmp(name,BASE L"AUSTATE.EXE")) {
        assert(!reader && access==GENERIC_READ && mode==OPEN_EXISTING);
        if (IS("absent")) { error=2; return BAD; }
        reader=TRUE; return 8;
    }
    assert(!wcscmp(name,LOGS L"AUSTATE.TXT") && reader && access==(GENERIC_READ|GENERIC_WRITE) && mode==1);
    ++creates;
    if (IS("stale")) { error=80; return BAD; }
    report=TRUE; return 9;
}
static BOOL GetFileInformationByHandle(HANDLE h,LuFileInfo *i) {
    if (h==8) { assert(reader); *i=(LuFileInfo){IS("reader_reparse")?LU_REPARSE:FILE_ATTRIBUTE_NORMAL,IS("reader_links")?2u:1u,32768,0}; }
    else {
        assert(h==9 && report); *i=(LuFileInfo){IS("log_reparse")?LU_REPARSE:FILE_ATTRIBUTE_NORMAL,
            IS("links")?2u:1u,IS("oversize")&&launches?CAP:(DWORD)nf,IS("size_high")&&launches?1u:0u};
    }
    return TRUE;
}
#include "file-info.inc"
static BOOL group(unsigned id,unsigned count) { assert(id==29 && count==1 && parents && reader && !report); return !IS("hash"); }
static BOOL wcopy(WCHAR *dest,unsigned cap,LPCWSTR s) { if (wcslen(s)>=cap) return FALSE; wcscpy(dest,s); return TRUE; }
static BOOL wappend(WCHAR *dest,unsigned cap,LPCWSTR s) { if(wcslen(s)+wcslen(dest)>=cap) return FALSE; wcscat(dest,s); return TRUE; }
static BOOL SetHandleInformation(HANDLE h,DWORD mask,DWORD flags) {
    assert(report && h==9 && mask==1);
    if (IS("inherit") && flags) { error=5; return FALSE; }
    if (IS("clear") && !flags) { error=6; return FALSE; }
    inherit=!!flags; return TRUE;
}
static BOOL CreateProcessW(LPCWSTR exe,WCHAR *line,void *ps,void *ts,BOOL inherit_handles,DWORD flags,
                           void *env,LPCWSTR cwd,STARTUPINFOW *si,PROCESS_INFORMATION *pi) {
    assert(parents && reader && report && inherit && !ps && !ts && inherit_handles && !flags && !env);
    assert(!wcscmp(cwd,BASE) && !wcscmp(exe,BASE L"AUSTATE.EXE") && !wcscmp(line,L"\"" BASE L"AUSTATE.EXE\""));
    assert(si->cb==sizeof(*si) && si->flags==0x100 && si->stdInput==3 && si->stdOutput==9 && si->stdError==9);
    assert(strstr(console,"Starting AUSTATE") && strstr(journal,"Starting AUSTATE")); ++calls;
    if (IS("create")) { error=2; return FALSE; }
    ++launches; *pi=(PROCESS_INFORMATION){61,62}; return TRUE;
}
static void CloseHandle(HANDLE h) {
    if (h==8) { assert(reader); reader=FALSE; }
    else if (h==9) { assert(report); report=FALSE; }
    else assert(h==61 || h==62);
}
static DWORD WaitForSingleObject(HANDLE h,DWORD ms) {
    assert(h==62 && reader && report && parents);
    if (killed) { assert(ms==1000); return 0; }
    assert(ms==5000 && waits<6); ++waits;
    if (IS("wait")) { error=6; return (DWORD)-1; }
    if (IS("deadline") || waits<=delays) return 258;
    pos=nf=nb; memcpy(file,body,nb); return 0;
}
static BOOL GetExitCodeProcess(HANDLE h,DWORD *rc) {
    assert(h==62); if (IS("exit_error")) { error=6; return FALSE; } *rc=exit_code; return TRUE;
}
static BOOL TerminateProcess(HANDLE h,DWORD rc) { assert(h==62 && rc==124 && !killed); return killed=TRUE; }
static DWORD SetFilePointer(HANDLE h,DWORD off,void *high,DWORD method) {
    assert(report && h==9 && !off && !high && !method); if (IS("seek")) { error=87; return (DWORD)-1; } pos=0; return 0;
}
static BOOL lu_read_at(HANDLE h,BYTE *dest,DWORD wanted,DWORD *got) {
    assert(report && !pos && h==9 && wanted==nf); *got=wanted-IS("short_read"); memcpy(dest,file,*got); pos=*got; return !IS("read");
}
#include "run.inc"
#include "menu.h"

int main(int argc,char **argv) {
    assert(argc==5); scenario=argv[1]; exit_code=(DWORD)strtoul(argv[2],NULL,10); delays=(unsigned)atoi(argv[3]);
    const char *expected=argv[4]; BOOL success=!strcmp(expected,"ok");
    nb=fread(body,1,sizeof(body)-1,stdin); assert(!ferror(stdin) && feof(stdin));
    if (IS("stale")) append(file,&nf,sizeof(file),"stale content",13);
    assert(!lu_name_ok(L"AuState.TxT") && !lu_name_ok(L"AUPATH.TXT") && lu_name_ok(L"SESSION.TXT"));
    unsigned first_launch=0,first_call=0,first_create=0,first_wait=0;
    for (int pass=0; pass<2; ++pass) {
        nc=nj=0; console[0]=journal[0]=0; guarded=FALSE; state_field_run();
        const char *ack=pass && !IS("guard")?"[Details 8] Same attempt.":"[Details 8] Accepted.";
        assert(!strncmp(console,ack,strlen(ack)) && !reader && (!pass || !strstr(console,"Starting AUSTATE")));
        if (IS("guard")) assert(nj==0); else assert(!strncmp(journal,ack,strlen(ack)));
        assert(lu_name_ok(L"AuState.TxT")==success && !lu_name_ok(L"AUPATH.TXT") && lu_name_ok(L"NATIVE.TXT"));
        if (success) {
            assert(state_committed && parents && report && launches==1 && creates==1 && !killed && waits==delays+1);
            char footer[64]; snprintf(footer,sizeof(footer),"\r\n[triad] native_exit=%u\r\n",exit_code);
            assert(nf==nb+strlen(footer) && !memcmp(file,body,nb) && !memcmp(file+nb,footer,strlen(footer)));
            assert(strstr(console,"Verified report.") && nc>=nf && !memcmp(console+nc-nf,file,nf));
            if (!pass) for (unsigned i=1;i<=delays;++i) {
                char text[64];snprintf(text,sizeof(text),"waited_ms=%u",5000*i);assert(strstr(console,text) && strstr(journal,text));
            }
        } else {
            assert(!state_committed && !report && !parents && strstr(console,expected) && !strstr(console,"Verified report."));
            assert(!strstr(console,"[triad] native_exit=") && !strstr(console,"stale content"));
            if (!IS("guard")) assert(strstr(journal,expected));
            if (IS("stale")) assert(!strcmp(file,"stale content"));
            if (IS("deadline")) assert(waits==6 && killed && !strstr(console,"AUSTATE TIMEOUT rc=23"));
        }
        if (pass) assert(launches==first_launch && calls==first_call && creates==first_create && waits==first_wait);
        else { first_launch=launches; first_call=calls; first_create=creates; first_wait=waits; }
    }
    return 0;
}
