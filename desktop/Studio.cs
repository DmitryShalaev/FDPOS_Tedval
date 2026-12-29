using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("DPOS350P Studio")]
[assembly: AssemblyProduct("DPOS350P Studio")]
[assembly: AssemblyDescription("Осциллограф, сегменты FPGA, ШИМ, вольтметр и анализатор Боде")]
[assembly: AssemblyVersion("1.6.0.0")]

internal static class Studio
{
    const string Page = "DPOS350P_Studio.html";

    // Chromium needs a file URL for the local page to request WebUSB.
    // Keep one copy per distinct page. The browser may not open it until
    // after a second, different launcher has finished extracting its copy.
    internal static Uri Extract(string directory)
    {
        byte[] html;
        using (var stream = typeof(Studio).Assembly.GetManifestResourceStream(Page))
        using (var reader = new BinaryReader(stream))
            html = reader.ReadBytes(checked((int)stream.Length));

        using (var hash = SHA256.Create())
            directory = Path.Combine(Path.GetFullPath(directory),
                                     BitConverter.ToString(hash.ComputeHash(html), 0, 10).Replace("-", ""));
        Directory.CreateDirectory(directory);
        string path = Path.Combine(directory, Page);
        // A literal "%20" in a Windows profile name is not an encoded
        // space. Escape it before parsing, including in redirected profiles.
        string url = path.Replace('\\', '/').Replace("%", "%25").Replace("#", "%23");
        Uri page = new Uri(url.StartsWith("//", StringComparison.Ordinal)
                           ? "file:" + url : "file:///" + url);
        // A concurrent first launch can win the rename, or Windows can
        // briefly deny access to a page being replaced. Retry the entire
        // check, including the read itself. Never replace a file that
        // appeared after we saw an empty destination.
        for (int attempt = 0; ; ++attempt)
        {
            try
            {
                // Concurrent ReplaceFile calls can leave an orphaned ~RF*.TMP.
                // One launcher checks and repairs a given page at a time.
                using (var gate = new Mutex(false, @"Local\DPOS350P_Studio_" + Path.GetFileName(directory)))
                {
                    try
                    {
                        if (!gate.WaitOne(250)) throw new IOException("Кэш Studio занят.");
                    }
                    catch (AbandonedMutexException) { } // We own the mutex. Recheck the page.
                    try { Publish(directory, path, html); }
                    finally { gate.ReleaseMutex(); }
                }
                return page;
            }
            catch (IOException)
            {
                if (attempt == 7) throw;
                Thread.Sleep(10 << attempt);
            }
        }
    }

    static void Publish(string directory, string path, byte[] html)
    {
        bool repair = File.Exists(path);
        if (repair)
        {
            using (var input = new FileStream(path, FileMode.Open, FileAccess.Read,
                                               FileShare.Read | FileShare.Delete))
            using (var reader = new BinaryReader(input))
                if (input.Length == html.Length && html.SequenceEqual(reader.ReadBytes(html.Length)))
                    return;
        }

        string temp = Path.Combine(directory, Path.GetRandomFileName());
        var output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        try
        {
            using (output) output.Write(html, 0, html.Length);
            if (repair) File.Replace(temp, path, null);
            else File.Move(temp, path);
            temp = null;
        }
        finally
        {
            if (temp != null) File.Delete(temp);
        }
    }

    [STAThread]
    static int Main()
    {
        try
        {
            var roots = new[] {
                Environment.SpecialFolder.ProgramFilesX86,
                Environment.SpecialFolder.ProgramFiles,
                Environment.SpecialFolder.LocalApplicationData
            };
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (String.IsNullOrEmpty(local)) throw new IOException("Недоступен каталог LocalAppData.");
            Uri page = Extract(Path.Combine(local, "DPOS350P", "Studio"));

            // Use known installation paths only. Keep the browser sandbox,
            // profile and device permission prompts intact.
            string error = "Установите Microsoft Edge или Google Chrome либо откройте файл в браузере с WebUSB.";
            foreach (string exe in new[] { @"Microsoft\Edge\Application\msedge.exe", @"Google\Chrome\Application\chrome.exe" })
            foreach (var root in roots)
            {
                string folder = Environment.GetFolderPath(root);
                if (String.IsNullOrEmpty(folder)) continue;
                string browser = Path.Combine(folder, exe);
                if (!File.Exists(browser)) continue;
                var start = new ProcessStartInfo(browser, "--app=\"" + page.AbsoluteUri + "\" --window-size=1280,820") {
                    UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(browser)
                };
                try
                {
                    using (Process.Start(start)) return 0;
                }
                catch (Win32Exception ex) { error = ex.Message; }
            }
            throw new IOException(error + "\n\n" + page.LocalPath);
        }
        catch (Exception ex)
        {
            MessageBox.Show(ex.Message, "DPOS350P Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
