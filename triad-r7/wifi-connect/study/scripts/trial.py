"""Trial changes for a tree of wifi-start-fix (scratch only). Every one is a replacement that must fit exactly once."""
from pathlib import Path
import sys
def sub(path, a, b):
    s = path.read_text(); assert s.count(a) == 1, (path.name, s.count(a), a[:90]); path.write_text(s.replace(a, b))
def clock_first(t):         # R5: function 1 and the chip's crystal clock before the card information, as in dhd_sdio.c
    c = t / 'wifi/chip.c'
    sub(c, '    c->step=2; TRY(identify(t,0)); TRY(identify(t,1)); TRY(identify(t,2));\n    c->step=3; TRY(t->enable(t->io.context,1,1)); c->f1=1;\n    TRY(t->enable(t->io.context,2,0));\n    c->step=4; TRY(clock_request(t,0x28,0xc0,0x21)); TRY(wb(t,0x1000f,0));\n',
           '    c->step=3; TRY(t->enable(t->io.context,1,1)); c->f1=1;\n    TRY(t->enable(t->io.context,2,0));\n    c->step=4; TRY(clock_request(t,0x28,0xc0,0x21));\n    c->step=2; TRY(identify(t,0)); TRY(identify(t,1)); TRY(identify(t,2));\n    c->step=4; TRY(wb(t,0x1000f,0));\n')
def no_switches(t):         # R4: the two switches the stock Android path never sends
    sub(t / 'wifi/fullmac.c', '    /* OEM wl_iw.c uses one-byte iovars for drop-unencrypted and its EAPOL exception. */\n    TRY(checked_flag(f,"rx_unencrypted_eapol",j->security==MW_WPA2_CCMP,1));\n    TRY(checked_flag(f,"wsec_restrict",j->security==MW_WPA2_CCMP,1));\n', '')
def keep_list(t):           # R1: a reset does not forget the networks found
    sub(t / 'wifi-ndis/oids.c', 'StaConfigReset(s);s->bssN=s->visibleN=s->observedN=0;DOT11_STATUS_INDICATION', 'StaConfigReset(s);s->observedN=0;DOT11_STATUS_INDICATION')
def beacon(t):              # R3: the last beacon goes into the association report, with or without its time stamp
    sub(t / 'wifi-ndis/station.c', 'if(s->peer.ieLen&&s->peer.tsfValid){', 'if(s->peer.ieLen){')
def multicast(t):           # R7: the same list under its Ethernet name
    sub(t / 'wifi-ndis/oids.c', ' case OID_DOT11_MULTICAST_LIST:if(io->in%6', ' case OID_802_3_MULTICAST_LIST:case OID_DOT11_MULTICAST_LIST:if(io->in%6')
def link_up(t):             # R10: as wl_is_linkup(): the link event or the answer to the join, whichever comes first
    sub(t / 'wifi/fullmac.c', """    /* SET_SSID is the station association result. LINK may precede SET_SSID. */
    if(f->phase==MW_PHASE_ASSOCIATING && (kind==0 || (kind==16 && status==3))) {
        link(f,!status,p+48,status,reason);""", """    /* As wl_is_linkup() and wl_is_nonetwork(): a link event with the link flag or SET_SSID, whichever comes first. */
    if(f->phase==MW_PHASE_ASSOCIATING && (kind==0 || (kind==16 && (status==3 || (flags&1))))) {
        link(f,!status,p+48,status,reason);""")
def empty_card(t):          # with the clock on the chip's own number decides (step 5); empty card information is no reason to give up
    sub(t / 'wifi/chip.c', "    if (fn && r==MW_EMPTY) return MW_OK; /* Function CIS may inherit common MANFID. */\n", "    if (r==MW_EMPTY) return MW_OK; /* Function CIS may inherit common MANFID. The chip's number is checked in step 5. */\n")
