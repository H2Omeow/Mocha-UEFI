"""Compile and evaluate a private two-device SSDT in ACPICA, not in board firmware."""

from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory


ASL = Path(__file__).resolve().with_name("wire.asl")
TRI = ASL.parent.parent
ROOT = TRI.parent
BIN = ROOT / ".deps/acpica/usr/bin"
HANDOFF = TRI / "gpu-i2c5-handoff/binding.py"
TREES = TRI / "gpu-board-bindings/trees.py"
REFERENCE = TRI / "gpu-pmic-connection/wire.py"
PINS = {
    BIN / "iasl": "07f0c8166ff1a65f3d11484fc7597dd6f24a22befe77f1bde81d871367a08327",
    BIN / "acpiexec": "1b6ef99994dd9bcace5aa570eb37e499a3fea6e388f1566f7fa4225884fe7bf6",
    HANDOFF: "31fdfa8ee8b2f03583da97a7b13037782d28e16d81d5a4e41f7d28f99d546e5b",
    TREES: "7f8c2f0e7edc8be799dd9db642bca4ba0982bd43ae8bd9b6d52bb9a676e5a613",
    REFERENCE: "afc16a4e3829f603f6c85831b349a5f504155c7d8d4907a01c66f08d778f34eb",
    REFERENCE.with_suffix(".asl"): "4fd1267c88afb1380a9e7418e9d33f05c22d24cf2567f4fbeb6f249c3a6b1ca7",
}
HOST = r"\_SB.I2C5"
PMIC = HOST + ".PMIC"
HIDS = {HOST: "MKAL0001", PMIC: "MKAL0002"}
END = b"\x79\x00"
SERIAL = struct.Struct("<BBBBHBH")  # payload after the large descriptor tag and length


def need(ok, why):
    if not ok:
        raise ValueError(why)


def run(argv, work):
    p = subprocess.run(argv, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=30, check=False)
    if p.returncode:
        raise RuntimeError(f"{argv[0].name} failed ({p.returncode}): {p.stdout}")
    return p.stdout


def buffer_dump(report):
    first, *lines = report.splitlines()
    length = re.fullmatch(r"\s*\[Buffer\] Length ([0-9A-F]+) =\s*", first)
    need(length, "expected an evaluated ACPICA Buffer")
    data = bytearray()
    for line in lines:
        offset, raw = line.partition("//")[0].split(":", 1)
        chunk = bytes.fromhex(raw)
        need(int(offset, 16) == len(data) and 0 < len(chunk) <= 16, "invalid ACPICA dump row")
        data.extend(chunk)
    need(len(data) == int(length[1], 16), "incomplete ACPICA Buffer")
    return bytes(data)


def evaluate(work):
    # Compile only a copy; zero executable opcodes before acpiexec is even started.
    source = work / "candidate.asl"
    source.write_bytes(ASL.read_bytes())
    report = run([BIN / "iasl", "-we", "-p", "candidate", source.name], work)
    need(re.search(r"\b0 opcodes\s+7 named objects\b", report), "fixture must be declaration-only")
    aml = (work / "candidate.aml").read_bytes()
    need(aml[:4] == b"SSDT" and len(aml) >= 36 and int.from_bytes(aml[4:8], "little") == len(aml)
         and sum(aml) % 256 == 0, "invalid SSDT")
    paths = [base + suffix for base in HIDS for suffix in ("._HID", "._CRS")]
    batch = ";".join(["paths", *("evaluate " + path for path in paths)])
    out = run([BIN / "acpiexec", "-r", "-di", "-dr", "-b", batch, "candidate.aml"], work)
    need(re.search(r"^Table \[SSDT: I2C5WIRE\] \(id \w+\) -\s+6 Objects with\s+2 Devices,"
                   r"\s+0 Regions,\s+0 Methods\b", out, re.M), "unexpected SSDT objects")
    nodes = {"\\" + p: kind for kind, p in re.findall(
        r"^ +\d+ +(\w+) +(_SB\.I2C5(?:\.\w+)*)$", out, re.M)}
    expected = {base + suffix: kind for base in HIDS for suffix, kind in
                [("", "Device"), ("._HID", "String"), ("._CRS", "Buffer")]}
    need(nodes == expected, "candidate namespace differs from the two static devices")
    parts = re.split(r"^Evaluating (\\[\w.]+)\n", out, flags=re.M)
    need(parts[1::2] == paths, "missing or ambiguous ACPICA evaluations")
    hids, crs = {}, {}
    for path, text in zip(parts[1::2], parts[2::2]):
        head, _, body = text.partition("\n")
        need(head.startswith(f"Evaluation of {path} returned object "), "failed evaluation: " + path)
        value = body.split("\n\n", 1)[0]
        base, name = path.rsplit(".", 1)
        if name == "_HID":
            m = re.fullmatch(r'\s*\[String\] Length 08 = "([A-Z0-9]{8})"', value)
            need(m and m[1] == HIDS[base], "unexpected fixture _HID: " + path)
            hids[base] = m[1]
        else:
            crs[base] = buffer_dump(value)
    return aml, nodes, hids, crs


