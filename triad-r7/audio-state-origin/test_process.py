"""Native AUSTATE stdout/exit replay, not a guest or a board observation.

The two snapshot() results are supplied; COM, PnP and endpoint-registry reads in
that function do not run. The platform guard, worker, snapshot comparisons,
ae_history, report clearing, stdout writes and entry/exit decisions do run.
"""
import json
from pathlib import Path
import runpy
import struct

from unicorn import UC_HOOK_CODE

H = runpy.run_path(str(Path(__file__).with_name('test_history.py')))
F = H['FIXTURE']
Binary, HistoryMachine, Row, equal, wide = (H[k] for k in ('Binary','HistoryMachine','Row','equal','wide'))
R, SP, LR, PC, RET, STACK, PAGE, RW = (F[k] for k in ('R','SP','LR','PC','RET','STACK','PAGE','RW'))
WORK_STACK = STACK + 0x100000
WORK_TOP = WORK_STACK + 8*PAGE
ENDPOINT = H['ENDPOINT']
OTHER = ENDPOINT[:-2] + '0}'
STDOUT, THREAD = 0xa001, 0xa002
AP_OK, SNAPSHOT = 7, 20


class Process(HistoryMachine):
    def __init__(self, binary, case):
        self.case = case
        rows = [] if case in ('empty','missing_evtx') else [Row()]
        super().__init__(binary,rows,attributes=0xffffffff if case=='missing_evtx' else 0x20)
        self.worker = self.worker_rc = self.rc = None
        self.joining = self.paused = self.closed = False
        self.snapshot_addrs, self.pending_report, self.output = [], [], bytearray()
        self.platform, self.lifecalls = [], []
        self.u.mem_map(WORK_STACK,WORK_TOP-WORK_STACK,RW)
        snap = self.b.symbols['snapshot']
        self.u.hook_add(UC_HOOK_CODE,self.snapshot,begin=snap,end=snap)
        for name,n,fn in (
                ('GetNativeSystemInfo',1,self.system_info), ('RtlGetVersion',1,self.version),
                ('RegOpenKeyExW',5,self.open_minint), ('RegCloseKey',1,self.close_minint),
                ('GetSystemWindowsDirectoryW',2,self.windows_directory), ('lstrcmpiW',2,self.directory_compare),
                ('GetDriveTypeW',1,self.drive_type), ('lstrcmpW',2,self.compare_ids),
                ('CreateThread',6,self.create), ('WaitForSingleObject',2,self.wait),
                ('GetExitCodeThread',2,self.get_exit), ('CloseHandle',1,self.close_thread),
                ('GetStdHandle',1,self.stdout_handle), ('strlen',1,lambda ptr:len(self.string(ptr).encode())),
                ('WriteFile',5,self.stdout_write), ('GetCurrentProcess',0,lambda:0xffffffff),
                ('TerminateProcess',2,self.terminate)):
            self.api(name,n,fn)

    def system_info(self, out):
        self.platform.append('arch')
        self.write(out,struct.pack('<H',0 if self.case=='guard_refused' else 5)+bytes(34))

    def version(self, out):
        self.platform.append('version'); equal(self.word(out),276,'RTL_OSVERSIONINFOW size')
        self.write(out+4,struct.pack('<4I',10,0,15035,2)); return 0

    def open_minint(self, h, key, options, access, out):
        equal((h,self.string(key,True),options,access),
              (0x80000002,r'SYSTEM\CurrentControlSet\Control\MiniNT',0,1),'read-only MiniNT guard')
        self.platform.append('MiniNT'); self.setword(out,self.handle('minint')); return 0

    def close_minint(self, handle):
        self.close(handle,('minint',)); return 0

    def windows_directory(self, out, capacity):
        equal(capacity,512,'guard directory capacity'); self.platform.append('directory')
        path = r'X:\Windows'; self.write(out,wide(path)); return len(path)

    def directory_compare(self, a, b):
        equal((self.string(a,True),self.string(b,True)),(r'X:\Windows',r'X:\Windows'),'guard directory identity')
        return 0

    def drive_type(self, path):
        equal(self.string(path,True),'X:\\','guard drive'); self.platform.append('drive'); return 6

    def compare_ids(self, p, q):
        left,right = self.string(p,True),self.string(q,True)
        equal((left,right),(ENDPOINT,OTHER if self.case=='changed_endpoint' else ENDPOINT),'pre/post ID comparison')
        return (left>right)-(left<right)

    def snapshot(self, u, pc, size, unused):
        # ARM32: reader = four 32-bit fields; eo_id = WCHAR[200], then DWORD
        # public_state and ap_result = six DWORDs. Both caller frames start zeroed.
        dst = u.reg_read(R[0]); idx = len(self.snapshot_addrs)
        equal(WORK_STACK<=dst and dst+444<=WORK_TOP,True,'snapshot belongs to worker stack')
        equal(self.read(dst,444),bytes(444),'native worker zeroed snapshot')
        equal(idx in (0,1),True,'two snapshot boundaries at most')
        if idx:
            equal(abs(dst-self.snapshot_addrs[0])>=444,True,'independent pre/post snapshot storage')
            self.pending_report = self.report()
            if self.case in ('timeout','changed_endpoint','changed_raw'):
                equal(Row().line() in self.pending_report,True,'real row queued before discard')
            if self.case=='timeout':
                self.paused = True; u.emu_stop(); return  # Job is alive, not finished or reported.
        self.snapshot_addrs.append(dst)
        ident = OTHER if idx and self.case=='changed_endpoint' else ENDPOINT
        raw = 0x20000004 if idx and self.case=='changed_raw' else 4
        self.write(dst+16,wide(ident))
        self.write(dst+416,struct.pack('<7I',4,AP_OK,0,4,4,raw,4))
        u.reg_write(R[0],SNAPSHOT); u.reg_write(PC,u.reg_read(LR))

    def create(self, attributes, stack_size, start, arg, flags, tid):
        self.lifecalls.append('create')
        equal((attributes,stack_size,start,arg,flags,tid),
              (0,0,self.b.symbols['collect_history']|1,0,0,0),'actual worker entry and parameters')
        if self.case=='launch_failure': return 0
        self.worker = start; return THREAD

    def wait(self, handle, ms):
        equal((handle,ms,self.joining),(THREAD,20000,False),'bounded single worker wait')
        self.lifecalls.append('wait'); self.joining = True; self.u.emu_stop()

    def get_exit(self, handle, out):
        equal((handle,self.paused,self.worker_rc is not None),(THREAD,False,True),'only join a completed worker')
        self.lifecalls.append('get_exit'); self.setword(out,self.worker_rc); return 1

    def close_thread(self, handle):
        equal((handle,self.closed),(THREAD,False),'close worker once'); self.closed = True
        self.lifecalls.append('close'); return 1

    def stdout_handle(self, kind):
        equal(kind,0xfffffff5,'STD_OUTPUT_HANDLE'); return STDOUT

    def stdout_write(self, handle, ptr, size, written, overlap):
        equal((handle,overlap,size>0),(STDOUT,0,True),'ordinary synchronous stdout')
        n = min(size,47)  # Exercise the native short-write loop for body and footer.
        self.output.extend(self.read(ptr,n)); self.setword(written,n); return 1

    def terminate(self, process, rc):
        equal(process,0xffffffff,'terminate this process only'); self.rc = rc
        self.lifecalls.append('terminate'); self.u.emu_stop()

    def run(self):
        u = self.u
        u.reg_write(SP,STACK+8*PAGE); u.reg_write(LR,RET|1)
        u.emu_start(self.b.symbols['mainCRTStartup']|1,RET,count=400000)
        if self.joining:
            # Save the blocked main thread, switch to another in-memory stack,
            # then restore only CPU state. Report data are shared across both.
            context, resume = u.context_save(),u.reg_read(LR)
            for reg in R: u.reg_write(reg,0)
            u.reg_write(SP,WORK_TOP); u.reg_write(LR,RET|1)
            u.emu_start(self.worker,RET,count=400000)
            if self.paused:
                equal((self.case,u.reg_read(PC)),('timeout',self.b.symbols['snapshot']),'timeout at post-check')
            else:
                equal((u.reg_read(PC),u.reg_read(SP)),(RET,WORK_TOP),'native worker returned with balanced stack')
                self.worker_rc = u.reg_read(R[0])
            u.context_restore(context); u.reg_write(R[0],258 if self.paused else 0)
            u.emu_start(resume,RET,count=400000)
        calls = ['create']
        if self.case!='launch_failure':
            calls += ['wait'] + ([] if self.case=='timeout' else ['get_exit']) + ['close']
        equal(self.lifecalls,calls+['terminate'],'native process lifetime')
        equal(self.live,{},'all registry, SCM and event handles closed')
        return self.rc,bytes(self.output)


