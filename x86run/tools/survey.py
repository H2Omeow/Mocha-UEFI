"""看一批程序是什么：位数、是否 .NET、编译器版本、导入了哪些库、要求的系统版本。只读，不运行。"""
import sys, pefile, os
for f in sys.argv[1:]:
    try: pe = pefile.PE(f, fast_load=True)
    except Exception as e: print(f, '不是 PE', e); continue
    if pe.FILE_HEADER.Machine != 0x14c: continue
    pe.parse_data_directories([0, 1, 13])
    net = pe.OPTIONAL_HEADER.DATA_DIRECTORY[14].VirtualAddress
    o = pe.OPTIONAL_HEADER
    flags = ''
    if net:
        fl = pe.get_dword_at_rva(net + 16); flags = f' .NET 标志={fl:x}({"只能32位" if fl & 2 else "任意CPU"}{"，含本机码" if not fl & 1 else ""})'
    dl = sorted({d.dll.decode(errors="replace").lower() for k in ('DIRECTORY_ENTRY_IMPORT', 'DIRECTORY_ENTRY_DELAY_IMPORT') for d in getattr(pe, k, [])})
    print(f'{f}\n   {os.path.getsize(f) >> 10} KB 链接器 {o.MajorLinkerVersion}.{o.MinorLinkerVersion} 子系统 {o.Subsystem} 最低系统 {o.MajorSubsystemVersion}.{o.MinorSubsystemVersion}{flags} 节 {" ".join(s.Name.rstrip(bytes(1)).decode(errors="replace") for s in pe.sections)}\n   {" ".join(dl)[:420]}')
