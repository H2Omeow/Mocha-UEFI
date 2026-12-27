# kgi.sh 名字 目录 秒数：酷狗到主窗口出现执行了多少指令（指令计时模式，1 毫秒 = 100 万条）
cd "$(dirname "$0")/../.."
ICOUNT=1 WIN=$2 FILES="build/kugou/KGMusic build/kgsys build/zh.ttf build/guest/addfont.exe build/vmtest/when.exe" X86="build/x86/msvcrt.dll build/x86/ucrtbase.dll" tests/t.sh ${V:-15035} ki-$1 $3 'copy D:\kgsys\*.* X:\windows\system32\ > nul' 'x86run.exe addfont.exe D:\zh.ttf > D:\f.txt' 'regsvr32 /s wintrust.dll' 'regsvr32 /s softpub.dll' 'cd KGMusic' "..\\when.exe 900w ..\\x86run.exe KuGou.exe > D:\\when.txt" > build/ki-$1.out 2>&1
