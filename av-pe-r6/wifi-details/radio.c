/* Adapted from audio-wifi-check/wlan.c: no interface index, join, profile or SSID logging. */
#include "check.h"
#include <wlanapi.h>

#define WLAN_FN(X) X(WlanOpenHandle) X(WlanCloseHandle) X(WlanEnumInterfaces) X(WlanFreeMemory) X(WlanRegisterNotification) X(WlanScan) X(WlanGetNetworkBssList) X(WlanQueryInterface)
#define DECLARE(fn) static __typeof__(&fn) p##fn;
WLAN_FN(DECLARE)

typedef struct { DOT11_SSID ssid; BYTE bssid[6]; } Association;
static struct { GUID id; HANDLE event; volatile LONG claimed; DWORD code; } notice;
static BOOL mac_ok(const BYTE mac[6]) {
    return !(mac[0]&1) && (mac[0]|mac[1]|mac[2]|mac[3]|mac[4]|mac[5]);
}
static BOOL ssid_eq(const DOT11_SSID *a,const DOT11_SSID *b) {
    return a->uSSIDLength>0 && a->uSSIDLength<=sizeof(a->ucSSID) && a->uSSIDLength==b->uSSIDLength &&
           !memcmp(a->ucSSID,b->ucSSID,a->uSSIDLength);
}
static Result api_error(const char *op,DWORD rc,const char *reason) {
    detail(op,rc);
    return RESULT(rc==ERROR_SERVICE_NOT_ACTIVE || rc==ERROR_NOT_SUPPORTED || rc==ERROR_ACCESS_DENIED ||
                  rc==RPC_S_SERVER_UNAVAILABLE || rc==ERROR_INVALID_STATE ? UNTESTABLE : FAIL,reason);
}
static void WINAPI notification(WLAN_NOTIFICATION_DATA *e,void *unused) {
    (void)unused;
    if (!e || e->NotificationSource!=WLAN_NOTIFICATION_SOURCE_ACM || memcmp(&e->InterfaceGuid,&notice.id,sizeof(GUID)) ||
        (e->NotificationCode!=wlan_notification_acm_scan_fail && e->NotificationCode!=wlan_notification_acm_scan_complete)) return;
    if (!InterlockedCompareExchange(&notice.claimed,1,0)) {notice.code=e->NotificationCode;SetEvent(notice.event);}
}
static Result associated(HANDLE h,const GUID *id,Association *a) {
    WLAN_CONNECTION_ATTRIBUTES *v=NULL;DWORD n=0;
    DWORD rc=pWlanQueryInterface(h,id,wlan_intf_opcode_current_connection,NULL,&n,(void **)&v,NULL);
    if (rc) return api_error("current association",rc,"no verified connection; pre-connect an authorized test AP");
    Result r=RESULT(UNTESTABLE,"no usable infrastructure association");
    if (v && n>=sizeof(*v) && v->isState==wlan_interface_state_connected) {
        WLAN_ASSOCIATION_ATTRIBUTES *b=&v->wlanAssociationAttributes;
        if (b->dot11BssType==dot11_BSS_type_infrastructure && b->dot11Ssid.uSSIDLength &&
            b->dot11Ssid.uSSIDLength<=sizeof(a->ssid.ucSSID) && mac_ok(b->dot11Bssid)) {
            a->ssid=b->dot11Ssid; memcpy(a->bssid,b->dot11Bssid,6); r=NEXT;
        }
    }
    if (v) pWlanFreeMemory(v); return r;
}
static ULONGLONG now(void) { FILETIME ft; GetSystemTimeAsFileTime(&ft); return (ULONGLONG)ft.dwHighDateTime<<32 | ft.dwLowDateTime; }
static Result scan(HANDLE h,const GUID *id,const Association *a) {
    notice.id=*id; notice.event=CreateEventW(NULL,TRUE,FALSE,NULL); notice.claimed=0;
    if (!notice.event) return RESULT(UNTESTABLE,"no scan event");
    DWORD rc=pWlanRegisterNotification(h,WLAN_NOTIFICATION_SOURCE_ACM,FALSE,notification,NULL,NULL,NULL);
    if (rc) return api_error("scan notification",rc,"cannot observe scan notification");
    ULONGLONG start=now(); rc=pWlanScan(h,id,NULL,NULL,NULL);
    if (rc) return api_error("WlanScan",rc,"board interface rejected scan");
    DWORD wait=WaitForSingleObject(notice.event,35000);
    if (wait!=WAIT_OBJECT_0) return RESULT(wait==WAIT_TIMEOUT?FAIL:UNTESTABLE,"no board scan completion within 35s");
    if (notice.code!=wlan_notification_acm_scan_complete) return RESULT(FAIL,"board interface reported scan failure");
    WLAN_BSS_LIST *list=NULL;
    /* Null SSID requests all BSS records; security filter is ignored in this mode. */
    rc=pWlanGetNetworkBssList(h,id,NULL,dot11_BSS_type_any,FALSE,NULL,&list);
    if (rc) return api_error("scan result",rc,"cannot read board scan results");
    BOOL found=FALSE; ULONGLONG end=now(); size_t off=offsetof(WLAN_BSS_LIST,wlanBssEntries);
    if (list && list->dwTotalSize>=off && list->dwNumberOfItems<=(list->dwTotalSize-off)/sizeof(WLAN_BSS_ENTRY)) {
        for (DWORD i=0;i<list->dwNumberOfItems;i++) { const WLAN_BSS_ENTRY *b=&list->wlanBssEntries[i];
            if (b->dot11BssType==dot11_BSS_type_infrastructure && ssid_eq(&a->ssid,&b->dot11Ssid) && !memcmp(a->bssid,b->dot11Bssid,6) &&
                start<=b->ullHostTimestamp && b->ullHostTimestamp<=end) {found=TRUE; break;}
        }
    }
    if (list) pWlanFreeMemory(list);
    if (!found) return RESULT(FAIL,"current AP not seen in this completed board scan");
    line("WLAN: associated AP observed in fresh board scan"); return NEXT;
}
static Result inspect(HANDLE h,const GUID *id) {
    WLAN_INTERFACE_INFO_LIST *list=NULL; DWORD rc=pWlanEnumInterfaces(h,NULL,&list);
    if (rc) return api_error("WlanEnumInterfaces",rc,"cannot enumerate Native Wi-Fi interfaces");
    DWORD matches=0; BOOL connected=FALSE;
    if (list) {
        for (DWORD i=0;i<list->dwNumberOfItems;i++) {
            if (!memcmp(id,&list->InterfaceInfo[i].InterfaceGuid,sizeof(*id))) {
                matches++; connected=list->InterfaceInfo[i].isState==wlan_interface_state_connected;
            }
        }
        pWlanFreeMemory(list);
    }
    if (matches!=1) return RESULT(FAIL,"no unique Native Wi-Fi interface for board F1");
    if (!connected) return RESULT(UNTESTABLE,"pre-connect board Wi-Fi to an authorized test AP");
    Association initial,after; Result r=associated(h,id,&initial); if (r.code) return r;
    r=scan(h,id,&initial); if (r.code) return r;
    r=transfer(id); if (r.code) return r;
    r=associated(h,id,&after); if (r.code) return r;
    if (!ssid_eq(&initial.ssid,&after.ssid) || memcmp(initial.bssid,after.bssid,6)) return RESULT(FAIL,"board association changed during test");
    return RESULT(OK,"board AP scan + verified local gateway echo (TX/RX)");
}
Result radio(const GUID *id,HMODULE api) {
#define LOAD(fn) p##fn=(__typeof__(p##fn))GetProcAddress(api,#fn); if (!p##fn) return RESULT(UNTESTABLE,"missing " #fn);
    WLAN_FN(LOAD)
    DWORD version=0; HANDLE h=NULL; DWORD rc=pWlanOpenHandle(2,NULL,&version,&h);
    if (rc) return api_error("WlanOpenHandle",rc,"cannot open Native Wi-Fi service");
    Result r=inspect(h,id); rc=pWlanCloseHandle(h,NULL);
    if (rc && !r.code) return api_error("WlanCloseHandle",rc,"could not finish Native Wi-Fi session");
    /* The single process-scoped event/context stays valid until ExitProcess, including on error. */
    return r;
}
