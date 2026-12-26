using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("Continuum")]
[assembly: AssemblyProduct("Continuum")]
[assembly: AssemblyDescription("Continuum 1.3")]
[assembly: AssemblyVersion("1.3.0.0")]
[assembly: AssemblyFileVersion("1.3.0.0")]
[assembly: AssemblyInformationalVersion("1.3.0")]

internal static class Desktop
{
    internal static readonly string Root = Path.GetFullPath(AppDomain.CurrentDomain.BaseDirectory).TrimEnd('\\');
    internal static int Port = 18769;
    internal static string Address { get { return "http://127.0.0.1:" + Port + "/"; } }
    internal static string Workspace
    {
        get
        {
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(Root.ToLowerInvariant())))
                    .Replace("-", "").ToLowerInvariant();
        }
    }

    [DllImport("user32.dll")]
    private static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    [STAThread]
    private static int Main()
    {
        try
        {
            try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch (EntryPointNotFoundException) {}
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
#if VERIFY
            Port = int.Parse(Environment.GetEnvironmentVariable("CONTINUUM_TEST_PORT"));
            if (Port == 18769 || Port <= 1024 || Port >= 65536) throw new Exception("测试端口无效。");
#endif
            string key = @"Local\Continuum-Desktop-" + Workspace;
            bool first;
            using (var signal = new EventWaitHandle(false, EventResetMode.AutoReset, key + "-show"))
            using (var mutex = new Mutex(false, key, out first))
            {
                if (!first) { signal.Set(); return 0; }
                foreach (string name in new [] {"Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll",
                                                "WebView2Loader.dll", @"desktop\live\launch.py"})
                    if (!File.Exists(Path.Combine(Root, name))) throw new Exception("程序缺少 " + name + "。请从完整包恢复。");
                RunWindow(signal);
            }
            return Environment.ExitCode;
        }
        catch (Exception ex) { Error(ex.Message); return 1; }
    }

    private static void RunWindow(EventWaitHandle signal)
    {
        using (var form = new Workbench(signal)) Application.Run(form);
    }

    internal static void Error(string reason)
    {
        Environment.ExitCode = 1;
#if VERIFY
        File.WriteAllText(Path.Combine(Root, "failed.txt"), reason, Encoding.UTF8);
#else
        MessageBox.Show(reason + "\n\n可在程序目录运行 start.cmd --check 诊断，或双击 start.cmd 使用浏览器入口。",
            "Continuum · 无法打开工作台", MessageBoxButtons.OK, MessageBoxIcon.Warning);
#endif
    }

    private static string Python()
    {
        string runtime = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
            @".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe");
        if (File.Exists(runtime)) return runtime;
        foreach (string folder in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
        {
            if (!Regex.IsMatch(folder, @"^[A-Za-z]:\\") ||
                Regex.IsMatch(folder, @"\\(WindowsApps|\.private)(\\|$)", RegexOptions.IgnoreCase)) continue;
            string exe = Path.Combine(folder, "python.exe");
            if (File.Exists(exe)) return exe;
        }
        throw new Exception("未找到可用的本机 Python 3.11 或更高版本。");
    }

    internal static bool Start()
    {
        string args = "-I -B -X utf8 \"" + Path.Combine(Root, @"desktop\live\launch.py") + "\" --desktop";
#if VERIFY
        args += " --isolated-port " + Port;
#endif
        var info = new ProcessStartInfo(Python(), args) {
            WorkingDirectory = Root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        using (var proc = Process.Start(info))
        {
            var output = proc.StandardOutput.ReadToEndAsync();
            var error = proc.StandardError.ReadToEndAsync();
            if (!proc.WaitForExit(45000)) throw new Exception("查看服务启动结果未知，请核对端口后再试。");
            if (proc.ExitCode != 0) throw new Exception(error.Result.Trim());
            string[] lines = output.Result.Trim().Split('\n');
            var meta = Parse(lines[lines.Length-1]);
            if (!Identity(meta) || (int)meta["port"] != Port || !Check())
                throw new Exception("工作区或接口不匹配，未连接。");
            return (bool)meta["started"];
        }
    }

    private static Dictionary<string, object> Parse(string json)
    {
        return new JavaScriptSerializer {MaxJsonLength=4096}.Deserialize<Dictionary<string, object>>(json);
    }

    private static bool Identity(Dictionary<string, object> response)
    {
        return (string)response["workspace"] == Workspace && (string)response["service"] == "Continuum"
            && (int)response["api"] == 13;
    }

    internal static bool Available()
    {
        try { return Check(); }
        catch (Exception) { return false; }
    }

    internal static bool Check()
    {
        var request = (HttpWebRequest)WebRequest.Create(Address + "api/identity");
        request.Proxy = null;
        request.Timeout = request.ReadWriteTimeout = 3000;
        request.AllowAutoRedirect = false;
        using (var reply = (HttpWebResponse)request.GetResponse())
        using (var reader = new StreamReader(reply.GetResponseStream()))
        {
            if (reply.StatusCode != HttpStatusCode.OK || reply.ContentLength < 1 || reply.ContentLength > 4096)
                return false;
            return Identity(Parse(reader.ReadToEnd()));
        }
    }
}

