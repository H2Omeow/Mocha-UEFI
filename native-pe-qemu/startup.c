/* UI-less ARM32 WinPE startup. All browsable UI belongs to the inbox Notepad. */
#include "../desktop/win32.h"

API void __stdcall Sleep(DWORD);
API DWORD __stdcall WaitForInputIdle(HANDLE,DWORD);
API DWORD __stdcall WaitForSingleObject(HANDLE,DWORD);
API int __stdcall lstrcmpW(LPCWSTR,LPCWSTR);
API int __stdcall lstrlenW(LPCWSTR);
API HMENU __stdcall GetMenu(HWND);
API HMENU __stdcall GetSubMenu(HMENU,int);
API int __stdcall GetMenuItemCount(HMENU);
API UINT __stdcall GetMenuItemID(HMENU,int);
API int __stdcall GetMenuStringW(HMENU,UINT,LPWSTR,int,UINT);
API HWND __stdcall GetDlgItem(HWND,int);
API HWND __stdcall FindWindowExW(HWND,HWND,LPCWSTR,LPCWSTR);
API LONG __stdcall CoInitializeEx(void *,DWORD);
API void __stdcall CoUninitialize(void);
API void __stdcall SysFreeString(WCHAR *);

typedef struct { DWORD data1; WORD data2,data3; BYTE data4[8]; } GUID;
typedef struct { WORD vt,reserved[3]; union { LONG id; double align; } value; } Variant;
_Static_assert(sizeof(Variant)==16,"VARIANT on Windows ARM32");
typedef struct Accessible Accessible;
typedef struct {
    void *query_interface,*add_ref;
    ULONG (__stdcall *release)(Accessible *);
    void *dispatch[4],*parent;
    LONG (__stdcall *child_count)(Accessible *,LONG *);
    void *child;
    LONG (__stdcall *name)(Accessible *,Variant,WCHAR **);
    void *properties_and_navigation[14];
    LONG (__stdcall *default_action)(Accessible *,Variant);
} AccessibleMethods;
struct Accessible { const AccessibleMethods *methods; };
API LONG __stdcall AccessibleObjectFromWindow(HWND,DWORD,const GUID *,void **);

void *memset(void *out,int value,SIZE_T count) {
    BYTE *next = out;
    while (count--) *next++ = (BYTE)value;
    return out;
}
API BOOL __stdcall EnumChildWindows(HWND,WNDENUMPROC,LPARAM);
API LRESULT __stdcall SendMessageTimeoutW(HWND,UINT,WPARAM,LPARAM,UINT,UINT,UINT_PTR *);

static void log_line(const char *text) {
    DWORD written;
    UINT length = 0;
    while (text[length]) ++length;
    WriteFile(GetStdHandle(STD_OUTPUT_HANDLE),text,length,&written,NULL);
    WriteFile(GetStdHandle(STD_OUTPUT_HANDLE),"\r\n",2,&written,NULL);
}

static BOOL has_text(LPCWSTR text,LPCWSTR part) {
    for (; *text; ++text) {
        unsigned i = 0;
        while (part[i] && text[i] == part[i]) ++i;
        if (!part[i]) return TRUE;
    }
    return FALSE;
}

static BOOL system_path(WCHAR *out,LPCWSTR leaf) {
    UINT length = GetSystemDirectoryW(out,260);
    if (!length || length + (UINT)lstrlenW(leaf) >= 260) return FALSE;
    do { out[length++] = *leaf; } while (*leaf++);
    return TRUE;
}

static BOOL apply_wallpaper(void) {
    WCHAR path[260], current[260];
    if (!system_path(path,L"\\PeWallpaper.bmp") ||
        !SystemParametersInfoW(0x0014,0,path,3)) return FALSE; /* SPI_SETDESKWALLPAPER */
    return SystemParametersInfoW(0x0073,260,current,0) && !lstrcmpW(current,path);
}

