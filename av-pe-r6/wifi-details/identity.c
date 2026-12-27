#include "check.h"
#include "pnp.h"
#include <objbase.h>

typedef struct {
    const WCHAR *id, *service, *version;
    GUID cls;
    const char *tag;
    enum PnpRole pnp_role;
    unsigned count;
    DEVINST dev;
    Result result;
} Role;

static BOOL text_eq(const WCHAR *s, const WCHAR *want) { return lstrcmpiW(s, want)==0; }
static BOOL hardware_id(HDEVINFO set, SP_DEVINFO_DATA *d, const WCHAR *id) {
    WCHAR ids[1024]; DWORD type, bytes;
    if (!SetupDiGetDeviceRegistryPropertyW(set, d, SPDRP_HARDWAREID, &type,
            (BYTE *)ids, sizeof(ids), &bytes) || type != REG_MULTI_SZ || bytes < 4 ||
            bytes % sizeof(WCHAR) || ids[bytes/sizeof(WCHAR)-1] || ids[bytes/sizeof(WCHAR)-2]) return FALSE;
    for (WCHAR *item=ids; *item; item+=lstrlenW(item)+1) if (text_eq(item,id)) return TRUE;
    return FALSE;
}
static BOOL valid_sz(DWORD type, DWORD bytes, DWORD cap, const WCHAR *s) {
    return type==REG_SZ && bytes>=2 && bytes<=cap && !(bytes & 1) && !s[bytes/2-1] &&
           (DWORD)(lstrlenW(s)+1)*sizeof(WCHAR)==bytes;
}
static BOOL read_sz(HKEY key, const WCHAR *name, WCHAR *s, DWORD cap) {
    DWORD type, bytes=cap;
    return RegQueryValueExW(key,name,NULL,&type,(BYTE *)s,&bytes)==ERROR_SUCCESS && valid_sz(type,bytes,cap,s);
}
Result state_of(const WCHAR *name, DWORD *state) {
    SC_HANDLE scm=OpenSCManagerW(NULL,NULL,SC_MANAGER_CONNECT);
    if (!scm) { detail("OpenSCManager",GetLastError()); return RESULT(UNTESTABLE,"service status unavailable"); }
    SC_HANDLE svc=OpenServiceW(scm,name,SERVICE_QUERY_STATUS);
    DWORD e=svc ? 0 : GetLastError(); SERVICE_STATUS status;
    if (svc && !QueryServiceStatus(svc,&status)) e=GetLastError();
    if (svc) CloseServiceHandle(svc);
    CloseServiceHandle(scm);
    if (e) {detail("service query",e);return RESULT(e==ERROR_SERVICE_DOES_NOT_EXIST?FAIL:UNTESTABLE,"service not observable");}
    *state=status.dwCurrentState;
    return NEXT;
}
static Result binding(HDEVINFO set, SP_DEVINFO_DATA *dev, Role *r, GUID *id, PnpSample *cm) {
    WCHAR s[96]; DWORD type, bytes, status=0, problem=0, state=0;
    if (memcmp(&dev->ClassGuid,&r->cls,sizeof(GUID))) return RESULT(FAIL,"wrong board device class");
    if (!SetupDiGetDeviceRegistryPropertyW(set,dev,SPDRP_SERVICE,&type,(BYTE *)s,sizeof(s),&bytes) ||
        !valid_sz(type,bytes,sizeof(s),s) || !text_eq(s,r->service)) return RESULT(FAIL,"board driver not bound to expected service");
    CONFIGRET cr=CM_Get_DevNode_Status(&status,&problem,dev->DevInst,0);
    *cm=(PnpSample){TRUE,cr,status,problem};
    if (cr) {detail("CM_Get_DevNode_Status",cr);return RESULT(UNTESTABLE,"PnP status unavailable");}
    if (!(status & DN_STARTED) || (status & DN_HAS_PROBLEM) || problem) {
        detail("CM status flags",status);detail("CM problem",problem);return RESULT(FAIL,"board device not started or has PnP problem");
    }
    Result v=state_of(r->service,&state); if (v.code) return v;
    if (state!=SERVICE_RUNNING) {detail("driver service state",state);return RESULT(FAIL,"board driver service is not running");}
    if (r->version) {
        HKEY key=SetupDiOpenDevRegKey(set,dev,DICS_FLAG_GLOBAL,0,DIREG_DRV,KEY_QUERY_VALUE);
        if (key==INVALID_HANDLE_VALUE) return RESULT(UNTESTABLE,"board driver key unavailable");
        if (!read_sz(key,L"DriverVersion",s,sizeof(s))) v=RESULT(UNTESTABLE,"cannot read bound driver version");
        else if (!text_eq(s,r->version)) v=RESULT(FAIL,"bound SDIO driver is not frozen version 0.2.0.2");
        else if (id && (!read_sz(key,L"NetCfgInstanceId",s,sizeof(s)) || lstrlenW(s)!=38 ||
                        s[0]!='{' || s[37]!='}' || FAILED(CLSIDFromString(s,id)))) v=RESULT(UNTESTABLE,"F1 NetCfgInstanceId unavailable");
        RegCloseKey(key);
    }
    return v;
}
static Result enumerate(const WCHAR *bus, Role *roles, size_t n, GUID *guid) {
    HDEVINFO set=SetupDiGetClassDevsW(NULL,bus,NULL,DIGCF_PRESENT|DIGCF_ALLCLASSES);
    if (set==INVALID_HANDLE_VALUE) {detail("SetupDiGetClassDevs",GetLastError());return RESULT(UNTESTABLE,"present-device enumeration unavailable");}
    SP_DEVINFO_DATA d; d.cbSize=sizeof(d); DWORD i=0;
    for (;SetupDiEnumDeviceInfo(set,i,&d);i++) {
        for (size_t k=0;k<n;k++) {Role *r=roles+k;
            if (!hardware_id(set,&d,r->id)) continue;
            r->count++; r->dev=d.DevInst;
            PnpSample cm={0};
            r->result=binding(set,&d,r,(guid && k==0)?guid:NULL,&cm);
            pnp_detail(set,&d,r->pnp_role,cm);
        }
    }
    DWORD e=GetLastError(); SetupDiDestroyDeviceInfoList(set);
    if (e!=ERROR_NO_MORE_ITEMS) {detail("SetupDiEnumDeviceInfo",e);return RESULT(UNTESTABLE,"incomplete board device inventory");}
    return NEXT;
}
Result board(GUID *id) {
    Role r[]={
        {L"ACPI\\MOCH0001",L"mochawifi",NULL,{0xa0a588a4,0xc46f,0x4b37,{0xb7,0xea,0xc8,0x2f,0xe8,0x98,0x70,0xc6}},"SDMMC1 host",PNP_HOST,0,0,NEXT},
        {L"SD\\VID_02D0&PID_4354&FN_1",L"MochaWlan",L"0.2.0.2",{0x4d36e972,0xe325,0x11ce,{0xbf,0xc1,0x08,0x00,0x2b,0xe1,0x03,0x18}},"F1 miniport",PNP_F1,0,0,NEXT},
        {L"SD\\VID_02D0&PID_4354&FN_2",L"MochaSdio",L"0.2.0.2",{0x4d36e97d,0xe325,0x11ce,{0xbf,0xc1,0x08,0x00,0x2b,0xe1,0x03,0x18}},"F2 transport",PNP_F2,0,0,NEXT}
    };
    Result a=enumerate(L"ACPI",r,1,NULL), b=enumerate(L"SD",r+1,2,id);
    if (a.code) return a; if (b.code) return b;
    for (int i=0;i<3;i++) {
        detail(r[i].tag,r[i].count);
        if (r[i].count==1 && r[i].result.code) line(r[i].result.reason);
    }
    const char *missing[]={"SDMMC1 host absent or ambiguous","F1 miniport absent or ambiguous","F2 transport absent or ambiguous"};
    for (int i=0;i<3;i++) {if (r[i].count!=1) return RESULT(FAIL,missing[i]); if (r[i].result.code) return r[i].result;}
    DEVINST p1,p2;
    if (CM_Get_Parent(&p1,r[1].dev,0) || CM_Get_Parent(&p2,r[2].dev,0)) return RESULT(UNTESTABLE,"cannot read SDIO parents");
    if (p1!=p2) return RESULT(FAIL,"F1 and F2 have different parents");
    for (int depth=0;depth<16;depth++) {
        if (p1==r[0].dev) {line("board: frozen F1/F2 started under SDMMC1");return NEXT;}
        DEVINST above; if (CM_Get_Parent(&above,p1,0)) break; p1=above;
    }
    return RESULT(FAIL,"SDIO functions are not under board SDMMC1");
}
