#!/usr/bin/python3 -B
"""小米平板 1 刷系统工具：（没有系统包时先制作）→ 看注意事项 → 选刷到哪里 → 选卡 → 确认 → 写入。

Only the window. The card is written by writer.py, which is started with pkexec and asks for the password of this computer; it checks
everything about the card once more. --demo FILE CARD practises with a plain file instead of a card (tests/).
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import maker  # noqa: E402
import writer  # noqa: E402

PACKAGE = HERE.parent
WORDS = json.loads((HERE / 'words.json').read_text())                     # the Windows version says the same
TITLE = WORDS['title']
CSS = '''
.target { padding: 20px; border-radius: 16px; }
.pill { padding: 3px 11px; border-radius: 99px; font-weight: bold; font-size: 0.86em; }
.pill.soon { background: alpha(currentColor, 0.12); }
.pill.ready { background: @accent_bg_color; color: @accent_fg_color; }
.percent { font-size: 3.2em; font-weight: 300; font-feature-settings: "tnum"; }
'''
ICONS = dict(trash='user-trash-symbolic', warning='dialog-warning-symbolic', tablet='computer-symbolic', card='media-flash-symbolic', power='battery-full-charging-symbolic',
             gear='system-run-symbolic', wifi='network-wireless-symbolic', shield='security-low-symbolic', people='system-users-symbolic')
BUILT = '还没有在平板上开过机'


def size(n):
    return f'{n / 1e9:.0f} GB' if n >= 1e10 else f'{n / 1e9:.1f} GB' if n >= 1e9 else f'{n / 1e6:.0f} MB'


def room(n):
    """of a drive, as Windows shows it"""
    return f'{n / writer.GIB:.0f} GB' if n >= 10 * writer.GIB else f'{n / writer.GIB:.1f} GB'


def words_for(p, name):
    """What is said about this package: one that was made here ("made") is started and equipped differently from one that was given as a whole."""
    kind = 'made' if p.get('format') == 3 else 'given'
    return [n for n in WORDS[name] if n.get('only', kind) == kind and n.get('uac_off', p.get('uac_off', True)) == p.get('uac_off', True)
            and not (n.get('untested') and p.get('tested_on_tablet'))]


def notices(p):
    return [(ICONS[n['icon']], n['title'], n['text']) for n in words_for(p, 'notices')]


def label(text, *css, **props):
    w = Gtk.Label(label=text, wrap=True, xalign=0, wrap_mode=Pango.WrapMode.WORD_CHAR, **props)
    for c in css:
        w.add_css_class(c)
    return w


def result(icon, title, text, css):
    """A big sign with words under it. (Adw.StatusPage scrolls on its own and shows only the sign in here.)"""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=12)
    image = Gtk.Image(icon_name=icon, pixel_size=72)
    image.add_css_class(css)
    box.append(image)
    for words, kind in ((title, 'title-1'), (text, 'body')):
        box.append(label(words, kind, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER))
    return box


class Window(Adw.ApplicationWindow):
    def __init__(self, app, demo):
        super().__init__(application=app, title=TITLE, default_width=700, default_height=740)
        self.demo, self.process, self.card, self.cards, self.seen, self.log = demo, None, None, [], None, []
        self.problem = None
        try:
            self.package = {}
            if (PACKAGE / '系统/package.json').exists():
                self.package = writer.package(PACKAGE)
            else:
                writer.need(self.can_make(), WORDS['no_package'])
        except writer.Stop as e:
            self.package, self.problem = {}, str(e)
        self.pages = Adw.NavigationView()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if demo:
            box.append(Adw.Banner(title='演练：写到电脑上的一个文件里，不会碰真的卡', revealed=True))
        self.pages.set_vexpand(True)
        box.append(self.pages)
        self.set_content(box)
        self.pages.add(self.notice_page() if self.package or self.problem else self.make_page())
        self.connect('close-request', self.closing)

    # ---- building blocks -------------------------------------------------------------------------------
    def page(self, title, tag, content, button=None, back=True):
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        clamp = Adw.Clamp(maximum_size=620, margin_top=12, margin_bottom=24, margin_start=18, margin_end=18, child=content)
        view.set_content(Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER))
        if button:
            bar = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=12, margin_bottom=16)
            bar.append(button)
            view.add_bottom_bar(bar)
        return Adw.NavigationPage(title=title, tag=tag, child=view, can_pop=back)

    def button(self, text, action, *css):
        b = Gtk.Button(label=text, width_request=240, height_request=46)
        for c in css:
            b.add_css_class(c)
        b.connect('clicked', lambda _: action())
        return b

    # ---- 0: making the package -------------------------------------------------------------------------
    @staticmethod
    def can_make():
        return (PACKAGE / '制作/additions.json').is_file()

    def make_page(self, back=False):
        w, self.image, self.firmware = WORDS['make'], None, None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(label(w['title'], 'title-1'))
        box.append(label(w['intro']))
        self.plan = json.loads((PACKAGE / '制作/additions.json').read_text())
        for name, look in (('image', self.look_image), ('wifi', self.look_firmware)):
            group = Adw.PreferencesGroup(title=w[name]['title'], description=w[name]['text'])
            row = Adw.ActionRow(title='还没有选', title_lines=0, subtitle_lines=0)
            pick = Gtk.Button(label=w[name]['button'], valign=Gtk.Align.CENTER)
            pick.connect('clicked', lambda _, name=name, row=row, look=look: self.pick(WORDS['make'][name]['title'], lambda path: look(path, row)))
            row.add_suffix(pick)
            group.add(row)
            box.append(group)
        group = Adw.PreferencesGroup()
        self.no_uac = Adw.SwitchRow(title=w['uac']['title'], subtitle=w['uac']['text'], title_lines=0, subtitle_lines=0)
        group.add(self.no_uac)
        box.append(group)
        box.append(label(w['room'], 'dim-label'))
        self.go_make = self.button(w['start'], self.start_making, 'suggested-action')
        self.go_make.set_sensitive(False)
        return self.page(TITLE, 'make', box, self.go_make, back)

    def pick(self, title, then):
        d = Gtk.FileDialog(title=title)

        def chosen(dialog, result):
            try:
                then(dialog.open_finish(result).get_path())
            except GLib.Error:                                          # closed without choosing
                pass
        d.open(self, None, chosen)

    def tell(self, row, title, text, ok):
        row.set_title(GLib.markup_escape_text(title))
        row.set_subtitle(GLib.markup_escape_text(text))
        (row.remove_css_class if ok else row.add_css_class)('error')

    def look_image(self, path, row):
        self.image = None
        try:
            with open(path, 'rb') as f:
                found = maker.choose(maker.images(f), self.plan['image'])
            self.image = path
            self.tell(row, Path(path).name, f"可以用：{found['name']}，{found['version']}", True)
        except (maker.Stop, OSError) as e:
            self.tell(row, Path(path).name, str(e) if isinstance(e, maker.Stop) else f'打不开：{e.strerror}', False)
        self.go_make.set_sensitive(bool(self.image) and self.firmware is not False)

    def look_firmware(self, path, row):
        self.firmware = False                                           # chosen, but not good: then nothing is made without saying so
        try:
            path = Path(path) if path.endswith('.zip') else Path(path).parent
            maker.firmware(path, self.plan['firmware'])
            self.firmware = str(path)
            self.tell(row, path.name, '可以用，做好以后有 WiFi', True)
        except maker.Stop as e:
            self.tell(row, Path(path).name, str(e), False)
        self.go_make.set_sensitive(bool(self.image) and self.firmware is not False)

    def start_making(self):
        self.pages.push(self.progress_page(maker.STEPS, '正在制作系统包', '原来的映像不会被改动。'))
        self.run([sys.executable, '-IB', str(HERE / 'maker.py'), '--package', str(PACKAGE), '--image', self.image, *(['--firmware', self.firmware] if self.firmware else []),
                  *(['--no-uac'] if self.no_uac.get_active() else [])], self.made)

    def made(self, error, done=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        if not error:
            try:
                self.package = writer.package(PACKAGE)
            except writer.Stop as e:
                error = str(e)
        if error:
            self.keep_log()
            box.append(result('dialog-error-symbolic', '没有做成', error, 'error'))
            button = self.button('回去重选', lambda: self.pages.pop_to_tag('make'), 'suggested-action')
        else:
            box.append(result('object-select-symbolic', WORDS['make']['done'], f"用了 {max(1, round(done['seconds'] / 60))} 分钟，" + ('有 WiFi。' if done['wlan'] else '没有 WiFi。') + '接下来可以写卡了。', 'success'))
            button = self.button('继续', lambda: self.pages.replace([self.notice_page()]), 'suggested-action')
        self.pages.push(self.page('结果', 'made', box, button, back=False))

    # ---- 1: what one has to know -----------------------------------------------------------------------
    def notice_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(label('使用前请先看完', 'title-1'))
        if self.problem:
            box.append(result('dialog-error-symbolic', '不能使用', self.problem, 'error'))
            return self.page(TITLE, 'notice', box)
        group = Adw.PreferencesGroup()
        for icon, title, text in notices(self.package):
            row = Adw.ActionRow(title=title, subtitle=text, subtitle_lines=0, title_lines=0)
            row.add_prefix(Gtk.Image(icon_name=icon))
            group.add(row)
        box.append(group)
        agree = Adw.PreferencesGroup(title='请逐条确认', description='三条都勾上才能继续')
        self.checks = []
        for text in (x['text'] for x in words_for(self.package, 'agree')):
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            row = Adw.ActionRow(title=text, title_lines=0, activatable_widget=check)
            row.add_prefix(check)
            check.connect('toggled', lambda _: self.go_on.set_sensitive(all(c.get_active() for c in self.checks)))
            self.checks.append(check)
            agree.add(row)
        box.append(agree)
        self.go_on = self.button('我看完了，继续', lambda: self.pages.push(self.target_page()), 'suggested-action')
        self.go_on.set_sensitive(False)
        return self.page(TITLE, 'notice', box, self.go_on)

    # ---- 2: where to -----------------------------------------------------------------------------------
    def target(self, icon, title, text, pill, ready):
        inside = Gtk.Box(spacing=18)
        inside.append(Gtk.Image(icon_name=icon, pixel_size=48, valign=Gtk.Align.CENTER))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, valign=Gtk.Align.CENTER)
        head = Gtk.Box(spacing=10)
        for text, css in ((title, ('title-3',)), (pill, ('pill', 'ready' if ready else 'soon'))):
            head.append(Gtk.Label(label=text, css_classes=css, valign=Gtk.Align.CENTER))
        words.append(head)
        words.append(label(text, 'dim-label'))
        inside.append(words)
        b = Gtk.Button(child=inside, sensitive=ready)
        b.add_css_class('card')
        b.add_css_class('target')
        return b

    def target_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(label('把系统刷到哪里？', 'title-1'))
        for t in WORDS['targets']:
            b = self.target('media-flash-symbolic' if t['ready'] else 'drive-harddisk-symbolic', t['title'], t['text'], t['pill'], t['ready'])
            if t['ready']:
                b.connect('clicked', lambda _: self.pages.push(self.card_page()))
            box.append(b)
        again = self.button(WORDS['make']['again'], lambda: self.pages.push(self.make_page(True))) if self.package.get('format') == 3 and self.can_make() else None
        return self.page('选择位置', 'target', box, again)

    # ---- 3: which card ---------------------------------------------------------------------------------
    def card_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(label('选择内存卡', 'title-1'))
        self.list = Adw.PreferencesGroup(description='把卡插进读卡器，这里会自动出现。电脑的硬盘不会列出来。')
        self.rows = []
        box.append(self.list)
        options = Adw.PreferencesGroup(title='空间怎么分')
        self.split = Adw.SwitchRow(title='留一个 D 盘放文件', subtitle='关掉的话，整张卡都给 C 盘')
        self.split.connect('notify::active', lambda *_: self.show_room())
        self.room = Adw.SpinRow.new_with_range(16, 512, 1)
        self.room.set_title('C 盘大小（GB）')
        self.room.connect('notify::value', lambda *_: self.show_room())
        options.add(self.split)
        options.add(self.room)
        box.append(options)
        about = Adw.PreferencesGroup(title='系统包')
        about.add(Adw.ActionRow(title=self.package['name'], subtitle=self.package['made'] + ' 做好' + ('' if self.package.get('tested_on_tablet') else '，' + BUILT)))
        box.append(about)
        self.write = self.button('清空这张卡并写入…', self.confirm, 'destructive-action')
        self.card = self.seen = None
        self.refresh()
        timer = GLib.timeout_add(1500, self.refresh)
        page = self.page('选择内存卡', 'card', box, self.write)
        page.connect('hidden', lambda _: GLib.source_remove(timer))
        return page

    def find_cards(self):
        if self.demo:
            return [dict(name='fake', model='演练用的假卡', bytes=os.stat(self.demo).st_size, diskseq='1', bus='usb', why_not=None, parts=[], mounted=[])]
        return writer.cards()

    def refresh(self):
        cards = self.find_cards()
        now = json.dumps(cards)
        if now != self.seen:
            self.seen, self.cards = now, cards
            for row in self.rows:
                self.list.remove(row)
            self.rows, first = [], None
            old = self.card and self.card['diskseq']
            self.card = None
            for c in cards:
                row = Adw.ActionRow(title=GLib.markup_escape_text(f"{c['model'] or '内存卡'}　{size(c['bytes'])}"), subtitle=GLib.markup_escape_text(self.describe(c)), subtitle_lines=0)
                pick = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=not c['why_not'])
                pick.set_group(first)
                first = first or pick
                pick.connect('toggled', lambda b, c=c: b.get_active() and self.choose(c))
                row.add_prefix(pick)
                row.set_activatable_widget(pick)
                row.set_sensitive(not c['why_not'])
                self.list.add(row)
                self.rows.append(row)
                if not c['why_not'] and c['diskseq'] == old:
                    pick.set_active(True)
            if not cards:
                row = Adw.ActionRow(title='没有找到内存卡', subtitle='插上读卡器和卡，等几秒')
                row.add_prefix(Gtk.Image(icon_name='media-flash-symbolic'))
                self.list.add(row)
                self.rows.append(row)
            if not self.card:
                self.choose(None)
        return True

    def describe(self, c):
        if c['why_not']:
            return '不能用：' + c['why_not']
        words = [f"设备 {c['name']}", f"现在有 {len(c['parts'])} 个分区" if c['parts'] else '现在是空的']
        c['is_ours'] = self.has_our_system(c)
        return '，'.join(words) + ('\n注意：这张卡里已经有平板的 Windows。如果它就是您正在用的那张，请换一张空卡' if c['is_ours'] else '')

    def has_our_system(self, c):
        """The number of the partition table is that of the package: this is the card of the tablet, or one that this tool has written."""
        try:
            r = subprocess.run(['lsblk', '-dno', 'PTUUID', '/dev/' + c['name']], capture_output=True, text=True, timeout=5)
            return r.stdout.strip().lower() == self.package['ids']['disk'].lower()
        except (OSError, subprocess.SubprocessError):
            return False

    def choose(self, c):
        self.card = c
        most = (c['bytes'] - writer.WINDOWS_AT) // writer.GIB - 2 if c else 0        # what C: may have if there is a D:
        self.may_split = most >= 24
        self.split.set_sensitive(bool(c) and self.may_split)
        self.split.set_active(bool(c) and self.may_split)
        if c and self.may_split:
            self.room.get_adjustment().set_upper(most)
            self.room.set_value(min(writer.C_DEFAULT, most - 8))
        self.show_room()

    def show_room(self):
        data = self.split.get_active()
        self.room.set_sensitive(data)
        self.write.set_sensitive(bool(self.card))
        if self.card:
            parts = writer.layout(self.card['bytes'], int(self.room.get_value()), data)
            self.room.set_subtitle(f"C 盘 {room(parts['windows'][1])}，D 盘 {room(parts['data'][1])}" if data else f"C 盘 {room(parts['windows'][1])}，没有 D 盘")
        else:
            self.room.set_subtitle('先选一张卡')

    # ---- 4: the last question --------------------------------------------------------------------------
    def confirm(self):
        c = dict(self.card)
        d = Adw.AlertDialog(heading='清空这张卡？', body=f"{c['model'] or '内存卡'}，{size(c['bytes'])}，设备 {c['name']}\n\n" + (f"卡里的 {len(c['parts'])} 个分区会全部删掉，找不回来。" if c['parts'] else '卡里的东西会全部删掉，找不回来。'))
        extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        if c.get('is_ours'):
            extra.append(label('这张卡里有平板的 Windows。清空以后，原来那个系统、里面的账户和文件都没有了。', 'error'))
        check = Gtk.CheckButton(label='我确定选对了卡')
        extra.append(check)
        d.set_extra_child(extra)
        d.add_response('no', '取消')
        d.add_response('yes', '清空并写入')
        d.set_response_appearance('yes', Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_response_enabled('yes', False)
        d.set_default_response('no')
        d.set_close_response('no')
        check.connect('toggled', lambda b: d.set_response_enabled('yes', b.get_active()))
        d.connect('response', lambda _, r: r == 'yes' and self.start(c))
        d.present(self)

    # ---- 5: writing ------------------------------------------------------------------------------------
    def start(self, c):
        self.pages.push(self.progress_page(writer.STEPS, '正在等您输入电脑密码', '写卡要用管理员权限。', hidden=() if self.split.get_active() else (5,)))
        what = ['--package', str(PACKAGE), '--disk', c['name'], '--diskseq', c['diskseq'], '--bytes', str(c['bytes']), '--c-gib', str(int(self.room.get_value())),
                *(['--data'] if self.split.get_active() else []), '--owner-agreed']
        if self.demo:
            cmd = [sys.executable, '-B', str(self.demo_writer()), self.demo, *what]
        else:
            cmd = ['pkexec', '/usr/bin/systemd-inhibit', '--what=sleep:idle:shutdown', '--who=' + TITLE, '--why=正在写内存卡', '/usr/bin/python3', '-IB', str(HERE / 'writer.py'), *what]
        self.run(cmd, self.finished, f"{c['model']} {c['bytes']}")

    def run(self, cmd, then, about=''):
        """A program of ours that tells in lines of JSON how far it is; then(error, done) in the end"""
        self.log, self.result, self.then = [f"{time.strftime('%F %T')} {about}"], None, then
        try:
            self.process = Gio.Subprocess.new(cmd, Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        except GLib.Error as e:
            return then(f'程序启动不了：{e.message}')
        self.lines = Gio.DataInputStream.new(self.process.get_stdout_pipe())
        self.lines.read_line_async(GLib.PRIORITY_DEFAULT, None, self.line)

    def demo_writer(self):
        return Path(os.environ['MOCHA_FLASH_TESTS']) / 'fake_writer.py'

    def progress_page(self, steps_of, doing, hint, hidden=()):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.doing = label(doing, 'title-1')
        self.percent = Gtk.Label(label='', halign=Gtk.Align.CENTER)
        self.percent.add_css_class('percent')
        self.bar = Gtk.ProgressBar()
        self.hint = label(hint, 'dim-label')
        for w in (self.doing, self.percent, self.bar, self.hint):
            box.append(w)
        steps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=13, margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        self.steps = []
        self.names, self.writes_card = steps_of, steps_of is writer.STEPS
        for text in steps_of:
            row, icon = Gtk.Box(spacing=12), Gtk.Image(icon_name='content-loading-symbolic')
            row.append(icon)
            row.append(Gtk.Label(label=text))
            row.add_css_class('dim-label')
            steps.append(row)
            self.steps.append((row, icon))
        for n in hidden:
            self.steps[n][0].set_visible(False)
        frame = Gtk.Frame(child=steps)
        frame.add_css_class('card')
        box.append(frame)
        self.stop = self.button('停止', self.ask_stop)
        self.at = -1
        return self.page('正在写卡' if self.writes_card else '正在制作', 'progress', box, self.stop, back=False)

    def line(self, stream, result):
        try:
            data, _ = stream.read_line_finish_utf8(result)
        except GLib.Error:
            data = None
        if data is None:
            return self.process.wait_async(None, self.ended)
        try:
            m = json.loads(data)
        except ValueError:
            m = dict(log=data)
        if 'step' in m:
            self.show_step(m['step'], m.get('part'))
        else:
            self.log.append(data)
            self.result = m if 'done' in m or 'error' in m else self.result
            self.emptied = m.get('card_is_empty', getattr(self, 'emptied', False))
        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self.line)

    def show_step(self, n, part):
        if n != self.at:
            for i, (row, icon) in enumerate(self.steps):
                icon.set_from_icon_name('object-select-symbolic' if i < n else 'go-next-symbolic' if i == n else 'content-loading-symbolic')
                (row.remove_css_class if i <= n else row.add_css_class)('dim-label')
            self.at = n
            self.doing.set_label(self.names[n])
            if self.writes_card:
                self.hint.set_label('请不要拔卡，也不要关电脑。' if n else '还没有动卡。')
        elif part == 1 and n and self.writes_card:
            self.hint.set_label('正在收尾，可能要几分钟。请不要拔卡，也不要关电脑。')
        if part is None:
            self.percent.set_label('')
            self.bar.pulse()
        else:
            self.percent.set_label(f'{part * 100:.0f}%')
            self.bar.set_fraction(part)

    def ask_stop(self):
        d = Adw.AlertDialog(heading='停止写卡？', body='卡会变成空的，以后可以重新写。平板不受影响。') if self.writes_card else Adw.AlertDialog(heading='停止制作？', body='做到一半的东西会删掉，以后可以重新做。')
        d.add_response('no', '继续')
        d.add_response('yes', '停止')
        d.set_response_appearance('yes', Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_close_response('no')
        d.connect('response', lambda _, r: r == 'yes' and self.send_stop())
        d.present(self)

    def send_stop(self):
        if self.process:
            self.stop.set_sensitive(False)
            self.doing.set_label('正在停止')
            try:
                self.process.get_stdin_pipe().write_all(b'stop\n', None)
                self.process.get_stdin_pipe().flush(None)
            except GLib.Error:
                pass

    def ended(self, process, result):
        process.wait_finish(result)
        code = process.get_exit_status() if process.get_if_exited() else -1
        self.process = None
        if self.result and 'done' in self.result:
            return self.then(None, self.result['done'])
        if self.result:
            return self.then(self.result['error'])
        self.then(f'制作的程序中途停了（{code}）' if not self.writes_card else '没有输入密码，或者密码不对。卡没有动。' if code in (126, 127) and self.at < 0 else f'写卡的程序中途停了（{code}）')

    # ---- 6: the end ------------------------------------------------------------------------------------
    def keep_log(self):
        for folder in (PACKAGE / '日志', Path(GLib.get_user_cache_dir())):
            try:
                folder.mkdir(exist_ok=True)
                path = folder / time.strftime('刷卡记录-%Y-%m-%d-%H%M%S.txt')
                path.write_text('\n'.join(self.log) + '\n')
                return path
            except OSError:
                continue

    def finished(self, error, done=None):
        log, box = self.keep_log(), Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        if error:
            box.append(result('dialog-error-symbolic', '没有写成', error, 'error'))
            if getattr(self, 'emptied', False):
                box.append(label('卡现在是空的，可以重新写一次。平板没有受影响。', justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER))
            button = self.button('重新选卡', self.again, 'suggested-action')
        else:
            minutes = max(1, round(done['seconds'] / 60))
            box.append(result('object-select-symbolic', '写好了', f"用了 {minutes} 分钟。{done['files']} 个文件和文件夹已经从卡上读回来，全部一致。", 'success'))
            todo = Adw.PreferencesGroup(title='接下来')
            for n, (title, text) in enumerate(((x['title'], x['text']) for x in words_for(self.package, 'next')), 1):
                row = Adw.ActionRow(title=title, subtitle=text, subtitle_lines=0, title_lines=0)
                row.add_prefix(label(str(n), 'title-3', width_chars=2))
                todo.add(row)
            box.append(todo)
            button = self.button('安全弹出', lambda: self.eject(button), 'suggested-action')
        if log:
            box.append(label(f'记录在 {log.name}，在“{log.parent.name}”文件夹里。', 'dim-label', 'caption', halign=Gtk.Align.CENTER))
        self.pages.push(self.page('结果', 'end', box, button, back=False))

    def again(self):
        self.emptied = False
        self.pages.pop_to_tag('target')

    def eject(self, button):
        """Unmounts what the desktop has opened by itself meanwhile. The reader stays on, so that another card can be put in."""
        name, problem = self.card and self.card['name'], None
        if not self.demo and name:
            for part in writer.look(name)['parts']:
                if any(True for _ in writer.mounts({writer.attr(f"/sys/class/block/{part['name']}/dev")})):
                    r = subprocess.run(['udisksctl', 'unmount', '--no-user-interaction', '-b', '/dev/' + part['name']], capture_output=True, text=True)
                    problem = problem or (r.returncode and '卡还在被使用。请关掉打开着卡的窗口，再点一次')
        button.set_label('还不能拔，再试一次' if problem else '可以拔卡了')
        button.set_sensitive(bool(problem))
        if problem:
            d = Adw.AlertDialog(heading='还不能拔卡', body=problem)
            d.add_response('ok', '知道了')
            d.present(self)

    def closing(self, _):
        if self.process:
            self.ask_stop()
            return True
        return False


class App(Adw.Application):
    def __init__(self, demo):
        super().__init__(application_id='local.mocha.flash', flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.demo = demo

    def do_activate(self):
        style = Gtk.CssProvider()
        style.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.window = Window(self, self.demo)
        self.window.present()


def main():
    if os.geteuid() == 0:
        sys.exit('请不要用 sudo 打开，直接运行就行，写卡的时候会问密码')
    demo = sys.argv[2] if sys.argv[1:2] == ['--demo'] else None
    return App(demo).run([sys.argv[0]])


if __name__ == '__main__':
    sys.exit(main())
