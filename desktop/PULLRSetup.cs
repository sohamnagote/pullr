using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

namespace PullrSetup
{
    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string installScript = Path.Combine(baseDir, "Install-PULLR.ps1");
            if (!File.Exists(installScript))
            {
                MessageBox.Show("Install-PULLR.ps1 was not found next to PULLR-Setup.exe.\n\nExpected: " + installScript,
                    "PULLR Setup Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }

            var confirm = MessageBox.Show(
                "Install PULLR AI Video Clipping Studio to:\n%LOCALAPPDATA%\\Programs\\PULLR\n\n" +
                "Existing databases, API keys, projects, clips, and settings will be preserved.\n" +
                "Desktop and Start Menu shortcuts will be created.",
                "PULLR Setup",
                MessageBoxButtons.OKCancel,
                MessageBoxIcon.Information);

            if (confirm != DialogResult.OK) return 0;

            var psi = new ProcessStartInfo
            {
                FileName = "powershell.exe",
                Arguments = "-NoProfile -ExecutionPolicy Bypass -File \"" + installScript + "\"",
                WorkingDirectory = baseDir,
                UseShellExecute = false,
                CreateNoWindow = false,
            };

            var p = Process.Start(psi);
            p.WaitForExit();
            if (p.ExitCode == 0)
            {
                MessageBox.Show("PULLR has been installed successfully!\n\nYou can now launch PULLR from your Desktop icon.",
                    "PULLR Setup Complete", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            else
            {
                MessageBox.Show("PULLR Setup exited with code " + p.ExitCode + ". Check the installer output for details.",
                    "PULLR Setup Failed", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            return p.ExitCode;
        }
    }
}
