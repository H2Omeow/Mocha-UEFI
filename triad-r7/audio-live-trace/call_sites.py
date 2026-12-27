"""Locate the two recorder call sites in the launcher's ordinary ARMNT COFF object."""
import struct


def entry_calls(data):
    def span(off, size):
        if not (0 <= off <= len(data) and 0 <= size <= len(data)-off):
            raise ValueError('truncated COFF data')
        return data[off:off+size]

    machine, nsec, _, symptr, nsym, optional, _ = struct.unpack('<HHIIIHH', span(0,20))
    if machine != 0x1c4 or optional or not (nsec and nsym):
        raise ValueError('expected ordinary ARMNT COFF object')
    sections=span(20,nsec*40); symbols=span(symptr,nsym*18)
    table=symptr+nsym*18; length,=struct.unpack('<I',span(table,4))
    strings=span(table,length)
    names={}; entry=[]; i=0
    while i<nsym:
        name,value,sec,_type,storage,aux=struct.unpack_from('<8sIhHBB',symbols,i*18)
        if name[:4]==bytes(4):
            off,=struct.unpack_from('<I',name,4)
            term=strings.find(b'\0',off)
            if not 4 <= off < term: raise ValueError('invalid COFF string offset')
            name=strings[off:term]
        else: name=name.rstrip(b'\0')
        if i+1+aux>nsym: raise ValueError('truncated COFF symbol auxiliaries')
        names[i]=(name,sec,storage)
        if name==b'mainCRTStartup' and storage==2: entry.append((sec,value))
        i+=1+aux
    if len(entry)!=1 or not 1<=entry[0][0]<=nsec or entry[0][1]!=0:
        raise ValueError('expected one dedicated entry function section')
    base=(entry[0][0]-1)*40
    size,raw,rel=struct.unpack_from('<III',sections,base+16)
    count,=struct.unpack_from('<H',sections,base+32)
    flags,=struct.unpack_from('<I',sections,base+36)
    if count==65535 or not flags&0x20 or not flags&0x20000000:
        raise ValueError('invalid entry code section')
    span(raw,size); records=span(rel,count*10); calls=[]
    for pc,index,kind in struct.iter_unpack('<IIH',records):
        if index not in names: raise ValueError('invalid relocation symbol')
        sym,sec,storage=names[index]
        if sym not in (b'ml_begin',b'ml_finish'): continue
        if sec!=0 or storage!=2 or kind!=0x14 or pc%2 or pc+4>size:
            raise ValueError('unexpected Thumb call relocation')
        calls.append((sym.decode('ascii'),pc))
    calls.sort(key=lambda x:x[1])
    if [n for n,_ in calls]!=['ml_begin','ml_finish'] or calls[1][1]-calls[0][1]<4:
        raise ValueError('missing, duplicated, or reordered capture calls')
    return calls
