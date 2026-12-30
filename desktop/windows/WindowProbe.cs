// Included only by verify_desktop.py, never in the delivered executable.
using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

internal sealed partial class Workbench
{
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
        await VerifyFrame(core, "document.querySelector('#title')?.textContent.trim() === '运行总览'");
    }

    private async Task Verify(CoreWebView2 core)
    {
        if (WindowState != FormWindowState.Maximized) throw new Exception("Window did not start maximized.");
        string route = Environment.GetEnvironmentVariable("CONTINUUM_TEST_ROUTE");
        if (!Desktop.IsTestPort(Desktop.Port) || !route.StartsWith("#task?")) throw new Exception("错误的测试目标。");
        core.Navigate(Desktop.Address + route);
        string view = "";
        for (int i=0; i<100; ++i) {
            await Task.Delay(120);
            if (!Document(core.Source)) continue;
            view = await core.ExecuteScriptAsync("document.getElementById('detail')?.innerText || ''");
            if (view.Contains("中文验收") && view.Contains("上下文与交接")) break;
        }
        if (!view.Contains("中文验收") || !view.Contains("上下文与交接"))
            throw new Exception("详情未载入 " + view);
        await VerifyFrame(core, "document.getElementById('detail').innerText.includes('中文验收')");
    }

    private async Task VerifyFrame(CoreWebView2 core, string visible)
    {
        foreach (double zoom in new double[] {1.0, 1.25, 1.5}) {
            browser.ZoomFactor = zoom;
            await Task.Delay(200);
            string ok = await core.ExecuteScriptAsync("document.documentElement.scrollWidth <= innerWidth + 1 && " + visible);
            if (ok != "true") throw new Exception("缩放检查失败 " + zoom);
        }
        if (Document(Desktop.Address+"api/observe") || Document(Desktop.Address.TrimEnd('/')+".example/") ||
            Document("file:///") || Document("javascript:void(0)")) throw new Exception("导航边界异常。");
        var blocked = new TaskCompletionSource<bool>();
        core.NavigationStarting += (s,e) => { if (e.Uri.Contains("invalid.invalid")) blocked.TrySetResult(e.Cancel); };
        core.Navigate("https://invalid.invalid/");
        if (await Task.WhenAny(blocked.Task, Task.Delay(2500)) != blocked.Task || !blocked.Task.Result)
            throw new Exception("未拒绝外部导航。");
        WindowState = FormWindowState.Minimized;
        File.WriteAllText(Path.Combine(Desktop.Root, "ready.txt"), Handle.ToString() + "|" +
            (started?"started":"reused") + "|" + Process.GetCurrentProcess().WorkingSet64.ToString());
        for (int i=0; i<200; ++i) {
            await Task.Delay(100);
            if (File.Exists(Path.Combine(Desktop.Root, "exit.txt"))) { Close(); return; }
        }
        throw new Exception("测试等待超时。");
    }
}