internal sealed partial class Workbench : Form
{
    private readonly WebView2 browser = new WebView2 {Dock=DockStyle.Fill, AllowExternalDrop=false};
    private readonly Label status = new Label {Dock=DockStyle.Bottom, Height=28, TextAlign=ContentAlignment.MiddleLeft,
        Padding=new Padding(12,0,0,0), ForeColor=Color.FromArgb(81,91,110), BackColor=Color.FromArgb(244,246,250)};
    private RegisteredWaitHandle activation;
    private bool started;
    private bool connected;
    private const string Changed = "查看服务已停止或工作区已变化。请关闭窗口，核实原入口后重新打开。";

    internal Workbench(EventWaitHandle signal)
    {
        Text = "Continuum 1.3 · 工作台";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Microsoft YaHei UI", 9);
        AutoScaleMode = AutoScaleMode.Dpi;
        StartPosition = FormStartPosition.CenterScreen;
        Size = new Size(1240, 840);
        MinimumSize = new Size(480, 480);
        BackColor = Color.White;
        Controls.Add(browser);
        Controls.Add(status);
        status.Text = "正在核对本机工作区和查看服务…";
        Shown += async delegate {
            activation = ThreadPool.RegisterWaitForSingleObject(signal, Restore, null, Timeout.Infinite, false);
            try { await Open(); }
            catch (Exception ex) { if (!IsDisposed) { Desktop.Error(ex.Message); Close(); } }
        };
        FormClosed += delegate { if (activation != null) activation.Unregister(null); };
    }

    private void Restore(object ignored, bool timedOut)
    {
        try {
            BeginInvoke((Action)async delegate {
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                Show(); BringToFront(); Activate();
                if (connected && !await Task.Run(() => Desktop.Available()) && !IsDisposed)
                    status.Text = Changed;
#if VERIFY
                File.WriteAllText(Path.Combine(Desktop.Root, "restored.txt"), Handle.ToString());
#endif
            });
        } catch (InvalidOperationException) {}
    }

    private static bool Document(string uri)
    {
        return uri == Desktop.Address || uri.StartsWith(Desktop.Address + "#", StringComparison.Ordinal);
    }

    private async Task Open()
    {
        if (String.IsNullOrEmpty(CoreWebView2Environment.GetAvailableBrowserVersionString()))
            throw new Exception("未检测到 WebView2 Runtime。");
        string profile = Desktop.Root;
        foreach (var name in new [] {"records", "window"}) {
            profile = Path.Combine(profile, name);
            if ((Directory.CreateDirectory(profile).Attributes & FileAttributes.ReparsePoint) != 0)
                throw new Exception("窗口缓存目录不能是链接，请核对工作区。");
        }
        var env = await CoreWebView2Environment.CreateAsync(null, profile);
        if (IsDisposed) return;
        await browser.EnsureCoreWebView2Async(env);
        if (IsDisposed) return;
        var core = browser.CoreWebView2;
        core.Settings.AreHostObjectsAllowed = false;
        core.Settings.IsWebMessageEnabled = false;
        core.Settings.AreDevToolsEnabled = false;
        core.Settings.AreDefaultContextMenusEnabled = false;
        core.Settings.IsPasswordAutosaveEnabled = false;
        core.Settings.IsGeneralAutofillEnabled = false;
        core.NewWindowRequested += (s,e) => { e.Handled = true; };
        core.LaunchingExternalUriScheme += (s,e) => { e.Cancel = true; };
        core.PermissionRequested += (s,e) => { e.State = CoreWebView2PermissionState.Deny; };
        core.DownloadStarting += (s,e) => { e.Cancel = true; };
        core.FrameNavigationStarting += (s,e) => { e.Cancel = true; };
        core.NavigationStarting += (s,e) => {
            if (Document(e.Uri) && !e.IsRedirected) return;
            e.Cancel = true;
            if (!e.IsUserInitiated || e.IsRedirected || !Document(core.Source) ||
                !Regex.IsMatch(e.Uri, @"\Acodex://threads/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\z")) return;
            try { Process.Start(new ProcessStartInfo(e.Uri) {UseShellExecute=true}); }
            catch (Exception) { status.Text = "无法打开 Codex，请检查本机应用。"; }
        };
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
        core.WebResourceRequested += async (s,e) => {
            if (!e.Request.Uri.StartsWith(Desktop.Address, StringComparison.Ordinal)) {
                e.Response = env.CreateWebResourceResponse(null, 403, "Forbidden", "");
                return;
            }
            e.Request.Headers.SetHeader("X-Continuum-Workspace", Desktop.Workspace);
            if (e.ResourceContext != CoreWebView2WebResourceContext.Document &&
                !e.Request.Uri.StartsWith(Desktop.Address + "api/", StringComparison.Ordinal)) return;
            using (var deferral = e.GetDeferral()) {
                if (!await Task.Run(() => Desktop.Available()) && !IsDisposed) {
                    status.Text = Changed;
                    e.Response = env.CreateWebResourceResponse(null, 403, "Wrong workspace", "");
                }
            }
        };
        core.ProcessFailed += (s,e) => { status.Text = "界面进程异常。请重新打开窗口，核实任务状态后继续。"; };
        started = await Task.Run(() => Desktop.Start());
        if (IsDisposed) return;
        connected = true;
        status.Text = (started ? "本机查看服务已启动" : "已复用本机查看服务") +
            "   ·   服务可能被其他窗口使用，关闭窗口会保留服务和任务。";
#if VERIFY
        await Verify(core);
#else
        core.Navigate(Desktop.Address);
#endif
    }
}
