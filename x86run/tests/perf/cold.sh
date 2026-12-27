# cold.sh 名字 目录 次数：刚开机的虚拟机里连续启动 MultiMC（内存盘）若干次。第一次是冷启动，后面是热启动
cd "$(dirname "$0")/../.."; N=$1; R=${3:-2}
D=build/mmco-$N; rm -rf $D; mkdir -p $D/a/x86; cp -r build/dl/multimc/x/MultiMC $D/; cp build/$2/x86run*.exe $D/a/; cp build/x86/msvcrt.dll build/x86/ucrtbase.dll build/guest/opengl32.dll build/guest/glu32.dll $D/a/x86/
printf 'Language=en_US\r\nJavaPath=X:/windows/system32/cmd.exe\r\nLastHostname=MINWINPC\r\nAnalytics=false\r\nAnalyticsSeen=2\r\nAutoUpdate=false\r\n' > $D/MultiMC/multimc.cfg
C=(); for ((k=0;k<R;k++)); do C+=('X:\m\w.exe 60w X:\m\a\x86run.exe MultiMC.exe >> D:\ab.txt'); done
FILES="$D/MultiMC $D/a build/vmtest/when.exe" tests/t.sh ${V:-15035} co-$N ${S:-$((R*40+60))} 'mkdir X:\m' 'xcopy /e /q /y D:\MultiMC X:\m\MultiMC\ > nul' 'xcopy /e /q /y D:\a X:\m\a\ > nul' 'copy D:\when.exe X:\m\w.exe > nul' 'cd /d X:\m\MultiMC' "${C[@]}" > build/co-$N.out 2>&1
rm -rf $D; tr -d '\r' < build/run/co-$N/out-${V:-15035}/ab.txt | sed "s/^/$2  /; s/  X:.*//"
