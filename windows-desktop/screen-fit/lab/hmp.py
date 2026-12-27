import socket, sys
sys.dont_write_bytecode = True
sys.path.insert(0, '<workspace>/mocha-uefi')
from qemu_full_windows import Monitor
s = socket.socket(socket.AF_UNIX); s.settimeout(20); s.connect(sys.argv[1] + '/ctl'); m = Monitor(s)
for c in sys.argv[2:]: print('$', c); print(str(m.call('human-monitor-command', **{'command-line': c})).strip())