def again(t):               # R8: a start of the chip that failed is tried again after 2, 4 and 8 s, as after a fault
    a = t / 'wifi-ndis/adapter.c'
    sub(a, ' if (s->radioPresent) InterlockedExchange(&s->hw, 1);\n s->radioStatus = StaStatus(result);\n return s->radioStatus;\n',
           ' s->radioStatus = StaStatus(result);\n if (s->radioPresent) InterlockedExchange(&s->hw, 1);\n else if (s->restarts < STA_RESTARTS) {\n  s->restarts++;\n  s->retryStart = TRUE;\n  s->retryAfter = KeQueryInterruptTime() + (10000000ull << s->restarts);\n  return NDIS_STATUS_ADAPTER_NOT_READY;\n }\n return s->radioStatus;\n')
    sub(t / 'wifi-ndis/oids.c', 'if(s->swOn==b&&(!b||s->hw||s->power!=NdisDeviceStateD0))return NDIS_STATUS_SUCCESS;', 'if(s->swOn==b&&(!b||s->hw||s->power!=NdisDeviceStateD0))return NDIS_STATUS_SUCCESS;s->restarts=0;')
def seek(t):                # R2: no network found fits: look for this one by its name before giving up
    h, c, o = t / 'wifi-ndis/sta.h', t / 'wifi-ndis/station.c', t / 'wifi-ndis/oids.c'
    sub(h, 'BOOLEAN scanning,joining,linked,', 'BOOLEAN scanning,joining,seeking,sought,associating,linked,')
    sub(c, ' if (!s->scanning || !b ||', ' if ((!s->scanning && !s->seeking) || !b ||')
    sub(c, ' s->visibleN = s->observedN;\n s->bssN = total;\n', ' s->visibleN = s->seeking ? total : s->observedN;       /* a search of our own hides nothing */\n s->bssN = total;\n')
    sub(c, 'void StaLinkEnd(STA *s,ULONG reason){if(s->joining){assoc_done(s,reason);connection_done(', 'void StaLinkEnd(STA *s,ULONG reason){s->seeking=FALSE;if(s->joining){if(s->associating)assoc_done(s,reason);connection_done(')
    sub(c, 's->authorized=s->pairKey=s->disconnecting=FALSE;s->earlyN=0;', 's->authorized=s->pairKey=s->disconnecting=s->associating=FALSE;s->earlyN=0;')
    sub(c, 'static void join(STA *s){DOT11_CONNECTION_START_PARAMETERS start={0};DOT_HDR(&start);start.BSSType=dot11_BSS_type_infrastructure;StaInd(s,NDIS_STATUS_DOT11_CONNECTION_START,&start,sizeof(start),NULL);\n STA_BSS *candidate=choose(s);if(!candidate){connection_done(s,DOT11_CONNECTION_STATUS_CANDIDATE_LIST_EXHAUSTED);return;}s->peer=*candidate;assoc_begin(s);',
        """static void join(STA *s){if(!s->sought){DOT11_CONNECTION_START_PARAMETERS start={0};DOT_HDR(&start);start.BSSType=dot11_BSS_type_infrastructure;StaInd(s,NDIS_STATUS_DOT11_CONNECTION_START,&start,sizeof(start),NULL);}
 STA_BSS *candidate=choose(s);
 if(!candidate&&!s->sought){
  /* "BSS Network Candidate List": when nothing found so far fits, the station must look for the wanted name itself. */
  s->sought=TRUE;s->observedN=0;s->scanBands=MW_SCAN_BAND_ALL;s->scanPassive=FALSE;s->scanSsid=s->cfg.ssid;CP(s->scanBssid,StaBroadcast,6);
  if(mw_scan_mode(s->fm,&s->scanSsid,MW_SCAN_BAND_ALL,0)==MW_OK){s->seeking=TRUE;return;}
 }
 if(!candidate){connection_done(s,DOT11_CONNECTION_STATUS_CANDIDATE_LIST_EXHAUSTED);return;}
 s->peer=*candidate;s->associating=TRUE;assoc_begin(s);""")
    sub(c, 'void StaWorkEvents(STA *s){if(s->scanPending)scan_done(s,StaStatus(s->scanResult));', 'void StaWorkEvents(STA *s){if(s->scanPending&&s->seeking){if(s->scanResult==MW_OK)publish_scan(s);s->seeking=s->scanPending=FALSE;s->joinCmd=s->joining;}if(s->scanPending)scan_done(s,StaStatus(s->scanResult));')
    sub(c, 'connection_done(s,DOT11_CONNECTION_STATUS_SUCCESS);StaLinkState(s);', 's->associating=FALSE;connection_done(s,DOT11_CONNECTION_STATUS_SUCCESS);StaLinkState(s);')
    sub(o, 's->joining=TRUE;s->joinCmd=1;return NDIS_STATUS_SUCCESS;', 's->joining=TRUE;s->sought=FALSE;s->joinCmd=1;return NDIS_STATUS_SUCCESS;')
    sub(o, 'if(!s->linked&&!s->joining)return NDIS_STATUS_INVALID_STATE;s->disconnecting=TRUE;', 'if(!s->linked&&!s->joining)return NDIS_STATUS_INVALID_STATE;if(s->seeking){StaLinkEnd(s,DOT11_ASSOC_STATUS_CANCELLED);return NDIS_STATUS_SUCCESS;}s->disconnecting=TRUE;')