struct WindowSearch { DWORD pid; LPCWSTR class_name; HWND owner,found; };
static BOOL __stdcall match_window(HWND hwnd,LPARAM param) {
    struct WindowSearch *search = (void *)param;
    DWORD pid = 0;
    WCHAR cls[64];
    GetWindowThreadProcessId(hwnd,&pid);
    if (pid == search->pid && IsWindowVisible(hwnd) &&
        (!search->owner || GetWindow(hwnd,GW_OWNER) == search->owner) &&
        GetClassNameW(hwnd,cls,64) && !lstrcmpW(cls,search->class_name)) {
        search->found = hwnd;
        return FALSE;
    }
    return TRUE;
}

static HWND wait_window(DWORD pid,LPCWSTR class_name,HWND owner,HANDLE process) {
    struct WindowSearch search = {pid,class_name,owner,NULL};
    for (unsigned attempt = 0; attempt < 450; ++attempt) {
        EnumWindows(match_window,(LPARAM)&search);
        if (search.found || WaitForSingleObject(process,100) == 0) break;
    }
    return search.found;
}

static BOOL open_file_menu(HWND editor) {
    HMENU file = GetSubMenu(GetMenu(editor),0);
    for (int i = 0; i < GetMenuItemCount(file); ++i) {
        WCHAR label[128];
        if (GetMenuStringW(file,i,label,128,0x400) && has_text(label,L"Ctrl+O"))
            return PostMessageW(editor,WM_COMMAND,GetMenuItemID(file,i),0);
    }
    return FALSE;
}

enum { WM_GETTEXT_ = 0x000d, WM_SETTEXT_ = 0x000c, CB_GETCURSEL_ = 0x0147,
       CB_GETLBTEXT_ = 0x0148, CB_GETLBTEXTLEN_ = 0x0149, LVM_GETITEMCOUNT_ = 0x1004,
       LVM_ENSUREVISIBLE_ = 0x1013, CMB_FILENAME = 0x047c, EDIT_FILENAME = 0x0480 };

static BOOL __stdcall invoke_place(HWND hwnd,LPARAM data) {
    static const GUID iid = {0x618736e0,0x3c3d,0x11cf,{0x81,0x0c,0x00,0xaa,0x00,0x38,0x9b,0x71}};
    WCHAR cls[64];
    Accessible *object = NULL;
    if (!GetClassNameW(hwnd,cls,64) || lstrcmpW(cls,L"ToolbarWindow32") ||
        AccessibleObjectFromWindow(hwnd,(DWORD)-4,&iid,(void **)&object) < 0 || !object) return TRUE;
    LONG count = 0;
    object->methods->child_count(object,&count);
    for (LONG i = 1; i <= count && i <= 64; ++i) {
        Variant child = {.vt=3,.value.id=i}; /* VT_I4, MSAA simple child identifier */
        WCHAR *name = NULL;
        LONG result = object->methods->name(object,child,&name);
        BOOL matched = result == 0 && name && !lstrcmpW(name,L"This PC");
        if (name) SysFreeString(name);
        if (matched && object->methods->default_action(object,child) == 0) {
            *(BOOL *)data = TRUE;
            break;
        }
    }
    object->methods->release(object);
    return !*(BOOL *)data;
}

static BOOL __stdcall current_folder(HWND hwnd,LPARAM data) {
    WCHAR cls[64],text[260];
    UINT_PTR selected = 0, length = 0;
    if (!GetClassNameW(hwnd,cls,64) || lstrcmpW(cls,L"ComboBox")) return TRUE;
    if (SendMessageTimeoutW(hwnd,WM_GETTEXT_,260,(LPARAM)text,2,500,&length) && length && !lstrcmpW(text,L"This PC")) {
        *(BOOL *)data = TRUE; return FALSE;
    }
    if (SendMessageTimeoutW(hwnd,CB_GETCURSEL_,0,0,2,500,&selected) && (LONG)selected >= 0 &&
        SendMessageTimeoutW(hwnd,CB_GETLBTEXTLEN_,selected,0,2,500,&length) && length > 0 && length < 260 &&
        SendMessageTimeoutW(hwnd,CB_GETLBTEXT_,selected,(LPARAM)text,2,500,&length) && !lstrcmpW(text,L"This PC")) {
        *(BOOL *)data = TRUE; return FALSE;
    }
    return TRUE;
}

