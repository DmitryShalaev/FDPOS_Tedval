using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("DPOS350P Studio")]
[assembly: AssemblyProduct("DPOS350P Studio")]
[assembly: AssemblyDescription("Осциллограф и анализатор Боде")]
[assembly: AssemblyVersion("1.2.3.0")]

internal static class Studio
{
    const string Page = "DPOS350P_Studio.html";

    // Chromium needs a file URL for the local page to request WebUSB.
    // Keep one copy per user and publish it atomically.
    internal static Uri Extract(string directory)
    {
        Directory.CreateDirectory(directory);
        string path = Path.Combine(directory, Page);
        byte[] html;
        using (var stream = typeof(Studio).Assembly.GetManifestResourceStream(Page))
        using (var reader = new BinaryReader(stream))
            html = reader.ReadBytes(checked((int)stream.Length));

        var target = new FileInfo(path);
        if (target.Exists && target.Length == html.Length && html.SequenceEqual(File.ReadAllBytes(path)))
            return new Uri(path);

        string temp = Path.Combine(directory, Path.GetRandomFileName());
        var output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        try
        {
            using (output) output.Write(html, 0, html.Length);
            if (File.Exists(path)) File.Replace(temp, path, null);
            else File.Move(temp, path);
            temp = null;
        }
        catch (IOException)
        {
            // A second launch may have just published the same build.
            if (!File.Exists(path) || !html.SequenceEqual(File.ReadAllBytes(path))) throw;
        }
        finally
        {
            if (temp != null) File.Delete(temp);
        }
        return new Uri(path);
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
