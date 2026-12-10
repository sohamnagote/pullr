using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

namespace KlypStudioSetup
{
    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string installScript = Path.Combine(baseDir, "Install-KLYP-STUDIO.ps1");
            if (!File.Exists(installScript))
            {
                MessageBox.Show("Install-KLYP-STUDIO.ps1 was not found next to KLYP-STUDIO-Setup.exe.\n\nExpected: " + installScript,
                    "KLYP STUDIO Setup Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }

            var confirm = MessageBox.Show(
                "Install KLYP STUDIO — AI Video Clipping Studio to:\n%LOCALAPPDATA%\\Programs\\KLYP STUDIO\n\n" +
                "Existing databases, API keys, projects, clips, and settings will be preserved.\n" +
                "Desktop and Start Menu shortcuts will be created.",
                "KLYP STUDIO Setup",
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
                MessageBox.Show("KLYP STUDIO has been installed successfully!\n\nYou can now launch KLYP STUDIO from your Desktop icon.",
                    "KLYP STUDIO Setup Complete", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            else
            {
                MessageBox.Show("KLYP STUDIO Setup exited with code " + p.ExitCode + ". Check the installer output for details.",
                    "KLYP STUDIO Setup Failed", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            return p.ExitCode;
        }
    }
}
