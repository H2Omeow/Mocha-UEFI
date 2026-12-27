# cbi.sh 名字 目录 秒数：CreateBlocks（.NET 单文件程序）到主窗口出现执行了多少指令（指令计时模式，1 毫秒 = 100 万条）
cd "$(dirname "$0")/../.."
ICOUNT=1 WIN=$2 FILES="$HOME/下载/CreateBlocksLauncher/CreateBlocksLauncher.exe build/net build/vmtest/when.exe" X86="build/x86/msvcrt.dll build/x86/ucrtbase.dll" tests/t.sh 15035 cbi-$1 $3 'set DOTNET_BUNDLE_EXTRACT_BASE_DIR=D:\net' 'when.exe 900w x86run.exe CreateBlocksLauncher.exe > D:\when.txt' > build/cbi-$1.out 2>&1