def transcripts(raw_exe, info):
    """Run and check each scenario. Values are the process exit code and real stdout bytes."""
    binary = Binary(raw_exe,info)
    equal(binary.symbols['mainCRTStartup']|1,binary.base+int(info['entry'],0),'linked process entry')
    prefix = ['  board_render_id='+ENDPOINT,'public_GetState=0x00000004','registry_DeviceState=0x00000004']
    row = Row().line()
    empty = 'scanned=0 matched=0 shown=0 (newest first)'
    changed = ['Board endpoint or state changed or could not be rechecked. History discarded.']
    cases = {
        'matched':(20,prefix+[row,'event65=SCANNED scanned=1 matched=1 shown=1 (newest first)']),
        'empty':(20,prefix+['event65=SCANNED '+empty]),
        'missing_evtx':(21,prefix+['RAM EVTX attributes error=2','event65=FILE_UNAVAILABLE '+empty]),
        'changed_endpoint':(22,changed), 'changed_raw':(22,changed),
        'guard_refused':(22,['Expected X: RAM WinPE ARM32 15035.']),
        'timeout':(23,['20 s timeout; history discarded.']),
        'launch_failure':(21,['Worker unavailable; no history.']),
    }
    names = {20:'SNAPSHOT_ONLY',21:'INCOMPLETE',22:'REFUSED',23:'TIMEOUT'}
    results = {}
    for case,(rc,body) in cases.items():
        m = Process(binary,case)
        try:
            observed = m.run()
            footer = f'AUSTATE {names[rc]} rc={rc}'
            expected = ('\r\n'.join([*body,footer])+'\r\n').encode('ascii')
            equal(observed,(rc,expected),'native exit and exact CRLF stdout')
            absent = case in ('launch_failure','guard_refused')
            equal(m.platform,[] if case=='launch_failure' else ['arch'] if case=='guard_refused' else
                  ['arch','version','MiniNT','directory','drive'],'actual RAM platform guard')
            equal(len(m.snapshot_addrs),0 if absent else 1 if case=='timeout' else 2,'completed snapshot boundaries')
            equal((m.file_checks,m.queries,m.cursor),
                  (int(not absent),int(not absent and case!='missing_evtx'),int(not absent and case not in ('empty','missing_evtx'))),
                  'actual ae_history file, query and event coverage')
            if case in ('changed_endpoint','changed_raw','guard_refused','timeout','launch_failure'):
                for marker in (b'board_render_id=',b'public_GetState=',b'registry_DeviceState=',b'record=',b'UTC_FILETIME=',b'NewState=',b'event65='):
                    equal(marker in observed[1],False,'discarded/private data not emitted')
        except Exception as exc:
            raise AssertionError(f'{case}: {exc}') from exc
        results[case] = observed
    return results


if __name__=='__main__':
    here = Path(__file__).resolve().parent
    info = json.loads((here/'build.json').read_bytes())
    for label,(rc,stdout) in transcripts((here/info['image']).read_bytes(),info).items():
        print(f'{label}: rc={rc}, {len(stdout)} bytes; {stdout.splitlines()[-1].decode()}')
