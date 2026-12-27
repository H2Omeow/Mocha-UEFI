#!/bin/bash
# 把 x86run 和若干程序放进虚拟机跑：tests/t.sh 版本 名称 秒数 "命令1" "命令2"… ；FILES 是要带上的文件
cd "$(dirname "$0")/.." || exit 1
V=$1; N=$2; S=$3; shift 3
D=build/run/$N; rm -rf "$D"; mkdir -p "$D/x86"
cp build/${WIN:-win}/x86run.exe build/${WIN:-win}/x86runw.exe "$D/"
# build 里的文件用硬链接，少写硬盘；测试只读它们，跑完删的是链接
for f in $FILES; do case $f in build/*) cp -rl "$f" "$D/" 2>/dev/null || cp -r "$f" "$D/";; *) cp -r "$f" "$D/";; esac; done
# 内存够就把测试盘和 QEMU 的临时文件放在内存里，硬盘忙的时候差别很大
if [ -z "$X86RUN_VM_CACHE" ] && [ "$(free -m | awk 'NR==2{print $7}')" -gt $(($(du -smL "$D" | cut -f1) * 2 + 2500)) ]; then
    M=/dev/shm/x86run-t-$N-$V-$$; mkdir -p "$M"; for s in "$PWD"/build/vm/*-r3*; do ln -s "$s" "$M/"; done
    export X86RUN_VM_CACHE=$M TMPDIR=$M; trap 'rm -rf "$M"' EXIT
fi
for f in $X86 build/guest/opengl32.dll build/guest/glu32.dll; do cp "$f" "$D/x86/"; done
{ printf '@echo off\r\n'; for c in "$@"; do printf '%s\r\n' "$c"; done; } > "$D/RUN.CMD"
timeout $((S + 150)) python3 -B tests/winvm.py run "$V" "$D" --seconds "$S" ${SHOT:+--shot "$D/shot"} --act "$ACT"
# 复制进来的目录可能有几百 MB，跑完就删（原件不动）；KEEP=1 保留
[ -n "$KEEP" ] || for f in $FILES; do b="$D/$(basename "$f")"; [ -d "$b" ] && rm -rf "$b"; done
for f in "$D/out-$V"/*; do echo "== $(basename "$f")"; case $f in *.txt|*.TXT|*.log|*.LOG) tr -d '\r' < "$f" | head -${LINES_MAX:-80};; esac; done
