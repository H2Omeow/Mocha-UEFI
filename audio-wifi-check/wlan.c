#include "check.h"
#include <objbase.h>
#include <wlanapi.h>
#include <string.h>

/* Load Native Wi-Fi independently, so even a missing provider can be recorded. */
#define FUNCTIONS(X) X(WlanOpenHandle) X(WlanCloseHandle) X(WlanFreeMemory) X(WlanEnumInterfaces) \
    X(WlanRegisterNotification) X(WlanScan) X(WlanGetNetworkBssList) X(WlanConnect) X(WlanQueryInterface)
#define DECLARE(name) static __typeof__(&name) p##name;
FUNCTIONS(DECLARE)

typedef struct { DOT11_SSID ssid; DOT11_BSSID_LIST addresses; } TARGET;
typedef struct {
    GUID guid;
    HANDLE event;
    const TARGET *join;
    volatile LONG claimed;
    DWORD code, reason;
} PENDING;
static PENDING pending;

static BOOL same_ssid(const DOT11_SSID *a, const DOT11_SSID *b) {
    return a->uSSIDLength==b->uSSIDLength && a->uSSIDLength<=sizeof(a->ucSSID) &&
           memcmp(a->ucSSID,b->ucSSID,a->uSSIDLength)==0;
}

static int hexval(WCHAR c) {
    if (c>='0' && c<='9') return c-'0';
    if (c>='a' && c<='f') return c-'a'+10;
    if (c>='A' && c<='F') return c-'A'+10;
    return -1;
}

static BOOL parse_target(TARGET *t, const WCHAR *ssid, const WCHAR *bssid) {
    int n=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,ssid,lstrlenW(ssid),(char *)t->ssid.ucSSID,32,NULL,NULL);
    if (n<=0 || lstrlenW(bssid)!=17) return FALSE;
    t->ssid.uSSIDLength=n;
    BYTE *mac=t->addresses.BSSIDs[0];
    for (int i=0;i<6;i++) {
        int hi=hexval(bssid[3*i]), lo=hexval(bssid[3*i+1]);
        if (hi<0 || lo<0 || (i<5 && bssid[3*i+2]!=':')) return FALSE;
        mac[i]=(BYTE)(hi*16+lo);
    }
    if ((mac[0]&1) || !(mac[0]|mac[1]|mac[2]|mac[3]|mac[4]|mac[5])) return FALSE;
    t->addresses.Header.Type=NDIS_OBJECT_TYPE_DEFAULT;
    t->addresses.Header.Revision=DOT11_BSSID_LIST_REVISION_1;
    t->addresses.Header.Size=sizeof(t->addresses);
    t->addresses.uNumOfEntries=t->addresses.uTotalNumOfEntries=1;
    return TRUE;
}

static void WINAPI notice(WLAN_NOTIFICATION_DATA *n, void *context) {
    PENDING *p=context;
    if (n->NotificationSource!=WLAN_NOTIFICATION_SOURCE_ACM || !IsEqualGUID(&n->InterfaceGuid,&p->guid)) return;
    DWORD code=n->NotificationCode, reason=0;
    if (p->join) {
        if (code!=wlan_notification_acm_connection_complete && code!=wlan_notification_acm_connection_attempt_fail) return;
        WLAN_CONNECTION_NOTIFICATION_DATA *c=n->pData;
        if (!c || n->dwDataSize<offsetof(WLAN_CONNECTION_NOTIFICATION_DATA,dwFlags) ||
            c->wlanConnectionMode!=wlan_connection_mode_discovery_unsecure || !same_ssid(&c->dot11Ssid,&p->join->ssid)) return;
        reason=c->wlanReasonCode;
        if (code==wlan_notification_acm_connection_attempt_fail && !reason) reason=ERROR_GEN_FAILURE;
    } else {
        if (code!=wlan_notification_acm_scan_complete && code!=wlan_notification_acm_scan_fail) return;
        if (code==wlan_notification_acm_scan_fail) {
            reason=n->pData && n->dwDataSize>=sizeof(DWORD) ? *(DWORD *)n->pData : 0;
            if (!reason) reason=ERROR_GEN_FAILURE;
        }
    }
    if (InterlockedCompareExchange(&p->claimed,1,0)==0) {
        p->code=code; p->reason=reason; SetEvent(p->event);
    }
}

