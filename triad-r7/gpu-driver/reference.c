/* Test-only harness. *.inc are generated in a temporary directory exclusively
 * from the checked, pinned upstream files. None of this links into ARMNT. */
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include "pmu_transport.h"
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int32_t s32;
struct mutex { bool locked; };
#define BIT(n) (1u << (n))
#define ALIGN(n,k) (((n)+(k)-1) & ~((k)-1))
#include "wire.inc"
_Static_assert(PMU_MSG_HDR_SIZE == 4 && sizeof(struct pmu_msg) == MOCHA_PMU_MSG_CAP, "Linux message ABI");
_Static_assert(sizeof(struct pmu_init_msg_pmu_v1) == 38 && offsetof(struct pmu_msg, msg) == 4, "Linux INIT ABI");
_Static_assert(PMU_QUEUE_COUNT == MOCHA_PMU_QUEUES && APP_VERSION_1 == MOCHA_PMU_V1, "Linux version/queues");
struct pmu_v {
    void *(*get_pmu_msg_pmu_init_msg_ptr)(struct pmu_init_msg *);
    u16 (*get_pmu_init_msg_pmu_sw_mg_off)(union pmu_init_msg_pmu *);
    u16 (*get_pmu_init_msg_pmu_sw_mg_size)(union pmu_init_msg_pmu *);
    void (*get_pmu_init_msg_pmu_queue_params)(struct pmu_queue *, u32, void *);
    u32 (*get_pmu_allocation_struct_size)(struct pmu_gk20a *);
};
struct alloc { int alloc; };
struct gk20a;
struct pmu_gk20a {
    struct gk20a *g;
    struct pmu_queue queue[PMU_QUEUE_COUNT]; struct mutex pmu_copy_lock;
    struct pmu_sha1_gid gid_info; struct alloc dmem;
    int pmu_ready, pmu_state, pg_init;
};
struct gk20a {
    struct pmu_gk20a pmu; struct { struct pmu_v pmu_ver; } ops;
    /* These are not register addresses; a single local test owns each set. */
    u8 *buffer; u32 bytes, head, tail, word_position, heap, heap_bytes;
    u8 seq; int post_result; bool dmem_write;
};
#define gk20a_dbg_fn(...) ((void)0)
#define gk20a_dbg_pmu(...) ((void)0)
#define gk20a_err(...) ((void)0)
#define gk20a_warn(...) ((void)0)
#define BUG_ON(x) assert(!(x))
#define BUG() assert(false)
#define PMU_STATE_INIT_RECEIVED 1
#define schedule_work(w) ((void)(w))
#define gk20a_allocator_init(a,name,off,n,align) do {     assert(!(a)->alloc && (align)==PMU_DMEM_ALLOC_ALIGNMENT);     g->heap=(off); g->heap_bytes=(n); (a)->alloc=1; } while(0)
#define mutex_init(m) ((m)->locked=false)
#define mutex_lock(m) do { assert(!(m)->locked); (m)->locked=true; } while(0)
#define mutex_unlock(m) do { assert((m)->locked); (m)->locked=false; } while(0)
/* Emulate three named operations, NOT a hardware register map. The real
 * driver word-copy loops below must produce/eat the correct byte stream. */
enum access_id { MSG_TAIL=1, DMEM_CURSOR, DMEM_WORD };
#define pwr_pmu_msgq_tail_r() MSG_TAIL
#define pwr_pmu_msgq_tail_val_f(x) (x)
#define pwr_pmu_msgq_tail_val_v(x) (x)
#define pwr_falcon_dmemc_r(p) (assert((p)==0), DMEM_CURSOR)
#define pwr_falcon_dmemd_r(p) (assert((p)==0), DMEM_WORD)
#define pwr_falcon_dmemc_offs_m() 0xfcu
#define pwr_falcon_dmemc_blk_m() 0xff00u
#define pwr_falcon_dmemc_aincr_f(x) ((u32)(x) << 24)
#define pwr_falcon_dmemc_aincw_f(x) ((u32)(x) << 25)
static u32 gk20a_readl(struct gk20a *g, enum access_id key) {
    if (key==MSG_TAIL) return g->tail;
    if (key==DMEM_CURSOR) return g->word_position;
    u32 v; assert(key==DMEM_WORD && !g->dmem_write && g->pmu.pmu_copy_lock.locked);
    assert(g->bytes>=4 && g->word_position <= g->bytes-4);
    memcpy(&v,g->buffer+g->word_position,4); g->word_position+=4; return v;
}
static void gk20a_writel(struct gk20a *g, enum access_id key, u32 value) {
    if (key==MSG_TAIL) { g->tail=value; return; }
    if (key==DMEM_CURSOR) {
        assert((value>>24)==1 || (value>>24)==2); g->word_position=value & 0xffffu;
        assert(!(g->word_position & 3)); g->dmem_write=(value>>24)==2; return;
    }
    assert(key==DMEM_WORD && g->dmem_write && g->pmu.pmu_copy_lock.locked);
    assert(g->bytes>=4 && g->word_position <= g->bytes-4);
    memcpy(g->buffer+g->word_position,&value,4); g->word_position+=4;
}
static int pmu_queue_lock(struct pmu_gk20a *p, struct pmu_queue *q) {
    (void)p; mutex_lock(&q->mutex); return 0;
}
static void pmu_queue_unlock(struct pmu_gk20a *p, struct pmu_queue *q) {
    (void)p; mutex_unlock(&q->mutex);
}
static void pmu_queue_head(struct pmu_gk20a *p, struct pmu_queue *q,u32 *v,bool set) {
    assert(q->id==PMU_MESSAGE_QUEUE || q->id==PMU_COMMAND_QUEUE_LPQ);
    if(set) p->g->head=*v; else *v=p->g->head;
}
static void pmu_queue_tail(struct pmu_gk20a *p, struct pmu_queue *q,u32 *v,bool set) {
    assert(q->id==PMU_MESSAGE_QUEUE || q->id==PMU_COMMAND_QUEUE_LPQ);
    if(set) p->g->tail=*v; else *v=p->g->tail;
}
#define jiffies 0ul
#define msecs_to_jiffies(t) (t)
#define time_before(now,end) ((void)(end), false)
#define usleep_range(a,b) assert(false)
#include "functions.inc"

