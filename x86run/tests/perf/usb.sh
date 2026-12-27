# usb.sh 名字 目录：刚开机的虚拟机里从 USB 盘冷启动 MultiMC 一次，报告指令数（1 毫秒 = 100 万条）和从盘上读了多少
cd "$(dirname "$0")/../.."; N=$1; T=/dev/shm/x86run-$N; rm -rf $T; mkdir -p $T/vm $T/f/a/x86
L=15035-r3; [ -n "$ICOUNT" ] && L=$L-ic; ln -s "$PWD/build/vm/$L" $T/vm/$L
cp -r build/dl/multimc/x/MultiMC $T/f/; cp build/$2/x86run*.exe $T/f/a/; cp build/x86/msvcrt.dll build/x86/ucrtbase.dll build/guest/opengl32.dll build/guest/glu32.dll $T/f/a/x86/
printf 'Language=en_US\r\nJavaPath=X:/windows/system32/cmd.exe\r\nLastHostname=MINWINPC\r\nAnalytics=false\r\nAnalyticsSeen=2\r\nAutoUpdate=false\r\n' > $T/f/MultiMC/multimc.cfg
X86RUN_VM_CACHE=$T/vm FILES="$T/f/MultiMC $T/f/a build/vmtest/when.exe" tests/t.sh 15035 us-$N ${S:-330} 'cd /d D:\MultiMC' 'D:\when.exe 90w D:\a\x86run.exe MultiMC.exe > D:\ab.txt' > build/us-$N.out 2>&1
rm -rf $T; echo "$2  $(tr -d '\r' < build/run/us-$N/out-15035/ab.txt | sed 's/  D:.*//')  盘：$(cat build/run/us-$N/blk.txt)"
