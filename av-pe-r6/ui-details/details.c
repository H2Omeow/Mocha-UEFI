#include "details.h"

#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
_Static_assert(sizeof(unsigned)==4, "32-bit DWORD diagnostics");
static const char *const roles[]={"SDMMC1 host", "F1 miniport", "F2 transport"};
static const char *const tags[]={"HOST", "F1", "F2"};
static const char *const reasons[]={
#include "wifi_reasons.inc"
};
static const char *const binding_reasons[]={
    "wrong board device class", "board driver not bound to expected service",
    "PnP status unavailable", "board device not started or has PnP problem",
    "service status unavailable", "service not observable", "board driver service is not running",
    "board driver key unavailable", "cannot read bound driver version",
    "bound SDIO driver is not frozen version 0.2.0.2", "F1 NetCfgInstanceId unavailable"
};
static const char *const speaker_finals[]={
    "SPK_RESULT rc=0 status=PASS_PHYSICAL", "SPK_RESULT rc=10 status=TARGET_ABSENT",
    "SPK_RESULT rc=11 status=TARGET_NOT_READY", "SPK_RESULT rc=12 status=STACK_UNAVAILABLE",
    "SPK_RESULT rc=13 status=NO_BOUND_ENDPOINT", "SPK_RESULT rc=14 status=AMBIGUOUS",
    "SPK_RESULT rc=15 status=PLAYBACK_FAILED", "SPK_RESULT rc=16 status=NOT_CONFIRMED",
    "SPK_RESULT rc=17 status=TIMEOUT", "SPK_RESULT rc=18 status=INTERNAL_ERROR",
    "SPK_RESULT rc=64 status=USAGE"
};
static const char *const steps[]={
    "REBIND_BOARD", "ENUMERATOR_CREATE", "ENUM_ACTIVE", "ACTIVE_COUNT", "ACTIVE_LIMIT", "NO_ACTIVE",
    "ITEM", "FORM_STORE", "FORM_READ", "FORM_TYPE", "FORM_VALUE", "TOPOLOGY_ACTIVATE",
    "CONNECTOR_COUNT_READ", "CONNECTOR_COUNT", "CONNECTOR_GET", "ADAPTER_ID_READ", "ADAPTER_ID_NULL",
    "ADAPTER_GET", "ADAPTER_STORE", "INSTANCE_READ", "INSTANCE_TYPE", "INSTANCE_NULL", "INSTANCE_MISMATCH",
    "PEER_GET", "PART_QUERY", "JACK_ACTIVATE", "JACK_COUNT_READ", "JACK_COUNT", "JACK_READ",
    "JACK_DISCONNECTED", "JACK_LOCATION", "JACK_PORT", "JACK_CHANNELS", "ENDPOINT_ID_READ",
    "ENDPOINT_ID_EMPTY", "REBIND_ENDPOINT", "MATCH"
};
static int eq(const char *p,const char *q) {while(*p && *p==*q){++p;++q;}return *p==*q;}
/* Failure leaves the input cursor unchanged. Only literals/digits are ever accepted. */
static int take(const char **p,const char *lit) {
    const char *s=*p;while(*lit){if(*s!=*lit)return 0;++s;++lit;}*p=s;return 1;
}
static const char *lookup(const char *s,const char *const *table,unsigned n) {
    for(unsigned i=0;i<n;++i)if(eq(s,table[i]))return table[i];
    return 0;
}
static DtFinal terminal(enum dt_kind kind,const char *s) {
    DtFinal none={0,0};
    if(kind==DT_SPEAKER){const char *name=lookup(s,speaker_finals,COUNT(speaker_finals));
        return name?(DtFinal){"",name}:none;}
    static const char pass[]="WIFI PASS: board AP scan + verified local gateway echo (TX/RX)";
    if(eq(s,pass))return (DtFinal){"",pass};
    const char *prefix=0;
    if(take(&s,"WIFI FAIL: "))prefix="WIFI FAIL: ";
    else if(take(&s,"WIFI UNTESTABLE: "))prefix="WIFI UNTESTABLE: ";
    if(prefix){const char *label=lookup(s,reasons,COUNT(reasons));if(label)return (DtFinal){prefix,label};}
    return none;
}
static int dec(const char **p,unsigned max,unsigned *out) {
    const char *s=*p;unsigned v=0;
    if(*s<'0'||*s>'9'||(*s=='0'&&s[1]>='0'&&s[1]<='9'))return 0;
    do {unsigned d=(unsigned)(*s++-'0');if(v>max/10||(v==max/10&&d>max%10))return 0;
        v=10*v+d;}while(*s>='0'&&*s<='9');
    *out=v;*p=s;return 1;
}
static int hex8(const char **p,unsigned *out) {
    const char *s=*p;unsigned v=0;
    if(!take(&s,"0x"))return 0;
    for(unsigned i=0;i<8;++i){unsigned c=(unsigned char)*s++;
        if(c>='0'&&c<='9')c-='0';else if(c>='a'&&c<='f')c=c-'a'+10;
        else if(c>='A'&&c<='F')c=c-'A'+10;else return 0;
        v=(v<<4)|c;}
    *out=v;*p=s;return 1;
}
static DtNum num(unsigned v) {return (DtNum){v,1};}
static DtNum na(void) {return (DtNum){0,2};}
static int hex_na(const char **p,DtNum *v){unsigned x;if(take(p,"NA")){*v=na();return 1;}
    if(!hex8(p,&x))return 0;
    *v=num(x);return 1;
}
void dt_init(DtLog *l,enum dt_kind k,enum dt_file f){*l=(DtLog){0};l->kind=k;l->file=f;}
void dt_begin(DtReader *r){*r=(DtReader){0};r->after_flags=r->after_role=-1;}
static int anon_row(DtLog *l){if(l->n_anon==DT_MAX_ANON){++l->extra_anon;return -2;}
    return (int)l->n_anon++;}
