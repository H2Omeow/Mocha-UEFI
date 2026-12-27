/* R6 recovery diagnostics. Only X: receives logs; this program has no install command. */
#include "../../desktop/win32.h"
#include "verdict.h"
#include "details.h"
#define ROOT L"X:\\MochaAV\\"
#define LOGS ROOT L"Logs\\"
#define NEL(x) (sizeof(x)/sizeof((x)[0]))
#define INFINITE_WAIT 258u
#define CREATE_NO_WINDOW 0x08000000u
#define STARTF_USESTDHANDLES 0x100u
#define HKEY_LOCAL_MACHINE ((HANDLE)0x80000002u)
#define WS_DISABLED 0x08000000u
#define WM_CTLCOLORSTATIC 0x138
#define FILE_BEGIN 0
#define FILE_ATTRIBUTE_REPARSE_POINT 0x400u
#define FILE_FLAG_OPEN_REPARSE_POINT 0x00200000u
#define ERROR_FILE_NOT_FOUND 2u
#define ERROR_PATH_NOT_FOUND 3u

typedef struct { DWORD length; void *descriptor; BOOL inherit; } SECATTR;
API DWORD __stdcall GetWindowsDirectoryW(LPWSTR,UINT);
API INT __stdcall lstrcmpiW(LPCWSTR,LPCWSTR);
API LONG __stdcall RegOpenKeyExW(HANDLE,LPCWSTR,DWORD,DWORD,HANDLE *);
API LONG __stdcall RegCloseKey(HANDLE);
API UINT __stdcall GetPrivateProfileStringW(LPCWSTR,LPCWSTR,LPCWSTR,LPWSTR,DWORD,LPCWSTR);
typedef struct {DWORD attrs;FILETIME created, accessed, written;DWORD volume, high, low, links, index_high, index_low;} FILE_INFO;
_Static_assert(sizeof(FILE_INFO)==52, "BY_HANDLE_FILE_INFORMATION");
API BOOL __stdcall GetFileInformationByHandle(HANDLE,FILE_INFO *);
API DWORD __stdcall GetFileType(HANDLE);
API DWORD __stdcall GetFileSize(HANDLE,DWORD *);
API DWORD __stdcall GetTickCount(void);
API DWORD __stdcall WaitForSingleObject(HANDLE,DWORD);
API BOOL __stdcall GetExitCodeProcess(HANDLE,DWORD *);
API BOOL __stdcall TerminateProcess(HANDLE,UINT);
API BOOL __stdcall EnableWindow(HWND,BOOL);
API BOOL __stdcall SetProcessDPIAware(void);
API INT __cdecl wsprintfW(LPWSTR,LPCWSTR,...);

static const LPCWSTR programs[] = {ROOT L"WIFICHECK.EXE", ROOT L"SPKCHECK.EXE", ROOT L"WIFIJOIN.EXE"};
static const LPCWSTR logs[] = {LOGS L"WIFI.TXT", LOGS L"SPEAKER.TXT"};
static const LPCWSTR keys[] = {L"HOST",L"F2",L"F1",L"AUDIO",L"TOUCH"};
static const LPCWSTR labels[] = {L"Not tested",L"Running",L"PASS",L"FAIL",L"Not verified"};
static WCHAR codes[5][24], load_line[260], note[2][264], join_note[160];
static enum av_state states[2];
static int load_ok, active = -1, timedout;
static DWORD started;
static HANDLE child;
static HWND box[10], wnd;
static HFONT normal, heading;
static HBRUSH paper;
static HINSTANCE app;
static DtLog snapshot[2];
enum { VIEW_TITLE, VIEW_META, VIEW_ROW, VIEW_BACK=VIEW_ROW+DT_ROWS, VIEW_OTHER, VIEW_PREV, VIEW_NEXT, VIEW_N };
static HWND view[VIEW_N];
static int viewing, selected;
static unsigned page;