def descriptors(raw, tags):
    """Consume every byte: exact large items in order, then a single EndTag."""
    out, pos = [], 0
    for expected in tags:
        need(pos + 3 <= len(raw), "truncated resource header")
        tag, size = struct.unpack_from("<BH", raw, pos)
        end = pos + 3 + size
        need(tag == expected and end <= len(raw), "wrong resource kind or truncated payload")
        out.append(raw[pos:end])
        pos = end
    need(raw[pos:] == END, "unexpected extra resource or invalid EndTag")
    return out


def irq(desc, expected):
    need(len(desc) == 9, "Interrupt has optional or missing data")
    flags, count, gsi = struct.unpack_from("<BBI", desc, 3)
    # Consumer=1, Edge/ActiveLow/Shared/Wake=0. Reject all reserved bits too.
    need((flags, count) == (1, 1), "expected one level-high exclusive consumer interrupt")
    need(gsi == expected, f"wrong interrupt owner: expected GSI {expected}, got {gsi}")
    return dict(gsi=gsi, trigger="Level", polarity="ActiveHigh", sharing="Exclusive")


def allocation(nodes, hids, crs, reference):
    mem, host_irq = descriptors(crs[HOST], (0x86, 0x89))
    serial, pmic_irq = descriptors(crs[PMIC], (0x8E, 0x89))
    need(len(mem) == 12, "wrong Memory32Fixed size")
    rw, base, length = struct.unpack_from("<BII", mem, 3)
    need((rw, base, length) == (1, 0x7000D000, 0x100), "not the exact controller RW span")
    host = dict(path=HOST, hid=hids[HOST], crs_hex=crs[HOST].hex(),
                mmio=dict(base=base, length=length, access="ReadWrite"), irq=irq(host_irq, 85))

    need(len(serial) > 3 + SERIAL.size + 6, "truncated I2C connection")
    need(SERIAL.unpack_from(serial, 3) == (2, 0, 1, 2, 0, 1, 6), "unexpected I2cSerialBusV2 header/flags")
    offset = 3 + SERIAL.size
    speed, address = struct.unpack_from("<IH", serial, offset)
    tail = serial[offset + 6:]
    need(tail.endswith(b"\0") and tail.count(0) == 1, "invalid I2C resource source")
    source = tail[:-1].decode("ascii")
    need(nodes.get(source) == "Device" and source == PMIC.rsplit(".", 1)[0],
         "I2C resource source does not resolve to the parent controller Device")
    need((address, speed) == (0x58, 400000), "wrong PMIC address or bus rate")
    need(serial.hex() == reference, "PMIC descriptor differs from independent compiler fixture")
    connection = dict(resource_source=source, address_bits=7, slave_address=address,
                      speed_hz=speed, descriptor_hex=serial.hex())
    child = dict(path=PMIC, hid=hids[PMIC], crs_hex=crs[PMIC].hex(),
                 i2c=connection, irq=irq(pmic_irq, 118))
    return host, child


def rejection_checks(nodes, hids, crs, reference):
    # Decoder controls only: alter evaluated byte buffers in memory, not any AML file.
    mem, h_irq = descriptors(crs[HOST], (0x86, 0x89))
    serial, p_irq = descriptors(crs[PMIC], (0x8E, 0x89))
    car = mem[:3] + struct.pack("<BII", 1, 0x60006000, 0x500)
    cases = {
        "swapped_irqs": ({HOST: mem + p_irq + END, PMIC: serial + h_irq + END}, "wrong interrupt owner"),
        "whole_car_instead": ({HOST: car + h_irq + END}, "not the exact controller RW span"),
        "extra_car": ({HOST: mem + h_irq + car + END}, "unexpected extra resource"),
        "missing_controller": ({PMIC: serial.replace(b"I2C5", b"I2C4") + p_irq + END}, "does not resolve"),
    }
    for name, (changed, reason) in cases.items():
        try:
            allocation(nodes, hids, {**crs, **changed}, reference)
        except ValueError as e:
            if reason not in str(e):
                raise
        else:
            raise ValueError("accepted negative control: " + name)
    return list(cases)