/* Replace sequence acquisition and completions, not the command fields,
 * queue implementation, copy, or commit. Callers pass valid samples only. */
static void gk20a_pmu_cmd_post(struct gk20a *g, struct pmu_cmd *cmd, void *msg,
    void *payload, u32 q, void *callback, void *arg, u32 *desc, unsigned long timeout) {
    assert(!msg && !payload && !callback && !arg && q==PMU_COMMAND_QUEUE_LPQ);
    struct {u8 id;} reservation={g->seq}, *seq=&reservation;
#include "envelope.inc"
    *desc=seq->id;
    if (!pmu_validate_cmd(&g->pmu,cmd,msg,payload,q)) { g->post_result=-EAGAIN; return; }
    g->post_result=pmu_write_cmd(&g->pmu,cmd,q,timeout);
}
#include "stop.inc"

static void setup(struct gk20a *g,u8 *d,const struct mocha_pmu_sample *s,
                  const struct mocha_pmu_layout *layout) {
    g->pmu.g=g; g->buffer=d; g->bytes=s->bytes; g->head=s->head; g->tail=s->tail;
    g->pmu.gid_info.valid=true; /* bypass GID check: out of scope */
    g->ops.pmu_ver=(struct pmu_v){get_pmu_msg_pmu_init_msg_ptr_v1,
        get_pmu_init_msg_pmu_sw_mg_off_v1,get_pmu_init_msg_pmu_sw_mg_size_v1,
        get_pmu_init_msg_pmu_queue_params_v1, NULL};
    if(layout) for(u32 i=0; i<PMU_QUEUE_COUNT; i++) {
        struct pmu_queue *q=&g->pmu.queue[i]; q->id=i;
        q->offset=layout->queue[i].offset; q->size=layout->queue[i].bytes; q->index=layout->queue[i].index;
    }
}
int ref_layout(u8 *d,const struct mocha_pmu_sample *s,u32 ver,struct mocha_pmu_layout *out) {
    assert(ver==APP_VERSION_1); struct gk20a g={0}; struct pmu_msg msg={0}; setup(&g,d,s,NULL);
    assert(!pmu_process_init_msg(&g.pmu,&msg) && g.pmu.dmem.alloc);
    *out=(struct mocha_pmu_layout){.version=ver,.dmem_bytes=g.bytes,.init_next_tail=g.tail,
        .os_debug_entry=msg.msg.init.pmu_init_v1.os_debug_entry_point,.heap_offset=g.heap,.heap_bytes=g.heap_bytes};
    for(u32 i=0;i<PMU_QUEUE_COUNT;i++) { const struct pmu_queue *q=&g.pmu.queue[i];
        out->queue[i]=(struct mocha_pmu_queue){q->offset,q->size,q->index}; }
    return MOCHA_PMU_OK;
}
int ref_receive(u8 *d,const struct mocha_pmu_sample *s,const struct mocha_pmu_layout *l,struct mocha_pmu_message *out) {
    struct gk20a g={0}; struct pmu_msg msg={0}; int status; setup(&g,d,s,l);
    if(!pmu_read_message(&g.pmu,&g.pmu.queue[PMU_MESSAGE_QUEUE],&msg,&status)) {
        assert(g.tail==s->tail); return s->head==s->tail?MOCHA_PMU_EMPTY:MOCHA_PMU_BAD_FRAME;
    }
    assert(!status && msg.hdr.size<=sizeof(msg)); out->next_tail=g.tail; out->frame_bytes=msg.hdr.size;
    memset(out->frame,0,sizeof(out->frame)); memcpy(out->frame,&msg,msg.hdr.size); return MOCHA_PMU_OK;
}
int ref_stop(u8 *d,const struct mocha_pmu_sample *s,const struct mocha_pmu_layout *l,u32 seq,u32 *out) {
    struct gk20a g={0}; setup(&g,d,s,l); g.seq=(u8)seq; g.post_result=-ENOSYS;
    pmu_perfmon_stop_sampling(&g.pmu);
    if(g.post_result==-EAGAIN) { assert(g.head==s->head); return MOCHA_PMU_NO_SPACE; }
    assert(!g.post_result); *out=g.head; return MOCHA_PMU_OK;
}
