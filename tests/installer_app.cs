// 설치 시험(test_installer.py)에 쓰는 가짜 앱. NoseOut과 같은 방법으로 설정 폴더를 잠그고 엔진을 띄운다.
// Windows에 든 csc.exe(C# 5)로 만든다.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Windows.Forms;

class FakeApp : Form
{
    static bool stubborn;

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
        string engine = Path.Combine(Path.GetDirectoryName(exe), "vendor", "llama", "llama-server.exe");
        Process child = Process.Start(new ProcessStartInfo(engine) { UseShellExecute = false, CreateNoWindow = true });
        string path = Path.Combine(data, "app.lock");
        // Qt의 QLockFile처럼 읽기만 허용하고 열어 둔다.
        using (FileStream file = new FileStream(path, FileMode.Create, FileAccess.ReadWrite, FileShare.Read))
        {
            byte[] text = Encoding.ASCII.GetBytes(Process.GetCurrentProcess().Id + "\n" + name + "\n");
            file.Write(text, 0, text.Length);
            file.Flush(true);
            FakeApp window = new FakeApp();
            IntPtr handle = window.Handle;      // 보이지 않는 창만 만든다
            Application.Run();
            GC.KeepAlive(window);
        }
        File.Delete(path);
        if (Array.IndexOf(args, "--leave-engine") < 0) child.Kill();
        File.WriteAllText(Path.Combine(data, "closed-by-itself.txt"), "ok");
    }
}
