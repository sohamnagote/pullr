using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace PullrDesktop
{
    static class Program
    {
        private static string _installDir;
        private static string _appRoot;
        private static string _dataRoot;
        private static string _dataDir;
        private static string _logDir;
        private static string _pidFile;
        private static string _lockFile;
        private static string _envFile;
        private static string _storageFile;
        private static string _browserProfileDir;
        private static string _launcherLog;
        private static string _backendLog;
        private static string _backendErrLog;

        private static Process _backendProc;
        private static Process _browserProc;
        private static NotifyIcon _trayIcon;
        private static int _activePort = 8765;
        private static string _controlToken = "";
        private static volatile bool _shuttingDown = false;
        private static readonly object _logLock = new object();

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        [STAThread]
        static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool headless = false;
            bool quitMode = false;
            bool strictPort = false;
            int requestedPort = 8765;

            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i].Trim().ToLowerInvariant();
                if (a == "--headless" || a == "--no-window") headless = true;
                else if (a == "--quit" || a == "--stop") quitMode = true;
                else if (a == "--strict-port") strictPort = true;
                else if (a == "--port" && i + 1 < args.Length)
                {
                    int p;
                    if (int.TryParse(args[++i], out p) && p > 1024 && p < 65535) requestedPort = p;
                }
            }

            string envPort = Environment.GetEnvironmentVariable("PULLR_PORT") ?? Environment.GetEnvironmentVariable("PEAKCUT_PORT");
            if (!string.IsNullOrEmpty(envPort))
            {
                int ep;
                if (int.TryParse(envPort.Trim(), out ep) && ep > 1024 && ep < 65535) requestedPort = ep;
            }
            if (Environment.GetEnvironmentVariable("PULLR_STRICT_PORT") == "1") strictPort = true;

            ResolvePaths();
            Directory.CreateDirectory(_dataDir);
            Directory.CreateDirectory(_logDir);

            if (quitMode)
            {
                return HandleQuitCommand();
            }

            Log("INFO", "==================================================");
            Log("INFO", "PULLR Desktop Launcher starting (InstallDir=" + _installDir + ")");

            // Check if PULLR is already running and healthy
            int existingPort;
            int existingPid;
            string existingToken;
            if (TryGetRunningPullr(out existingPort, out existingPid, out existingToken))
            {
                Log("INFO", "Existing PULLR backend detected on 127.0.0.1:" + existingPort + " (PID=" + existingPid + "). Reusing instance.");
                if (!headless)
                {
                    if (!FocusExistingWindow())
                    {
                        LaunchAppWindow("http://127.0.0.1:" + existingPort + "/app/videos");
                    }
                }
                return 0;
            }

            CleanStaleLockAndPid();

            bool createdNew = false;
            using (var mutex = new Mutex(true, @"Local\PULLR_Desktop_Launcher_Startup", out createdNew))
            {
                if (!createdNew)
                {
                    // Another launcher instance is currently starting up; wait briefly and attach
                    for (int w = 0; w < 20; w++)
                    {
                        Thread.Sleep(400);
                        if (TryGetRunningPullr(out existingPort, out existingPid, out existingToken))
                        {
                            if (!headless && !FocusExistingWindow())
                                LaunchAppWindow("http://127.0.0.1:" + existingPort + "/app/videos");
                            return 0;
                        }
                    }
                }

                string pythonExe;
                string sitePackages;
                if (!FindPythonRuntime(out pythonExe, out sitePackages))
                {
                    string msg = "PULLR Python runtime could not be found in:\n" + _installDir + "\n\nPlease reinstall PULLR using Install-PULLR.ps1 or PULLR-Setup.exe.";
                    Log("ERROR", msg.Replace("\n", " "));
                    if (!headless) MessageBox.Show(msg, "PULLR Startup Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }

                string ffmpegDir = FindFfmpegDir();
                if (string.IsNullOrEmpty(ffmpegDir))
                {
                    Log("WARN", "FFmpeg executable was not found during preflight. Video rendering will require FFmpeg.");
                }
                else
                {
                    Log("INFO", "Using FFmpeg from: " + ffmpegDir);
                }

                int port;
                if (!SelectAvailablePort(requestedPort, strictPort, out port))
                {
                    string msg = "Port " + requestedPort + " is already in use by another application, and no free local port was available.\n\nClose the conflicting program or set PULLR_PORT to a free port.";
                    Log("ERROR", msg.Replace("\n", " "));
                    if (!headless) MessageBox.Show(msg, "PULLR Port Conflict", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }
                _activePort = port;
                _controlToken = Guid.NewGuid().ToString("N");

                if (!StartBackend(pythonExe, sitePackages, ffmpegDir, port, _controlToken))
                {
                    string errTail = ReadLogTail(_backendErrLog, 18);
                    string msg = "PULLR backend failed to start on 127.0.0.1:" + port + ".\n\nCheck logs at:\n" + _backendErrLog +
                                 (string.IsNullOrEmpty(errTail) ? "" : "\n\nDetails:\n" + errTail);
                    Log("ERROR", "Backend startup failed on port " + port);
                    if (!headless) MessageBox.Show(msg, "PULLR Startup Failed", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    ShutdownGracefully();
                    return 1;
                }

                WriteLockAndPid(_backendProc.Id, port, _controlToken);
                Log("INFO", "Backend ready on http://127.0.0.1:" + port + " (PID=" + _backendProc.Id + ")");

                SetupTrayIcon();

                if (!headless)
                {
                    string appUrl = "http://127.0.0.1:" + port + "/app/videos";
                    if (!LaunchAppWindow(appUrl))
                    {
                        Log("WARN", "Dedicated Chromium/Edge app window unavailable; opening default browser.");
                        Process.Start(new ProcessStartInfo(appUrl) { UseShellExecute = true });
                    }
                    else
                    {
                        Log("INFO", "Frontend loaded in dedicated PULLR window.");
                    }
                }
            }

            // Run message loop for tray icon & window lifecycle monitoring
            var timer = new System.Windows.Forms.Timer { Interval = 1000 };
            timer.Tick += (s, e) =>
            {
                if (_shuttingDown) return;

                if (_backendProc != null && _backendProc.HasExited)
                {
                    int code = _backendProc.ExitCode;
                    _shuttingDown = true;
                    timer.Stop();
                    CleanupFiles();
                    if (_trayIcon != null) _trayIcon.Visible = false;
                    if (code != 0 && code != 15 && code != -1073741510)
                    {
                        Log("ERROR", "Backend process exited unexpectedly with code " + code);
                        if (!headless)
                        {
                            MessageBox.Show("PULLR backend stopped unexpectedly (exit code " + code + "). Check logs at:\n" + _backendErrLog,
                                "PULLR Stopped", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                        }
                    }
                    else
                    {
                        Log("INFO", "Backend process exited cleanly (code " + code + ").");
                    }
                    Application.Exit();
                    return;
                }

                if (!headless && _browserProc != null && _browserProc.HasExited)
                {
                    Log("INFO", "PULLR application window closed by user.");
                    timer.Stop();
                    ShutdownAndExit();
                }
            };
            timer.Start();

            Application.Run();
            return 0;
        }

        private static void ResolvePaths()
        {
            _installDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string appCandidate = Path.Combine(_installDir, "application");
            if (Directory.Exists(Path.Combine(appCandidate, "studio")))
                _appRoot = appCandidate;
            else
                _appRoot = _installDir;

            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            _dataRoot = Path.Combine(localAppData, "PULLR");
            _dataDir = Path.Combine(_dataRoot, "data");
            _logDir = Path.Combine(_dataRoot, "logs");
            _pidFile = Path.Combine(_dataRoot, "pullr.pid");
            _lockFile = Path.Combine(_dataRoot, "pullr.lock.json");
            _envFile = Path.Combine(_dataRoot, ".env");
            _storageFile = Path.Combine(_dataRoot, "storage.json");
            _browserProfileDir = Path.Combine(_dataRoot, "browser-profile");
            _launcherLog = Path.Combine(_logDir, "launcher.log");
            _backendLog = Path.Combine(_logDir, "backend.log");
            _backendErrLog = Path.Combine(_logDir, "backend_error.log");
        }

        private static void Log(string level, string message)
        {
            try
            {
                lock (_logLock)
                {
                    string line = "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] [" + level + "] " + message + Environment.NewLine;
                    File.AppendAllText(_launcherLog, line, Encoding.UTF8);
                }
            }
            catch { }
        }

        private static bool FindPythonRuntime(out string pythonExe, out string sitePackages)
        {
            pythonExe = null;
            sitePackages = "";

            string[] candidates = new string[]
            {
                Path.Combine(_installDir, @"runtime\python\pythonw.exe"),
                Path.Combine(_installDir, @"runtime\python\python.exe"),
                Path.Combine(_installDir, @".venv\Scripts\pythonw.exe"),
                Path.Combine(_installDir, @".venv\Scripts\python.exe"),
                Path.Combine(_appRoot, @".venv\Scripts\pythonw.exe"),
                Path.Combine(_appRoot, @".venv\Scripts\python.exe"),
            };

            foreach (string c in candidates)
            {
                if (File.Exists(c))
                {
                    pythonExe = c;
                    break;
                }
            }

            if (string.IsNullOrEmpty(pythonExe)) return false;

            string sp = Path.Combine(_installDir, @"runtime\site-packages");
            if (Directory.Exists(sp)) sitePackages = sp;

            return true;
        }

        private static string FindFfmpegDir()
        {
            string[] candidates = new string[]
            {
                Path.Combine(_installDir, @"runtime\ffmpeg"),
                Path.Combine(_appRoot, @"ffmpeg\bin"),
                Path.Combine(_appRoot, @"bin"),
                Path.Combine(_installDir, @"tools"),
                @"C:\ffmpeg\bin",
            };

            foreach (string c in candidates)
            {
                if (File.Exists(Path.Combine(c, "ffmpeg.exe")) && File.Exists(Path.Combine(c, "ffprobe.exe")))
                    return c;
            }

            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string seg in pathEnv.Split(';'))
            {
                string d = seg.Trim();
                if (!string.IsNullOrEmpty(d) && File.Exists(Path.Combine(d, "ffmpeg.exe")))
                    return d;
            }

            string wingetPkgs = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Microsoft\WinGet\Packages");
            if (Directory.Exists(wingetPkgs))
            {
                foreach (string pkg in Directory.GetDirectories(wingetPkgs, "*FFmpeg*"))
                {
                    string b1 = Path.Combine(pkg, "bin");
                    if (File.Exists(Path.Combine(b1, "ffmpeg.exe"))) return b1;
                    foreach (string sub in Directory.GetDirectories(pkg))
                    {
                        string b2 = Path.Combine(sub, "bin");
                        if (File.Exists(Path.Combine(b2, "ffmpeg.exe"))) return b2;
                    }
                }
            }
            return "";
        }

        private static bool IsPortFree(int port)
        {
            TcpListener listener = null;
            try
            {
                listener = new TcpListener(IPAddress.Loopback, port);
                listener.Start();
                return true;
            }
            catch
            {
                return false;
            }
            finally
            {
                if (listener != null)
                {
                    try { listener.Stop(); } catch { }
                }
            }
        }

        private static bool SelectAvailablePort(int preferred, bool strict, out int chosenPort)
        {
            if (IsPortFree(preferred))
            {
                chosenPort = preferred;
                return true;
            }

            Log("WARN", "Preferred port 127.0.0.1:" + preferred + " is already occupied by another process.");
            if (strict)
            {
                chosenPort = 0;
                return false;
            }

            for (int p = preferred + 1; p <= preferred + 50; p++)
            {
                if (IsPortFree(p))
                {
                    Log("INFO", "Selected free fallback port 127.0.0.1:" + p);
                    chosenPort = p;
                    return true;
                }
            }

            chosenPort = 0;
            return false;
        }

        private static bool TryGetRunningPullr(out int port, out int pid, out string token)
        {
            port = 8765;
            pid = 0;
            token = "";

            if (File.Exists(_lockFile))
            {
                try
                {
                    string json = File.ReadAllText(_lockFile, Encoding.UTF8);
                    Match pm = Regex.Match(json, @"""port""\s*:\s*(\d+)");
                    Match idm = Regex.Match(json, @"""pid""\s*:\s*(\d+)");
                    Match tm = Regex.Match(json, @"""token""\s*:\s*""([^""]*)""");
                    if (pm.Success) int.TryParse(pm.Groups[1].Value, out port);
                    if (idm.Success) int.TryParse(idm.Groups[1].Value, out pid);
                    if (tm.Success) token = tm.Groups[1].Value;
                }
                catch { }
            }

            if (pid > 0)
            {
                try
                {
                    Process p = Process.GetProcessById(pid);
                    if (p.HasExited) return false;
                }
                catch
                {
                    return false;
                }
            }

            return CheckHealth(port);
        }

        private static bool CheckHealth(int port)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/healthz");
                req.Method = "GET";
                req.Timeout = 1500;
                req.ReadWriteTimeout = 1500;
                using (var resp = (HttpWebResponse)req.GetResponse())
                using (var sr = new StreamReader(resp.GetResponseStream()))
                {
                    string body = sr.ReadToEnd();
                    return resp.StatusCode == HttpStatusCode.OK && body.Contains("\"ok\"") && body.Contains("pullr");
                }
            }
            catch
            {
                return false;
            }
        }

        private static bool StartBackend(string pythonExe, string sitePackages, string ffmpegDir, int port, string controlToken)
        {
            var psi = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = "-m studio.server",
                WorkingDirectory = _appRoot,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
            };

            string pyPath = string.IsNullOrEmpty(sitePackages) ? _appRoot : (sitePackages + ";" + _appRoot);
            psi.EnvironmentVariables["PYTHONPATH"] = pyPath;
            psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PULLR_HOST"] = "127.0.0.1";
            psi.EnvironmentVariables["PULLR_PORT"] = port.ToString();
            psi.EnvironmentVariables["PULLR_PUBLIC_URL"] = "http://127.0.0.1:" + port;
            psi.EnvironmentVariables["PULLR_STORAGE_FILE"] = _storageFile;
            psi.EnvironmentVariables["PULLR_ENV_FILE"] = _envFile;
            psi.EnvironmentVariables["PULLR_CONTROL_TOKEN"] = controlToken;
            psi.EnvironmentVariables["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1";

            if (!File.Exists(_storageFile))
            {
                psi.EnvironmentVariables["PULLR_DATA"] = _dataDir;
                psi.EnvironmentVariables["PEAKCUT_DATA"] = _dataDir;
            }

            if (!string.IsNullOrEmpty(ffmpegDir))
            {
                psi.EnvironmentVariables["PULLR_FFMPEG_DIR"] = ffmpegDir;
                string curPath = psi.EnvironmentVariables["PATH"] ?? "";
                psi.EnvironmentVariables["PATH"] = ffmpegDir + ";" + curPath;
            }

            _backendProc = new Process { StartInfo = psi, EnableRaisingEvents = true };
            _backendProc.OutputDataReceived += (s, e) =>
            {
                if (!string.IsNullOrEmpty(e.Data)) AppendBackendLog(_backendLog, e.Data);
            };
            _backendProc.ErrorDataReceived += (s, e) =>
            {
                if (!string.IsNullOrEmpty(e.Data)) AppendBackendLog(_backendErrLog, e.Data);
            };

            Log("INFO", "Launching backend process: " + pythonExe + " -m studio.server on 127.0.0.1:" + port);
            if (!_backendProc.Start()) return false;
            _backendProc.BeginOutputReadLine();
            _backendProc.BeginErrorReadLine();

            for (int i = 0; i < 100; i++)
            {
                if (_backendProc.HasExited)
                {
                    Log("ERROR", "Backend process exited during startup with code " + _backendProc.ExitCode);
                    return false;
                }
                if (CheckHealth(port))
                {
                    return true;
                }
                Thread.Sleep(350);
            }

            Log("ERROR", "Timed out waiting for backend health check on 127.0.0.1:" + port);
            return false;
        }

        private static void AppendBackendLog(string path, string line)
        {
            try
            {
                lock (_logLock)
                {
                    File.AppendAllText(path, line + Environment.NewLine, Encoding.UTF8);
                }
            }
            catch { }
        }

        private static bool LaunchAppWindow(string url)
        {
            string browser = FindAppBrowser();
            if (string.IsNullOrEmpty(browser)) return false;

            Directory.CreateDirectory(_browserProfileDir);
            string args = "--app=\"" + url + "\" --user-data-dir=\"" + _browserProfileDir + "\" --window-size=1440,920 --no-first-run --no-default-browser-check --class=PULLR";

            var psi = new ProcessStartInfo
            {
                FileName = browser,
                Arguments = args,
                UseShellExecute = false,
                CreateNoWindow = false,
            };

            _browserProc = Process.Start(psi);
            return _browserProc != null;
        }

        private static string FindAppBrowser()
        {
            string[] candidates = new string[]
            {
                @"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                @"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                @"C:\Program Files\Google\Chrome\Application\chrome.exe",
                @"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"BraveSoftware\Brave-Browser\Application\brave.exe"),
                @"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            };

            foreach (string c in candidates)
            {
                if (File.Exists(c)) return c;
            }
            return "";
        }

        private static bool FocusExistingWindow()
        {
            try
            {
                foreach (Process p in Process.GetProcesses())
                {
                    if (p.MainWindowHandle != IntPtr.Zero && !string.IsNullOrEmpty(p.MainWindowTitle))
                    {
                        if (p.MainWindowTitle.IndexOf("PULLR", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            ShowWindow(p.MainWindowHandle, 9);
                            SetForegroundWindow(p.MainWindowHandle);
                            return true;
                        }
                    }
                }
            }
            catch { }
            return false;
        }

        private static void SetupTrayIcon()
        {
            try
            {
                string icoPath = Path.Combine(_installDir, "PULLR.ico");
                Icon icon = File.Exists(icoPath) ? new Icon(icoPath) : SystemIcons.Application;

                var menu = new ContextMenuStrip();
                menu.Items.Add("Open PULLR", null, (s, e) =>
                {
                    if (!FocusExistingWindow())
                        LaunchAppWindow("http://127.0.0.1:" + _activePort + "/app/videos");
                });
                menu.Items.Add("Open Data Folder", null, (s, e) =>
                {
                    Process.Start(new ProcessStartInfo("explorer.exe", _dataDir) { UseShellExecute = true });
                });
                menu.Items.Add("Open Logs Folder", null, (s, e) =>
                {
                    Process.Start(new ProcessStartInfo("explorer.exe", _logDir) { UseShellExecute = true });
                });
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Quit PULLR", null, (s, e) => ShutdownAndExit());

                _trayIcon = new NotifyIcon
                {
                    Icon = icon,
                    Text = "PULLR Studio (127.0.0.1:" + _activePort + ")",
                    ContextMenuStrip = menu,
                    Visible = true,
                };
                _trayIcon.DoubleClick += (s, e) =>
                {
                    if (!FocusExistingWindow())
                        LaunchAppWindow("http://127.0.0.1:" + _activePort + "/app/videos");
                };
            }
            catch (Exception ex)
            {
                Log("WARN", "Tray icon setup failed: " + ex.Message);
            }
        }

        private static void ShutdownAndExit()
        {
            if (_shuttingDown) return;
            _shuttingDown = true;
            ShutdownGracefully();
            if (_trayIcon != null)
            {
                _trayIcon.Visible = false;
                _trayIcon.Dispose();
            }
            Log("INFO", "Application closed.");
            Application.Exit();
        }

        private static void ShutdownGracefully()
        {
            try
            {
                if (_browserProc != null && !_browserProc.HasExited)
                {
                    try { _browserProc.CloseMainWindow(); } catch { }
                }
            }
            catch { }

            if (_backendProc != null && !_backendProc.HasExited)
            {
                SendShutdownRequest(_activePort, _controlToken);
                for (int i = 0; i < 24; i++)
                {
                    if (_backendProc.HasExited) break;
                    Thread.Sleep(250);
                }
                if (!_backendProc.HasExited)
                {
                    Log("WARN", "Backend did not exit gracefully in time; terminating owned PID " + _backendProc.Id);
                    try { _backendProc.Kill(); } catch { }
                }
            }

            CleanupFiles();
        }

        private static bool SendShutdownRequest(int port, string token)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/app/shutdown");
                req.Method = "POST";
                req.ContentLength = 0;
                req.Timeout = 2000;
                if (!string.IsNullOrEmpty(token)) req.Headers.Add("X-PULLR-Token", token);
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    return resp.StatusCode == HttpStatusCode.OK;
                }
            }
            catch
            {
                return false;
            }
        }

        private static int HandleQuitCommand()
        {
            int port, pid;
            string token;
            if (!TryGetRunningPullr(out port, out pid, out token))
            {
                CleanStaleLockAndPid();
                return 0;
            }
            SendShutdownRequest(port, token);
            for (int i = 0; i < 24; i++)
            {
                Thread.Sleep(250);
                try
                {
                    if (pid > 0 && Process.GetProcessById(pid).HasExited) break;
                }
                catch { break; }
            }
            if (pid > 0)
            {
                try
                {
                    var p = Process.GetProcessById(pid);
                    if (!p.HasExited && p.ProcessName.ToLowerInvariant().Contains("python"))
                        p.Kill();
                }
                catch { }
            }
            CleanupFiles();
            Log("INFO", "Application closed via --quit.");
            return 0;
        }

        private static void WriteLockAndPid(int pid, int port, string token)
        {
            try
            {
                File.WriteAllText(_pidFile, pid.ToString(), Encoding.UTF8);
                string json = "{\"pid\":" + pid + ",\"port\":" + port + ",\"token\":\"" + token + "\",\"started_at\":\"" + DateTime.UtcNow.ToString("o") + "\"}";
                File.WriteAllText(_lockFile, json, Encoding.UTF8);
            }
            catch { }
        }

        private static void CleanStaleLockAndPid()
        {
            try
            {
                if (File.Exists(_pidFile))
                {
                    string raw = File.ReadAllText(_pidFile, Encoding.UTF8).Trim();
                    int pid;
                    if (int.TryParse(raw, out pid))
                    {
                        bool alive = false;
                        try { alive = !Process.GetProcessById(pid).HasExited; } catch { alive = false; }
                        if (!alive) File.Delete(_pidFile);
                    }
                    else
                    {
                        File.Delete(_pidFile);
                    }
                }
                if (File.Exists(_lockFile))
                {
                    int p, id;
                    string tok;
                    if (!TryGetRunningPullr(out p, out id, out tok))
                        File.Delete(_lockFile);
                }
            }
            catch { }
        }

        private static void CleanupFiles()
        {
            try { if (File.Exists(_pidFile)) File.Delete(_pidFile); } catch { }
            try { if (File.Exists(_lockFile)) File.Delete(_lockFile); } catch { }
        }

        private static string ReadLogTail(string path, int lines)
        {
            try
            {
                if (!File.Exists(path)) return "";
                string[] all = File.ReadAllLines(path);
                int start = Math.Max(0, all.Length - lines);
                var sb = new StringBuilder();
                for (int i = start; i < all.Length; i++) sb.AppendLine(all[i]);
                return sb.ToString().Trim();
            }
            catch { return ""; }
        }
    }
}
