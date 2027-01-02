// 설치 시험(test_installer.py)에 쓰는 가짜 앱. NoseOut과 같은 방법으로 설정 폴더를 잠그고 엔진을 띄운다.
// Windows에 든 csc.exe(C# 5)로 만든다.
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

class FakeApp : Form
{
    static bool stubborn;

    // MessageBox.Show는 화면이 없는 세션에서 창을 띄우지 않고 오류를 낸다.
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr owner, string text, string title, uint kind);

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == 0x11) { m.Result = (IntPtr)(stubborn ? 0 : 1); return; }      // WM_QUERYENDSESSION
        if (m.Msg == 0x16)                                                          // WM_ENDSESSION
        {
            if (m.WParam != IntPtr.Zero && !stubborn) Application.Exit();
            return;
        }
        base.WndProc(ref m);
    }

    static void Main(string[] args)
    {
        string exe = Process.GetCurrentProcess().MainModule.FileName;
        string name = Path.GetFileNameWithoutExtension(exe);
        if (name == "llama-server" || name == "ffmpeg") { Thread.Sleep(Timeout.Infinite); return; }

        stubborn = Array.IndexOf(args, "--stubborn") >= 0;
        string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), name);
        Directory.CreateDirectory(data);
        string path = Path.Combine(data, "app.lock");
        // Qt의 QLockFile처럼 읽기만 허용하고 열어 둔다.
        FileStream file;
        try { file = new FileStream(path, FileMode.Create, FileAccess.ReadWrite, FileShare.Read); }
        catch (IOException) { MessageBoxW(IntPtr.Zero, "already running", name + " notice", 0); return; }      // 두 번째로 켰다
        string engine = Path.Combine(Path.GetDirectoryName(exe), "vendor", "llama", "llama-server.exe");
        Process child = Process.Start(new ProcessStartInfo(engine) { UseShellExecute = false, CreateNoWindow = true });
        using (file)
        {
            byte[] text = Encoding.ASCII.GetBytes(Process.GetCurrentProcess().Id + "\n" + name + "\n");
            file.Write(text, 0, text.Length);
            file.Flush(true);
            FakeApp window = new FakeApp();
            IntPtr handle = window.Handle;      // 보이지 않는 창만 만든다
            Application.Run();
            GC.KeepAlive(window);
        }
        // 그 순간 다른 프로그램이 읽고 있으면 못 지운다. QLockFile도 그때는 그대로 두고 끝난다.
        try { File.Delete(path); } catch (IOException) { }
        if (Array.IndexOf(args, "--leave-engine") < 0) child.Kill();
        File.WriteAllText(Path.Combine(data, "closed-by-itself.txt"), "ok");
    }
}