static BOOL __stdcall show_last_item(HWND hwnd,LPARAM data) {
    WCHAR cls[64]; UINT_PTR count = 0,ok = 0;
    if (GetClassNameW(hwnd,cls,64) && !lstrcmpW(cls,L"SysListView32") &&
        SendMessageTimeoutW(hwnd,LVM_GETITEMCOUNT_,0,0,2,500,&count) && count &&
        SendMessageTimeoutW(hwnd,LVM_ENSUREVISIBLE_,count-1,0,2,500,&ok) && ok) {
        *(BOOL *)data = TRUE; return FALSE;
    }
    return TRUE;
}

static int visit_this_pc(HWND dialog) {
    SetForegroundWindow(dialog);
    BOOL invoked = FALSE;
    LONG com = CoInitializeEx(NULL,2);
    if (com >= 0) {
        for (unsigned i = 0; i < 30 && !invoked; ++i) {
            EnumChildWindows(dialog,invoke_place,(LPARAM)&invoked);
            if (!invoked) Sleep(200);
        }
        CoUninitialize();
    }
    if (invoked) {
        log_line("Invoked the native This PC Places button through MSAA.");
    } else {
        HWND combo = GetDlgItem(dialog,CMB_FILENAME);
        HWND edit = combo ? FindWindowExW(combo,NULL,L"Edit",NULL) : NULL;
        if (!edit) edit = GetDlgItem(dialog,EDIT_FILENAME);
        UINT_PTR ok = 0;
        if (!edit || !SendMessageTimeoutW(edit,WM_SETTEXT_,0,(LPARAM)L"shell:MyComputerFolder",2,1000,&ok) || !ok ||
            !PostMessageW(dialog,WM_COMMAND,1,(LPARAM)GetDlgItem(dialog,1))) return 24;
        log_line("Submitted shell:MyComputerFolder to the native File name control.");
    }
    for (unsigned i = 0; i < 150; ++i) {
        BOOL found = FALSE;
        EnumChildWindows(dialog,current_folder,(LPARAM)&found);
        if (found) {
            log_line("Native Look in combo reports This PC.");
            for (unsigned j = 0; j < 35; ++j) {
                BOOL visible = FALSE;
                Sleep(200);
                EnumChildWindows(dialog,show_last_item,(LPARAM)&visible);
                if (visible && j >= 8) break;
            }
            return 0;
        }
        Sleep(100);
    }
    return 26;
}

static int start_view(void) {
    WCHAR app[260];
    STARTUPINFOW startup = {.cb=sizeof(startup)};
    PROCESS_INFORMATION process;
    if (!system_path(app,L"\\notepad.exe") ||
        !CreateProcessW(app,NULL,NULL,NULL,FALSE,0,NULL,NULL,&startup,&process)) return 10;
    log_line("Launched inbox System32\\notepad.exe.");
    WaitForInputIdle(process.process,30000);
    HWND editor = wait_window(process.processId,L"Notepad",NULL,process.process);
    int result = 21;
    if (editor && open_file_menu(editor)) {
        log_line("Dispatched the real Notepad File > Open menu command.");
        HWND dialog = wait_window(process.processId,L"#32770",editor,process.process);
        result = dialog ? visit_this_pc(dialog) : 23;
    }
    CloseHandle(process.thread);
    CloseHandle(process.process);
    return result;
}

void mainCRTStartup(void) {
    BOOL applied = apply_wallpaper();
    log_line(applied ? "SPI_GETDESKWALLPAPER confirmed the PE wallpaper." : "Wallpaper API read-back failed.");
    if (has_text(GetCommandLineW(),L"/wallpaper")) ExitProcess(applied ? 0 : 11);
    ExitProcess(start_view());
}