def ciphers(t):             # R11: "Reload the default values for the enabled unicast / multicast cipher algorithms"; Windows sets only the unicast one
    sub(t / 'wifi-ndis/oids.c', 'return NDIS_STATUS_INVALID_DATA;c->auth=val;break;', 'return NDIS_STATUS_INVALID_DATA;c->auth=val;c->uc=c->mc=val==DOT11_AUTH_ALGO_RSNA_PSK?DOT11_CIPHER_ALGO_CCMP:DOT11_CIPHER_ALGO_NONE;break;')
def packet_filter(t):       # R12: Windows also asks for beacons (management frames), which this chip never hands out: no reason to refuse the rest
    h, o = t / 'wifi-ndis/sta.h', t / 'wifi-ndis/oids.c'
    sub(h, '#define STA_DOT_FILTERS (', '#define STA_MANAGEMENT (NDIS_PACKET_TYPE_802_11_DIRECTED_MGMT|NDIS_PACKET_TYPE_802_11_BROADCAST_MGMT|NDIS_PACKET_TYPE_802_11_MULTICAST_MGMT|NDIS_PACKET_TYPE_802_11_ALL_MULTICAST_MGMT)\n#define STA_DOT_FILTERS (')
    sub(o, 'case OID_GEN_CURRENT_PACKET_FILTER:if(val&~STA_FILTERS)return', 'case OID_GEN_CURRENT_PACKET_FILTER:if(val&~(STA_FILTERS|STA_MANAGEMENT))return')
def while_searching(t):     # R13: a connect request during a search waits for its end
    sub(t / 'wifi-ndis/oids.c', 'if(s->scanning||s->joining||s->linked)return NDIS_STATUS_INVALID_STATE;if(!c->ssid.length', 'if(s->joining||s->linked)return NDIS_STATUS_INVALID_STATE;if(!c->ssid.length')
    sub(t / 'wifi-ndis/station.c', 'if(s->joinCmd){s->joinCmd=0;join(s);}', 'if(s->joinCmd&&!s->scanning){s->joinCmd=0;join(s);}')
