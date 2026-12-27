#include "../desktop/win32.h"
#include "probe_abi.h"

typedef struct { DWORD a; WORD b, c; BYTE tail[8]; } GUID;
typedef struct { DWORD size; GUID guid; DWORD flags; UINT_PTR reserved; } DEV_INTERFACE;
typedef struct { DWORD length; BYTE bytes[32]; } SSID;
typedef struct { GUID guid; WCHAR description[256]; DWORD state; } ADAPTER;
typedef struct { DWORD count, index; ADAPTER items[1]; } ADAPTERS;
typedef struct {
    WCHAR profile[256]; SSID ssid; DWORD bss, bssCount; BOOL usable; DWORD reason, phyCount, phy[8];
    BOOL morePhys; DWORD signal; BOOL secured; DWORD auth, cipher, flags, reserved;
} NETWORK;
typedef struct { DWORD count, index; NETWORK items[1]; } NETWORKS;
typedef struct { DWORD mode; LPCWSTR profile; SSID *ssid; void *bssid; DWORD bss, flags; } CONNECT;
typedef struct { DWORD source, code; GUID guid; DWORD size; void *data; } NOTICE;
typedef struct { DWORD mode; WCHAR profile[256]; SSID ssid; DWORD bss, secure, reason; } CONNECT_NOTICE;
typedef struct { DWORD state, mode; WCHAR profile[256]; SSID ssid; } CURRENT_PREFIX;
_Static_assert(sizeof(DEV_INTERFACE)==28 && sizeof(ADAPTER)==532 && sizeof(NETWORK)==628, "ARM32 WLAN ABI");
_Static_assert(sizeof(NOTICE)==32 && sizeof(CONNECT)==24 && sizeof(CONNECT_NOTICE)==564, "ARM32 notification ABI");
_Static_assert(sizeof(struct mw_snapshot)==84,"probe ABI");
API HANDLE __stdcall SetupDiGetClassDevsW(const GUID *, LPCWSTR, HWND, DWORD);
API BOOL __stdcall SetupDiEnumDeviceInterfaces(HANDLE, void *, const GUID *, DWORD, DEV_INTERFACE *);
API BOOL __stdcall SetupDiGetDeviceInterfaceDetailW(HANDLE, DEV_INTERFACE *, void *, DWORD, DWORD *, void *);
API BOOL __stdcall SetupDiDestroyDeviceInfoList(HANDLE);
API BOOL __stdcall DeviceIoControl(HANDLE,DWORD,void *,DWORD,void *,DWORD,DWORD *,void *);
API DWORD __stdcall WlanOpenHandle(DWORD,void *,DWORD *,HANDLE *);
API DWORD __stdcall WlanCloseHandle(HANDLE,void *);
API DWORD __stdcall WlanEnumInterfaces(HANDLE,void *,ADAPTERS **);
API void __stdcall WlanFreeMemory(void *);
API DWORD __stdcall WlanScan(HANDLE,const GUID *,const SSID *,void *,void *);
API DWORD __stdcall WlanGetAvailableNetworkList(HANDLE,const GUID *,DWORD,void *,NETWORKS **);
API DWORD __stdcall WlanConnect(HANDLE,const GUID *,const CONNECT *,void *);
API DWORD __stdcall WlanQueryInterface(HANDLE,const GUID *,DWORD,void *,DWORD *,void **,DWORD *);
API DWORD __stdcall WlanRegisterNotification(HANDLE,DWORD,BOOL,void (__stdcall *)(NOTICE *,void *),void *,void *,DWORD *);
API DWORD __stdcall WlanReasonCodeToString(DWORD,DWORD,LPWSTR,void *);
API HANDLE __stdcall CreateEventW(void *,BOOL,BOOL,LPCWSTR);
API BOOL __stdcall SetEvent(HANDLE);
API DWORD __stdcall WaitForSingleObject(HANDLE,DWORD);
API BOOL __stdcall ReadConsoleW(HANDLE,void *,DWORD,DWORD *,void *);
API BOOL __stdcall WriteConsoleW(HANDLE,const void *,DWORD,DWORD *,void *);
API BOOL __stdcall GetConsoleMode(HANDLE,DWORD *);
API BOOL __stdcall SetConsoleMode(HANDLE,DWORD);
API INT __stdcall WideCharToMultiByte(UINT,DWORD,LPCWSTR,INT,char *,INT,LPCSTR,BOOL *);
API LPWSTR *__stdcall CommandLineToArgvW(LPCWSTR,INT *);
API HANDLE __stdcall LocalFree(HANDLE);
static const WCHAR digits[] = L"0123456789ABCDEF";
static const GUID probeGuid = MW_INTERFACE_GUID;

