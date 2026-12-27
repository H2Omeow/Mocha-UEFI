/* Private, serial desktop draw path. No device handle, state change or path parsing. */
#include "binding.h"
#include <initguid.h>
#include <devpkey.h>
#include <setupapi.h>
#include <stddef.h>

#define N(a) (sizeof(a)/sizeof((a)[0]))
_Static_assert(sizeof(WCHAR)==2 && sizeof(LUID)==8 && sizeof(DEVINST)==4, "ARM32 Windows ABI");
_Static_assert(sizeof(DISPLAYCONFIG_DEVICE_INFO_HEADER)==20 &&
               sizeof(DISPLAYCONFIG_ADAPTER_NAME)==276 &&
               sizeof(((DISPLAYCONFIG_ADAPTER_NAME*)0)->adapterDevicePath)==sizeof(((struct board_binding*)0)->path),
               "adapter-name packet ABI");
static const WCHAR hid[]=L"ACPI\\MOCH0016", acpi[]=L"ACPI";
/* Preserve native-node's conservative caps. Static buffers belong to this single-threaded probe. */
static WCHAR list[65536], property[4096];

static int stop(const char *where, ULONG code) {
    report("draw.board_refusal=%s code=0x%08lx",where,code);
    return 0;
}
static ULONG length(const WCHAR *s, ULONG cap) {
    ULONG n=0; while(n<cap && s[n]) ++n; return n;
}
static void poison(WCHAR *s, ULONG n) { while(n) s[--n]=0xffff; }
static WCHAR fold(WCHAR c) { return (c>='A' && c<='Z') ? (WCHAR)(c+32) : c; }
/* Locale independent, exact in length; non-ASCII differences refuse, never approximate. */
static int equal(const WCHAR *a, ULONG n, const WCHAR *b, ULONG m) {
    if(n!=m) return 0;
    for(ULONG i=0;i<n;++i) if(fold(a[i])!=fold(b[i])) return 0;
    return 1;
}
static int same_luid(LUID a,LUID b) { return a.LowPart==b.LowPart && a.HighPart==b.HighPart; }

/* Walk a sized MULTI_SZ; do not accept an early terminator followed by data.
   An empty result from a CM list may occupy one NUL or two. */
static int next(const WCHAR *s,ULONG n,ULONG *pos,ULONG *len) {
    ULONG p=*pos;
    if(p>=n) return -1;
    if(!s[p]) return (p+1==n || (!p && n==2 && !s[1])) ? 0 : -1;
    *len=length(s+p,n-p);
    if(*len>=n-p-1) return -1;
    *pos=p+*len+1; return 1;
}
static int hits(const WCHAR *s,ULONG n,const WCHAR *key,ULONG m) {
    int count=0,more; ULONG p=0,len;
    do {
        ULONG start=p;
        more=next(s,n,&p,&len);
        if(more>0 && equal(s+start,len,key,m)) ++count;
    } while(more>0);
    return more<0 ? -1 : count;
}
static int prop(DEVINST d,const DEVPROPKEY *key,DEVPROPTYPE want,ULONG *chars) {
    ULONG bytes=sizeof(property); DEVPROPTYPE type=0;
    poison(property,N(property));
    CONFIGRET cr=CM_Get_DevNode_PropertyW(d,key,&type,(PBYTE)property,&bytes,0);
    if(cr!=CR_SUCCESS) return stop("node_property",cr);
    if(type!=want || bytes<sizeof(WCHAR) || bytes>sizeof(property) || bytes%sizeof(WCHAR))
        return stop("node_property_shape",key->pid);
    *chars=bytes/sizeof(WCHAR); return 1;
}
/* Enumerate only present ACPI nodes. Fail closed on a shrinking/malformed list or repeated growth. */
static int get_list(ULONG *count) {
    ULONG n=0,flags=CM_GETIDLIST_FILTER_ENUMERATOR|CM_GETIDLIST_FILTER_PRESENT;
    for(unsigned i=0;i<3;++i) {
        CONFIGRET cr=CM_Get_Device_ID_List_SizeW(&n,acpi,flags);
        if(cr!=CR_SUCCESS) return stop("list_size",cr);
        if(!n || n>N(list)) return stop("list_capacity",n);
        poison(list,n);
        cr=CM_Get_Device_ID_ListW(acpi,list,n,flags);
        if(cr==CR_BUFFER_SMALL) continue;
        if(cr!=CR_SUCCESS) return stop("list_read",cr);
        *count=n; return 1;
    }
    return stop("list_churn",CR_BUFFER_SMALL);
}
static int board(struct board_binding *w) {
    ULONG n,p=0,count=0,len=0; int more;
    if(!get_list(&n)) return 0;
    do {
        ULONG start=p,chars; DEVINST dev=0;
        more=next(list,n,&p,&len);
        if(more<=0) break;
        if(len>=MAX_DEVICE_ID_LEN) return stop("instance_length",len);
        CONFIGRET cr=CM_Locate_DevNodeW(&dev,list+start,CM_LOCATE_DEVNODE_NORMAL);
        if(cr!=CR_SUCCESS) return stop("present_locate",cr);
        if(!prop(dev,&DEVPKEY_Device_HardwareIds,DEVPROP_TYPE_STRING_LIST,&chars)) return 0;
        int exact=chars<2 ? -1 : hits(property,chars,hid,N(hid)-1);
        if(exact<0 || exact>1) return stop("hardware_ids_shape",0);
        if(!exact) continue;
        if(++count!=1) return stop("ambiguous_board",count);
        if(!prop(dev,&DEVPKEY_Device_EnumeratorName,DEVPROP_TYPE_STRING,&chars)) return 0;
        if(length(property,chars)+1!=chars || !equal(property,chars-1,acpi,N(acpi)-1))
            return stop("not_acpi_enumerator",0);
        poison(w->instance,N(w->instance));
        cr=CM_Get_Device_IDW(dev,w->instance,N(w->instance),0);
        if(cr!=CR_SUCCESS) return stop("canonical_instance",cr);
        if(!equal(list+start,len,w->instance,length(w->instance,N(w->instance))))
            return stop("canonical_mismatch",0);
        w->dev=dev;
    } while(more>0);
    if(more<0) return stop("acpi_list_shape",0);
    if(!count) return stop("no_present_board",0);
    ULONG status=0,problem=0; CONFIGRET cr=CM_Get_DevNode_Status(&status,&problem,w->dev,0);
    if(cr!=CR_SUCCESS) return stop("board_status",cr);
    if(status&DN_HAS_PROBLEM) return stop("board_problem",problem);
    if(!(status&DN_STARTED)) return stop("board_not_started",0);
    return 1;
}
/* Resolve the *opaque* CCD path to its active local interface and owner, not to
   a guessed interface GUID. SetupDiOpenDeviceInterface adds metadata to a new
   in-process set; it does not open the device or perform I/O on it. */
