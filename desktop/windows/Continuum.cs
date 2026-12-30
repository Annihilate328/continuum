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

[assembly: AssemblyTitle("Continuum 1.5 试用版")]
[assembly: AssemblyProduct("Continuum Trial")]
[assembly: AssemblyDescription("Continuum 1.5 试用版")]
[assembly: AssemblyVersion("1.5.0.0")]
[assembly: AssemblyFileVersion("1.5.0.0")]
[assembly: AssemblyInformationalVersion("1.5.0-trial")]

internal static class Desktop
{
    internal static readonly string Root = Path.GetFullPath(AppDomain.CurrentDomain.BaseDirectory).TrimEnd('\\');
    internal const int TrialPort = 18776;
    internal static int Port = TrialPort;
    internal static bool Demo;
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

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string id);

    internal static bool IsTestPort(int port)
    {
        return port > 1024 && port <= 65535 && port != TrialPort && port != 18769 && port != 18775;
    }

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch (EntryPointNotFoundException) {}
            Marshal.ThrowExceptionForHR(SetCurrentProcessExplicitAppUserModelID("Continuum.Trial.1.5.R4"));
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            if (args.Length != 0)
            {
                int port;
                if (args.Length != 2 || args[0] != "--demo" || !int.TryParse(args[1], out port)
                    || !IsTestPort(port))
                    throw new Exception("演示参数无效。");
                byte[] expected = Encoding.UTF8.GetBytes(Root);
                foreach (string marker in new [] {".desktop-probe", ".continuum-demo"})
                {
                    string file = Path.Combine(Root, marker);
                    if (!File.Exists(file) || !BytesEqual(File.ReadAllBytes(file), expected))
                        throw new Exception("演示目录标记不匹配。");
                }
                string ledger = Path.Combine(Root, @"records\live\control.db");
                if (!File.Exists(ledger) || File.Exists(Path.Combine(Root, @"records\live\access.json")))
                    throw new Exception("演示需要独立记录库，且不能有执行配置。");
                Port = port;
                Demo = true;
            }
#if VERIFY
            if (!Demo)
            {
                Port = int.Parse(Environment.GetEnvironmentVariable("CONTINUUM_TEST_PORT"));
                if (!IsTestPort(Port)) throw new Exception("测试端口无效。");
            }
#endif
            string key = @"Local\Continuum-Trial-1.5-R4-" + Workspace + (Demo ? "-demo-" + Port : "");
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

    private static bool BytesEqual(byte[] a, byte[] b)
    {
        if (a.Length != b.Length) return false;
        for (int i=0; i<a.Length; i++) if (a[i] != b[i]) return false;
        return true;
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
        MessageBox.Show(reason + "\n\n可在程序目录运行 start.cmd --check 诊断。",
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
        if (Demo) args += " --isolated-port " + Port;
#if VERIFY
        else args += " --isolated-port " + Port;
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
            && (int)response["api"] == 15 && (string)response["version"] == "1.5";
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
    private FormWindowState lastState = FormWindowState.Maximized;
    private const string Changed = "查看服务已停止或工作区已变化。请关闭窗口，核实原入口后重新打开。";

    internal Workbench(EventWaitHandle signal)
    {
        Text = "Continuum 1.5 试用版 · R4 · " + (Desktop.Demo ? "演示工作台" : "工作台");
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Microsoft YaHei UI", 9);
        AutoScaleMode = AutoScaleMode.Dpi;
        StartPosition = FormStartPosition.CenterScreen;
        Size = new Size(1240, 840);
        MinimumSize = new Size(480, 480);
        Resize += delegate { if (WindowState != FormWindowState.Minimized) lastState = WindowState; };
        WindowState = FormWindowState.Maximized;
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
                if (WindowState == FormWindowState.Minimized) WindowState = lastState;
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

#if VERIFY
    private async Task VerifyLanding(CoreWebView2 core)
    {
        core.Navigate(Desktop.Address);
        string ready = "false";
        for (int i=0; i<150; i++)
        {
            await Task.Delay(120);
            if (!Document(core.Source)) continue;
            ready = await core.ExecuteScriptAsync(
                "document.querySelector('#title')?.textContent.trim() === '运行总览' && " +
                "Array.from(document.querySelectorAll('#opsNav button'), b => b.dataset.page).join(',') === " +
                "'monitor,alerts' && !!document.querySelector('#home[data-page=home]') && " +
                "Array.from(document.querySelectorAll('#pages button'), b => b.dataset.page).join(',') === " +
                "'overview,task,run,versions,settings' && " +
                "!!document.querySelector('#opsRoom[data-page=monitor] .op-kpi[data-page=agents]')?.offsetWidth && " +
                "location.hash === '#monitor'");
            if (ready == "true") break;
        }
        if (ready != "true") throw new Exception("运行总览未载入。");
        foreach (double zoom in new double[] {1.0, 1.25, 1.5})
        {
            browser.ZoomFactor = zoom;
            await Task.Delay(200);
            string ok = await core.ExecuteScriptAsync(
                "document.documentElement.scrollWidth <= innerWidth + 1 && " +
                "document.querySelector('#title')?.textContent.trim() === '运行总览'");
            if (ok != "true") throw new Exception("缩放检查失败 " + zoom);
        }
        if (Document(Desktop.Address+"api/observe") || Document("file:///") ||
            Document("javascript:void(0)")) throw new Exception("导航边界异常。");
        var blocked = new TaskCompletionSource<bool>();
        core.NavigationStarting += (s,e) => { if (e.Uri.Contains("invalid.invalid")) blocked.TrySetResult(e.Cancel); };
        core.Navigate("https://invalid.invalid/");
        if (await Task.WhenAny(blocked.Task, Task.Delay(2500)) != blocked.Task || !blocked.Task.Result)
            throw new Exception("未拒绝外部导航。");
        WindowState = FormWindowState.Minimized;
        File.WriteAllText(Path.Combine(Desktop.Root, "ready.txt"), Handle.ToString() + "|" +
            (started?"started":"reused") + "|" + Process.GetCurrentProcess().WorkingSet64.ToString());
        for (int i=0; i<200; ++i)
        {
            await Task.Delay(100);
            if (File.Exists(Path.Combine(Desktop.Root, "exit.txt"))) { Close(); return; }
        }
        throw new Exception("测试等待超时。");
    }
#endif

    private async Task Open()
    {
        if (String.IsNullOrEmpty(CoreWebView2Environment.GetAvailableBrowserVersionString()))
            throw new Exception("未检测到 WebView2 Runtime。");
        if (!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("WEBVIEW2_USER_DATA_FOLDER")))
            throw new Exception("检测到外部窗口缓存设置，无法确认试用版缓存隔离。");
        // Validate the installed slot and its records before creating any cache.
        started = await Task.Run(() => Desktop.Start());
        if (IsDisposed) return;
        string profile = String.Equals(Path.GetFileName(Desktop.Root), "Continuum.app", StringComparison.OrdinalIgnoreCase)
            ? Path.GetDirectoryName(Desktop.Root) : Desktop.Root;
        foreach (var name in new [] {"records", "window", "Trial-1.5-R4"}) {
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
            if (Desktop.Demo || !e.IsUserInitiated || e.IsRedirected || !Document(core.Source) ||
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
        connected = true;
        status.Text = (started ? "本机查看服务已启动" : "已复用本机查看服务") +
            "   ·   服务可能被其他窗口使用，关闭窗口会保留服务和任务。";
#if VERIFY
        if (Desktop.Demo) await VerifyLanding(core);
        else await Verify(core);
#else
        core.Navigate(Desktop.Address);
#endif
    }
}