static void wifi_line(DtLog *l,DtReader *r,const char *line,int previous,int frow) {
    unsigned x,y;const char *s=line;
    if(take(&s,"PNP ")){
        for(unsigned i=0;i<COUNT(tags);++i){const char *p=s;DtNum flags,problem,status;
            if(!take(&p,tags[i])||!take(&p," flags="))continue;
            if(take(&p,"NA problem=NA")){flags=na();problem=na();}
            else if(hex8(&p,&x)&&take(&p," problem=")&&dec(&p,~0u,&y)){flags=num(x);problem=num(y);}
            else continue;
            if(!take(&p," status=")||!hex_na(&p,&status)||*p)continue;
            DtRole *role=&l->roles[i];role->flags=flags;role->problem=problem;role->status=status;++role->samples;
            break;
        }
        return;
    }
    for(unsigned i=0;i<COUNT(roles);++i){const char *p=line;
        if(take(&p,roles[i])&&take(&p,"=")&&hex8(&p,&x)&&!*p){
            l->roles[i].matches=num(x);l->roles[i].reason=0;
            if(x==1)r->after_role=(int)i;
            return;
        }
    }
    if(previous>=0)l->roles[previous].reason=lookup(line,binding_reasons,COUNT(binding_reasons));
    s=line;
    if(take(&s,"CM status flags=")&&hex8(&s,&x)&&!*s){
        int i=anon_row(l);if(i>=0)l->anon[i].flags=num(x);r->after_flags=i;return;
    }
    s=line;
    if(take(&s,"CM problem=")&&hex8(&s,&x)&&!*s){
        int i=frow==-1?anon_row(l):frow;if(i>=0)l->anon[i].problem=num(x);return;
    }
    if(eq(line,"board: frozen F1/F2 started under SDMMC1"))l->all_started=1;
}
static void event(DtLog *l,const char *name,DtNum index,DtNum hr){
    if(l->n_event==DT_MAX_EVENTS){++l->extra_event;return;}
    l->events[l->n_event++]=(DtEvent){name,index,hr};
}
static void speaker_line(DtLog *l,const char *line){
    const char *p=line;unsigned a,b,c;
    if(take(&p,"target.version=")){
        unsigned v[4];for(unsigned i=0;i<4;++i)
            if((i&&!take(&p,"."))||!dec(&p,65535,&v[i]))return;
        if(*p)return;
        for(unsigned i=0;i<4;++i)l->version[i]=v[i];
        l->version_seen=1;return;
    }
    if(take(&p,"target.cfgret=")){
        if(dec(&p,~0u,&a)&&take(&p," flags=")&&hex8(&p,&b)&&take(&p," problem=")&&dec(&p,~0u,&c)&&!*p){
            l->cfgret=num(a);l->flags=a?na():num(b);l->problem=a?na():num(c);
        }return;
    }
    if(take(&p,"active_render=")){
        if(dec(&p,256,&a)&&take(&p," bound_integrated_speaker=")&&dec(&p,1,&b)&&b<=a&&!*p){
            l->active=num(a);l->bound=num(b);
        }return;
    }
    if(take(&p,"EPCHK index=")){
        if(!dec(&p,255,&a)||!take(&p," step="))return;
        for(unsigned i=0;i<COUNT(steps);++i){const char *t=p;DtNum hr={0};
            if(take(&t,steps[i])&&take(&t," hr=")&&hex_na(&t,&hr)&&!*t){
                /* These six steps precede item enumeration: index=0 is a sentinel. */
                if(i<6 && a!=0)return;
                event(l,steps[i],i<6?na():num(a),hr);return;
            }
        }return;
    }
    /* Only these two rejection messages identify legacy endpoint-stage tests.
       In particular NO_BOUND_ENDPOINT alone cannot identify the failing stage. */
    if(eq(line,"board endpoint lacks verifiable jack metadata"))event(l,"Jack metadata unavailable",(DtNum){0},(DtNum){0});
    else if(eq(line,"board jack is not connected internal L/R"))event(l,"Jack not connected internal L/R",(DtNum){0},(DtNum){0});
}
static void record(DtLog *l,DtReader *r){
    int prev=r->after_role,frow=r->after_flags;r->after_flags=r->after_role=-1;
    l->final=(DtFinal){0};
    unsigned n=r->n;if(n&&r->line[n-1]=='\r')--n;
    if(!r->drop && n<=DT_MAX_LINE){
        for(unsigned i=0;i<n;++i)if((unsigned char)r->line[i]<32||(unsigned char)r->line[i]>126){r->drop=1;break;}
        if(!r->drop){r->line[n]=0;l->final=terminal(l->kind,r->line);
            if(l->kind==DT_WIFI)wifi_line(l,r,r->line,prev,frow);else speaker_line(l,r->line);}
    }
    r->n=0;r->drop=0;
}
void dt_feed(DtLog *l,DtReader *r,const char *s,unsigned n){
    while(n--){char c=*s++;if(c=='\n'){record(l,r);continue;}
        if(r->n<sizeof(r->line)-1)r->line[r->n++]=c;else r->drop=1;}
}
void dt_finish(DtLog *l,DtReader *r){if(r->n||r->drop){l->incomplete=1;l->final=(DtFinal){0};}
    dt_begin(r);
}