static int directory_ok(LPCWSTR path) {
    DWORD attr = GetFileAttributesW(path);
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY) && !(attr & FILE_ATTRIBUTE_REPARSE_POINT);
}
static int pe_only(void) {
    HANDLE k; WCHAR path[260];
    if (GetWindowsDirectoryW(path, NEL(path)) != 10 || lstrcmpiW(path,L"X:\\Windows")) return 0;
    if (RegOpenKeyExW(HKEY_LOCAL_MACHINE,L"SYSTEM\\CurrentControlSet\\Control\\MiniNT",0,1,&k)) return 0;
    RegCloseKey(k);
    return directory_ok(L"X:\\MochaAV") && directory_ok(L"X:\\MochaAV\\Logs");
}
static int marker(void) {
    const char expect[]="MOCHA-R6-AVPE-DRVLOAD-OK-v1\r\n"; char s[sizeof(expect)+1]; DWORD got=0;
    HANDLE f=CreateFileW(LOGS L"LOAD.OK",GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,0,NULL);
    if(f==INVALID_HANDLE_VALUE)return 0;
    BOOL read=ReadFile(f,s,sizeof(s)-1,&got,NULL); CloseHandle(f);
    if (!read || got!=sizeof(expect)-1) return 0;
    for (UINT i=0;i<got;++i) if(s[i]!=expect[i])return 0;
    return 1;
}
static void load_report(void) {
    load_ok=marker();
    for (UINT i=0;i<NEL(keys);++i) {
        GetPrivateProfileStringW(L"drvload",keys[i],L"NA",codes[i],NEL(codes[i]),ROOT L"LOAD.INI");
        int valid=wequal(codes[i],L"NA");
        if(!valid){UINT n=wlen(codes[i]);valid=n>0&&n<=10;for(UINT j=0;j<n;++j)if(codes[i][j]<L'0'||codes[i][j]>L'9')valid=0;}
        if(!valid)wcopy(codes[i],NEL(codes[i]),L"invalid");
        if(!wequal(codes[i],L"0"))load_ok=0;
    }
    wsprintfW(load_line,L"Driver load   Host %s    F2 %s    F1 %s    Speaker %s    Touch %s    [%s]",codes[0],codes[1],codes[2],codes[3],codes[4],load_ok?L"OK":L"incomplete");
}
static void text_write(HANDLE f,LPCWSTR s){
    char out[320]; UINT n=0;DWORD done;
    while(*s){WCHAR c=*s++;out[n++]=(c>=32&&c<=126)?(char)c:'?';if(n==sizeof(out)){WriteFile(f,out,n,&done,NULL);n=0;}}
    if(n)WriteFile(f,out,n,&done,NULL);
    WriteFile(f,"\r\n",2,&done,NULL);
}
static void receipt(LPCWSTR overall) {
    HANDLE f=CreateFileW(LOGS L"RESULT.TXT",GENERIC_WRITE,FILE_SHARE_READ,NULL,CREATE_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);
    if(f==INVALID_HANDLE_VALUE)return;
    text_write(f,L"MOCHA R6 | RAM recovery 15035 | board diagnostics");text_write(f,load_line);
    text_write(f,L"WIFI");text_write(f,labels[states[0]]);text_write(f,note[0]);
    text_write(f,L"SPEAKER");text_write(f,labels[states[1]]);text_write(f,note[1]);
    text_write(f,overall);CloseHandle(f);
}
static void refresh(void) {
    WCHAR line[345]; LPCWSTR status=eligible(load_ok,states[0],states[1]) ? L"Both physical checks passed. Original system not changed." : L"Hold installation. Original system not changed.";
    SetWindowTextW(box[1],load_line);SetWindowTextW(box[2],join_note);
    wsprintfW(line,L"Wi-Fi  |  %s\r\n%s",labels[states[0]],note[0]);SetWindowTextW(box[3],line);
    wsprintfW(line,L"Speaker  |  %s\r\n%s",labels[states[1]],note[1]);SetWindowTextW(box[4],line);
    SetWindowTextW(box[5],status);
    for(int i=0;i<4;++i)EnableWindow(box[6+i],active<0);
    receipt(status);
}
static int output_tail(LPCWSTR name,char *line,UINT cap) {
    char buf[1024];DWORD high=0,got=0;
    HANDLE f=CreateFileW(name,GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,NULL,OPEN_EXISTING,0,NULL);
    if(f==INVALID_HANDLE_VALUE)return 0;
    DWORD n=GetFileSize(f,&high);int valid=!high && n!=0xffffffffu && n<=8*1024*1024u;
    if(valid&&n>sizeof(buf))valid=SetFilePointer(f,(LONG)(n-sizeof(buf)),NULL,FILE_BEGIN)!=0xffffffffu;
    if(valid)valid=ReadFile(f,buf,sizeof(buf),&got,NULL) && got==(n<sizeof(buf)?n:sizeof(buf));
    CloseHandle(f);return valid&&tail_line(buf,got,n>sizeof(buf),line,cap);
}
static void from_ascii(WCHAR*dst,UINT cap,const char*s){UINT i=0;while(i+1<cap&&s[i]){dst[i]=(BYTE)s[i];++i;}dst[i]=0;}
static void launch(int id) {
    if(active>=0||id<0||id>2)return;
    if(id<2){states[id]=AV_RUNNING;wcopy(note[id],NEL(note[id]),L"Waiting for result.");}
    else {states[0]=AV_PENDING;wcopy(note[0],NEL(note[0]),L"Run the packet test after connecting.");wcopy(join_note,NEL(join_note),L"Hotspot setup is open.");}
    SECATTR sa={sizeof(sa),NULL,TRUE};HANDLE in=INVALID_HANDLE_VALUE,out=INVALID_HANDLE_VALUE;
    STARTUPINFOW si; PROCESS_INFORMATION pi;memset(&si,0,sizeof(si));memset(&pi,0,sizeof(pi));si.cb=sizeof(si);
    DWORD err=0;BOOL ok=FALSE;
    if(id<2){
        in=CreateFileW(L"NUL",GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,&sa,OPEN_EXISTING,0,NULL);
        out=CreateFileW(logs[id],GENERIC_WRITE,FILE_SHARE_READ,&sa,CREATE_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);
        if(in==INVALID_HANDLE_VALUE||out==INVALID_HANDLE_VALUE){err=GetLastError();goto close_handles;}
        si.flags=STARTF_USESTDHANDLES;si.stdInput=in;si.stdOutput=out;si.stdError=out;
    }
    ok=CreateProcessW(programs[id],NULL,NULL,NULL,id<2,CREATE_NO_WINDOW,NULL,L"X:\\MochaAV",&si,&pi);
    if(!ok)err=GetLastError();
close_handles:
    if(in!=INVALID_HANDLE_VALUE)CloseHandle(in);
    if(out!=INVALID_HANDLE_VALUE)CloseHandle(out);
    if(ok){active=id;started=GetTickCount();timedout=0;child=pi.process;CloseHandle(pi.thread);}
    else if(id==2)wsprintfW(join_note,L"Hotspot setup unavailable (Win32 %u).",err);
    else {states[id]=AV_UNTESTABLE;wsprintfW(note[id],L"Cannot start test (Win32 %u).",err);}
    refresh();
}
static void tick(void){
    if(active<0)return;
    DWORD wait=WaitForSingleObject(child,0);
    if(wait==INFINITE_WAIT){if(!timedout && (DWORD)(GetTickCount()-started)>(active==2?300000u:130000u)){timedout=1;TerminateProcess(child,1460);}return;}
    DWORD rc=0xffffffffu;BOOL done=wait==0&&GetExitCodeProcess(child,&rc);
    CloseHandle(child);child=NULL;
    int id=active;active=-1;
    if(id==2){wsprintfW(join_note,L"Hotspot setup closed (rc %u). Wi-Fi needs its own packet test.",rc);}
    else {
        char last[256];states[id]=AV_UNTESTABLE;
        if(timedout)wcopy(note[id],NEL(note[id]),L"Test timed out.");
        else if(!done||!output_tail(logs[id],last,sizeof(last)))wsprintfW(note[id],L"Missing or invalid final result (rc %u).",rc);
        else {char safe[DT_TEXT];states[id]=classify(id,rc,last);
            dt_safe_result(id==0?DT_WIFI:DT_SPEAKER,last,rc,safe,sizeof(safe));from_ascii(note[id],NEL(note[id]),safe);}
    }
    refresh();SetForegroundWindow(wnd);
}
/* Fixed-name snapshot. No writes, processes, timer or verdict refresh on this path. */
static void read_details(enum dt_kind k){
    DtLog *d=&snapshot[k];DtReader reader;char chunk[2048];
    dt_init(d,k,DT_UNREADABLE);
    if(!directory_ok(L"X:\\MochaAV")||!directory_ok(L"X:\\MochaAV\\Logs"))return;
    HANDLE f=CreateFileW(logs[k],GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_FLAG_OPEN_REPARSE_POINT,NULL);
    if(f==INVALID_HANDLE_VALUE){DWORD err=GetLastError();if(err==ERROR_FILE_NOT_FOUND||err==ERROR_PATH_NOT_FOUND)d->file=DT_MISSING;return;}
    FILE_INFO info;
    if(GetFileType(f)!=1u||!GetFileInformationByHandle(f,&info)||
       (info.attrs&(FILE_ATTRIBUTE_REPARSE_POINT|FILE_ATTRIBUTE_DIRECTORY)))goto done;
    if(info.high||info.low>DT_MAX_FILE){d->file=DT_TOO_BIG;goto done;}
    if(!info.low){d->file=DT_EMPTY;goto done;}
    dt_begin(&reader);
    for(DWORD left=info.low;left;){DWORD got=0,n=left<sizeof(chunk)?left:sizeof(chunk);
        if(!ReadFile(f,chunk,n,&got,NULL)||got!=n){dt_init(d,k,DT_UNREADABLE);goto done;}
        dt_feed(d,&reader,chunk,got);left-=got;
    }
    dt_finish(d,&reader);d->file=DT_READY;
done:
    CloseHandle(f);
}
static void view_text(HWND w,const char *safe){WCHAR text[DT_TEXT];from_ascii(text,NEL(text),safe);SetWindowTextW(w,text);}
static void paint_page(void){
    char text[DT_TEXT];const DtLog *d=&snapshot[selected];
    dt_title(d,page,text,sizeof(text));view_text(view[VIEW_TITLE],text);
    dt_meta(d,page,text,sizeof(text));view_text(view[VIEW_META],text);
    for(unsigned i=0;i<DT_ROWS;++i){dt_row(d,page,i,text,sizeof(text));view_text(view[VIEW_ROW+i],text);}
    SetWindowTextW(view[VIEW_OTHER],selected==DT_WIFI?L"Speaker":L"Wi-Fi");
    EnableWindow(view[VIEW_PREV],page>0);EnableWindow(view[VIEW_NEXT],page+1<dt_pages(d));
}
static void change_view(int enter){
    if(enter==viewing||active>=0)return;
    if(enter){read_details(DT_WIFI);read_details(DT_SPEAKER);page=0;selected=DT_WIFI;paint_page();}
    viewing=enter;
    for(unsigned i=0;i<NEL(box);++i)ShowWindow(box[i],enter?SW_HIDE:SW_SHOWNA);
    for(unsigned i=0;i<NEL(view);++i)ShowWindow(view[i],enter?SW_SHOWNA:SW_HIDE);
    SetFocus(enter?view[VIEW_BACK]:box[9]);
}
static void arrange(void){
    RECT r;if(!GetClientRect(wnd,&r))return;int w=r.right,h=r.bottom,m=w<1024?14:32,g=12,aw=w-2*m;
    const int y[]={3,15,24,38,55,74};const int height[]={10,8,9,15,15,9};
    for(int i=0;i<6;++i)MoveWindow(box[i],m,y[i]*h/100,aw,height[i]*h/100,TRUE);
    int bw=(aw-2*g)/3;for(int i=0;i<3;++i)MoveWindow(box[6+i],m+i*(bw+g),h*86/100,bw,h*11/100,TRUE);
    int tab=aw/5;if(tab>240)tab=240;
    MoveWindow(box[0],m,h*3/100,aw-tab-g,h/10,TRUE);MoveWindow(box[9],m+aw-tab,h*2/100,tab,h*11/100,TRUE);
    MoveWindow(view[VIEW_TITLE],m,h*3/100,aw,h/10,TRUE);MoveWindow(view[VIEW_META],m,h*14/100,aw,h*8/100,TRUE);
    for(int i=0;i<DT_ROWS;++i)MoveWindow(view[VIEW_ROW+i],m,(24+15*i)*h/100,aw,h*14/100,TRUE);
    bw=(aw-3*g)/4;for(int i=0;i<4;++i)MoveWindow(view[VIEW_BACK+i],m+i*(bw+g),h*86/100,bw,h*11/100,TRUE);
}
static LRESULT __stdcall proc(HWND window,UINT msg,WPARAM wp,LPARAM lp){
    switch(msg){
    case WM_SIZE:if(view[VIEW_NEXT])arrange();return 0;
    case WM_COMMAND:{
        if(HIWORD(wp)!=BN_CLICKED)return 0;
        UINT id=LOWORD(wp);HWND source=(HWND)lp;
        if(!viewing){if(id>=101&&id<=103 && source==box[6+id-101]){const int ids[]={2,0,1};launch(ids[id-101]);}
            else if(id==104 && source==box[9])change_view(1);
        }else if(id>=201&&id<=204&&source==view[VIEW_BACK+id-201]){
            if(id==201)change_view(0);
            else if(id==202){selected=1-selected;page=0;paint_page();}
            else if(id==203&&page){--page;paint_page();}
            else if(id==204&&page+1<dt_pages(&snapshot[selected])){++page;paint_page();}
        }return 0;}
    case WM_TIMER:tick();return 0;
    case WM_CTLCOLORSTATIC:SetBkMode((HDC)wp,TRANSPARENT);SetTextColor((HDC)wp,(HWND)lp==box[5]?RGB(13,96,62):RGB(24,33,35));return (LRESULT)paper;
    case WM_CLOSE:if(active<0)DestroyWindow(window);return 0;
    case WM_DESTROY:KillTimer(window,1);PostQuitMessage(0);return 0;
    default:return DefWindowProcW(window,msg,wp,lp);
    }
}
void mainCRTStartup(void){
    if(!pe_only()){MessageBoxW(NULL,L"Expected an X: RAM recovery session with MochaAV logs.",L"Mocha R6",MB_ICONERROR);ExitProcess(2);}
    SetProcessDPIAware();app=GetModuleHandleW(NULL);paper=CreateSolidBrush(RGB(244,245,240));
    WNDCLASSW wc={0};wc.lpfnWndProc=proc;wc.hInstance=app;wc.hbrBackground=paper;wc.hCursor=LoadCursorW(NULL,MAKEINTRESOURCEW(32512));wc.lpszClassName=L"MochaAvR6UI";
    if(!RegisterClassW(&wc))ExitProcess(3);
    int w=GetSystemMetrics(SM_CXSCREEN),h=GetSystemMetrics(SM_CYSCREEN),px=h>=1050?32:h>=700?24:17;
    wnd=CreateWindowExW(0,wc.lpszClassName,L"Mocha R6 | Board diagnostics",WS_POPUP|WS_CLIPCHILDREN,0,0,w,h,NULL,NULL,app,NULL);
    if(!wnd)ExitProcess(4);
    normal=CreateFontW(-px,0,0,0,400,0,0,0,1,0,0,5,0,L"Segoe UI");heading=CreateFontW(-(px+8),0,0,0,600,0,0,0,1,0,0,5,0,L"Segoe UI");
    const LPCWSTR caption[]={L"Mocha R6   /   Board diagnostics",L"",L"",L"",L"",L"",L"Connect hotspot",L"Test Wi-Fi",L"Test speaker",L"Details"};
    for(UINT i=0;i<NEL(caption);++i){box[i]=CreateWindowExW(0,i<6?L"STATIC":L"BUTTON",caption[i],WS_CHILD|WS_VISIBLE|(i<6?0:WS_TABSTOP),0,0,0,0,wnd,i<6?NULL:(HMENU)(101+i-6),app,NULL);if(!box[i])ExitProcess(5);SendMessageW(box[i],WM_SETFONT,(WPARAM)(i==0?heading:normal),FALSE);}
    const LPCWSTR vcap[]={L"",L"",L"",L"",L"",L"",L"Back",L"Speaker",L"Prev",L"Next"};
    _Static_assert(NEL(vcap)==VIEW_N,"details control count");
    for(UINT i=0;i<VIEW_N;++i){int button=i>=VIEW_BACK;
        view[i]=CreateWindowExW(0,button?L"BUTTON":L"STATIC",vcap[i],WS_CHILD|(button?WS_TABSTOP:0),0,0,0,0,wnd,button?(HMENU)(201+i-VIEW_BACK):NULL,app,NULL);
        if(!view[i])ExitProcess(5);SendMessageW(view[i],WM_SETFONT,(WPARAM)(i==VIEW_TITLE?heading:normal),FALSE);
    }
    load_report();wcopy(join_note,NEL(join_note),L"Hotspot: not configured by this session.");wcopy(note[0],NEL(note[0]),L"No board packet result yet.");wcopy(note[1],NEL(note[1]),L"No listening result yet.");arrange();refresh();
    if(!SetTimer(wnd,1,300,NULL))ExitProcess(6);
    ShowWindow(wnd,SW_SHOWNORMAL);UpdateWindow(wnd);MSG msg;int r;while((r=GetMessageW(&msg,NULL,0,0))>0){TranslateMessage(&msg);DispatchMessageW(&msg);}DeleteObject(normal);DeleteObject(heading);DeleteObject(paper);ExitProcess(r<0?7:0);
}
