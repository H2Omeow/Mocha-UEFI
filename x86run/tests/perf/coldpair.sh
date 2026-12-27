# coldpair.sh 目录1 目录2 轮数：每轮两台同时跑，核互换
cd "$(dirname "$0")/../.."; A=$1; B=$2
for ((r=0;r<${3:-3};r++)); do
  if ((r%2)); then x=5,11; y=4,10; else x=4,10; y=5,11; fi
  taskset -c $x bash tests/perf/cold.sh p1 $A 2 > build/cp1.txt & taskset -c $y bash tests/perf/cold.sh p2 $B 2 > build/cp2.txt & wait
  cat build/cp1.txt build/cp2.txt
done