def quiet_stop(t):          # R14: Windows takes the power from the card as soon as the shutdown handler returns; a request still on its way must end first
    h, a = t / 'wifi-ndis/sta.h', t / 'wifi-ndis/adapter.c'
    sub(h, 'KEVENT wake,drained;', 'KEVENT wake,drained,quiet;')
    sub(a, 'KeInitializeEvent(&s->drained,NotificationEvent,FALSE);', 'KeInitializeEvent(&s->drained,NotificationEvent,FALSE);KeInitializeEvent(&s->quiet,NotificationEvent,FALSE);')
    sub(a, 'if(s->paused&&idle)KeSetEvent(&s->drained,IO_NO_INCREMENT,FALSE);KeReleaseSpinLock(&s->lock,irq);\n', 'if(s->paused&&idle)KeSetEvent(&s->drained,IO_NO_INCREMENT,FALSE);KeReleaseSpinLock(&s->lock,irq);\n  if(s->removed)KeSetEvent(&s->quiet,IO_NO_INCREMENT,FALSE); /* nothing below uses the bus any more */\n')
    sub(a, 'static void StaShutdown(NDIS_HANDLE c,NDIS_SHUTDOWN_ACTION action){STA *s=c;(void)action;InterlockedExchange(&s->removed,1);InterlockedExchange(&s->bus.cancelled,1);}',
           """static void StaShutdown(NDIS_HANDLE c,NDIS_SHUTDOWN_ACTION action){STA *s=c;InterlockedExchange(&s->removed,1);InterlockedExchange(&s->bus.cancelled,1);
 /* The card loses its power next. A request still on its way has to end first; after a crash nothing may wait. */
 if(action==NdisShutdownPowerOff&&s->thread&&KeGetCurrentIrql()==PASSIVE_LEVEL){LARGE_INTEGER limit;limit.QuadPart=-50000000;wake(s);KeWaitForSingleObject(&s->quiet,Executive,KernelMode,FALSE,&limit);}}""")
def open_port(t):           # R15: 15035 never sends the port notification for a password network; its own port opens when the pairwise key was accepted
    sub(t / 'wifi-ndis/oids.c', 'if(st==NDIS_STATUS_SUCCESS&&key->pairwise){s->pairKey=!key->remove;if(key->remove){s->authorized=FALSE;mw_set_port(s->fm,0);}}',
        '/* OID_DOT11_PORT_STATE_NOTIFICATION is optional, and 15035 does not send it for a password network: Windows opens its own\n'
        '    port as soon as the pairwise key was accepted (nwifi.sys), and so does this side. */\n'
        ' if(st==NDIS_STATUS_SUCCESS&&key->pairwise){s->pairKey=!key->remove;if(key->remove){s->authorized=FALSE;mw_set_port(s->fm,0);}else if(mw_set_port(s->fm,1)==MW_OK)s->authorized=TRUE;}\n ')
    sub(t / 'wifi-ndis/model.py', "assert self.keys==[(1,0,key),(0,2,key)];assert self.request('DOT11_PORT_STATE_NOTIFICATION',port,d['DOT11_PORT_STATE_NOTIFICATION'])==0 and self.port==[0,1]",
        "assert self.keys==[(1,0,key),(0,2,key)] and self.port==[0,1];assert self.request('DOT11_PORT_STATE_NOTIFICATION',port,d['DOT11_PORT_STATE_NOTIFICATION'])==0 and self.port==[0,1,1]")
def key_last(t):            # R16: a key waits for the frames queued before it (the last message of the handshake must leave in the clear)
    h, a = t / 'wifi-ndis/sta.h', t / 'wifi-ndis/adapter.c'
    sub(h, 'PNET_BUFFER_LIST txHead,txTail; ULONG txN;', 'PNET_BUFFER_LIST txHead,txTail; ULONG txN,before;')
    sub(a, 'oid=s->oid;s->oid=NULL;tx=s->txHead;if(tx){', 'oid=s->oid;if(s->txN<s->before)s->before=s->txN;if(oid&&s->before&&sta_key_oid(oid))oid=NULL;else s->oid=NULL;tx=s->txHead;if(tx){if(s->before)s->before--;')
    sub(a, 'static void worker(void *context){\n', """/* A key waits for the frames that were queued before it: the last message of the handshake has to leave in the clear. */
static BOOLEAN sta_key_oid(PNDIS_OID_REQUEST r){NDIS_OID id=r->DATA.SET_INFORMATION.Oid;return r->RequestType==NdisRequestSetInformation&&(id==OID_DOT11_CIPHER_KEY_MAPPING_KEY||id==OID_DOT11_CIPHER_DEFAULT_KEY);}
static void worker(void *context){
""")
    sub(a, 'else if(s->oid)st=NDIS_STATUS_RESOURCES;else s->oid=r;', 'else if(s->oid)st=NDIS_STATUS_RESOURCES;else{s->oid=r;s->before=s->txN;}')
