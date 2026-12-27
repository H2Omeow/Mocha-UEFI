/* Compiled in the private binding translation unit so both routes use the same
 * exact ACPI node and SetupAPI interface-owner checks. No CCD or VidPn source. */
extern int MochaCheckRenderPath(const WCHAR *path, UINT cch, LUID expected);
_Static_assert(sizeof(LUID)==8 && sizeof(UINT)==4 && sizeof(WCHAR)==2, "ARM32 bridge ABI");
/* ntddvdeo.h: GUID_DISPLAY_DEVICE_ARRIVAL, not the display setup class,
 * a display output interface, or GUID_DEVINTERFACE_DISPLAY_ADAPTER. */
static const GUID render_arrival={0x1ca05180,0xa699,0x450a,{0x9a,0x0c,0xde,0x4f,0xbe,0x3d,0xdd,0x89}};

static int board_interface(struct board_binding *w, ULONG *chars) {
    WCHAR paths[N(w->path)+1];
    for(unsigned i=0;i<3;++i) {
        ULONG n=0, pos=0, len=0, extra=0;
        CONFIGRET cr=CM_Get_Device_Interface_List_SizeW(&n,(LPGUID)&render_arrival,w->instance,
                                                       CM_GET_DEVICE_INTERFACE_LIST_PRESENT);
        if(cr!=CR_SUCCESS) return stop("render_list_size",cr);
        if(!n || n>N(paths)) return stop("render_list_bound",n);
        poison(paths,n);
        cr=CM_Get_Device_Interface_ListW((LPGUID)&render_arrival,w->instance,paths,n,
                                        CM_GET_DEVICE_INTERFACE_LIST_PRESENT);
        if(cr==CR_BUFFER_SMALL) continue;
        if(cr!=CR_SUCCESS) return stop("render_list_read",cr);
        if(next(paths,n,&pos,&len)!=1 || next(paths,n,&pos,&extra)!=0 || !len || len>=N(w->path))
            return stop("render_interface_not_unique",0);
        if(!owner_of(paths,len,w->dev)) return 0;
        for(ULONG j=0;j<=len;++j) w->path[j]=paths[j];
        *chars=len; return 1;
    }
    return stop("render_list_churn",CR_BUFFER_SMALL);
}

int board_bound(LUID luid,const struct board_binding *previous,struct board_binding *out) {
    struct board_binding w={0}; ULONG n=0;
    if(!out || (!luid.LowPart && !luid.HighPart)) return stop("bad_input",0);
    if(!board(&w) || !board_interface(&w,&n)) return 0;
    /* Check stable devnode, instance and opaque link before opening it again. */
    if(previous && (!same_luid(previous->luid,luid) || previous->dev!=w.dev ||
        !equal(previous->instance,length(previous->instance,N(previous->instance)),w.instance,length(w.instance,N(w.instance))) ||
        !equal(previous->path,length(previous->path,N(previous->path)),w.path,n))) return stop("binding_changed",0);
    int rc=MochaCheckRenderPath(w.path,n+1,luid);
    if(rc) return stop("render_capability",(ULONG)rc);
    w.luid=luid; *out=w; return 1;
}
