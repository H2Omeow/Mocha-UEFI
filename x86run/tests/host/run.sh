#!/bin/bash
# 处理器核心的全部对照，约两分钟。用法：run.sh 起始种子 每类个数
#   1 解释器（i386 版）和真实 CPU 比    2 解释器（ARM 版）和真实 CPU 的结果比
#   3 翻译器逐条（整数和 SSE）和真实 CPU 的结果比      4 翻译器整段和解释器比，后一半带 SSE
#   5 同 4，但第一次写内存时碰到写保护，恢复现场再接着做（程序改自己的代码时就是这样）
cd "$(dirname "$0")/../../build/host" || exit 2
q=qemu-arm-static
for k in 1 2 3; do for part in 0 1 2; do ./diff-i386 gen v$k-$part.bin $(( $1 + part * $2 )) $2 $k > r$k-$part.txt & done; done
wait
for k in 1 2 3; do for part in 0 1 2; do $q ./diff-arm check v$k-$part.bin > a$k-$part.txt & done; done
wait
for k in 1 3; do for part in 0 1 2; do $q ./diff-arm jit v$k-$part.bin > j$k-$part.txt & done; done
wait
for part in 0 1 2 3 4 5 6 7 8 9; do $q ./diff-arm seq $(( $1 + part * $2 )) $2 > s$part.txt & done
wait
for part in 0 1 2 3 4 5 6 7 8 9; do $q ./diff-arm x $(( $1 + part * $2 )) $2 > x$part.txt & done
wait
for part in 0 1 2 3 4 5 6 7 8 9; do $q ./diff-arm p $(( $1 + part * $2 )) $2 > p$part.txt & done
wait
echo "== 解释器 i386"; grep -h "^真机" r?-?.txt
echo "== 解释器 ARM"; grep -h "^向量" a?-?.txt
echo "== 翻译器单条"; grep -h "^向量" j?-?.txt
echo "== 翻译器整段"; grep -h "^序列" s?.txt
echo "== 翻译器整段（带 SSE）"; grep -h "^序列" x?.txt
echo "== 翻译器整段（中途写保护）"; grep -h "^序列\|写保护" p?.txt
