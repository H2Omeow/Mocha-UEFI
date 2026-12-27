"""A card that is a plain file: the whole of writer.flash() without a card, without root. Only what the kernel does is replaced: the loop devices
are files that qemu-storage-daemon shows (each a piece of the big file), and there are no mounts and no partition nodes."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import time

APP = Path(__file__).resolve().parents[1] / 'app'
spec = importlib.util.spec_from_file_location('mocha_writer', APP / 'writer.py')
writer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(writer)


class Piece:
    """bytes at … at+size of a file, as a file of its own"""

    def __init__(self, path, at, size, folder, readonly=False):
        self.file = Path(folder) / f'piece-{at}-{time.monotonic_ns()}'
        self.file.touch()
        esc = str(path).replace(',', ',,')
        self.daemon = subprocess.Popen(['qemu-storage-daemon', '--blockdev', f'driver=file,node-name=f,filename={esc},locking=off,discard=unmap',
                                        '--blockdev', f'driver=raw,node-name=r,file=f,offset={at},size={size}',
                                        '--export', f'type=fuse,id=e,node-name=r,mountpoint={str(self.file).replace(",", ",,")},writable={"off" if readonly else "on"},allow-other=off'])
        for _ in range(1200):                                           # a busy computer needs a while
            if self.file.stat().st_size == size:
                return
            if self.daemon.poll() is not None:
                break
            time.sleep(.05)
        raise RuntimeError('no piece')

    def close(self):
        self.daemon.terminate()
        self.daemon.wait(60)
        self.file.unlink(missing_ok=True)


class FakeCard(writer.Card):
    def __init__(self, path):
        self.pieces, self.room = {}, tempfile.TemporaryDirectory(prefix='mocha-fake-card-', dir='/dev/shm')
        super().__init__('fake', '1', os.stat(path).st_size)
        self.path = str(path)

    def check(self):
        return dict(mounted=[])

    def open(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_CLOEXEC)

    def let_go(self):
        os.fsync(self.fd)

    def reread(self):
        pass

    def part(self, at, size, readonly=False):
        piece = Piece(self.path, at, size, self.room.name, readonly)
        self.pieces[str(piece.file)] = piece
        return str(piece.file)

    def done_with(self, path):
        self.pieces.pop(path).close()
        os.fsync(self.fd)

    def forget(self):
        os.fsync(self.fd)
        os.posix_fadvise(self.fd, 0, 0, os.POSIX_FADV_DONTNEED)

    def close(self):
        for piece in self.pieces.values():
            piece.close()
        self.pieces = {}
        os.close(self.fd)
