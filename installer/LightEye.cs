// This launcher uses .NET Framework supplied with Windows. No embedded runtime.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("LightEye")]
[assembly: AssemblyProduct("LightEye")]
[assembly: AssemblyCompany("LightEye contributors")]
[assembly: AssemblyVersion("APP_QUAD_VERSION")]
[assembly: AssemblyFileVersion("APP_QUAD_VERSION")]

static class LightEyeLauncher {
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;

    static IEnumerable<string> Interpreters() {
        string selected = Environment.GetEnvironmentVariable("LIGHTEYE_PYTHON");
        if (!String.IsNullOrWhiteSpace(selected)) {
            yield return selected;
            yield break;
        }
        foreach (string basePath in new[] {
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles) }) {
            yield return Path.Combine(basePath, "Programs", "Python", "Python313", "python.exe");
            yield return Path.Combine(basePath, "Python313", "python.exe");
        }
        foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')) {
            string path = dir.Trim().Trim('"');
            if (Path.IsPathRooted(path) && path.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) < 0)
                yield return Path.Combine(path, "python.exe");
        }
        yield return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "py.exe");
    }

    // Quote each argument separately according to the Windows argv rules.
    static string Quote(string value) {
        StringBuilder result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char ch in value) {
            if (ch == '\\') { ++slashes; continue; }
            result.Append('\\', ch == '"' ? 2 * slashes + 1 : slashes);
            slashes = 0;
            result.Append(ch);
        }
        return result.Append('\\', 2 * slashes).Append('"').ToString();
    }

    [STAThread]
    static int Main(string[] args) {
        string error = "LightEye needs 64-bit Python 3.13. Install it from python.org and add it to PATH, "
            + "or set LIGHTEYE_PYTHON to the full path of python.exe.\n"
            + "请安装 64 位 Python 3.13，或设置 LIGHTEYE_PYTHON 指向 python.exe。";
        try {
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string python in Interpreters()) {
                if (!File.Exists(python) || !seen.Add(python)) continue;
                bool launcher = String.Equals(Path.GetFileName(python), "py.exe", StringComparison.OrdinalIgnoreCase);
                string command = (launcher ? "-3.13 " : "") + "-I -B -X utf8 "
                    + Quote(Path.Combine(Root, "installer", "bootstrap.py"));
                foreach (string arg in args) command += " " + Quote(arg);
                var info = new ProcessStartInfo(python, command);
                info.WorkingDirectory = Root;
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                using (var p = Process.Start(info)) {
                    p.WaitForExit();
                    int code = p.ExitCode;
                    if (code == 87 || (launcher && code == 103)) continue;
                    if (code == 0 || code == 2) return code;
                    error = "LightEye exited with code " + code + ". See installer\\FirstRun.txt.";
                    break;
                }
            }
        } catch (Exception e) {
            error = e.Message;
        }
        if (Environment.GetEnvironmentVariable("LIGHTEYE_NO_DOWNLOAD") != "1")
            MessageBox.Show(error, "LightEye", MessageBoxButtons.OK, MessageBoxIcon.Error);
        return 1;
    }
}
