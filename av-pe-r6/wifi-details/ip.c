#include "check.h"
#include <iphlpapi.h>
#include <icmpapi.h>
#include <bcrypt.h>

typedef struct { NET_LUID luid; NET_IFINDEX index; ULONG src,gw; } Path;

/* IPv4 addresses here are network byte order; only a directly attached unicast peer is permitted. */
BOOL peer_pair(ULONG source,ULONG dest,ULONG prefix) {
    ULONG s=__builtin_bswap32(source),d=__builtin_bswap32(dest);
    if (!prefix || prefix>31 || s==d || (s>>24)==0 || (d>>24)==0 || (s>>24)==127 || (d>>24)==127 ||
        (s>>24)>=224 || (d>>24)>=224 || s>>16==0xa9fe || d>>16==0xa9fe) return FALSE;
    ULONG mask=~0u << (32-prefix),host=~mask;
    return (s&mask)==(d&mask) && (prefix==31 || ((s&host)!=0 && (s&host)!=host && (d&host)!=0 && (d&host)!=host));
}
BOOL echo_evidence(DWORD count,ULONG status,ULONG actual,ULONG wanted,const void *reply,size_t reply_size,
                   const void *data,size_t length,const BYTE nonce[32]) {
    uintptr_t base=(uintptr_t)reply, b=(uintptr_t)data;
    return count==1 && status==IP_SUCCESS && actual==wanted && length==32 && reply_size>=sizeof(ICMP_ECHO_REPLY)+32 &&
           b>=base && b-base>=sizeof(ICMP_ECHO_REPLY) && b-base<=reply_size-32 && !memcmp(data,nonce,32);
}
static BOOL ipv4(const SOCKET_ADDRESS *a,ULONG *addr) {
    if (!a->lpSockaddr || a->iSockaddrLength<(int)sizeof(struct sockaddr_in) || a->lpSockaddr->sa_family!=AF_INET) return FALSE;
    *addr=((struct sockaddr_in *)a->lpSockaddr)->sin_addr.s_addr;return TRUE;
}
static Result inventory(const GUID *id,Path *p) {
    NETIO_STATUS rc=ConvertInterfaceGuidToLuid(id,&p->luid);
    if (rc) {detail("ConvertInterfaceGuidToLuid",rc);return RESULT(FAIL,"F1 has no IP-interface identity");}
    ULONG size=16384; PIP_ADAPTER_ADDRESSES head=NULL;
    for (int tries=0;tries<3;tries++) {
        if (size>4*1024*1024 || !size) return RESULT(UNTESTABLE,"invalid address inventory size");
        head=HeapAlloc(GetProcessHeap(),0,size); if (!head) return RESULT(UNTESTABLE,"insufficient address inventory memory");
        rc=GetAdaptersAddresses(AF_INET,GAA_FLAG_INCLUDE_GATEWAYS|GAA_FLAG_SKIP_ANYCAST|GAA_FLAG_SKIP_MULTICAST|GAA_FLAG_SKIP_DNS_SERVER,
                                NULL,head,&size);
        if (!rc) break;
        HeapFree(GetProcessHeap(),0,head); head=NULL;
        if (rc!=ERROR_BUFFER_OVERFLOW) break;
    }
    if (rc || !head) {detail("GetAdaptersAddresses",rc);return RESULT(UNTESTABLE,"no usable IPv4 address inventory");}
    unsigned matches=0,choices=0; BOOL other=FALSE,own=FALSE; p->index=p->src=p->gw=0;
    for (PIP_ADAPTER_ADDRESSES a=head;a;a=a->Next) {
        if (a->Luid.Value!=p->luid.Value) {
            if (a->IfType!=IF_TYPE_SOFTWARE_LOOPBACK && a->OperStatus==IfOperStatusUp && a->Ipv4Enabled) other=TRUE;
            continue;
        }
        if (a->IfType!=IF_TYPE_IEEE80211 || a->OperStatus!=IfOperStatusUp || !a->Ipv4Enabled || !a->IfIndex) continue;
        matches++; p->index=a->IfIndex;
        for (PIP_ADAPTER_UNICAST_ADDRESS u=a->FirstUnicastAddress;u;u=u->Next) {
            ULONG s,d; if (u->DadState!=IpDadStatePreferred || !ipv4(&u->Address,&s)) continue;
            for (PIP_ADAPTER_GATEWAY_ADDRESS g=a->FirstGatewayAddress;g;g=g->Next) {
                if (ipv4(&g->Address,&d) && peer_pair(s,d,u->OnLinkPrefixLength)) {choices++;p->src=s;p->gw=d;}
            }
        }
    }
    for (PIP_ADAPTER_ADDRESSES a=head;a;a=a->Next) for (PIP_ADAPTER_UNICAST_ADDRESS u=a->FirstUnicastAddress;u;u=u->Next) {
        ULONG s; if (ipv4(&u->Address,&s) && (s==p->gw || (s==p->src && a->Luid.Value!=p->luid.Value))) own=TRUE;
    }
    HeapFree(GetProcessHeap(),0,head);
    if (matches!=1 || choices!=1) return RESULT(UNTESTABLE,"board needs one preferred IPv4 and one on-link gateway");
    if (other) return RESULT(UNTESTABLE,"another IPv4 link is up; disconnect USB/VPN/other networking");
    if (own) return RESULT(UNTESTABLE,"gateway is local or source address is ambiguous");
    return NEXT;
}
static Result route(const GUID *id,const Path *p,MIB_IF_ROW2 *row) {
    memset(row,0,sizeof(*row));row->InterfaceLuid=p->luid; NETIO_STATUS rc=GetIfEntry2(row);
    if (rc) {detail("GetIfEntry2",rc);return RESULT(UNTESTABLE,"F1 link counters unavailable");}
    if (row->InterfaceIndex!=p->index || memcmp(id,&row->InterfaceGuid,sizeof(*id)) || row->Type!=IF_TYPE_IEEE80211 ||
        row->PhysicalMediumType!=NdisPhysicalMediumNative802_11 || !row->InterfaceAndOperStatusFlags.HardwareInterface ||
        row->InterfaceAndOperStatusFlags.FilterInterface || row->InterfaceAndOperStatusFlags.EndPointInterface ||
        row->OperStatus!=IfOperStatusUp || row->MediaConnectState!=MediaConnectStateConnected)
        return RESULT(FAIL,"F1 is not an active physical Native Wi-Fi link");
    SOCKADDR_INET src={0},dst={0},best={0}; MIB_IPFORWARD_ROW2 r; src.Ipv4.sin_family=dst.Ipv4.sin_family=AF_INET;
    src.Ipv4.sin_addr.s_addr=p->src; dst.Ipv4.sin_addr.s_addr=p->gw;
    /* Verify Windows' own egress choice, then require the best route for the exact F1 and source. */
    DWORD egress=0; rc=GetBestInterfaceEx((struct sockaddr *)&dst,&egress);
    if (rc || egress!=p->index) return RESULT(UNTESTABLE,"default gateway egress is not board F1");
    rc=GetBestRoute2((NET_LUID *)&p->luid,0,&src,&dst,0,&r,&best);
    if (rc || r.InterfaceLuid.Value!=p->luid.Value || r.InterfaceIndex!=p->index || best.si_family!=AF_INET ||
        best.Ipv4.sin_addr.s_addr!=p->src || r.NextHop.si_family!=AF_INET || r.NextHop.Ipv4.sin_addr.s_addr!=0) {
        detail("board on-link route",rc);return RESULT(UNTESTABLE,"no unambiguous on-link gateway route through F1");
    }
    return NEXT;
}
Result transfer(const GUID *id) {
    Path p={0},after={0}; MIB_IF_ROW2 before,last; Result r=inventory(id,&p); if (r.code) return r;
    r=route(id,&p,&before); if (r.code) return r;
    BYTE nonce[32]; NTSTATUS rand=BCryptGenRandom(NULL,nonce,sizeof(nonce),BCRYPT_USE_SYSTEM_PREFERRED_RNG);
    if (rand<0) {detail("BCryptGenRandom",(DWORD)rand);return RESULT(UNTESTABLE,"cannot generate fresh echo challenge");}
    union {ICMP_ECHO_REPLY echo; BYTE buffer[sizeof(ICMP_ECHO_REPLY)+32+64];} reply={0};
    HANDLE h=IcmpCreateFile();if (h==INVALID_HANDLE_VALUE) {detail("IcmpCreateFile",GetLastError());return RESULT(UNTESTABLE,"ICMP is unavailable");}
    DWORD count=IcmpSendEcho2Ex(h,NULL,NULL,NULL,p.src,p.gw,nonce,sizeof(nonce),NULL,&reply,sizeof(reply),3500);
    DWORD err=count ? reply.echo.Status : GetLastError();IcmpCloseHandle(h);
    if (!echo_evidence(count,err,reply.echo.Address,p.gw,&reply,sizeof(reply),reply.echo.Data,reply.echo.DataSize,nonce)) {
        detail("gateway echo status",err);return RESULT(FAIL,"no verified gateway reply; AP must permit one ICMP echo");
    }
    r=inventory(id,&after); if (r.code) return r;
    if (p.luid.Value!=after.luid.Value || p.index!=after.index || p.src!=after.src || p.gw!=after.gw) return RESULT(FAIL,"board IP path changed during echo");
    for (unsigned i=0;i<5;i++) {
        r=route(id,&p,&last); if (r.code) return r;
        if (last.OutOctets<before.OutOctets || last.InOctets<before.InOctets) return RESULT(FAIL,"board F1 data counters reset");
        if (last.OutOctets>before.OutOctets && last.InOctets>before.InOctets) {line("IP: one 32-byte echo matched; board TX and RX advanced");return NEXT;}
        if (i<4) Sleep(250);
    }
    return RESULT(UNTESTABLE,"echo seen but both board TX/RX counters did not advance");
}
