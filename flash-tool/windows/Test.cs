// Tests of the Windows version. This program can write to virtual disks only (Flash.Look with TEST), and it is not part of a release.
//   test.exe pictures FOLDER              every page of the window as a PNG, light and dark
//   test.exe card PACKAGE DISK            everything about writing, on the virtual disk with this number (tests/windows.ps1 makes it)
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace Mocha
{
    static class Test
    {
        static int bad;
        static void Expect(bool ok, string what) { Console.WriteLine((ok ? "ok    " : "FAIL  ") + what); if (!ok) bad++; }

        [STAThread]
        static int Main(string[] a)
        {
            Console.OutputEncoding = new UTF8Encoding(false);
            Flash.Log = delegate(string s) { Console.WriteLine("      " + s); };
            if (a.Length == 2 && a[0] == "pictures") Pictures(a[1]);
            else if (a.Length == 3 && a[0] == "card") Card(a[1], int.Parse(a[2]));
            else return 2;
            Console.WriteLine(bad == 0 ? "all ok" : bad + " failed");
            return bad == 0 ? 0 : 1;
        }

        // ---- the window ---------------------------------------------------------------------------------
        static void Pump(double seconds)
        {
            var f = new DispatcherFrame();
            var t = new DispatcherTimer { Interval = TimeSpan.FromSeconds(seconds) };
            t.Tick += delegate { t.Stop(); f.Continue = false; };
            t.Start();
            Dispatcher.PushFrame(f);
        }

        static void Picture(System.Windows.Window w, string path)
        {
            Pump(.25);
            var root = (FrameworkElement)w.Content;
            int x = (int)Math.Ceiling(root.ActualWidth), y = (int)Math.Ceiling(root.ActualHeight);
            var v = new DrawingVisual();
            using (var d = v.RenderOpen())
            {
                d.DrawRectangle(w.Background, null, new Rect(0, 0, x, y));
                d.DrawRectangle(new VisualBrush(root) { Stretch = Stretch.None, AlignmentX = AlignmentX.Left, AlignmentY = AlignmentY.Top }, null, new Rect(0, 0, x, y));
            }
            var b = new RenderTargetBitmap(x, y, 96, 96, PixelFormats.Pbgra32);
            b.Render(v);
            var png = new PngBitmapEncoder();
            png.Frames.Add(BitmapFrame.Create(b));
            using (var f = File.Create(path)) png.Save(f);
            Console.WriteLine("picture " + Path.GetFileName(path) + " " + x + "x" + y);
        }

        static IEnumerable<T> All<T>(DependencyObject at) where T : DependencyObject
        {
            if (at is T) yield return (T)at;
            for (int i = 0; i < VisualTreeHelper.GetChildrenCount(at); i++)
                foreach (T x in All<T>(VisualTreeHelper.GetChild(at, i))) yield return x;
        }

        static void Click(System.Windows.Controls.Primitives.ButtonBase b)
        {
            if (b is CheckBox) ((CheckBox)b).IsChecked = !(((CheckBox)b).IsChecked == true);
            if (b is RadioButton) ((RadioButton)b).IsChecked = true;
            b.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Primitives.ButtonBase.ClickEvent));
        }

        static void Pictures(string to)
        {
            Directory.CreateDirectory(to);
            string empty = Path.Combine(to, "nothing"), folder = Path.Combine(to, "package");
            Directory.CreateDirectory(empty);
            Directory.CreateDirectory(Path.Combine(folder, "系统"));
            File.WriteAllText(Path.Combine(folder, @"系统\package.json"), "{\"format\":2,\"name\":\"Windows 10 15035 中文版（带全部驱动）\",\"made\":\"2026-12-27\",\"tested_on_tablet\":false,\"ids\":{\"disk\":\"11111111-2222-3333-4444-555555555555\"}}");
            var app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
            foreach (bool dark in new[] { false, true })
            {
                string at = Path.Combine(to, dark ? "dark-" : "light-");
                var none = new Window(empty, dark);
                none.Show();
                Picture(none, at + "0-no-package.png");
                none.Close();
                var w = new Window(folder, dark);
                w.Show();
                Picture(w, at + "1-notices.png");
                Pump(.1);
                var go = All<Button>(w).Last(delegate(Button b) { return (b.Content as string) == "我看完了，继续"; });
                Expect(!go.IsEnabled, "nothing goes on before the three points are ticked");
                var boxes = All<CheckBox>(w).ToList();
                Expect(boxes.Count == 3, "three points");
                Click(boxes[0]); Click(boxes[1]);
                Expect(!go.IsEnabled, "two of three are not enough");
                Click(boxes[2]);
                Expect(go.IsEnabled, "all three are enough");
                All<ScrollViewer>(w).First().ScrollToEnd();
                Picture(w, at + "1-notices-end.png");
                Click(go);
                Picture(w, at + "2-target.png");
                var targets = All<Button>(w).Where(delegate(Button b) { return b.Content is Grid; }).ToList();
                Expect(targets.Count == 2 && targets[0].IsEnabled && !targets[1].IsEnabled, "the memory card can be chosen, the internal storage cannot");
                var found = new List<Disk>();
                w.Find = delegate { return found; };
                Click(targets[0]);
                Picture(w, at + "3-no-card.png");
                var write = All<Button>(w).Last(delegate(Button b) { return (b.Content as string) == "清空这张卡并写入…"; });
                Expect(!write.IsEnabled, "without a card nothing can be written");
                found = new List<Disk> {
                    new Disk { Number = 2, Model = "Generic SD/MMC", Bus = "usb", Bytes = 62500000000, Partitions = 4, Letters = { "E:", "F:" }, Table = new Guid("11111111-2222-3333-4444-555555555555"), Removable = true },
                    new Disk { Number = 3, Model = "Generic STORAGE DEVICE", Bus = "usb", Bytes = 8000000000, WhyNot = "卡太小，至少要 16 GB", Removable = true } };
                Pump(2);
                var cards = All<RadioButton>(w).ToList();
                Expect(cards.Count == 2 && cards[0].IsEnabled && !cards[1].IsEnabled && !write.IsEnabled, "a card that is too small cannot be chosen, and none is chosen by itself");
                Click(cards[0]);
                Expect(write.IsEnabled, "a chosen card can be written");
                Picture(w, at + "3-card.png");
                var q = w.Confirm();
                q.Show();
                Picture(q, at + "4-question.png");
                var yes = All<Button>(q).Last();
                Expect(!yes.IsEnabled, "the last question wants a tick too");
                Click(All<CheckBox>(q).First());
                Expect(yes.IsEnabled, "ticked");
                q.Close();
                w.Progress(true);
                w.Step(0, 1);
                w.Step(4, .37);
                Picture(w, at + "5-progress.png");
                w.Finished(null, new Flash.Result { Files = 56234, Seconds = 1130 }, found[0]);
                Picture(w, at + "6-done.png");
                w.Finished("从卡上读回来的文件有 3 个和系统包不一样，这张卡可能是坏的，请换一张卡", null, found[0]);
                Picture(w, at + "6-failed.png");
                w.Close();
            }
            Directory.Delete(folder, true);
            Directory.Delete(empty, true);
        }

        // ---- writing ------------------------------------------------------------------------------------
        static Disk Now(int n) { return Flash.Look(n, Flash.Volumes()); }

        static string Try(string package, Disk d, int c, bool data, Action<int, double> say)
        {
            try { var r = Flash.Run(package, d, c, data, say ?? delegate { }); return "written " + r.Files; }
            catch (Exception e) { if (!(e is Stop)) Console.WriteLine("      " + e); return Flash.Explain(e); }
        }

        /// <summary>The same package with one file changed and its number in the list put right.</summary>
        static string Copy(string package, string name, Func<byte[], byte[]> change, bool honest)
        {
            string to = Path.Combine(Path.GetTempPath(), "mocha-flash-test-" + Guid.NewGuid().ToString("N")), json = Path.Combine(to, @"系统\package.json");
            Directory.CreateDirectory(Path.Combine(to, "系统"));
            foreach (string f in Directory.GetFiles(Path.Combine(package, "系统"))) File.Copy(f, Path.Combine(to, "系统", Path.GetFileName(f)));
            string path = Path.Combine(to, "系统", name);
            byte[] now = change(File.ReadAllBytes(path));
            File.WriteAllBytes(path, now);
            if (honest)
            {
                var p = Flash.Package(to);
                var x = Flash.Sub(Flash.Sub(p, "files"), "系统/" + name);
                x["bytes"] = now.Length;
                using (var h = SHA256.Create()) x["sha256"] = BitConverter.ToString(h.ComputeHash(now)).Replace("-", "").ToLowerInvariant();
                File.WriteAllText(json, new JavaScriptSerializer().Serialize(p));
            }
            return to;
        }

        static byte[] Squeeze(byte[] d, bool pack)
        {
            using (var from = new MemoryStream(d))
            using (var to = new MemoryStream())
            {
                if (pack) using (var z = new System.IO.Compression.GZipStream(to, System.IO.Compression.CompressionMode.Compress, true)) from.CopyTo(z);
                else using (var z = new System.IO.Compression.GZipStream(from, System.IO.Compression.CompressionMode.Decompress)) z.CopyTo(to);
                return to.ToArray();
            }
        }

        static void Card(string package, int number)
        {
            var volumes = Flash.Volumes();
            var system = volumes.First(delegate(Flash.Volume v) { return v.Points.Contains(Path.GetPathRoot(Environment.SystemDirectory)); });
            Expect(Flash.Look(system.Disk, volumes).WhyNot == "电脑的系统在这个盘上", "the disk with the running Windows is refused");
            Expect(Flash.Cards().All(delegate(Disk x) { return x.Removable; }), "only removable disks are in the list of the window");
            long[] n = Flash.Layout(62500000000, 32, true);
            Expect(n[0] == 32 * Flash.GiB && n[0] + n[1] + Flash.WindowsAt <= 62500000000 - Flash.Edge, "C: and D: fit");
            try { Flash.Layout(15 * Flash.GiB, 16, true); Expect(false, "no room for D:"); } catch (Stop) { Expect(true, "no room for D:"); }

            var d = Now(number);
            Expect(d.WhyNot == null, "the virtual disk can be used " + d.WhyNot);
            int last = -1;
            var steps = new List<int>();
            string said = Try(package, d, 16, true, delegate(int s, double p) { if (s != last) steps.Add(s); last = s; });
            Expect(said.StartsWith("written"), "written with D: " + said);
            Expect(steps.SequenceEqual(Enumerable.Range(0, 9)), "all steps in their order");
            Thread.Sleep(3000);
            d = Now(number);
            Expect(d.Partitions == 4 && d.Table == new Guid((string)Flash.Sub(Flash.Package(package), "ids")["disk"]), "four partitions, and the number of the package");
            var c = Flash.Volumes().First(delegate(Flash.Volume v) { return v.Disk == number && v.At == Flash.WindowsAt; });
            var data = Flash.Volumes().First(delegate(Flash.Volume v) { return v.Disk == number && v.At == Flash.WindowsAt + 16 * Flash.GiB; });
            Expect(c.Points.Count == 1 && data.Points.Count == 1, "C: and D: have got letters: " + string.Join(" ", c.Points.Concat(data.Points)));
            if (c.Points.Count == 0 || data.Points.Count == 0) return;
            Expect(new DriveInfo(c.Points[0]).DriveFormat == "NTFS" && new DriveInfo(data.Points[0]).DriveFormat == "exFAT", "NTFS and exFAT");
            Expect(File.ReadAllBytes(c.Points[0] + @"Windows\big.bin").Length == 9000001 && new FileInfo(c.Points[0] + @"Windows\System32\中文\说明.txt").Length == 300, "files are there, also with Chinese names");

            string open = data.Points[0] + "open.txt";
            using (var f = File.Create(open))
            {
                said = Try(package, d, 16, true, null);
                Expect(said.Contains("有程序正在用这张卡") && !Flash.Emptied, "a card in use is refused: " + said);
            }
            Expect(File.Exists(open) && Now(number).Partitions == 4, "and it is as it was");

            string other = Copy(package, "windows.wim", delegate(byte[] x) { x[x.Length / 2] ^= 1; return x; }, false);
            said = Try(other, d, 16, true, null);
            Expect(said.Contains("坏了") && !Flash.Emptied && Now(number).Partitions == 4, "a damaged package is noticed before the card is touched: " + said);
            Directory.Delete(other, true);

            said = Try(package, new Disk { Number = d.Number, Bytes = d.Bytes, Changes = d.Changes + 1, Model = d.Model }, 16, true, null);
            Expect(said.Contains("卡换过了") && Now(number).Partitions == 4, "another card than the chosen one is refused: " + said);

            other = Copy(package, "files.tsv.gz", delegate(byte[] x)                    // another content of every file
            {
                string t = Encoding.UTF8.GetString(Squeeze(x, false));
                return Squeeze(Encoding.UTF8.GetBytes(string.Join("\n", t.TrimEnd('\n').Split('\n').Select(delegate(string l) { return new string('1', 40) + l.Substring(40); }).ToArray()) + "\n"), true);
            }, true);
            said = Try(other, d, 16, true, null);
            Expect(said.Contains("请换一张卡") && Flash.Emptied, "a file that is not what it should be is noticed: " + said);
            Thread.Sleep(1000);
            Expect(Now(number).Partitions == 0, "and the card is empty then");
            Directory.Delete(other, true);

            said = Try(package, Now(number), 16, false, delegate(int s, double p) { if (s == 4) Flash.Stopped = true; });
            Expect(said == "已经停止" && Flash.Emptied, "it can be stopped: " + said);
            Thread.Sleep(1000);
            Expect(Now(number).Partitions == 0, "and the card is empty then");

            said = Try(package, Now(number), 16, false, null);
            Thread.Sleep(1000);
            Expect(said.StartsWith("written") && Now(number).Partitions == 3, "written without D: " + said);
        }
    }
}
