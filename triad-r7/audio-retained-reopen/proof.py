#!/usr/bin/python3 -B
"""Bounded stock 15035 classifier and Builder controls, never a real GetDevice lookup."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import sys

import capstone
import pefile
import unicorn
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UcError, UC_ERR_READ_UNMAPPED
from unicorn.arm_const import (UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1, UC_ARM_REG_R2 as R2,
    UC_ARM_REG_R4 as R4, UC_ARM_REG_R5 as R5, UC_ARM_REG_R6 as R6, UC_ARM_REG_R7 as R7,
    UC_ARM_REG_R8 as R8, UC_ARM_REG_R9 as R9, UC_ARM_REG_R10 as R10, UC_ARM_REG_R11 as R11,
    UC_ARM_REG_LR as LR, UC_ARM_REG_PC as PC, UC_ARM_REG_SP as SP)

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
SOURCE_PINS = {
    "audio-host-decision/inputs.py": "57265469ea9ece3a47cdfeb544f65dcab6e515dbf1bceae91a0848ae6db5f57a",
    "audio-retained-host/probe.py": "a786dfec0312a82e31d7a7f29476de1aeaf1beb27634b6720e01afbe301aa87e",
}


def need(actual, expected, label):
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


for relative, expected in SOURCE_PINS.items():
    need(sha((TRIAD / relative).read_bytes()), expected, relative + " SHA256")
ABI = runpy.run_path(str(TRIAD / "audio-host-decision/inputs.py"))
machine, put, words = (ABI[k] for k in ("machine", "put", "words"))
DATA, TOP, STOP = (ABI[k] for k in ("DATA", "TOP", "STOP"))
CLASSIFIER, LOOKUP, START = 0x25210, 0x209f4, 0x209de
CLASS_IAT, CFG_IAT, CFG = 0x69000, 0x694cc, 0x21980
RENDER = "{0.0.0.00000000}.{12345678-89ab-4cde-8123-456789abcdef}"
CAPTURE = "{0.0.1.00000000}.{12345678-89ab-4cde-8123-456789abcdef}"
HELPER, FRAME, ENUM, DEVICE, STORE, IDS = (DATA + n for n in (0x100, 0x800, 0x1000, 0x1100, 0x1200, 0x2000))
SENTINEL = 0x5a17ca11
PRESERVED = (R4, R5, R6, R7, R8, R9, R10, R11)


def hx(value):
    return f"0x{value:08x}"


def text_at(image, rva):
    return image[rva:image.index(0, rva)].decode("ascii")


def directory(module, index):
    with pefile.PE(data=module.image, fast_load=True) as pe:
        item = pe.OPTIONAL_HEADER.DATA_DIRECTORY[index]
        return item.VirtualAddress, item.Size


def imports(module):
    """Read mapped PE32 normal import descriptors, including unnamed ordinal imports."""
    rva, size = directory(module, 1)
    result = []
    for off in range(rva, rva + size, 20):
        original, _, _, name_rva, iat = module.words(off, 5)
        if not any((original, name_rva, iat)):
            break
        need(original != 0, True, "original thunk table is available")
        for index in range(4096):
            value, = module.words(original + 4 * index)
            if not value:
                break
            result.append(dict(library=text_at(module.image, name_rva), iat=iat+4*index,
                ordinal=(value & 0xffff) if value & 0x80000000 else None,
                name=None if value & 0x80000000 else text_at(module.image, value+2)))
        else:
            raise AssertionError("unterminated import thunk table")
    return result


def export_ordinal(module, ordinal):
    rva, size = directory(module, 0)
    _, _, _, _, _, base, count, _, functions, _, _ = struct.unpack_from("<IIHHIIIIIII", module.image, rva)
    need(base <= ordinal < base+count, True, "ordinal in export range")
    target, = module.words(functions + 4*(ordinal-base))
    need(rva <= target < rva+size, False, "export is code, not a forwarder")
    return target


def disassembly(module, start, end):
    decoder = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
    rows = [dict(rva=hex(i.address), bytes=bytes(i.bytes).hex(), mnemonic=i.mnemonic, operands=i.op_str)
            for i in decoder.disasm(module.image[start:end], start)]
    need(sum(len(bytes.fromhex(row["bytes"])) for row in rows), end-start, "complete disassembly")
    return rows


def static_proof(builder, mm):
    route, = [row for row in imports(builder) if row["iat"] == CLASS_IAT]
    need((route["library"].lower(), route["ordinal"], route["name"]), ("mmdevapi.dll", 7, None), "ordinal import")
    need(export_ordinal(mm, 7), CLASSIFIER | 1, "actual ordinal 7 export")
    need(builder.words(CFG_IAT), (builder.base+CFG+1,), "stock CFG function")
    classifier = disassembly(mm, CLASSIFIER, CLASSIFIER+0x10)
    need([(r["mnemonic"], r["operands"]) for r in classifier], [
        ("push.w", "{fp, lr}"), ("mov", "fp, sp"), ("ldrh", "r3, [r0, #2]"),
        ("sub.w", "r0, r3, #0x30"), ("pop.w", "{fp, pc}")], "whole classifier")
    branch = disassembly(builder, START, 0x20a3a)
    instructions = {int(row["rva"],16):(row["mnemonic"],row["operands"]) for row in branch}
    expected = {
        0x209e6:("ldr", "r5, [r3, #0x14]"), 0x209ee:("mov", "r1, sl"),
        0x209f0:("add.w", "r2, r6, #0xc"), 0x209f4:("blx", "r5"),
        0x209f8:("cmp", "r0, #0"), 0x209fa:("blt.w", "#0x20c9c"),
        0x209fe:("mov", "r0, sl"), 0x20a00:("bl", "#0x2af88"),
        0x20a04:("str", "r0, [r6, #0x10]"), 0x20a06:("cbnz", "r0, #0x20a22"),
        0x20a0c:("ldr", "r5, [r3, #0x10]"), 0x20a16:("mov", "r0, r4"),
        0x20a18:("movs", "r1, #2"), 0x20a1a:("add.w", "r2, r6, #0x14"),
        0x20a1e:("blx", "r5"), 0x20a20:("b", "#0x20a32"),
        0x20a2e:("bl", "#0x43ae4"), 0x20a32:("mov", "r8, r0"),
        0x20a34:("cmp", "r0, #0"), 0x20a36:("blt.w", "#0x20c9c"),
    }
    for offset, instruction in expected.items():
        need(instructions[offset], instruction, "Builder instruction " + hex(offset))
    thunk = disassembly(builder, 0x2af88, 0x2af94)
    need([(r["mnemonic"], r["operands"]) for r in thunk], [
        ("movw", "ip, #0x9000"), ("movt", "ip, #0x1006"), ("ldr.w", "pc, [ip]")], "actual import thunk")
    return dict(import_route=route, ordinal7_rva=hex(CLASSIFIER | 1),
        classifier=classifier, builder=branch, thunk=thunk, native_cfg=disassembly(builder, CFG, CFG+10))


def reject_image_writes(cpu, module):
    def check_write(u, access, address, size, value, unused):
        if module.base <= address < module.base+module.size:
            raise AssertionError(f"unexpected stock image write at {address-module.base:#x}")
    return cpu.hook_add(UC_HOOK_MEM_WRITE, check_write)


class Classifier:
    def __init__(self, module):
        self.module = module

    def run(self, raw, null=False):
        m = self.module
        u = machine(m)
        u.mem_write(IDS, raw)
        trace = []
        u.hook_add(UC_HOOK_CODE, lambda cpu, address, size, unused: trace.append(address-m.base))
        reject_image_writes(u, m)
        for index, reg in enumerate(PRESERVED):
            u.reg_write(reg, 0x51510000+index)
        saved = tuple(u.reg_read(reg) for reg in PRESERVED)
        u.reg_write(R0, 0 if null else IDS)
        if null:
            try:
                u.emu_start((m.base+CLASSIFIER)|1, STOP, count=16)
            except UcError as error:
                need(error.errno, UC_ERR_READ_UNMAPPED, "null ID fault")
                need(u.reg_read(PC)-m.base, CLASSIFIER+6, "faulting halfword load")
                return dict(fault="UC_ERR_READ_UNMAPPED", rva=hex(CLASSIFIER+6))
            raise AssertionError("null classifier input unexpectedly returned")
        u.emu_start((m.base+CLASSIFIER)|1, STOP, count=16)
        need((u.reg_read(PC), u.reg_read(SP)), (STOP, TOP), "classifier bounded return")
        need(tuple(u.reg_read(reg) for reg in PRESERVED), saved, "classifier callee-saved registers")
        need(bytes(u.mem_read(IDS, len(raw))), raw, "classifier input unchanged")
        need(trace, [0x25210,0x25214,0x25216,0x25218,0x2521c], "exact classifier instructions executed")
        return dict(value=u.reg_read(R0), trace=[hex(rv) for rv in trace])


def utf16(text):
    return (text+"\0\0").encode("utf-16-le")


def branch_control(builder, classifier, name, text, lookup_hr, open_hr, stop):
    """Enter before the stock lookup call, with explicit synthetic COM objects and returns."""
    u = machine(builder)
    raw = utf16(text)
    u.mem_write(IDS, raw)
    put(u, HELPER+8, SENTINEL, 0, SENTINEL, 0, SENTINEL)
    put(u, FRAME+0xc, ENUM)
    put(u, ENUM, ENUM+0x40)
    put(u, DEVICE, DEVICE+0x40)
    get_stub, open_stub, classifier_stub = STOP+0x100, STOP+0x108, STOP+0x110
    for address in (get_stub, open_stub, classifier_stub):
        u.mem_write(address, bytes.fromhex("7047"))  # synthetic import/COM return only
    put(u, ENUM+0x40+0x14, get_stub | 1)
    put(u, DEVICE+0x40+0x10, open_stub | 1)
    put(u, builder.base+CLASS_IAT, classifier_stub | 1)
    # Both DLLs have preferred base 0x10000000. The import bridge runs MM bytes
    # in a separate CPU; it does not substitute a Python classifier formula.
    u.reg_write(R6, HELPER)
    u.reg_write(R7, FRAME)
    u.reg_write(R9, builder.base+CFG_IAT)
    u.reg_write(R10, IDS)
    events, reached = [], []
    stopped = []
    sentinels = (SENTINEL, SENTINEL)
    reject_image_writes(u, builder)

    def hook(cpu, address, size, unused):
        rv = address-builder.base
        if rv in (0x20a22,0x20a3a,0x20c9c):
            stopped.append(rv)
            cpu.emu_stop()
            return
        if address in (get_stub, open_stub, classifier_stub):
            a, b, c = (cpu.reg_read(reg) for reg in (R0,R1,R2))
            caller = (cpu.reg_read(LR)&~1)-builder.base
            if address == get_stub:
                need((a,b,c,caller,words(cpu,c)), (ENUM,IDS,HELPER+0xc,0x209f6,(0,)), "synthetic GetDevice boundary")
                put(cpu,c,0 if lookup_hr & 0x80000000 else DEVICE)
                cpu.reg_write(R0,lookup_hr)
                events.append(dict(method="GetDevice fixture", call_rva=hex(LOOKUP), id=text, hresult=hx(lookup_hr),
                    out="null" if lookup_hr & 0x80000000 else "synthetic IMMDevice"))
            elif address == classifier_stub:
                need((a,caller),(IDS,0x20a04),"classifier import argument and return")
                result = classifier.run(bytes(cpu.mem_read(a,len(raw))))
                cpu.reg_write(R0,result["value"])
                events.append(dict(method="native MMDevAPI ordinal 7", value=hx(result["value"])))
            else:
                need((a,b,c,caller,words(cpu,c)),(DEVICE,2,HELPER+0x14,0x20a20,(0,)),"OpenPropertyStore arguments")
                if not open_hr & 0x80000000:
                    put(cpu,c,STORE)
                cpu.reg_write(R0,open_hr)
                events.append(dict(method="OpenPropertyStore fixture",call_rva="0x20a1e",stgm_access=2,
                    out_member="helper+0x14",hresult=hx(open_hr)))
            return
        if not 0 <= rv < builder.size:
            raise AssertionError(f"unexpected execution {address:#x}")
        need(START <= rv < 0x20a22 or 0x20a32 <= rv < 0x20a3a or
             0x2af88 <= rv < 0x2af94 or CFG <= rv < CFG+10, True, "bounded stock code")
        reached.append(rv)

    u.hook_add(UC_HOOK_CODE,hook)
    u.emu_start((builder.base+START)|1, STOP, count=200)
    need(stopped,[stop],"expected native branch stop")
    need((u.reg_read(PC),u.reg_read(SP),u.reg_read(R6),u.reg_read(R7),u.reg_read(R10)),
         (builder.base+stop,TOP,HELPER,FRAME,IDS),"bounded stack and live inputs")
    need((words(u,HELPER+8)[0],words(u,HELPER+0x18)[0]),sentinels,"helper output guards")
    need(bytes(u.mem_read(IDS,len(raw))),raw,"Builder ID unchanged")
    if lookup_hr & 0x80000000:
        need([e["method"] for e in events],["GetDevice fixture"],"failure bypasses classification and open")
        need(words(u,HELPER+0xc,3),(0,SENTINEL,0),"failed lookup output slots")
        need(u.reg_read(R8),lookup_hr,"native saved lookup HRESULT")
    else:
        classification, = words(u,HELPER+0x10)
        need(classification,(struct.unpack_from("<H",raw,2)[0]-0x30)&0xffffffff,"native saved classification")
        need(words(u,HELPER+0xc),(DEVICE,),"device from supplied lookup result")
        names = ["GetDevice fixture","native MMDevAPI ordinal 7"]
        if classification == 0:
            names.append("OpenPropertyStore fixture")
            need(u.reg_read(R8),open_hr,"native saved property-store HRESULT")
            need(words(u,HELPER+0x14),(0 if open_hr & 0x80000000 else STORE,),"supplied property-store result")
            need(0x20a34 in reached,True,"property HRESULT comparison executed")
        else:
            need(words(u,HELPER+0x14),(0,),"alternate helper not entered")
        need([e["method"] for e in events],names,"exact executed external boundaries")
    return dict(name=name,events=events,stop_rva=hex(stop),stock_instruction_count=len(reached),
        helper_members={"+0xc":hx(words(u,HELPER+0xc)[0]),"+0x10":hx(words(u,HELPER+0x10)[0]),
                        "+0x14":hx(words(u,HELPER+0x14)[0])})


def measure():
    if not __debug__:
        raise RuntimeError("assertions required; do not use -O")
    builder, mm = (ABI["dll"](n) for n in ("AudioEndpointBuilder.dll","MMDevAPI.dll"))
    proof = static_proof(builder,mm)
    classifier = Classifier(mm)
    controls = []
    for name,text,value in (("render-shaped",RENDER,0),("capture-shaped",CAPTURE,0),
            ("second-one","{1",1),("second-nine","{9",9),("invalid-prefix","x0",0),
            ("minus-one","{/",0xffffffff),("one-character","{",0xffffffd0),
            ("non-ascii-second","{\u0100",0xd0)):
        row = classifier.run(utf16(text))
        need(row["value"],value,"classifier control "+name)
        controls.append(dict(name=name,input=text,result=hx(row["value"]),trace=row["trace"]))
    null = classifier.run(utf16(""),null=True)
    cases = (("render-open-success",RENDER,0,0,0x20a3a),
             ("lookup-not-found",RENDER,0x80070490,0,0x20c9c),
             ("render-open-denied",RENDER,0,0x80070005,0x20c9c),
             ("positive-lookup-HRESULT",RENDER,1,0,0x20a3a),
             ("positive-open-HRESULT",RENDER,0,1,0x20a3a),
             ("nonzero-classifier","{1",0,0,0x20a22),
             ("negative-classifier","{/",0,0,0x20a22),
             ("invalid-prefix-zero-classifier","x0",0,0,0x20a3a))
    branches = [branch_control(builder,classifier,*case) for case in cases]
    return dict(kind="stock-audio-retained-reopen-armnt-15035-v1",
        scope=dict(executed="Pinned stock Thumb instructions in Unicorn; classifier and bounded Builder branches only.",
            supplied="Builder local frame and helper; synthetic GetDevice and OpenPropertyStore COM results; classifier IAT bridge to a separate native CPU.",
            unproved="True MMDevAPI GetDevice resolution, cache membership, returned COM identity, state eligibility and reference ownership. No successful real endpoint lookup is claimed.",
            stop="Before alternate helper at 0x20a22, before subsequent work at 0x20a3a, or before failure cleanup at 0x20c9c.",
            excluded="Service startup, registry I/O, device or board access, TF/boot/trust/signing/network/VM, endpoint ACTIVE state, stream initialization and playback."),
        provenance=dict(dll_sha256={n:ABI["SHA"][n] for n in ("AudioEndpointBuilder.dll","MMDevAPI.dll")},
            source_sha256=SOURCE_PINS,proof_sha256=sha(Path(__file__).read_bytes()),
            tool_versions=dict(capstone=capstone.__version__,pefile=pefile.__version__,unicorn=unicorn.__version__)),
        static=proof,classifier_controls=controls,null_classifier_control=null,builder_controls=branches)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true",help="execute all checks and print a compact summary")
    mode.add_argument("--record",action="store_true",help="create evidence.json exclusively after all checks pass")
    mode.add_argument("--verify",action="store_true",help="compare a fresh run with evidence.json")
    args = parser.parse_args()
    result = json.dumps(measure(),indent=2)+"\n"
    if args.record:
        with (HERE/"evidence.json").open("x",encoding="utf-8") as output:
            output.write(result)
    elif args.verify:
        need(result,(HERE/"evidence.json").read_text(encoding="utf-8"),"fresh evidence")
        print("PASS: fresh stock evidence matches evidence.json (8 classifier values, null fault, 8 Builder controls).")
    elif args.check:
        print("PASS: pinned stock ordinal/import proof; 8 classifier values, null fault, 8 bounded Builder controls. True GetDevice identity remains UNPROVED.")
    else:
        print(result,end="")


if __name__ == "__main__":
    main()
