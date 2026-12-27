/* Host Win32 boundary for the staged production capture, wait, and child launcher. */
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
#define LU_REPARSE 0x400
#define LU_OPEN_REPARSE 0x200000
#define FILE_ATTRIBUTE_NORMAL 0x80
#define FILE_ATTRIBUTE_DIRECTORY 0x10
#define STD_OUTPUT_HANDLE ((DWORD)-11)
typedef uint32_t DWORD;
typedef uint8_t BYTE;
typedef int BOOL, HANDLE;
typedef wchar_t WCHAR;
typedef const WCHAR *LPCWSTR;
typedef struct {DWORD attributes,links,sizeLow,sizeHigh;} LuFileInfo;
typedef struct {HANDLE base,logs;} LuDirs;
typedef struct {BOOL valid;DWORD rc;BOOL fresh;} Result;
typedef struct {DWORD cb,flags;HANDLE stdInput,stdOutput,stdError;} STARTUPINFOW;
typedef struct {HANDLE thread,process;} PROCESS_INFORMATION;
static int good_io=1,session=2,on_guard,dirs,held,inherit,killed,calls,launches,attempts,waits,ticks;
static unsigned hp_committed;
static DWORD exit_code,err;
static const char *scenario;
#define IS(s) (!strcmp(scenario,s))
#define CAP (400u*1024u)
static char console[CAP+4096],journal[8192],file[CAP+256],body[CAP];
static size_t nc,nj,nf,nb,pos;
static HANDLE GetStdHandle(DWORD type){return type==STD_OUTPUT_HANDLE ? 1 : 3;}
static DWORD GetLastError(void){return err;}
static void append(char *p,size_t *n,size_t cap,const char *s,size_t z){assert(*n+z<cap);memcpy(p+*n,s,z);*n+=z;p[*n]=0;}
static int WriteFile(HANDLE h,const char *s,DWORD n,DWORD *used,void *ov){
    assert(!ov); *used=n;
    if(h==1) append(console,&nc,sizeof(console),s,n);
    else if(h==session){assert(on_guard);append(journal,&nj,sizeof(journal),s,n);}
    else{assert(h==9 && held && pos==nf);if(IS("footer")){*used=0;return 0;}append(file,&nf,sizeof(file),s,n);pos=nf;}
    return 1;
}
#include "io.inc"
static BOOL begins(const char *s,const char *p){return !strncmp(s,p,strlen(p));}
static BOOL safe_pe(void){assert(strstr(console,"[9] Accepted:")||strstr(console,"[9] Same attempt"));return on_guard=!IS("guard");}
static BOOL lu_dirs(LuDirs *d){assert(!dirs && on_guard && strstr(console,"Checking RAM log"));if(IS("dirs"))return 0;*d=(LuDirs){10,11};dirs=1;return 1;}
static void lu_done(LuDirs *d){assert(dirs && d->base==10 && d->logs==11);dirs=0;}
static HANDLE CreateFileW(LPCWSTR name,DWORD access,DWORD share,void *sec,DWORD mode,DWORD attr,void *temp){
    assert(dirs && !held && !wcscmp(name,LOGS L"AUPATH.TXT") && access==(GENERIC_READ|GENERIC_WRITE) && share==FILE_SHARE_READ && mode==1 && attr==(LU_OPEN_REPARSE|FILE_ATTRIBUTE_NORMAL) && !sec && !temp);++attempts;
    if(IS("stale")){err=80;return BAD;}held=1;return 9;
}
static BOOL GetFileInformationByHandle(HANDLE h,LuFileInfo *i){assert(h==9 && held);*i=(LuFileInfo){FILE_ATTRIBUTE_NORMAL,IS("links")?2:1,IS("oversize")&&launches?CAP:(DWORD)nf,0};return 1;}
static BOOL group(unsigned g,unsigned n){assert(g==28 && n==1 && held && dirs);return !IS("hash");}
static BOOL wcopy(WCHAR *dst,unsigned n,LPCWSTR s){if(wcslen(s)>=n)return 0;wcscpy(dst,s);return 1;}
static BOOL wappend(WCHAR *dst,unsigned n,LPCWSTR s){if(wcslen(dst)+wcslen(s)>=n)return 0;wcscat(dst,s);return 1;}
static BOOL SetHandleInformation(HANDLE h,DWORD mask,DWORD flags){assert(h==9 && held && mask==1);if(IS("inherit") && flags){err=5;return 0;}if(IS("clear") && !flags){err=6;return 0;}inherit=(int)flags;return 1;}
static BOOL CreateProcessW(LPCWSTR exe,WCHAR *line,void *p,void *t,BOOL inherit_flag,DWORD flags,void *env,LPCWSTR dir,STARTUPINFOW *si,PROCESS_INFORMATION *pi){
    assert(held && dirs && inherit && !p && !t && inherit_flag && !flags && !env && !wcscmp(dir,BASE) && !wcscmp(exe,BASE L"AUPATH.EXE") && !wcscmp(line,L"\"" BASE L"AUPATH.EXE\"") && si->cb==sizeof(*si) && si->flags==0x100 && si->stdInput==3 && si->stdOutput==9 && si->stdError==9);
    assert(strstr(console,"Starting AUPATH") && strstr(journal,"Starting AUPATH"));++calls;if(IS("create")){err=2;return 0;}++launches;*pi=(PROCESS_INFORMATION){61,62};return 1;
}
static void CloseHandle(HANDLE h){if(h==9){assert(held);held=0;}else assert(h==61||h==62);}
static DWORD WaitForSingleObject(HANDLE h,DWORD ms){assert(h==62);if(killed){assert(ms==1000);return 0;}assert(ms==5000 && waits<6);++waits;
    if(IS("wait")){err=6;return (DWORD)-1;}if(IS("deadline") || waits<=ticks)return 258;
    pos=nf=nb;memcpy(file,body,nb+1);return 0;
}
static BOOL GetExitCodeProcess(HANDLE h,DWORD *rc){assert(h==62);if(IS("exit_error")){err=6;return 0;}*rc=exit_code;return 1;}
static BOOL TerminateProcess(HANDLE h,DWORD rc){assert(h==62 && rc==124 && !killed);killed=1;return 1;}
static DWORD SetFilePointer(HANDLE h,DWORD off,void *hi,DWORD method){assert(held && h==9 && !off && !hi && !method);if(IS("seek")){err=87;return (DWORD)-1;}pos=0;return 0;}
static BOOL lu_read_at(HANDLE h,BYTE *dst,DWORD wanted,DWORD *got){assert(held && !pos && h==9 && wanted==nf);*got=wanted-IS("read_short");memcpy(dst,file,*got);pos=*got;return !IS("read_error");}
#include "run.inc"
#include "menu.h"
int main(int argc,char **argv){
    assert(argc==5);scenario=argv[1];exit_code=(DWORD)strtoul(argv[2],NULL,10);ticks=atoi(argv[3]);const char *reason=argv[4];
    nb=fread(body,1,sizeof(body)-1,stdin);assert(!ferror(stdin) && feof(stdin));body[nb]=0;
    if(IS("stale")) append(file,&nf,sizeof(file),"STALE AUDIO BYTES",17);
    int launched=-1,created=-1,first_calls=-1,first_waits=-1;
    for(int pass=0;pass<2;++pass){nc=nj=0;console[0]=journal[0]=0;on_guard=0;hp_field_run();
        const char *mark=(pass && !IS("guard"))?"[9] Same attempt":"[9] Accepted:";assert(!strncmp(console,mark,strlen(mark)));
        if(!IS("guard"))assert(!strncmp(journal,mark,strlen(mark)));else assert(nj==0);
        if(!strcmp(reason,"ok")){
            assert(hp_committed && held && dirs && launches==1 && attempts==1 && !killed && waits==ticks+1);
            char footer[64];snprintf(footer,sizeof(footer),"\r\n[triad] native_exit=%u\r\n",exit_code);
            size_t total=nb+strlen(footer);assert(nf==total && !memcmp(file,body,nb) && !memcmp(file+nb,footer,strlen(footer)));
            assert(strstr(console,"Verified report") && nc>=nf && !memcmp(console+nc-nf,file,nf));
            if(!pass){for(int i=1;i<=ticks;i++){char msg[64];snprintf(msg,sizeof(msg),"[9] AUPATH: waited_ms=%u",5000*i);assert(strstr(console,msg) && strstr(journal,msg));}}
            else assert(!strstr(console,"Starting AUPATH"));
        }else{
            assert(!held && !dirs && !hp_committed && strstr(console,reason) && !strstr(console,"Verified report") && !strstr(console,"[triad] native_exit=") && !strstr(console,"STALE AUDIO BYTES"));
            if(!IS("guard"))assert(strstr(journal,reason));
            if(IS("stale"))assert(!strcmp(file,"STALE AUDIO BYTES"));
            if(IS("deadline")){assert(waits==6 && killed && !strstr(console,"AUPATH TIMEOUT rc=23"));if(!pass)assert(strstr(console,"waited_ms=25000"));}
            if(IS("wait"))assert(waits==1 && killed);
            if(IS("create") && !pass)assert(strstr(console,"CreateProcess_win32=2"));
        }
        if(!pass){launched=launches;created=attempts;first_calls=calls;first_waits=waits;}
        else assert(launches==launched && attempts==created && calls==first_calls && waits==first_waits);
    }return 0;
}