static void say(LPCWSTR text) {
    HANDLE h = GetStdHandle(STD_OUTPUT_HANDLE); DWORD done; UINT length=wlen(text);
    if (WriteConsoleW(h,text,length,&done,NULL)) return;
    while (length) {
        char utf8[512]; UINT chunk=length>120?120:length;
        if (chunk<length && text[chunk-1]>=0xd800 && text[chunk-1]<=0xdbff) chunk--;
        INT n=WideCharToMultiByte(65001,0,text,chunk,utf8,sizeof(utf8),NULL,NULL);
        if (n<=0 || !WriteFile(h,utf8,n,&done,NULL) || done!=(DWORD)n) return;
        text+=chunk; length-=chunk;
    }
}
static void number(DWORD value) {
    WCHAR out[11]; UINT pos=10; out[pos]=0;
    do {out[--pos]=L'0'+(WCHAR)(value%10); value/=10;} while(value);
    say(out+pos);
}
static void hex(DWORD val) {
    WCHAR out[11]=L"0x00000000";
    for (UINT i=0;i<8;i++) out[9-i]=digits[(val>>(4*i))&15];
    say(out);
}
static void report(LPCWSTR label,DWORD code) {say(label); say(L" "); hex(code); say(L"\r\n");}
static DWORD failure(LPCWSTR label,DWORD code) {report(label,code); return code?code:1;}
static void wipe(void *p, UINT size) {volatile BYTE *b=p; while(size--) *b++=0;}
static BOOL same_bytes(const BYTE *a,const BYTE *b,UINT n) {while(n--) if(*a++!=*b++) return FALSE; return TRUE;}
static BOOL same_ssid(const SSID *a,const SSID *b) {return a->length==b->length && a->length<=32 && same_bytes(a->bytes,b->bytes,a->length);}
static void show_ssid(const SSID *s) {
    WCHAR out[129]; UINT n=0;
    if (s->length>32 || !s->length) {say(L"<hidden>"); return;}
    for(UINT i=0;i<s->length;i++) {
        BYTE b=s->bytes[i];
        if(b>=32 && b<127 && b!='\\') out[n++]=b;
        else {out[n++]=L'\\'; out[n++]=L'x'; out[n++]=digits[b>>4]; out[n++]=digits[b&15];}
    }
    out[n]=0; say(out);
}
static BOOL read_line(WCHAR *out,UINT capacity,BOOL secret) {
    HANDLE input=GetStdHandle((DWORD)-10); DWORD old, count=0;
    if (!GetConsoleMode(input,&old)) return FALSE;
    if (!SetConsoleMode(input,secret?((old|2u)&~4u):(old|6u))) return FALSE;
    BOOL ok=ReadConsoleW(input,out,capacity-1,&count,NULL);
    if (!SetConsoleMode(input,old)) ok=FALSE;
    if (secret) say(L"\r\n");
    if (!ok || !count || (out[count-1]!=L'\n' && out[count-1]!=L'\r')) return FALSE;
    while (count && (out[count-1]==L'\r' || out[count-1]==L'\n')) count--;
    out[count]=0; return TRUE;
}
static BOOL choice(LPCWSTR input, DWORD count,DWORD *index) {
    DWORD n=0;
    if(!*input) return FALSE;
    while(*input) {if(*input<L'0' || *input>L'9' || n>429496728u) return FALSE; n=n*10+(*input++-L'0');}
    if(!n || n>count) return FALSE;
    *index=n-1; return TRUE;
}

