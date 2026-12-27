#!/usr/bin/env python3
"""把 build/dist/x86run-免安装.zip 里的文件换到 TF 卡 Windows 分区的 C:\\x86run（已有这个文件夹时）。
  card.py look  --device /dev/sdX                       只读：卡上和包里各是什么
  card.py write --device /dev/sdX --owner-said-write    写卡；每次都要用户自己说“写卡”
只覆盖同名文件，不删别的，不碰注册表和系统文件。Windows 没有完全关机或在休眠时不写。
这一条没有例外开关：2026-12-27 试过硬写，Linux 可写挂载时先处理了没做完的文件系统日志，再把分区标成“脏”，然后拒绝写。
正确做法是先在平板上启动 Windows 并正常关机。不运行 ntfsfix。
写完真正卸载，再只读挂载，逐字节核对。"""
import argparse, ctypes, hashlib, importlib.util, json, os, pathlib, subprocess, sys, time, zipfile
sys.dont_write_bytecode = True
ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('battery_card', ROOT.parent / 'triad-r7/battery-card-1/card.py')
shared = importlib.util.module_from_spec(spec); spec.loader.exec_module(shared)
desk, base, need = shared.desk, shared.base, shared.need
h = lambda b: hashlib.sha256(b).hexdigest()

class Mounted(shared.Mounted):
    def __exit__(self, *exc):
        """只同步卡上这个分区。共用的那份用 os.sync()，会等整台电脑的硬盘，忙的时候要好几分钟。"""
        fd = os.open(self.point, os.O_RDONLY)
        bad = ctypes.CDLL(None, use_errno=True).syncfs(fd)
        os.close(fd)
        for _ in range(40):
            r = subprocess.run(['udisksctl', 'unmount', '-b', self.part, '--no-user-interaction'], capture_output=True, text=True)
            if not r.returncode: break
            time.sleep(.5)
        else:
            need(False, '卡还挂着，先别拔：' + (r.stderr or r.stdout).strip())
        need(not bad or exc[0], '卡上的数据没有全部落盘')
        return False

ap = argparse.ArgumentParser(); ap.add_argument('what', choices=['look', 'write']); ap.add_argument('--device', required=True)
ap.add_argument('--owner-said-write', action='store_true'); a = ap.parse_args()
with zipfile.ZipFile(ROOT / 'build/dist/x86run-免安装.zip') as z:
    pack = {i.filename.replace('\\', '/').removeprefix('x86run/'): z.read(i) for i in z.infolist() if not i.is_dir()}
need(pack.get('x86run.exe') == (ROOT / 'build/win/x86run.exe').read_bytes(), '包里的 x86run.exe 不是刚编译的那个')
disk, _, part = desk.card(a.device)

def look(root):
    d = desk.resolve(root, 'x86run')
    need(d and d.is_dir() and not d.is_symlink(), '卡上没有 C:\\x86run，没有写')
    return d, {p.relative_to(d).as_posix(): h(p.read_bytes()) for p in sorted(d.rglob('*')) if p.is_file()}

with Mounted(part['path'], readonly=True) as root:
    state, (d, before) = base.windows_state(root), look(root)
    around = base.neighbours(root) if a.what == 'write' else {}
print('Windows 状态：', {k: state[k] for k in ('registry_clean', 'hibernated')})
todo = [n for n in pack if before.get(n) != h(pack[n])]
for n in sorted({*pack, *before}): print(f"  {n:28} 卡 {before.get(n, '没有')[:12]:12}  包 {h(pack[n])[:12] if n in pack else '不涉及':12} {'要换' if n in todo else ''}")
if a.what == 'look': sys.exit()
need(a.owner_said_write, '需要用户说“写卡”')
need(state['registry_clean'] and not state['hibernated'], 'Windows 上次没有完全关机，没有写')
need(todo, '卡上已经是这个版本，没有写')
with Mounted(part['path'], readonly=False) as root:
    need(not os.statvfs(root).f_flag & os.ST_RDONLY, '分区只能只读挂载，没有写')
    d, now = look(root); need(now == before, '检查之后卡上的内容变了，没有写')
    for n in todo:
        p = d / n
        need(p.parent.is_dir(), '卡上缺文件夹 ' + n)
        with open(p, 'r+b' if p.exists() else 'xb') as f:          # 原地覆盖，保留文件的权限设置
            f.write(pack[n]); f.truncate(); f.flush(); os.fsync(f.fileno())
with Mounted(part['path'], readonly=True) as root:
    after_state, (d, after), around_after = base.windows_state(root), look(root), base.neighbours(root)
    for n in pack: need((d / n).read_bytes() == pack[n], '读回来不一样：' + n)
need(after == {**before, **{n: h(b) for n, b in pack.items()}}, '别的文件变了')
changed = sorted(k for k in {*around, *around_after} if around.get(k) != around_after.get(k))
print(f'相邻文件（驱动、注册表等）{len(around)} 个，', '都没变' if not changed else '有变化：' + '、'.join(changed), '；注册表已收尾：', after_state['registry_clean'])
log = ROOT / 'build' / f'card-{desk.now()}.json'
log.write_text(json.dumps(dict(partition=part['path'], written=todo, before=before, after=after, windows_before=state, windows_after=after_state, neighbours=len(around), neighbours_changed=changed), indent=1, ensure_ascii=False) + '\n')
print('已写入并逐字节核对：', '、'.join(todo)); print('记录：', log.relative_to(ROOT))
