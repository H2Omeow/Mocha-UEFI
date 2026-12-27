#include "join.h"
#include <setupapi.h>
#include <cfgmgr32.h>

_Static_assert(sizeof(void *) == 4 && sizeof(WCHAR)==2 && sizeof(GUID)==16, "ARM32 ABI");
_Static_assert(sizeof(SP_DEVINFO_DATA)==28 && sizeof(WLAN_INTERFACE_INFO)==532 &&
               sizeof(WLAN_CONNECTION_PARAMETERS)==24 && sizeof(WLAN_CONNECTION_ATTRIBUTES)==604, "Native Wi-Fi ABI");

static const GUID net_class = {0x4d36e972,0xe325,0x11ce,{0xbf,0xc1,0x08,0x00,0x2b,0xe1,0x03,0x18}};
static const wchar_t f1_id[] = L"SD\\VID_02D0&PID_4354&FN_1";

/* Read only the present SD devnodes. No device paths, raw handles, or device I/O. */
static Result board_guid(wchar_t guid[39]) {
    HDEVINFO set = SetupDiGetClassDevsW(NULL, L"SD", NULL, DIGCF_PRESENT | DIGCF_ALLCLASSES);
    if (set==INVALID_HANDLE_VALUE) return stop(L"Cannot list the SD devices.",GetLastError());
    Result r = stop(L"Board Wi-Fi (SDIO function 1) not found.",0);
    DWORD found = 0;
    for (DWORD i=0;; ++i) {
        SP_DEVINFO_DATA dev = {.cbSize=sizeof(dev)};
        if (!SetupDiEnumDeviceInfo(set,i,&dev)) {
            DWORD err=GetLastError();
            if (err!=ERROR_NO_MORE_ITEMS) r=stop(L"Incomplete SD device list.",err);
            break;
        }
        wchar_t ids[2048]; DWORD bytes=0, type=0;
        if (!SetupDiGetDeviceRegistryPropertyW(set,&dev,SPDRP_HARDWAREID,&type,(BYTE *)ids,sizeof(ids),&bytes)) {
            r=stop(L"Cannot verify SD hardware IDs.",GetLastError()); break;
        }
        int hit = type==REG_MULTI_SZ && !(bytes%sizeof(wchar_t)) && bytes<=sizeof(ids)
                ? hardware_match(ids,bytes/sizeof(wchar_t),f1_id) : -1;
        if (hit<0) { r=stop(L"Cannot verify SD hardware IDs.",ERROR_INVALID_DATA); break; }
        if (!hit) continue;
        if (++found!=1) { r=stop(L"More than one matching SDIO device. No request sent.",0); break; }
        if (!IsEqualGUID(&dev.ClassGuid,&net_class)) { r=stop(L"Board function 1 is not a network adapter.",0); break; }
        ULONG status=0,problem=0; CONFIGRET cr=CM_Get_DevNode_Status(&status,&problem,dev.DevInst,0);
        if (cr || !(status&DN_STARTED) || (status&DN_HAS_PROBLEM) || problem) {
            r=stop(L"Board Wi-Fi driver is not ready.",cr?cr:problem); break;
        }
        /* Reject an otherwise matching external SD adapter: it must have the Mocha SDMMC1 ACPI ancestor. */
        DEVINST node=dev.DevInst; BOOL parent_ok=FALSE;
        static const wchar_t host[]=L"ACPI\\MOCH0001\\";
        for (int k=0; k<16; ++k) {
            DEVINST parent; wchar_t id[MAX_DEVICE_ID_LEN];
            if (CM_Get_Parent(&parent,node,0)!=CR_SUCCESS || parent==node ||
                CM_Get_Device_IDW(parent,id,MAX_DEVICE_ID_LEN,0)!=CR_SUCCESS) break;
            size_t j=0;
            for (; host[j]; ++j) {
                wchar_t a=id[j]; if (a>=L'a' && a<=L'z') a-=32;
                if (a!=host[j]) break;
            }
            if (!host[j] && id[j]) { parent_ok=TRUE; break; }
            node=parent;
        }
        if (!parent_ok) { r=stop(L"SDIO function 1 is not under the Mocha host.",0); break; }
        HKEY key=SetupDiOpenDevRegKey(set,&dev,DICS_FLAG_GLOBAL,0,DIREG_DRV,KEY_QUERY_VALUE);
        if (key==INVALID_HANDLE_VALUE) { r=stop(L"Board driver key unavailable.",GetLastError()); break; }
        bytes=39*sizeof(wchar_t); type=0;
        LONG err=RegQueryValueExW(key,L"NetCfgInstanceId",NULL,&type,(BYTE *)guid,&bytes);
        RegCloseKey(key);
        if (err || type!=REG_SZ || bytes!=39*sizeof(wchar_t) || guid[38]) {
            r=stop(L"Cannot verify the board interface GUID.",err ? (DWORD)err : ERROR_INVALID_DATA); break;
        }
        r=(Result){J_PENDING,NULL,0};
    }
    SetupDiDestroyDeviceInfoList(set);
    return r;
}