def answer_first(t):        # R16: a key waits until the last message of the handshake has gone out; Windows may ask for the key first
    h, c, a = t / 'wifi-ndis/sta.h', t / 'wifi-ndis/station.c', t / 'wifi-ndis/adapter.c'
    sub(h, 'PNET_BUFFER_LIST txHead,txTail; ULONG txN;', 'PNET_BUFFER_LIST txHead,txTail; ULONG txN; ULONGLONG owed; /* until when a key waits for our answer to the router */')
    sub(h, '#define STA_MAX_BSS 64u', '#define STA_ANSWER 10000000ull /* 1 s */\n#define STA_MAX_BSS 64u')
    sub(c, "if(!s->linked||(!s->authorized&&!sta_eapol(e,len))||!accept(s,e)){s->rxDrop++;return;}", "if(!s->linked||(!s->authorized&&!sta_eapol(e,len))||!accept(s,e)){s->rxDrop++;return;}\n if(sta_eapol(e,len))s->owed=KeQueryInterruptTime()+STA_ANSWER;")
    sub(c, 's->txOk++;s->txBytes+=len;', 's->txOk++;s->txBytes+=len;if(sta_eapol(s->eth,len))s->owed=0;')
    sub(a, 'BOOLEAN stopping;\n', 'BOOLEAN stopping,held;\n')
    sub(a, 'oid=s->oid;s->oid=NULL;tx=s->txHead;', 'oid=s->oid;held=(BOOLEAN)(oid&&sta_key_oid(oid)&&s->linked&&!s->paused&&!s->stop&&!s->removed&&KeQueryInterruptTime()<s->owed);if(held)oid=NULL;else s->oid=NULL;tx=s->txHead;')
    sub(a, 'BOOLEAN idle=(s->txHead==NULL&&s->oid==NULL);if(s->paused&&idle)', 'if(held&&!s->owed)held=FALSE;BOOLEAN idle=(s->txHead==NULL&&(s->oid==NULL||held));if(s->paused&&idle&&!s->oid)')
    sub(a, 'static void worker(void *context){\n', """/* The router sends the last but one message of the handshake, Windows answers it and hands out the keys, and either can come
   first. The answer has to leave in the clear, so a key waits for it (the stock driver: dhd_wait_pend8021x()). */
static BOOLEAN sta_key_oid(PNDIS_OID_REQUEST r){NDIS_OID id=r->DATA.SET_INFORMATION.Oid;return r->RequestType==NdisRequestSetInformation&&(id==OID_DOT11_CIPHER_KEY_MAPPING_KEY||id==OID_DOT11_CIPHER_DEFAULT_KEY);}
static void worker(void *context){
""")
def gate(t):                # R14, second half: function 2 loses its power only when no request of function 1 is on its way
    h, o, i, j, d = (t / 'wifi' / n for n in ('sdbus_ops.h', 'sdbus_ops.c', 'sdbus_io.h', 'sdbus_io.c', 'driver.c'))
    sub(h, '#define MW_PARENT_CHARS 256\n', """#define MW_PARENT_CHARS 256
/* sdport has one request object per slot. When it switches a function's power it sends commands of its own through that object, and
   a request of ours that is still on its way then finishes twice. F2 owns this gate, open only while F2 has power; F1 passes
   it for every request. Both drivers hold it by a reference, neither calls code of the other. */
typedef struct { EX_RUNDOWN_REF run; volatile LONG users; } MW_GATE;
MW_GATE *mw_gate_new(void); /* closed */
void mw_gate_drop(MW_GATE *);
""")
    sub(h, 'mw_u8 *buffer;\n', 'mw_u8 *buffer; MW_GATE *gate;\n')
    sub(o, 'void mw_sd_close(MW_SD_FN *s)\n', """MW_GATE *mw_gate_new(void)
{
    MW_GATE *g=ExAllocatePoolWithTag(NonPagedPoolNx,sizeof(*g),'4wcM'); if(!g) return NULL;
    g->users=1; ExInitializeRundownProtection(&g->run); ExWaitForRundownProtectionRelease(&g->run); return g;
}
void mw_gate_drop(MW_GATE *g) { if(g && !InterlockedDecrement(&g->users)) ExFreePoolWithTag(g,'4wcM'); }
void mw_sd_close(MW_SD_FN *s)
""")
    sub(i, '    PDEVICE_OBJECT f2_device;\n', '    PDEVICE_OBJECT f2_device;\n    MW_GATE *gate; /* of the sibling, with a reference */\n')
    sub(j, 'if(!NT_SUCCESS(st) || req.result!=MW_OK) { ObDereferenceObject(file);', 'if(!NT_SUCCESS(st) || req.result!=MW_OK) { mw_gate_drop(req.gate); ObDereferenceObject(file);')
    sub(j, 'req.operation=MW_F2_IDENTIFY; st=call(', 'req.operation=MW_F2_IDENTIFY; req.gate=NULL; st=call(')
    sub(j, 'if(b->f2_file) { ObDereferenceObject(file);', 'if(b->f2_file) { mw_gate_drop(req.gate); ObDereferenceObject(file);')
    sub(j, 'b->f2_file=file; b->f2_device=device;\n        } else ObDereferenceObject(file);', 'b->f2_file=file; b->f2_device=device; b->gate=req.gate;\n        } else { mw_gate_drop(req.gate); ObDereferenceObject(file); }')
    sub(j, 'static mw_result own(MW_WIN_BUS *b,mw_result r) {', """/* One request, or one run of them, between these two. */
static BOOLEAN enter(MW_WIN_BUS *b) { return (BOOLEAN)(!InterlockedCompareExchange(&b->cancelled,0,0) && b->gate && ExAcquireRundownProtection(&b->gate->run)); }
static mw_result leave(MW_WIN_BUS *b,mw_result r) { ExReleaseRundownProtection(&b->gate->run); return r; }
static mw_result own(MW_WIN_BUS *b,mw_result r) {""")
    sub(j, """    MW_WIN_BUS *b=ctx; if(InterlockedCompareExchange(&b->cancelled,0,0)) return MW_OFFLINE;
    if(!fn && write && addr==6) return *v==2?abort_f2(b):MW_RANGE;
    return own(b,mw_sd_direct(&b->f1,fn,write,addr,v));""", """    MW_WIN_BUS *b=ctx; if(!enter(b)) return MW_OFFLINE;
    if(!fn && write && addr==6) return leave(b,*v==2?abort_f2(b):MW_RANGE);
    return leave(b,own(b,mw_sd_direct(&b->f1,fn,write,addr,v)));""")
    sub(j, """    if(InterlockedCompareExchange(&b->cancelled,0,0)) return MW_OFFLINE;
    if(fn==1) return own(b,mw_sd_extended(&b->f1,fn,write,increment,addr,data,n));
    if(fn!=2 || addr!=0x8000 || !n || n>32768 || (!write && increment) || (write && !increment)) return MW_RANGE;
    req.operation=MW_F2_FIFO; req.write=!!write; req.increment=!!increment; req.bytes=n; req.buffer=data; return remote(b,&req);""", """    if(fn!=1 && (fn!=2 || addr!=0x8000 || !n || n>32768 || (!write && increment) || (write && !increment))) return MW_RANGE;
    if(!enter(b)) return MW_OFFLINE;
    if(fn==1) return leave(b,own(b,mw_sd_extended(&b->f1,fn,write,increment,addr,data,n)));
    req.operation=MW_F2_FIFO; req.write=!!write; req.increment=!!increment; req.bytes=n; req.buffer=data; return leave(b,remote(b,&req));""")
    sub(j, """    if(InterlockedCompareExchange(&b->cancelled,0,0)) return MW_OFFLINE;
    if(fn==1) return own(b,mw_sd_enable(&b->f1,enabled));
    if(fn!=2) return MW_RANGE; req.operation=MW_F2_ENABLE; req.write=!!enabled; return remote(b,&req);""", """    if(fn!=1 && fn!=2) return MW_RANGE;
    if(!enter(b)) return MW_OFFLINE;
    if(fn==1) return leave(b,own(b,mw_sd_enable(&b->f1,enabled)));
    req.operation=MW_F2_ENABLE; req.write=!!enabled; return leave(b,remote(b,&req));""")
    sub(j, 'st=sibling(b,pdo); if(NT_SUCCESS(st)) st=mw_sd_open(&b->f1,pdo,lower,1);', 'st=sibling(b,pdo); if(NT_SUCCESS(st)) { if(!enter(b)) st=STATUS_DEVICE_NOT_READY; else { st=mw_sd_open(&b->f1,pdo,lower,1); (void)leave(b,MW_OK); } }')
    sub(j, 'mw_sd_close(&b->f1); if(b->f2_file) ObDereferenceObject(b->f2_file); b->f2_file=NULL; b->f2_device=NULL;', 'mw_sd_close(&b->f1); if(b->f2_file) ObDereferenceObject(b->f2_file); b->f2_file=NULL; b->f2_device=NULL; mw_gate_drop(b->gate); b->gate=NULL;')
    sub(d, 'WCHAR parent[MW_PARENT_CHARS]; struct mw_snapshot snapshot; } FUNCTION;', 'WCHAR parent[MW_PARENT_CHARS]; struct mw_snapshot snapshot; MW_GATE *gate; } FUNCTION;')
    sub(d, 'EVT_WDF_IO_QUEUE_IO_DEVICE_CONTROL Query;\n', 'EVT_WDF_OBJECT_CONTEXT_DESTROY Gone;\nEVT_WDF_IO_QUEUE_IO_DEVICE_CONTROL Query;\n')
    sub(d, '    WdfWaitLockRelease(c->lock);\n    if(previous==WdfPowerDeviceD3Final)', '    WdfWaitLockRelease(c->lock); if(NT_SUCCESS(st)) ExReInitializeRundownProtection(&c->gate->run);\n    if(previous==WdfPowerDeviceD3Final)')
    sub(d, 'FUNCTION *c=Ctx(d); UNREFERENCED_PARAMETER(target); WdfWaitLockAcquire(c->lock,NULL); c->online=FALSE;', '/* The power goes when this returns: no request may be on its way any more, F1\'s own included. */\n    FUNCTION *c=Ctx(d); UNREFERENCED_PARAMETER(target); ExWaitForRundownProtectionRelease(&c->gate->run); WdfWaitLockAcquire(c->lock,NULL); c->online=FALSE;')
    sub(d, 'case MW_F2_IDENTIFY: RtlCopyMemory(r->parent,c->parent,sizeof(c->parent));', 'case MW_F2_IDENTIFY: RtlCopyMemory(r->parent,c->parent,sizeof(c->parent)); InterlockedIncrement(&c->gate->users); r->gate=c->gate;')
    sub(d, 'NTSTATUS Add(WDFDRIVER driver,PWDFDEVICE_INIT init)\n', 'void Gone(WDFOBJECT d) { mw_gate_drop(Ctx(d)->gate); }\nNTSTATUS Add(WDFDRIVER driver,PWDFDEVICE_INIT init)\n')
    sub(d, 'a.ExecutionLevel=WdfExecutionLevelPassive;\n    st=WdfDeviceCreate(&init,&a,&d); if(!NT_SUCCESS(st)) return st;', 'a.ExecutionLevel=WdfExecutionLevelPassive; a.EvtDestroyCallback=Gone;\n    st=WdfDeviceCreate(&init,&a,&d); if(!NT_SUCCESS(st)) return st;\n    Ctx(d)->gate=mw_gate_new(); if(!Ctx(d)->gate) return STATUS_INSUFFICIENT_RESOURCES;')
ALL = dict(answer_first=answer_first, gate=gate, open_port=open_port, key_last=key_last, clock_first=clock_first, no_switches=no_switches, keep_list=keep_list, beacon=beacon, multicast=multicast, link_up=link_up, empty_card=empty_card, again=again, seek=seek, ciphers=ciphers, packet_filter=packet_filter, while_searching=while_searching, quiet_stop=quiet_stop)
if __name__ == '__main__':
    for name in sys.argv[2:]: ALL[name](Path(sys.argv[1])); print('changed:', name)