static int request(HANDLE client, const GUID *id, TARGET *join) {
    pending.guid=*id; pending.join=join; pending.claimed=0; pending.code=pending.reason=0;
    if (!ResetEvent(pending.event)) return native_error("ResetEvent",GetLastError());
    DWORD rc=pWlanRegisterNotification(client,WLAN_NOTIFICATION_SOURCE_ACM,FALSE,notice,&pending,NULL,NULL);
    if (rc) return native_error("WlanRegisterNotification",rc);
    WLAN_CONNECTION_PARAMETERS params={0};
    if (join) {
        params.wlanConnectionMode=wlan_connection_mode_discovery_unsecure;
        params.pDot11Ssid=&join->ssid; params.pDesiredBssidList=&join->addresses;
        params.dot11BssType=dot11_BSS_type_infrastructure;
        rc=pWlanConnect(client,id,&params,NULL);
    } else rc=pWlanScan(client,id,NULL,NULL,NULL);
    const char *op=join?"WlanConnect":"WlanScan";
    line("%s.request=0x%08lx",op,rc);
    int status=CHECK_OK;
    if (rc) status=native_error(op,rc);
    else {
        DWORD waited=WaitForSingleObject(pending.event,join?60000:20000);
        if (waited!=WAIT_OBJECT_0) status=native_error("WlanNotification.wait",waited==WAIT_TIMEOUT?ERROR_TIMEOUT:GetLastError());
        else {
            line("%s.notification=%lu reason=0x%08lx",op,pending.code,pending.reason);
            if (pending.reason) status=CHECK_FAILED;
        }
    }
    rc=pWlanRegisterNotification(client,WLAN_NOTIFICATION_SOURCE_NONE,FALSE,NULL,NULL,NULL,NULL);
    return rc ? native_error("WlanRegisterNotification.unregister",rc) : status;
}

static int scan(HANDLE client, const GUID *id, const TARGET *target) {
    int status=request(client,id,NULL);
    if (status!=CHECK_OK) return status;
    WLAN_BSS_LIST *list=NULL;
    DWORD rc=pWlanGetNetworkBssList(client,id,NULL,dot11_BSS_type_any,FALSE,NULL,&list);
    if (rc) return native_error("WlanGetNetworkBssList",rc);
    BOOL found=FALSE;
    if (!list || list->dwTotalSize<offsetof(WLAN_BSS_LIST,wlanBssEntries) ||
        list->dwNumberOfItems>(list->dwTotalSize - offsetof(WLAN_BSS_LIST,wlanBssEntries))/sizeof(WLAN_BSS_ENTRY)) {
        status=native_error("WlanGetNetworkBssList.layout",ERROR_INVALID_DATA);
    } else {
        line("wlan.bss_count=%lu",list->dwNumberOfItems);
        for (DWORD i=0; target && i<list->dwNumberOfItems; i++) {
            WLAN_BSS_ENTRY *b=&list->wlanBssEntries[i];
            if (same_ssid(&b->dot11Ssid,&target->ssid) && !memcmp(b->dot11Bssid,target->addresses.BSSIDs[0],6) &&
                b->dot11BssType==dot11_BSS_type_infrastructure && !(b->usCapabilityInformation&0x10)) found=TRUE;
        }
        if (target) { line("wlan.target_open_bss=%d",found); if (!found) status=CHECK_NO_TARGET; }
    }
    if (list) pWlanFreeMemory(list);
    return status;
}

