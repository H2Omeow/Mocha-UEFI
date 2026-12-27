"""System32\\acpitabl.dat: one ACPI table after the other, which the boot loader of Windows adds to those of the firmware (test signing only). Two of
our drivers bring one each, ../emmc-1 (SDC4) and ../usb-otg-1 (USB1), and each card script may only touch its own."""
OURS = {b'MOCHEMMC', b'MOCHUSB1'}


def need(condition, message):
    if not condition: raise SystemExit('FAIL: ' + message)


def split(data):
    """name -> table. What winload.efi asks for (0xf238): whole tables, each with the right sum. And only ours."""
    out = {}
    while data:
        size = int.from_bytes(data[4:8], 'little'); table, data = data[:size], data[size:]
        need(table[:4] == b'SSDT' and 36 < size == len(table) and not sum(table) % 256, 'acpitabl.dat on the card has another content; nothing written')
        name = table[16:24]; need(name in OURS and name not in out, f'acpitabl.dat on the card has another content, the table {name!r}; nothing written'); out[name] = table
    return out


def whole(data):
    """False: a write broke off in the middle, or somebody else's."""
    try: split(data)
    except SystemExit: return False
    return True


def of(table):
    names = list(split(table)); need(len(names) == 1, 'not one table'); return names[0]


def has(data, table): return split(data).get(of(table)) is not None
def without(data, table): return b''.join(t for n, t in split(data).items() if n != of(table))


def with_it(data, table):
    there = split(data).get(of(table)); need(there in (None, table), 'acpitabl.dat on the card has another content: an older table of the same name; nothing written')
    return data if there else data + table