static DWORD probe(void) {
    HANDLE set=SetupDiGetClassDevsW(&probeGuid,NULL,NULL,0x12); DWORD n=0, errors=0;
    if(set==INVALID_HANDLE_VALUE) return failure(L"SetupDiGetClassDevs",GetLastError());
    for(;;n++) {
        DEV_INTERFACE info={sizeof(info),{0},0,0}; DWORD needed=0,bytes=0;
        if(!SetupDiEnumDeviceInterfaces(set,NULL,&probeGuid,n,&info)) {DWORD e=GetLastError(); if(e!=259) errors=failure(L"SetupDiEnumDeviceInterfaces",e); break;}
        SetupDiGetDeviceInterfaceDetailW(set,&info,NULL,0,&needed,NULL);
        if(needed<6 || needed>131072) {errors=failure(L"Device path",GetLastError()); continue;}
        BYTE *detail=HeapAlloc(GetProcessHeap(),0,needed);
        if(!detail) {errors=8; break;}
        *(DWORD*)detail=6; /* SP_DEVICE_INTERFACE_DETAIL_DATA_W under the 32-bit SetupAPI packing. */
        HANDLE device=INVALID_HANDLE_VALUE;
        if(SetupDiGetDeviceInterfaceDetailW(set,&info,detail,needed,NULL,NULL))
            device=CreateFileW((WCHAR*)(detail+4),GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,NULL,OPEN_EXISTING,0,NULL);
        if(device==INVALID_HANDLE_VALUE) errors=failure(L"Open SD function interface",GetLastError());
        else {
            struct mw_snapshot s;
            if(!DeviceIoControl(device,MW_IOCTL_STATUS,NULL,0,&s,sizeof(s),&bytes,NULL)) errors=failure(L"SD probe IOCTL",GetLastError());
            else if(bytes!=sizeof(s) || s.size!=bytes || s.version!=MW_ABI) errors=failure(L"SD probe ABI",13);
            else {
                report(L"Function",s.function); report(L"CCCR status",s.cccr_status); report(L"CCCR revision",s.cccr_revision);
                report(L"IOEx",s.io_enable); report(L"IORx",s.io_ready); report(L"IENx",s.interrupt_enable);
                report(L"Common CIS pointer",s.common_pointer); report(L"Common CIS status",s.common_status);
                report(L"Common MANFID",s.common_vendor); report(L"Common product",s.common_product);
                report(L"Function CIS pointer",s.function_pointer); report(L"Function CIS status",s.function_status);
                report(L"Function MANFID",s.function_vendor); report(L"Function product",s.function_product);
                report(L"ChipCommon status",s.chip_status); report(L"ChipCommon CHIPID",s.chip_id);
                report(L"Function block length",s.block_length); report(L"Translated interrupt resources",s.irq_resources);
                report(L"Last failed SD command NTSTATUS",s.bus_status);
            }
            CloseHandle(device);
        }
        HeapFree(GetProcessHeap(),0,detail);
    }
    SetupDiDestroyDeviceInfoList(set);
    if(!n && !errors) return failure(L"No Mocha SD function interface present",1168);
    return errors;
}