static int owner_of(const WCHAR *path,ULONG len,DEVINST board_dev) {
    SP_DEVICE_INTERFACE_DATA iface={.cbSize=sizeof(iface)};
    SP_DEVINFO_DATA owner={.cbSize=sizeof(owner)};
    union {
        SP_DEVICE_INTERFACE_DETAIL_DATA_W api;
        struct { DWORD cbSize; WCHAR path[128]; } storage;
    } detail;
    const DWORD offset=offsetof(SP_DEVICE_INTERFACE_DETAIL_DATA_W,DevicePath);
    _Static_assert(sizeof(iface)==28 && sizeof(owner)==28 &&
                   offsetof(SP_DEVICE_INTERFACE_DETAIL_DATA_W,DevicePath)==sizeof(DWORD),"ARM32 SetupAPI ABI");
    HDEVINFO set=SetupDiCreateDeviceInfoList(NULL,NULL);
    if(set==INVALID_HANDLE_VALUE) return stop("interface_set",GetLastError());
    DWORD need=0,code=0; const char *error=NULL;
    detail.api.cbSize=sizeof(detail.api);
    poison(detail.storage.path,N(detail.storage.path));
    if(!SetupDiOpenDeviceInterfaceW(set,path,0,&iface)) {code=GetLastError();error="interface_lookup";}
    else if(!(iface.Flags&SPINT_ACTIVE) || (iface.Flags&SPINT_REMOVED)) error="interface_inactive";
    else if(!SetupDiGetDeviceInterfaceDetailW(set,&iface,&detail.api,sizeof(detail),&need,&owner)) {
        code=GetLastError();error="interface_detail";
    } else if(need<offset+sizeof(WCHAR) || need>sizeof(detail) || (need-offset)%sizeof(WCHAR)) error="interface_detail_size";
    else {
        ULONG cap=(need-offset)/sizeof(WCHAR),n=length(detail.storage.path,cap);
        if(!n || n==cap || !equal(path,len,detail.storage.path,n)) error="interface_path_mismatch";
        else if(owner.DevInst!=board_dev) error="foreign_interface_owner";
    }
    if(!SetupDiDestroyDeviceInfoList(set)) return stop("interface_cleanup",GetLastError());
    return error ? stop(error,code) : 1;
}
int board_bound(LUID luid,const struct board_binding *previous,struct board_binding *out) {
    struct board_binding w={0}; DISPLAYCONFIG_ADAPTER_NAME name={0};
    if(!out || (!luid.LowPart && !luid.HighPart)) return stop("bad_input",0);
    if(!board(&w)) return 0;
    name.header.type=DISPLAYCONFIG_DEVICE_INFO_GET_ADAPTER_NAME;
    name.header.size=sizeof(name); name.header.adapterId=luid; /* id=0 for the adapter. */
    poison(name.adapterDevicePath,N(name.adapterDevicePath));
    LONG rc=DisplayConfigGetDeviceInfo(&name.header);
    if(rc!=ERROR_SUCCESS) return stop("ccd_adapter_name",(ULONG)rc);
    if(name.header.type!=DISPLAYCONFIG_DEVICE_INFO_GET_ADAPTER_NAME || name.header.size!=sizeof(name) ||
       name.header.id!=0 || !same_luid(name.header.adapterId,luid)) return stop("ccd_header_changed",0);
    ULONG len=length(name.adapterDevicePath,N(name.adapterDevicePath));
    if(!len || len==N(name.adapterDevicePath)) return stop("ccd_path_shape",0);
    if(!owner_of(name.adapterDevicePath,len,w.dev)) return 0;
    for(ULONG i=0;i<=len;++i) w.path[i]=name.adapterDevicePath[i];
    w.luid=luid;
    if(previous && (!same_luid(previous->luid,luid) || previous->dev!=w.dev ||
        !equal(previous->instance,length(previous->instance,N(previous->instance)),w.instance,length(w.instance,N(w.instance))) ||
        !equal(previous->path,length(previous->path,N(previous->path)),w.path,len))) return stop("binding_changed",0);
    *out=w; return 1;
}
