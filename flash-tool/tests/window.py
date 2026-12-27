#!/usr/bin/python3 -B
"""Goes through the whole window by itself and takes a picture of every page.

  xvfb-run -a -s '-screen 0 1000x900x24' python3 -B flash-tool/tests/window.py PACKAGE CARD-FILE PICTURES [dark]

PACKAGE has a 系统 and 程序/tools; the card is a plain file. If PACKAGE is one of mini.py --make, the system package is made first, in the window too."""
import importlib.util
import os
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
os.environ['MOCHA_FLASH_TESTS'] = str(HERE)
os.environ.setdefault('GSK_RENDERER', 'cairo')
package, card, out = (Path(a).resolve() for a in sys.argv[1:4])
spec = importlib.util.spec_from_file_location('flash_window', HERE.parent / 'app/刷系统.py')
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)
from gi.repository import Adw, GLib, Graphene, Gtk
ui.PACKAGE = package
out.mkdir(parents=True, exist_ok=True)
failed = []


def picture(window, name):
    paintable = Gtk.WidgetPaintable.new(window)
    w, h = paintable.get_intrinsic_width(), paintable.get_intrinsic_height()
    snap = Gtk.Snapshot()
    paintable.snapshot(snap, w, h)
    node = snap.to_node()
    if not node:                                                        # between two frames
        return False
    window.get_native().get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w, h)).save_to_png(str(out / f'{name}.png'))
    print('picture', name, w, h, flush=True)
    return True


def expect(ok, what):
    print('ok  ' if ok else 'FAIL', what, flush=True)
    if not ok:
        failed.append(what)


def walk(w):
    yield w
    c = w.get_first_child()
    while c:
        yield from walk(c)
        c = c.get_next_sibling()


def making(w):
    press = lambda text: next(x for x in walk(w.pages.get_visible_page()) if isinstance(x, Gtk.Button) and x.get_label() == text).emit('clicked')
    choose = lambda button, name: (setattr(w, 'pick', lambda title, then: then(str(package / '原版' / name))), press(ui.WORDS['make'][button]['button']))
    says = lambda text: any(text in (x.get_label() or '') for x in walk(w) if isinstance(x, Gtk.Label))
    picture(w, '0-制作')
    expect(not w.go_make.get_sensitive(), 'nothing is made without an image')
    choose('image', 'x64.wim')
    yield .4
    picture(w, '0-制作-选错了')
    expect(not w.go_make.get_sensitive() and says('64 位电脑版'), 'an image for another processor is refused at once, with the reason')
    choose('image', 'install.wim')
    expect(w.go_make.get_sensitive() and says('可以用：'), 'the right one is taken')
    choose('wifi', '别的.zip')
    expect(not w.go_make.get_sensitive() and says('没有找到无线固件'), 'a wrong file for the WLAN chip is refused')
    choose('wifi', '小米.zip')
    expect(w.go_make.get_sensitive(), 'the right one is taken')
    w.no_uac.set_active('no-uac' in sys.argv)
    yield .4
    picture(w, '0-制作-选好了')
    w.go_make.emit('clicked')
    begun = time.time()
    while w.pages.get_visible_page().get_tag() != 'made' and time.time() - begun < 300:
        yield .1
    yield 1
    picture(w, '0-制作-结果')
    expect(w.package.get('wlan') is True and w.package['uac_off'] == ('no-uac' in sys.argv), 'the package is made as it was chosen')
    press('继续')
    yield 1
    expect(says('平板要从电脑启动') and not says('平板要先装好启动菜单'), 'the notices are those for a package that was made here')


def story(app):
    """yields seconds to wait"""
    if 'dark' in sys.argv:
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    w = app.window
    yield .8
    if not (package / '系统').exists():
        yield from making(w)
    picture(w, '1-注意事项')
    expect(not w.go_on.get_sensitive(), 'nothing goes on before the three points are ticked')
    scroll = next(x for x in walk(w) if isinstance(x, Gtk.ScrolledWindow))
    scroll.get_vadjustment().set_value(1e5)
    for c in w.checks[:2]:
        c.set_active(True)
    expect(not w.go_on.get_sensitive(), 'two ticks are not enough')
    w.checks[2].set_active(True)
    expect(w.go_on.get_sensitive(), 'three ticks are')
    yield .5
    picture(w, '1-注意事项-下半页')
    w.go_on.emit('clicked')
    yield 1
    picture(w, '2-选择位置')
    a, b = [x for x in walk(w.pages.get_visible_page()) if isinstance(x, Gtk.Button) and x.has_css_class('target')]
    words = [x.get_label() for x in walk(b) if isinstance(x, Gtk.Label)]
    expect(a.get_sensitive() and not b.get_sensitive() and '内部存储' in words and '暂时不支持' in words, 'the internal storage is there, cannot be chosen and says so')
    a.emit('clicked')
    yield 1
    expect(not w.write.get_sensitive(), 'no writing before a card is chosen')
    row = next(x for x in walk(w.rows[0]) if isinstance(x, Gtk.CheckButton))
    row.set_active(True)
    expect(w.write.get_sensitive(), 'with a card there is')
    yield .5
    picture(w, '3-选择内存卡')
    w.split.set_active('no-d' not in sys.argv)
    w.write.emit('clicked')
    yield 1
    picture(w, '4-确认')
    d = w.get_visible_dialog()
    check = next(x for x in walk(d) if isinstance(x, Gtk.CheckButton))
    expect(not d.get_response_enabled('yes'), 'the last question needs a tick too')
    check.set_active(True)
    expect(d.get_response_enabled('yes'), 'and then it can be answered')
    d.emit('response', 'yes')
    d.force_close()
    begun, taken = time.time(), False
    while w.pages.get_visible_page().get_tag() != 'end' and time.time() - begun < 900:
        yield .1
        if w.at == 4 and not taken:
            taken = picture(w, '5-正在写卡')
    yield 1
    picture(w, '6-结果')
    expect(bool(w.result and 'done' in w.result), f'the end: {w.result}')
    app.quit()


def main():
    app = ui.App(str(card))
    todo = []

    def step():
        try:
            wait = next(todo[0])
        except StopIteration:
            return False
        except Exception as e:                                          # else the window would wait forever
            failed.append(repr(e))
            print('FAIL', repr(e), flush=True)
            app.quit()
            return False
        GLib.timeout_add(int(wait * 1000), step)
        return False
    app.connect_after('activate', lambda a: (todo.append(story(a)), step()))
    app.run([])
    sys.exit(f'{len(failed)} failed' if failed else 0)


main()