static Result is_current(const JoinSession *s, const Ticket *t) {
    void *data=NULL; DWORD n=0;
    DWORD err=WlanQueryInterface(s->wlan,&s->id,wlan_intf_opcode_current_connection,NULL,&n,&data,NULL);
    Result r=stop(L"Cannot verify the current association. No change made.",err);
    if (!err && data && n>=sizeof(WLAN_CONNECTION_ATTRIBUTES)) {
        const WLAN_CONNECTION_ATTRIBUTES *c=data;
        const WLAN_ASSOCIATION_ATTRIBUTES *a=&c->wlanAssociationAttributes;
        const WLAN_SECURITY_ATTRIBUTES *p=&c->wlanSecurityAttributes;
        if (c->isState==wlan_interface_state_connected && a->dot11BssType==dot11_BSS_type_infrastructure &&
            ssid_matches(a->dot11Ssid.ucSSID,a->dot11Ssid.uSSIDLength,t) && p->bSecurityEnabled &&
            !p->bOneXEnabled && p->dot11AuthAlgorithm==DOT11_AUTH_ALGO_RSNA_PSK &&
            p->dot11CipherAlgorithm==DOT11_CIPHER_ALGO_CCMP) {
            r=(Result){J_LINK,L"Associated with this WPA2 hotspot. Internet access is not tested.",0};
        } else r=stop(L"Another connection is active. It was left unchanged.",0);
    }
    if (data) WlanFreeMemory(data);
    return r;
}

static DWORD state_of(const JoinSession *s, WLAN_INTERFACE_STATE *state) {
    void *data=NULL; DWORD n=0;
    DWORD err=WlanQueryInterface(s->wlan,&s->id,wlan_intf_opcode_interface_state,NULL,&n,&data,NULL);
    if (!err) {
        if (!data || n!=sizeof(*state)) err=ERROR_INVALID_DATA;
        else *state=*(WLAN_INTERFACE_STATE *)data;
    }
    if (data) WlanFreeMemory(data);
    return err;
}

static Result from_state(const JoinSession *s, const Ticket *t, WLAN_INTERFACE_STATE state) {
    return state==wlan_interface_state_connected ? is_current(s,t) :
        stop(L"Board Wi-Fi is busy or not ready. No request sent.",state);
}

void close_session(JoinSession *s) {
    if (s->wlan) WlanCloseHandle(s->wlan,NULL);
    s->wlan=NULL;
}

Result join_clicked(JoinSession *s, const Ticket *t) {
    close_session(s);
    wchar_t reg[39]; Result r=board_guid(reg);
    if (r.state==J_STOP) return r;
    DWORD version=0, err=WlanOpenHandle(2,NULL,&version,&s->wlan);
    if (err) { s->wlan=NULL; return stop(L"Windows WLAN AutoConfig is unavailable.",err); }
    if (version!=2 || !s->wlan) return stop(L"Native Wi-Fi version 2 is unavailable.",version);
    WLAN_INTERFACE_INFO_LIST *list=NULL;
    err=WlanEnumInterfaces(s->wlan,NULL,&list);
    if (err || !list) return stop(L"Cannot enumerate WLAN interfaces.",err);
    DWORD hits=0; WLAN_INTERFACE_STATE state=wlan_interface_state_not_ready;
    if (list->dwNumberOfItems<=1024) {
        for (DWORD i=0; i<list->dwNumberOfItems; ++i) {
            const WLAN_INTERFACE_INFO *a=&list->InterfaceInfo[i]; const GUID *g=&a->InterfaceGuid;
            if (guid_matches(reg,39,g->Data1,g->Data2,g->Data3,g->Data4)) {
                ++hits; s->id=*g; state=a->isState;
            }
        }
    }
    WlanFreeMemory(list);
    if (hits!=1) return stop(L"No unique WLAN interface for this board device.",0);
    if (state!=wlan_interface_state_disconnected) return from_state(s,t,state);
    /* A disconnected interface has no current connection (documented ERROR_INVALID_STATE).
       Unknown or contradictory snapshots are never permission to replace a connection. */
    void *current=NULL; DWORD bytes=0;
    err=WlanQueryInterface(s->wlan,&s->id,wlan_intf_opcode_current_connection,NULL,&bytes,&current,NULL);
    if (current) WlanFreeMemory(current);
    if (err!=ERROR_INVALID_STATE) return stop(L"Cannot confirm that the existing connection is idle.",err);

    wchar_t xml[PROFILE_CAP];
    if (!make_profile(xml,PROFILE_CAP,t)) { burn(xml,sizeof(xml)); return stop(L"Session credentials unavailable.",0); }
    WLAN_CONNECTION_PARAMETERS args={.wlanConnectionMode=wlan_connection_mode_temporary_profile,
        .strProfile=xml,.dot11BssType=dot11_BSS_type_infrastructure};
    /* Last observable state check immediately before the only association request. Native
       Wi-Fi does not provide an atomic idle-and-connect operation. Never disconnect. */
    err=state_of(s,&state);
    if (err) r=stop(L"Cannot verify the board interface state.",err);
    else if (state!=wlan_interface_state_disconnected) r=from_state(s,t,state);
    else {
        err=WlanConnect(s->wlan,&s->id,&args,NULL);
        r=err ? stop(L"Windows rejected the hotspot request.",err) :
            (Result){J_PENDING,L"Waiting for association with your hotspot...",0};
    }
    burn(xml,sizeof(xml));
    return r;
}

/* Read-only after the user's one request. Never retry or change a connection here. */
Result observe_link(const JoinSession *s, const Ticket *t) {
    WLAN_INTERFACE_STATE st; DWORD err=state_of(s,&st);
    if (err) return stop(L"Cannot read association status.",err);
    if (st==wlan_interface_state_connected) return is_current(s,t);
    if (st==wlan_interface_state_disconnected || st==wlan_interface_state_associating ||
        st==wlan_interface_state_discovering || st==wlan_interface_state_authenticating)
        return (Result){J_PENDING,L"Waiting for association with your hotspot...",0};
    return stop(L"Board Wi-Fi is no longer available for this request.",st);
}