/* The same bounded renderer is used on the host and the ARMNT dashboard. */
typedef struct {char *p;unsigned left;} Buf;
static Buf buf(char *p,unsigned cap){if(cap)*p=0;return (Buf){p,cap};}
static void addc(Buf *b,char c){if(b->left>1){*b->p++=c;*b->p=0;--b->left;}}
static void put(Buf *b,const char *s){while(*s)addc(b,*s++);}
static void decimal(Buf *b,unsigned v){char d[10];unsigned n=0;do{d[n++]=(char)('0'+v%10);v/=10;}while(v);while(n)addc(b,d[--n]);}
static void number(Buf *b,DtNum n,int hex){
    if(n.seen!=1){put(b,n.seen?"unavailable":"not logged");return;}
    if(!hex){decimal(b,n.v);return;}
    put(b,"0x");for(int s=28;s>=0;s-=4)addc(b,"0123456789ABCDEF"[(n.v>>s)&15]);
}
static void field(Buf *b,const char *label,DtNum value,int hex){put(b,label);put(b,": ");number(b,value,hex);}
static void show_final(Buf *b,DtFinal f){if(f.label){put(b,f.prefix);put(b,f.label);}else put(b,"Final record: not logged / not recognised");}
void dt_safe_result(enum dt_kind k,const char *line,unsigned rc,char *out,unsigned cap){
    Buf b=buf(out,cap);DtFinal f=terminal(k,line);if(f.label){show_final(&b,f);return;}
    put(&b,"Unrecognised final record (process rc ");decimal(&b,rc);put(&b,").");
}
static unsigned groups(unsigned n){return n?(n+DT_ROWS-1)/DT_ROWS:1;}
unsigned dt_pages(const DtLog *l){return l->kind==DT_WIFI?4+groups(l->n_anon):2+groups(l->n_event);}
void dt_title(const DtLog *l,unsigned pg,char *out,unsigned cap){
    Buf b=buf(out,cap);
    if(l->kind==DT_WIFI){put(&b,"Wi-Fi  /  ");put(&b,pg==0?"Board roles":pg<=3?roles[pg-1]:"Untagged CM records");}
    else{put(&b,"Speaker  /  ");put(&b,pg==0?"Board driver":pg==1?"Endpoint inventory":"Endpoint checks");}
}
void dt_meta(const DtLog *l,unsigned pg,char *out,unsigned cap){
    static const char *const file[]={"missing", "read", "empty", "over 1 MiB - not read", "unreadable"};
    Buf b=buf(out,cap);put(&b,l->kind==DT_WIFI?"WIFI.TXT: ":"SPEAKER.TXT: ");put(&b,file[l->file]);
    put(&b,"   |   ");decimal(&b,pg+1);put(&b," / ");decimal(&b,dt_pages(l));
    if(l->incomplete)put(&b,"   |   incomplete last line");
    unsigned lost=l->kind==DT_WIFI?l->extra_anon:l->extra_event;
    if(lost){put(&b,"   |   omitted: ");decimal(&b,lost);}
}
static const char *role_state(const DtLog *l,const DtRole *r){
    if(r->matches.seen && !r->matches.v)return "absent";
    if(r->matches.seen && r->matches.v!=1)return "multiple matches";
    if(r->reason)return r->reason;
    if(r->samples){if(r->flags.seen!=1)return "PnP unavailable";
        if(!(r->flags.v&8)||(r->flags.v&0x400)||r->problem.v)return "not started or PnP problem";
        return "started (PnP)";}
    if(l->all_started && r->matches.seen && r->matches.v==1)return "started (board record)";
    if(r->matches.seen)return "present; PnP not logged";
    return "not logged";
}
static void wifi_row(Buf *b,const DtLog *l,unsigned pg,unsigned row){
    if(!pg){if(row<3){const DtRole *r=&l->roles[row];put(b,roles[row]);put(b,": ");put(b,role_state(l,r));}
        else show_final(b,l->final);
        return;
    }
    if(pg<=3){const DtRole *r=&l->roles[pg-1];
        switch(row){case 0:field(b,"Matches",r->matches,0);put(b,"   |   ");put(b,role_state(l,r));break;
        case 1:field(b,"CM flags",r->flags,1);break;
        case 2:field(b,"CM problem",r->problem,0);break;
        case 3:field(b,"Problem status",r->status,1);break;}
        if(row==1 && r->samples>1){put(b,"   |   latest of ");decimal(b,r->samples);}
        return;
    }
    unsigned i=(pg-4)*DT_ROWS+row;
    if(i<l->n_anon){put(b,"Untagged #");decimal(b,i+1);put(b,"   |   ");field(b,"CM flags",l->anon[i].flags,1);
        put(b,"   |   ");field(b,"CM problem",l->anon[i].problem,0);}
    else if(!row&&!i)put(b,"No untagged CM record logged.");
}
static void speaker_row(Buf *b,const DtLog *l,unsigned pg,unsigned row){
    if(!pg){switch(row){case 0:put(b,"Driver version: ");if(!l->version_seen)put(b,"not logged");
        else {for(unsigned i=0;i<4;++i){if(i)addc(b,'.');decimal(b,l->version[i]);}}
        break;
    case 1:field(b,"CM query (cfgret)",l->cfgret,0);break;
    case 2:field(b,"CM flags",l->flags,1);break;case 3:field(b,"CM problem",l->problem,0);break;}return;}
    if(pg==1){switch(row){case 0:field(b,"active_render",l->active,0);break;
    case 1:field(b,"bound_integrated_speaker",l->bound,0);break;
    case 2:show_final(b,l->final);break;
    case 3:if(l->n_event){put(b,"Endpoint check records: ");decimal(b,l->n_event+l->extra_event);}else put(b,"Endpoint checks: not logged");break;}return;}
    unsigned i=(pg-2)*DT_ROWS+row;
    if(i<l->n_event){const DtEvent *e=&l->events[i];put(b,e->step);
        if(e->index.seen){if(e->index.seen==2)put(b,"   |   global");
            else {put(b,"   |   index=");number(b,e->index,0);}put(b,"   hr=");number(b,e->hr,1);}}
    else if(!row&&!i)put(b,"No recognised endpoint check logged.");
}
void dt_row(const DtLog *l,unsigned pg,unsigned row,char *out,unsigned cap){
    Buf b=buf(out,cap);if(pg>=dt_pages(l)||row>=DT_ROWS)return;
    if(l->kind==DT_WIFI)wifi_row(&b,l,pg,row);else speaker_row(&b,l,pg,row);
}