static int join_target(HANDLE client, const GUID *id, TARGET *target) {
    int status=request(client,id,target);
    if (status!=CHECK_OK) return status;
    WLAN_CONNECTION_ATTRIBUTES *a=NULL; DWORD size=0;
    DWORD rc=pWlanQueryInterface(client,id,wlan_intf_opcode_current_connection,NULL,&size,(PVOID *)&a,NULL);
    if (rc) return native_error("WlanQueryInterface.current_connection",rc);
    status=CHECK_FAILED;
    if (a && size>=sizeof(*a)) {
        WLAN_ASSOCIATION_ATTRIBUTES *as=&a->wlanAssociationAttributes;
        BYTE *mac=as->dot11Bssid;
        line("wlan.current_state=%u bssid=%02x:%02x:%02x:%02x:%02x:%02x",a->isState,mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
        if (a->isState==wlan_interface_state_connected && as->dot11BssType==dot11_BSS_type_infrastructure &&
            !a->wlanSecurityAttributes.bSecurityEnabled && same_ssid(&as->dot11Ssid,&target->ssid) &&
            !memcmp(mac,target->addresses.BSSIDs[0],6)) { line("wlan.result=target_association_confirmed"); status=CHECK_OK; }
    } else native_error("WlanQueryInterface.layout",ERROR_INVALID_DATA);
    if (a) pWlanFreeMemory(a);
    return status;
}

int wifi(int argc, WCHAR **argv) {
    BOOL enumerate=argc==1 && !lstrcmpW(argv[0],L"enum");
    BOOL scanning=(argc==1 || argc==2) && !lstrcmpW(argv[0],L"scan");
    BOOL joining=(argc==3 || argc==4) && !lstrcmpW(argv[0],L"join");
    if (!enumerate && !scanning && !joining) return CHECK_USAGE;
    DWORD index=0;
    BOOL explicit_index=(scanning && argc==2) || (joining && argc==4);
    if (explicit_index && !index_arg(argv[argc-1],&index)) return CHECK_USAGE;
    TARGET target={0};
    if (joining && !parse_target(&target,argv[1],argv[2])) return CHECK_USAGE;
    HMODULE module=LoadLibraryExW(L"wlanapi.dll",NULL,LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!module) return native_error("LoadLibrary.wlanapi",GetLastError());
    int status=CHECK_FAILED; HANDLE client=NULL; WLAN_INTERFACE_INFO_LIST *adapters=NULL; DWORD version=0;
#define LOAD(name) p##name=(__typeof__(p##name))GetProcAddress(module,#name); \
    if (!p##name) { status=native_error("GetProcAddress." #name,GetLastError()); goto done; }
    FUNCTIONS(LOAD)
    line("wlan.api_exports=available");
    DWORD rc=pWlanOpenHandle(2,NULL,&version,&client);
    if (rc) { status=native_error("WlanOpenHandle",rc); goto done; }
    line("wlan.negotiated_version=%lu",version);
    rc=pWlanEnumInterfaces(client,NULL,&adapters);
    if (rc) { status=native_error("WlanEnumInterfaces",rc); goto done; }
    if (!adapters) { status=native_error("WlanEnumInterfaces.layout",ERROR_INVALID_DATA); goto done; }
    line("wlan.interface_count=%lu",adapters->dwNumberOfItems);
    for (DWORD i=0;i<adapters->dwNumberOfItems;i++) {
        WLAN_INTERFACE_INFO *d=&adapters->InterfaceInfo[i];
        WCHAR guid[40]; StringFromGUID2(&d->InterfaceGuid,guid,40);
        line("wlan.index=%lu state=%u",i,d->isState); wide_field("wlan.interface_guid",guid); wide_field("wlan.description",d->strInterfaceDescription);
    }
    if (!adapters->dwNumberOfItems) { status=CHECK_NO_DEVICE; goto done; }
    if (enumerate) { status=CHECK_OK; goto done; }
    if (index>=adapters->dwNumberOfItems || (!explicit_index && adapters->dwNumberOfItems!=1)) { status=CHECK_USAGE; goto done; }
    const GUID *id=&adapters->InterfaceInfo[index].InterfaceGuid;
    pending.event=CreateEventW(NULL,TRUE,FALSE,NULL);
    if (!pending.event) { status=native_error("CreateEvent",GetLastError()); goto done; }
    status=scan(client,id,joining?&target:NULL);
    if (status==CHECK_OK && joining) status=join_target(client,id,&target);
done:
    if (adapters) pWlanFreeMemory(adapters);
    if (client) {
        DWORD close=pWlanCloseHandle(client,NULL);
        if (close) return native_error("WlanCloseHandle",close);
    }
    if (pending.event) CloseHandle(pending.event);
    FreeLibrary(module);
    return status;
}