def field_board(work, host, pmic):
    # board() re-hashes the packed image/map and decodes both field AML tables and the DTB.
    # Do not call binding.measure(): no WIM, driver, guest, or running system is needed.
    data, aud = runpy.run_path(str(HANDOFF))["board"](work)
    dt = data["firmware_dt"]
    trees = runpy.run_path(str(TREES))
    tree = trees["Tree"](work / "firmware.dtb")
    rate = tree.cells(dt["host_path"], "clock-frequency")
    hi, pi = [trees["interrupts"](tree, dt[key], True) for key in ("host_path", "PMIC_path")]
    mem, i2c = host["mmio"], pmic["i2c"]
    need(dt["reg"] == [mem["base"], mem["length"]] and dt["PMIC_7bit_address"] == i2c["slave_address"]
         and rate == [i2c["speed_hz"]], "fixture disagrees with field DT address, span or clock-frequency")
    need(hi["controller_chain"] == pi["controller_chain"] and hi["specifiers"] == [dt["SPI_specifier"]]
         and pi["specifiers"] == [dt["PMIC_SPI_specifier"]] and hi["spi_intids"] == [host["irq"]["gsi"]]
         and pi["spi_intids"] == [pmic["irq"]["gsi"]], "fixture disagrees with field DT interrupt sources")
    captured = data["field_namespace"]
    need(not {h["path"] for h in captured.values()}.intersection(HIDS)
         and not {h["hid"] for h in captured.values()}.intersection(HIDS.values()), "fixture IDs or nodes in field AML")
    need(not data["ACPI_I2C5_mmio_or_opregion_matches"] and not data["ACPI_GSI85_or_118_matches"]
         and data["ACPI_serial_bus_connections"] == 0, "field AML already contains target resources")
    lo, hi_car = map(lambda n: int(n, 16), data["shared_CAR"]["AUD0_half_open"])
    need([hex(lo), hex(hi_car - lo)] in aud and not (mem["base"] < hi_car and lo < mem["base"] + mem["length"]),
         "fixture covers existing AUD0 CAR range")
    return dict(image=data["image"], image_sha256=data["image_sha256"], dtb_sha256=data["dtb_sha256"],
                dtb_file_offset=data["dtb_file_offset"], host_path=dt["host_path"], reg=dt["reg"],
                pmic_path=dt["PMIC_path"], pmic_7bit_address=dt["PMIC_7bit_address"], clock_frequency_hz=rate[0],
                host_spi=dt["SPI_specifier"], pmic_spi=dt["PMIC_SPI_specifier"],
                interrupt_chain=[c["path"] for c in hi["controller_chain"]],
                aml_devices=sorted(h["path"] for h in captured.values()), aml_i2c5_mmio_or_opregions=0,
                aml_gsi85_or_118=0, aml_serial_connections=0, aml_AUD0_CAR_half_open=[lo, hi_car])


def measure(work: Path) -> dict:
    """Return deterministic JSON-safe evidence; work is an existing scratch parent."""
    for path, expected in PINS.items():
        need(path.is_file() and not path.is_symlink() and sha256(path.read_bytes()).hexdigest() == expected,
             "unexpected local tool or evidence reader: " + str(path))
    old = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        with TemporaryDirectory(prefix="i2c5-allocation-", dir=work) as tmp:
            scratch = Path(tmp)
            aml, nodes, hids, crs = evaluate(scratch)
            ref = runpy.run_path(str(REFERENCE))["measure"](scratch)["fixture"]
            host, pmic = allocation(nodes, hids, crs, ref["descriptor_hex"])
            controls = rejection_checks(nodes, hids, crs, ref["descriptor_hex"])
            board = field_board(scratch, host, pmic)
    finally:
        sys.dont_write_bytecode = old
    return {
        "controller": host, "pmic": pmic, "field_board": board,
        "validation": {"evaluator": "ACPICA acpiexec 20230628", "iasl_sha256": PINS[BIN / "iasl"],
                       "acpiexec_sha256": PINS[BIN / "acpiexec"], "aml_sha256": sha256(aml).hexdigest(),
                       "aml_bytes": len(aml), "regions": 0, "methods": 0,
                       "resolved_controller": pmic["i2c"]["resource_source"],
                       "reference_asl": str(REFERENCE.with_suffix(".asl").relative_to(ROOT)),
                       "reference_aml_sha256": ref["aml_sha256"], "reference_descriptor_equal": True,
                       "rejected_buffer_controls": controls},
        "limits": ("Host-only, uninstalled SSDT. MMIO, address, 400 kHz and level-high SPI cells are field DT facts; "
                   "ACPI GSIs are SPI + 32. RW/exclusive attributes, private IDs and namespace are candidate declarations. "
                   "Separate Windows CM delivery is modeled, not observed: no PnP allocation, translated vector, "
                   "Resource Hub ID, clock/reset ownership, register access or hardware transfer was measured."),
    }


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        print(json.dumps(measure(Path(temp)), indent=2, sort_keys=True))
