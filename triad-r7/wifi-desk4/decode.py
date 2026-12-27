#!/usr/bin/python3 -B
"""Read the five lines of the WLAN step, typed off a photo. Host only; nothing touches a device.

decode.py FILE    the typed lines must fit their own sum; then says in Chinese what they mean
decode.py --test  lines printed by the linked firmware in emulation and in QEMU must fit; every single wrong
                  digit must be noticed; the four kinds of result must be told apart
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('mocha_wifi_desk4_emulate_for_decode', HERE / 'emulate.py')
em = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(em)

LINES = (r'MWF clk=(\w+) pad=(\w+)>(\w+) kg=(\w+)>(\w+) kga=(\w+)>(\w+) host=(\d+) card=(\d+) step=(\d+) cmd=(\d+)',
         r'MWF int=(\w+) resp=(\w+) ocr=(\w+) fn=(\d+) cccr=(\w+)',
         r'MWF id0=(\w+):(\w+) id1=(\w+):(\w+) id2=(\w+):(\w+) ms=(\d+) sdc1=([01]) sum=(\w+)')
DECIMAL = {7, 8, 9, 10, 14, 22, 23}                             # places of the values printed with %u
FIELDS = ('probe_status', 'step', 'last_command', 'interrupt_status', 'response', 'ocr', 'functions', 'cccr', 'manufacturer',
          'product', 'fn1_manufacturer', 'fn1_product', 'fn2_manufacturer', 'fn2_product')
STEPS = ('给模块上电、准备主控', '识别芯片', '读卡信息和编号', '打开功能 1', '两种读法对照', '中断采样', '全部走完')
WHY = {'OK': '成功', 'PAD_POWER': '引脚没有退出省电状态', 'PINMUX': '引脚功能没有设上', 'PARENT_CLOCK': '主控的上级时钟不对',
       'HOST_RESET': '主控复位没有完成', 'PAD_CALIBRATION': '引脚校准没有完成', 'POWER': '主控电源没有设上', 'CLOCK': '主控时钟没有稳定',
       'TIMEOUT': '等待超时', 'COMMAND_ERROR': '芯片没有应答命令', 'NO_IO_CARD': '没有发现 SDIO 芯片', 'CIS_ERROR': '芯片信息读出来不合格式',
       'R5_ERROR': '芯片应答了，但报告出错', 'UNSUPPORTED_PROBE': '不是 Broadcom 芯片，没有往下读', 'DATA_MISMATCH': '两种读法结果不同'}


def values(text):
    """The 24 printed values and the sum, or None if the lines do not have their form."""
    lines = [' '.join(x.split()) for x in text.splitlines() if x.strip()]
    found = []
    for form in LINES:
        hits = [m for m in (re.fullmatch(form, x) for x in lines) if m]
        if len(hits) != 1:
            return None
        found += hits[0].groups()
    try:
        return [int(x, 10 if i in DECIMAL else 16) for i, x in enumerate(found)], lines
    except ValueError:
        return None


def judge(text):
    """(kind, sentences); kind is wrong, chip, other, none or host."""
    got = values(text)
    if not got:
        return 'wrong', ['这几行的格式不对，请对照照片重抄。']
    v, lines = got
    r = dict(zip(FIELDS, v[8:22]))
    want = em.screen(v[0], v[1:7], v[7], r, v[22] * 1000, v[23]).splitlines()
    if [x for x in lines if x.startswith('MWF ') and '=' in x] != want[1:4]:
        return 'wrong', [f'校验值对不上：照片上是 {v[24]:08x}，按抄下的数字算是 {want[3][-8:]}。有数字抄错了。']
    if any(x.startswith('WLAN') and x != want[4] for x in lines):
        return 'wrong', ['最后一行和前面的数字不一致：应当是 ' + want[4]]
    out = ['校验值一致，数字没有抄错。']
    if v[0] == 8:
        out.append('时钟：没有找到电源芯片，三个设置都没有做。')
    else:
        for name, place, bit, off, on in (('GPIO5 脚', 1, 1, '原来不输出 32 kHz', '原来就输出 32 kHz'),
                                          ('从 GPIO5 送出去的 32 kHz ', 5, 4, '原来是关的', '原来就开着'),
                                          ('另一路 32 kHz ', 3, 2, '原来是关的', '原来就开着')):
            before, after = v[place], v[place + 1]
            mask, value = em.WANT[em.ORDER[place // 2]]
            mask &= 6 if place == 1 else 1                      # of the clocks only the bit that switches them
            was = '读不出来' if before == 0x100 else on if before & mask == value & mask else off
            out.append(f'时钟：{name}{was}（{before:02x}），' + ('现在仍不符合要求' if v[0] & bit else '现在符合要求') + f'（{after:02x}）。')
    status = em.probe.STATUS
    out.append(f'主控交给 Windows 前的冷启动：{WHY.get(status[v[7]], v[7]) if v[7] < len(status) else v[7]}。'
               f'节点{"已" if v[23] else "没有"}交给 Windows。读卡过程等了 {v[22]} 毫秒。')
    if r['manufacturer']:
        same = (r['manufacturer'], r['product']) == em.probe.INF
        out.append(f'芯片应答了，编号 {r["manufacturer"]:04x}:{r["product"]:04x}。' +
                   ('和驱动要的一致。' if same else '驱动只认 02d0:4354，先停下来改驱动，不强行绑定。'))
        kind = 'chip' if same else 'other'
    else:
        out.append('没有读到芯片编号。')
        kind = 'none'
    if r['probe_status'] and r['probe_status'] < len(status):
        out.append(f'读卡停在"{STEPS[r["step"]] if r["step"] < len(STEPS) else r["step"]}"：{WHY.get(status[r["probe_status"]], "")}'
                   f'（错误码 {r["probe_status"]}，最后一条命令 CMD{r["last_command"]}）。')
    return 'host' if v[7] else kind, out


def test():
    def need(ok, message):
        if not ok:
            raise SystemExit('FAIL: ' + message)
    real = ['\n'.join(json.loads((HERE / 'receipt.json').read_text())['screen_in_the_model']),
            '\n'.join(json.loads((HERE / 'tables-test.json').read_text())['with_new_code']['firmware_text'])]
    need(all(judge(t)[0] == 'other' for t in real), 'lines printed by the linked firmware')      # its identity is invented

    def made(host=0, sdc1=1, **kw):
        return em.screen(0, (0xa8, 0xaa, 4, 1, 0, 1), host, dict.fromkeys(FIELDS, 0) | kw, 401000, sdc1)
    good = made(step=6, last_command=52, manufacturer=0x2d0, product=0x4354)
    cases = {'chip': good, 'other': made(step=6, manufacturer=0x2d0, product=0x4335),
             'none': made(probe_status=10, step=1, last_command=5), 'host': made(5, 0, probe_status=5)}
    need([judge(t)[0] for t in cases.values()] == list(cases), 'kinds of result')
    need(judge(em.screen(8, [0x100] * 6, 0, dict.fromkeys(FIELDS, 0) | dict(step=6, manufacturer=0x2d0, product=0x4354), 401000, 1))[0] == 'chip', 'no PMIC')
    tried = 0
    for text in (*real, good):
        lines = text.splitlines()
        for i in (1, 2, 3):
            for m in re.finditer(r'(?<=[=:>])\w+', lines[i]):
                for at in range(*m.span()):
                    for new in '0123456789' if lines[i][at].isdigit() else 'abcdef':
                        if new != lines[i][at]:
                            wrong = [*lines]
                            wrong[i] = lines[i][:at] + new + lines[i][at + 1:]
                            need(judge('\n'.join(wrong))[0] == 'wrong', f'not noticed: {wrong[i]}')
                            tried += 1
    need(judge(good.replace('4354 answered', '4355 answered'))[0] == 'wrong' and judge('MWF')[0] == 'wrong', 'last line')
    print(f'OK: {len(real)} real and {len(cases) + 1} made texts read, {tried} wrong digits noticed')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('file', nargs='?', type=Path)
    ap.add_argument('--test', action='store_true')
    a = ap.parse_args()
    if a.test:
        return test()
    if not a.file:
        ap.error('a file or --test')
    kind, out = judge(a.file.read_text())
    print('\n'.join(out))
    if kind == 'wrong':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
