# kgab.sh 名字 秒数 目录 核 [KuGou 的参数]：酷狗到主窗口出现的时间，出现就结束
cd "$(dirname "$0")/../.."; N=$1; S=$2
WIN=$3 FILES="build/kugou/KGMusic build/kgsys build/zh.ttf build/guest/addfont.exe build/vmtest/when.exe" X86="build/x86/msvcrt.dll build/x86/ucrtbase.dll" taskset -c $4 tests/t.sh ${V:-15035} ka-$N $((S+75)) 'copy D:\kgsys\*.* X:\windows\system32\ > nul' 'x86run.exe addfont.exe D:\zh.ttf > D:\f.txt' 'regsvr32 /s wintrust.dll' 'regsvr32 /s softpub.dll' 'cd KGMusic' "..\\when.exe ${S}w ..\\x86run.exe KuGou.exe $5 > D:\\when.txt" > build/ka-$N.out 2>&1