typedef struct { GUID guid; HANDLE event; BOOL connect; LPCWSTR profile; const SSID *ssid; volatile DWORD reason; } WAIT_STATE;
static WAIT_STATE waiting;
static void __stdcall notified(NOTICE *n,void *context) {
    WAIT_STATE *w=context; DWORD reason=0;
    if(n->source!=8 || !same_bytes((BYTE*)&n->guid,(BYTE*)&w->guid,sizeof(GUID))) return;
    if(w->connect) {
        if(n->code!=10 || n->size<sizeof(CONNECT_NOTICE) || !n->data) return;
        CONNECT_NOTICE *p=n->data;
        if(w->ssid && !same_ssid(w->ssid,&p->ssid)) return;
        if(w->profile && !wequal(w->profile,p->profile)) return;
        reason=p->reason;
    } else {
        if(n->code!=7 && n->code!=8) return;
        if(n->code==8) reason=n->size>=4 && n->data?*(DWORD*)n->data:31;
    }
    w->reason=reason; SetEvent(w->event);
}
static DWORD operation(HANDLE wlan,const GUID *id,CONNECT *params,const SSID *ssid) {
    waiting.guid=*id; waiting.connect=params!=NULL; waiting.profile=params && params->mode==0?params->profile:NULL;
    waiting.ssid=ssid; waiting.reason=0; waiting.event=CreateEventW(NULL,TRUE,FALSE,NULL);
    if(!waiting.event) return failure(L"CreateEvent",GetLastError());
    DWORD rc=WlanRegisterNotification(wlan,8,FALSE,notified,&waiting,NULL,NULL);
    if(!rc) {
        rc=params?WlanConnect(wlan,id,params,NULL):WlanScan(wlan,id,NULL,NULL,NULL);
        if(!rc) {
            DWORD wait=WaitForSingleObject(waiting.event,params?60000u:15000u);
            if(wait!=0) rc=wait==258?1460:GetLastError();
            else if(waiting.reason) {
                WCHAR message[512]; rc=waiting.reason;
                if(WlanReasonCodeToString(rc,512,message,NULL)==0) {say(message); say(L"\r\n");}
            }
        }
        DWORD off=WlanRegisterNotification(wlan,0,FALSE,NULL,NULL,NULL,NULL);
        if(off) {failure(L"Unregister WLAN callback",off); WlanCloseHandle(wlan,NULL); ExitProcess(off);}
    }
    CloseHandle(waiting.event); waiting.event=NULL;
    return rc?failure(params?L"WLAN connection":L"WLAN scan",rc):0;
}
static DWORD connect_to(HANDLE wlan,const GUID *id,LPCWSTR profile,BOOL temporary,const SSID *ssid) {
    CONNECT args={temporary?1u:0u,profile,NULL,NULL,1,0};
    DWORD rc=operation(wlan,id,&args,ssid);
    if(rc) return rc;
    CURRENT_PREFIX *connected=NULL; DWORD bytes=0;
    rc=WlanQueryInterface(wlan,id,7,NULL,&bytes,(void**)&connected,NULL);
    if(!rc) {
        if(bytes<sizeof(*connected) || connected->state!=1 || (ssid && !same_ssid(ssid,&connected->ssid)) ||
           (!temporary && !wequal(profile,connected->profile))) rc=1168;
        else {say(L"Connected to "); show_ssid(&connected->ssid); say(L"\r\n");}
    }
    if(connected) WlanFreeMemory(connected);
    return rc?failure(L"Current association",rc):0;
}
static DWORD join_network(HANDLE wlan,const GUID *id,const NETWORK *net) {
    if(!net->usable) return failure(L"Unavailable network",net->reason);
    if(net->profile[0]) return connect_to(wlan,id,net->profile,FALSE,&net->ssid);
    if(!net->ssid.length || net->ssid.length>32 || net->bss!=1) return failure(L"Unsupported SSID or BSS",50);
    BOOL personal=net->secured && net->auth==7 && net->cipher==4;
    if(!personal && (net->secured || net->auth!=1 || net->cipher!=0)) return failure(L"Use a Windows profile for this security type",50);
    WCHAR ssidHex[65],key[128]={0},escaped[400]={0},xml[1600]={0};
    for(UINT i=0;i<net->ssid.length;i++) {ssidHex[i*2]=digits[net->ssid.bytes[i]>>4]; ssidHex[i*2+1]=digits[net->ssid.bytes[i]&15];}
    ssidHex[net->ssid.length*2]=0;
    DWORD rc=0; BOOL networkKey=FALSE;
    if(personal) {
        say(L"WPA2 passphrase (hidden): ");
        if(!read_line(key,128,TRUE)) rc=87;
        UINT size=wlen(key); networkKey=size==64;
        if(size<8 || size>64) rc=87;
        for(UINT i=0;!rc && i<size;i++) {
            WCHAR c=key[i];
            if(c<32 || c>126 || (networkKey && !((c>=L'0'&&c<=L'9')||(c>=L'a'&&c<=L'f')||(c>=L'A'&&c<=L'F')))) {rc=87;break;}
            WCHAR one[2]={c,0};
            wappend(escaped,400,c==L'&'?L"&amp;":c==L'<'?L"&lt;":c==L'>'?L"&gt;":one);
        }
        wipe(key,sizeof(key));
    }
    if(!rc) {
        wcopy(xml,1600,L"<WLANProfile xmlns=\"http://www.microsoft.com/networking/WLAN/profile/v1\"><name>Mocha-");
        wappend(xml,1600,ssidHex); wappend(xml,1600,L"</name><SSIDConfig><SSID><hex>"); wappend(xml,1600,ssidHex);
        wappend(xml,1600,L"</hex></SSID></SSIDConfig><connectionType>ESS</connectionType><connectionMode>manual</connectionMode><MSM><security><authEncryption>");
        wappend(xml,1600,personal?L"<authentication>WPA2PSK</authentication><encryption>AES</encryption>":L"<authentication>open</authentication><encryption>none</encryption>");
        wappend(xml,1600,L"<useOneX>false</useOneX></authEncryption>");
        if(personal) {
            wappend(xml,1600,networkKey?L"<sharedKey><keyType>networkKey":L"<sharedKey><keyType>passPhrase");
            wappend(xml,1600,L"</keyType><protected>false</protected><keyMaterial>"); wappend(xml,1600,escaped);
            wappend(xml,1600,L"</keyMaterial></sharedKey>");
        }
        wappend(xml,1600,L"</security></MSM></WLANProfile>");
        rc=connect_to(wlan,id,xml,TRUE,&net->ssid);
    } else failure(L"Invalid WPA2 personal key",rc);
    wipe(xml,sizeof(xml)); wipe(escaped,sizeof(escaped)); return rc;
}
static DWORD station(int argc,WCHAR **argv) {
    BOOL interactive=argc==1, list=argc==2 && wequal(argv[1],L"interfaces");
    BOOL scan=argc>=2 && argc<=3 && wequal(argv[1],L"scan");
    BOOL connect=argc>=3 && argc<=4 && wequal(argv[1],L"connect");
    if(!interactive && !list && !scan && !connect) {say(L"MochaWiFi [interfaces | probe | scan [adapter] | connect PROFILE [adapter]]\r\n");return 87;}
    DWORD abi=0,rc,idx=0; HANDLE wlan=NULL; ADAPTERS *adapters=NULL; NETWORKS *networks=NULL; WCHAR input[20];
    rc=WlanOpenHandle(2,NULL,&abi,&wlan);
    if(rc) return failure(L"WlanOpenHandle (WLAN AutoConfig)",rc);
    rc=WlanEnumInterfaces(wlan,NULL,&adapters);
    if(rc) {failure(L"WlanEnumInterfaces",rc); goto done;}
    for(DWORD i=0;i<adapters->count;i++) {number(i+1); say(L". "); say(adapters->items[i].description); say(L"\r\n");}
    if(!adapters->count) {rc=failure(L"No Windows WLAN adapter",1168); goto done;}
    if(list) goto done;
    LPCWSTR adapter=scan && argc==3?argv[2]:connect && argc==4?argv[3]:NULL;
    if(!adapter && adapters->count>1) {
        if(!interactive) {rc=failure(L"Specify adapter number",87);goto done;}
        say(L"Adapter number: "); if(!read_line(input,20,FALSE)) {rc=87;goto done;} adapter=input;
    }
    if(adapter && !choice(adapter,adapters->count,&idx)) {rc=failure(L"Invalid adapter number",87);goto done;}
    const GUID *id=&adapters->items[idx].guid;
    if(connect) {rc=connect_to(wlan,id,argv[2],FALSE,NULL);goto done;}
    rc=operation(wlan,id,NULL,NULL); if(rc) goto done;
    rc=WlanGetAvailableNetworkList(wlan,id,0,NULL,&networks);
    if(rc) {failure(L"WlanGetAvailableNetworkList",rc);goto done;}
    for(DWORD i=0;i<networks->count;i++) {
        NETWORK *n=&networks->items[i]; number(i+1);say(L". ");show_ssid(&n->ssid);say(L"  ");number(n->signal);say(L"%  ");
        say(n->secured?L"secured":L"open"); if(n->profile[0]) say(L"  saved profile"); say(L"\r\n");
    }
    if(!networks->count) say(L"Scan completed with zero available networks.\r\n");
    else if(interactive) {
        say(L"Network number (Enter to leave): ");
        if(!read_line(input,20,FALSE)) rc=87;
        else if(*input) {
            if(choice(input,networks->count,&idx)) rc=join_network(wlan,id,&networks->items[idx]);
            else rc=failure(L"Invalid network number",87);
        }
    }
done:
    if(networks) WlanFreeMemory(networks);
    if(adapters) WlanFreeMemory(adapters);
    WlanCloseHandle(wlan,NULL); return rc;
}
void mainCRTStartup(void) {
    int argc=0; WCHAR **argv=CommandLineToArgvW(GetCommandLineW(),&argc);
    if(!argv) ExitProcess(GetLastError());
    DWORD rc=argc==2 && wequal(argv[1],L"probe")?probe():station(argc,argv);
    LocalFree(argv); ExitProcess(rc);
}
