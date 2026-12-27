"""Exercise the unchanged R6 guard with the linked DT and non-hardware inputs."""
import subprocess
from build_firmware import SOURCE, USR
from build_sd_diagnostic import require, run
from host_gates import function, native


ENV = '''
#include <stdio.h>
#include <libfdt.h>
typedef int ofnode; typedef uint32_t u32; typedef uint32_t fdt_size_t;
static unsigned char dt[131072];
static int chip, stage;
static struct { unsigned sealed_addr, offline; } mocha_touch_hw;
#define CHIPID_TEGRA124 0x40
#define MT_BOOT_SEALED 17
#define MT_ADDR_RMI 0x20
#define MT_ADDR_MXT 0x4a
static int tegra_get_chip(void) { return chip; }
static int mocha_touch_platform_stage(void) { return stage; }
static ofnode ofnode_path(const char *p) { return fdt_path_offset(dt,p); }
static const char *ofnode_read_string(int n,const char *k) { return fdt_getprop(dt,n,k,NULL); }
static bool ofnode_valid(int n) { return n >= 0; }
static bool ofnode_device_is_compatible(int n,const char *k) { return !fdt_node_check_compatible(dt,n,k); }
static bool ofnode_is_enabled(int n) { const char *s=ofnode_read_string(n,"status"); return !s || !strcmp(s,"okay") || !strcmp(s,"ok"); }
static int ofnode_read_u32_array(int n,const char *k,u32 *out,unsigned count) {
    int len=0; const fdt32_t *p=fdt_getprop(dt,n,k,&len);
    if (!p || len < (int)(count*4)) return -1;
    for (unsigned i=0;i<count;++i) out[i]=fdt32_to_cpu(p[i]);
    return 0;
}
static u32 ofnode_get_addr_size_index(int n,int idx,u32 *sz) {
    u32 reg[2]; if(idx || ofnode_read_u32_array(n,"reg",reg,2)) return UINT32_MAX;
    *sz=reg[1]; return reg[0];
}
static u32 ofnode_get_addr(int n) { u32 size; return ofnode_get_addr_size_index(n,0,&size); }
static int ofnode_parse_phandle(int n,const char *k,int idx) { u32 ph;
    return idx || ofnode_read_u32_array(n,k,&ph,1) ? -1 : fdt_node_offset_by_phandle(dt,ph); }
static bool ofnode_equal(int a,int b) { return a==b; }
'''
MAIN = '''
int main(int argc,char **argv) {
    if (argc != 6) return 2;
    FILE *f=fopen(argv[1],"rb"); if (!f) return 2;
    size_t size=fread(dt,1,sizeof(dt),f); fclose(f);
    if (size<40 || fdt_check_header(dt) || size!=fdt_totalsize(dt)) return 2;
    chip=atoi(argv[2]); stage=atoi(argv[3]); mocha_touch_hw.sealed_addr=atoi(argv[4]);
    mocha_touch_hw.offline=atoi(argv[5]); puts(mocha_av_board_matches(0) ? "accept" : "reject");
    return 0;
}
'''


def exercise(work, dtb, guard):
    lib = SOURCE / 'scripts/dtc/libfdt'
    exe = native(work, 'host-guard', ENV + function(guard.read_text(), 'mocha_av_board_matches') + MAIN,
                 ['-I' + str(lib), str(lib / 'fdt.c'), str(lib / 'fdt_ro.c')])
    cases = {}
    def test(name, table=dtb, chip=64, stage=17, addr=32, offline=0, expected='reject'):
        result = subprocess.check_output([exe, table, *map(str, (chip, stage, addr, offline))], text=True, timeout=3).strip()
        require(result == expected, f'Board guard {name}: expected {expected}, got {result}')
        cases[name] = result
    test('sealed-RMI', expected='accept')
    test('sealed-MXT', addr=74, expected='accept')
    test('wrong-chip', chip=53)
    test('unsealed-panel', stage=16)
    test('offline-panel', offline=1)
    test('unknown-panel', addr=33)
    sd1, sd3, emmc = '/sdhci@700b0000', '/sdhci@700b0400', '/sdhci@700b0600'
    car = run([USR / 'bin/fdtget', '-t', 'x', dtb, '/clock@60006000', 'phandle']).strip()
    for name, node, prop, kind, values in [
            ('model','/','model','s',['not-Mocha']), ('virt','/','compatible','s',['linux,dummy-virt']),
            ('other-soc','/','compatible','s',['xiaomi,mocha']), ('sd3-disabled',sd3,'status','s',['disabled']),
            ('sd3-base',sd3,'reg','x',['700b0404','200']), ('emmc-enabled',emmc,'status','s',['okay']),
            ('sd1-enabled',sd1,'status','s',['okay']), ('sd1-size',sd1,'reg','x',['700b0000','400']),
            ('sd1-irq',sd1,'interrupts','x',['0','f','4']), ('sd1-clock',sd1,'clocks','x',[car,'f']),
            ('sd1-reset',sd1,'resets','x',[car,'f']), ('sd1-parent',sd1,'clocks','x',['ffff','e'])]:
        bad = work / (name + '.dtb')
        bad.write_bytes(dtb.read_bytes())
        run([USR / 'bin/fdtput','-t',kind,bad,node,prop,*values])
        test(name, table=bad)
    return cases
