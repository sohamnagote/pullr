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
using Microsoft.Win32;

namespace KlypStudioDesktop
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
        private static string _stopFlagFile;
        private static string _envFile;
        private static string _storageFile;
        private static string _browserProfileDir;
        private static string _launcherLog;
        private static string _backendLog;
        private static string _backendErrLog;

        private static Process _backendProc; // cmd.exe wrapper in windowed mode, or python.exe in --headless
        private static int _backendPyPid = 0;
        private static int _cmdPid = 0;
        private static Process _browserProc;
        private static NotifyIcon _trayIcon;
        private static ToolStripMenuItem _statusTrayItem;
        private static ToolStripMenuItem _keepTrayItem;
        private static bool _minimizeToTrayOnClose = true;
        private static bool _trayHintShown = false;
        private static int _activeVideos = 0;
        private static int _activeClips = 0;
        private static int _lastAlertId = 0;
        private static int _activePort = 8765;
        private static string _controlToken = "";
        private static string _backendState = "Starting";
        private static int _restartCount = 0;
        private static DateTime _lastRestartWindow = DateTime.UtcNow;
        private static int _consecutiveHealthFailures = 0;
        private static volatile bool _shuttingDown = false;
        private static bool _headless = false;
        private static string _pythonExe = "";
        private static string _sitePackages = "";
        private static string _ffmpegDir = "";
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
            _headless = headless;

            string envPort = Environment.GetEnvironmentVariable("KLYP_PORT") ?? Environment.GetEnvironmentVariable("PULLR_PORT") ?? Environment.GetEnvironmentVariable("PEAKCUT_PORT");
            if (!string.IsNullOrEmpty(envPort))
            {
                int ep;
                if (int.TryParse(envPort.Trim(), out ep) && ep > 1024 && ep < 65535) requestedPort = ep;
            }
            if ((Environment.GetEnvironmentVariable("KLYP_STRICT_PORT") ?? Environment.GetEnvironmentVariable("PULLR_STRICT_PORT")) == "1") strictPort = true;

            ResolvePaths();
            Directory.CreateDirectory(_dataDir);
            Directory.CreateDirectory(_logDir);

            if (quitMode)
            {
                return HandleQuitCommand();
            }

            SetState("Starting", 0);
            Log("INFO", "==================================================");
            Log("INFO", "KLYP STUDIO Desktop Launcher starting (InstallDir=" + _installDir + ")");

            // Check if KLYP STUDIO is already running and healthy
            int existingPort;
            int existingPid;
            string existingToken;
            if (TryGetRunningKlyp(out existingPort, out existingPid, out existingToken))
            {
                Log("INFO", "Existing KLYP STUDIO backend detected on 127.0.0.1:" + existingPort + " (PID=" + existingPid + "). Reusing instance.");
                if (!headless)
                {
                    if (!FocusExistingWindow())
                    {
                        string err;
                        if (!LaunchBraveWindow("http://127.0.0.1:" + existingPort + "/app/videos", out err))
                        {
                            MessageBox.Show(err, "Brave Browser Required", MessageBoxButtons.OK, MessageBoxIcon.Error);
                            return 1;
                        }
                    }
                }
                return 0;
            }

            // Require Brave BEFORE spinning up backend in normal desktop mode
            if (!headless)
            {
                string braveCheck = FindBraveExecutable();
                if (string.IsNullOrEmpty(braveCheck))
                {
                    string msg = "Brave Browser is required to open KLYP STUDIO.\n\n" +
                                 "Brave was not found in standard Windows locations or Windows Registry.\n" +
                                 "Install Brave from https://brave.com or set the KLYP_BRAVE_PATH environment variable to brave.exe.\n\n" +
                                 "Microsoft Edge and Internet Explorer are never used as fallbacks.";
                    SetState("Failed", 0);
                    Log("ERROR", msg.Replace("\n", " "));
                    MessageBox.Show(msg, "Brave Browser Required", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }
                Log("INFO", "Verified Brave browser: " + braveCheck);
            }

            CleanStaleLockAndPid();

            bool createdNew = false;
            using (var mutex = new Mutex(true, @"Local\KLYP_STUDIO_Desktop_Launcher_Startup", out createdNew))
            {
                if (!createdNew)
                {
                    for (int w = 0; w < 25; w++)
                    {
                        Thread.Sleep(400);
                        if (TryGetRunningKlyp(out existingPort, out existingPid, out existingToken))
                        {
                            if (!headless && !FocusExistingWindow())
                            {
                                string err;
                                LaunchBraveWindow("http://127.0.0.1:" + existingPort + "/app/videos", out err);
                            }
                            return 0;
                        }
                    }
                }

                if (!FindPythonRuntime(headless, out _pythonExe, out _sitePackages))
                {
                    SetState("Failed", 0);
                    string msg = "KLYP STUDIO Python runtime could not be found in:\n" + _installDir + "\n\nPlease reinstall KLYP STUDIO using Install-KLYP-STUDIO.ps1 or KLYP-STUDIO-Setup.exe.";
                    Log("ERROR", msg.Replace("\n", " "));
                    if (!headless) MessageBox.Show(msg, "KLYP STUDIO Startup Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }

                _ffmpegDir = FindFfmpegDir();
                if (string.IsNullOrEmpty(_ffmpegDir))
                    Log("WARN", "FFmpeg executable was not found during preflight. Video rendering will require FFmpeg.");
                else
                    Log("INFO", "Using FFmpeg from: " + _ffmpegDir);

                int port;
                if (!SelectAvailablePort(requestedPort, strictPort, out port))
                {
                    SetState("Failed", 0);
                    string msg = "Port " + requestedPort + " is already in use by another application, and no free local port was available.\n\nClose the conflicting program or set KLYP_PORT to a free port.";
                    Log("ERROR", msg.Replace("\n", " "));
                    if (!headless) MessageBox.Show(msg, "KLYP STUDIO Port Conflict", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }
                _activePort = port;
                _controlToken = Guid.NewGuid().ToString("N");

                SetState("Initializing", port);
                if (!StartBackend(_pythonExe, _sitePackages, _ffmpegDir, port, _controlToken, headless))
                {
                    SetState("Failed", port);
                    string errTail = ReadLogTail(_backendErrLog, 18);
                    string msg = "KLYP STUDIO backend failed to start on 127.0.0.1:" + port + ".\n\nCheck logs at:\n" + _backendErrLog +
                                 (string.IsNullOrEmpty(errTail) ? "" : "\n\nDetails:\n" + errTail);
                    Log("ERROR", "Backend startup failed on port " + port);
                    if (!headless) MessageBox.Show(msg, "KLYP STUDIO Startup Failed", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    ShutdownGracefully();
                    return 1;
                }

                SetState("Ready", port);
                WriteLockAndPid(_backendPyPid > 0 ? _backendPyPid : _backendProc.Id, _cmdPid, port, _controlToken, _backendState);
                Log("INFO", "Backend ready on http://127.0.0.1:" + port + " (PythonPID=" + _backendPyPid + ", WrapperPID=" + _backendProc.Id + ")");

                SetupTrayIcon();

                if (!headless)
                {
                    string appUrl = "http://127.0.0.1:" + port + "/app/videos";
                    string braveErr;
                    if (!LaunchBraveWindow(appUrl, out braveErr))
                    {
                        SetState("Failed", port);
                        Log("ERROR", "Failed to open Brave browser: " + braveErr);
                        MessageBox.Show(braveErr, "Brave Browser Error", MessageBoxButtons.OK, MessageBoxIcon.Error);
                        ShutdownGracefully();
                        return 1;
                    }
                    Log("INFO", "Frontend opened in Brave application window.");
                }
                SetState("Running", port);
                WriteLockAndPid(_backendPyPid > 0 ? _backendPyPid : _backendProc.Id, _cmdPid, port, _controlToken, _backendState);
            }

            // Lifecycle monitor: backend health, crash auto-restart, and Brave window close
            int tickCount = 0;
            var timer = new System.Windows.Forms.Timer { Interval = 1000 };
            timer.Tick += (s, e) =>
            {
                if (_shuttingDown) return;
                tickCount++;

                bool pyDead = _backendPyPid > 0 && !IsProcessAlive(_backendPyPid);
                bool wrapDead = _backendProc != null && _backendProc.HasExited;

                if (wrapDead || pyDead)
                {
                    if (File.Exists(_stopFlagFile))
                    {
                        _shuttingDown = true;
                        timer.Stop();
                        CleanupFiles();
                        if (_trayIcon != null) _trayIcon.Visible = false;
                        Log("INFO", "Backend exited cleanly via intentional stop.");
                        Application.Exit();
                        return;
                    }
                    int code = wrapDead ? _backendProc.ExitCode : -1;
                    Log("ERROR", "KLYP STUDIO backend exited unexpectedly (code=" + code + ").");
                    if (TryRecoverBackend()) return;

                    _shuttingDown = true;
                    SetState("Failed", _activePort);
                    timer.Stop();
                    CleanupFiles();
                    if (_trayIcon != null) _trayIcon.Visible = false;
                    if (!_headless && code != 0 && code != 15 && code != -1073741510)
                    {
                        MessageBox.Show("KLYP STUDIO backend stopped unexpectedly (exit code " + code + "). Check logs at:\n" + _backendErrLog,
                            "KLYP STUDIO Stopped", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    }
                    Application.Exit();
                    return;
                }

                // Periodic /healthz check every 4 seconds
                if (tickCount % 4 == 0)
                {
                    int polledPid;
                    if (CheckHealth(_activePort, out polledPid))
                    {
                        if (polledPid > 0) _backendPyPid = polledPid;
                        if (_consecutiveHealthFailures > 0 || _backendState != "Running")
                        {
                            _consecutiveHealthFailures = 0;
                            SetState("Running", _activePort);
                            WriteLockAndPid(_backendPyPid > 0 ? _backendPyPid : (_backendProc != null ? _backendProc.Id : 0), _cmdPid, _activePort, _controlToken, _backendState);
                        }
                    }
                    else
                    {
                        _consecutiveHealthFailures++;
                        if (_consecutiveHealthFailures >= 2 && _backendState == "Running")
                        {
                            SetState("Degraded", _activePort);
                            Log("WARN", "Backend health check degraded (consecutive failures=" + _consecutiveHealthFailures + ").");
                        }
                        if (_consecutiveHealthFailures >= 5)
                        {
                            Log("ERROR", "Backend unresponsive for 20s; attempting controlled restart.");
                            if (!TryRecoverBackend())
                            {
                                SetState("Failed", _activePort);
                                ShutdownAndExit();
                                return;
                            }
                        }
                    }
                }

                if (!_headless && _browserProc != null && _browserProc.HasExited)
                {
                    // Brave app process exited: keep running in tray if background tray mode or active jobs exist
                    if (!IsKlypBraveWindowOpen())
                    {
                        if (_minimizeToTrayOnClose || _activeVideos > 0 || _activeClips > 0)
                        {
                            _browserProc = null;
                            if (!_trayHintShown)
                            {
                                _trayHintShown = true;
                                string msg = (_activeVideos > 0 || _activeClips > 0)
                                    ? "Processing continues in the background (" + _activeVideos + " video, " + _activeClips + " clips). Double-click tray icon to reopen."
                                    : "KLYP STUDIO minimized to Windows system tray. Double-click tray icon to reopen.";
                                ShowNotification("KLYP STUDIO Running in Tray", msg);
                            }
                        }
                        else
                        {
                            Log("INFO", "KLYP STUDIO Brave window closed by user.");
                            timer.Stop();
                            ShutdownAndExit();
                        }
                    }
                }
            };
            timer.Start();

            Application.Run();
            return 0;
        }

        private static bool TryRecoverBackend()
        {
            if (_shuttingDown) return false;
            if ((DateTime.UtcNow - _lastRestartWindow).TotalMinutes > 5)
            {
                _restartCount = 0;
                _lastRestartWindow = DateTime.UtcNow;
            }
            if (_restartCount >= 3)
            {
                Log("ERROR", "Maximum auto-restart attempts (3 in 5 min) reached.");
                return false;
            }
            _restartCount++;
            SetState("Restarting", _activePort);
            Log("WARN", "Attempting safe backend recovery restart #" + _restartCount + " on port " + _activePort + "...");

            KillOwnedBackendProcesses();
            Thread.Sleep(500);

            if (!StartBackend(_pythonExe, _sitePackages, _ffmpegDir, _activePort, _controlToken, _headless))
            {
                Log("ERROR", "Backend recovery restart #" + _restartCount + " failed.");
                return false;
            }
            _consecutiveHealthFailures = 0;
            SetState("Running", _activePort);
            WriteLockAndPid(_backendPyPid > 0 ? _backendPyPid : _backendProc.Id, _cmdPid, _activePort, _controlToken, _backendState);
            Log("INFO", "Backend recovered cleanly (PythonPID=" + _backendPyPid + ").");
            return true;
        }

        private static void SetState(string state, int port)
        {
            _backendState = state;
            UpdateTrayStatus();
        }

        private static void UpdateTrayStatus()
        {
            string jobTxt = (_activeVideos > 0 || _activeClips > 0)
                ? (" · " + _activeVideos + " vid / " + _activeClips + " clips")
                : "";
            string tip = "KLYP STUDIO (" + _backendState + (_activePort > 0 ? " :" + _activePort : "") + jobTxt + ")";
            if (tip.Length > 63) tip = tip.Substring(0, 63);
            if (_trayIcon != null)
            {
                try { _trayIcon.Text = tip; } catch { }
            }
            if (_statusTrayItem != null)
            {
                try
                {
                    _statusTrayItem.Text = (_activeVideos > 0 || _activeClips > 0)
                        ? ("Working: " + _activeVideos + " video(s), " + _activeClips + " clip(s) queued")
                        : ("Backend " + _backendState + " (Idle)");
                }
                catch { }
            }
        }

        private static void ResolvePaths()
        {
            _installDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            string appCandidate = Path.Combine(_installDir, "application");
            _appRoot = Directory.Exists(Path.Combine(appCandidate, "studio")) ? appCandidate : _installDir;

            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            _dataRoot = Path.Combine(localAppData, "KLYP STUDIO");
            _dataDir = Path.Combine(_dataRoot, "data");
            _logDir = Path.Combine(_dataRoot, "logs");
            _pidFile = Path.Combine(_dataRoot, "klyp-studio.pid");
            _lockFile = Path.Combine(_dataRoot, "klyp-studio.lock.json");
            _stopFlagFile = Path.Combine(_dataRoot, "klyp-studio.stopping");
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

        private static bool FindPythonRuntime(bool preferWindowless, out string pythonExe, out string sitePackages)
        {
            pythonExe = null;
            sitePackages = "";

            string[] candidates = preferWindowless
                ? new[]
                {
                    Path.Combine(_installDir, @"runtime\python\pythonw.exe"),
                    Path.Combine(_installDir, @"runtime\python\python.exe"),
                    Path.Combine(_installDir, @".venv\Scripts\pythonw.exe"),
                    Path.Combine(_installDir, @".venv\Scripts\python.exe"),
                    Path.Combine(_appRoot, @".venv\Scripts\pythonw.exe"),
                    Path.Combine(_appRoot, @".venv\Scripts\python.exe"),
                }
                : new[]
                {
                    Path.Combine(_installDir, @"runtime\python\python.exe"),
                    Path.Combine(_installDir, @".venv\Scripts\python.exe"),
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

        private static string FindBraveExecutable()
        {
            string envBrave = Environment.GetEnvironmentVariable("KLYP_BRAVE_PATH") ?? Environment.GetEnvironmentVariable("PULLR_BRAVE_PATH");
            if (!string.IsNullOrWhiteSpace(envBrave) && File.Exists(envBrave.Trim().Trim('"')))
                return envBrave.Trim().Trim('"');

            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);

            string[] stdPaths = new string[]
            {
                Path.Combine(localAppData, @"BraveSoftware\Brave-Browser\Application\brave.exe"),
                Path.Combine(pf, @"BraveSoftware\Brave-Browser\Application\brave.exe"),
                Path.Combine(pf86, @"BraveSoftware\Brave-Browser\Application\brave.exe"),
                Path.Combine(localAppData, @"BraveSoftware\Brave-Browser-Beta\Application\brave.exe"),
                Path.Combine(pf, @"BraveSoftware\Brave-Browser-Beta\Application\brave.exe"),
            };
            foreach (string p in stdPaths)
            {
                if (!string.IsNullOrEmpty(p) && File.Exists(p)) return p;
            }

            string[] regKeys = new string[]
            {
                @"HKEY_CURRENT_USER\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\brave.exe",
                @"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\brave.exe",
                @"HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\brave.exe",
                @"HKEY_CURRENT_USER\SOFTWARE\Clients\StartMenuInternet\Brave\shell\open\command",
                @"HKEY_LOCAL_MACHINE\SOFTWARE\Clients\StartMenuInternet\Brave\shell\open\command",
            };
            foreach (string rk in regKeys)
            {
                try
                {
                    object val = Registry.GetValue(rk, "", null);
                    if (val != null)
                    {
                        string raw = val.ToString().Trim();
                        string exe = raw;
                        if (raw.StartsWith("\""))
                        {
                            int endQ = raw.IndexOf('"', 1);
                            if (endQ > 1) exe = raw.Substring(1, endQ - 1);
                        }
                        else if (raw.IndexOf("brave.exe", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            int idx = raw.IndexOf("brave.exe", StringComparison.OrdinalIgnoreCase);
                            exe = raw.Substring(0, idx + 9).Trim('"');
                        }
                        if (!string.IsNullOrEmpty(exe) && File.Exists(exe)) return exe;
                    }
                }
                catch { }
            }

            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string seg in pathEnv.Split(';'))
            {
                string d = seg.Trim();
                if (!string.IsNullOrEmpty(d))
                {
                    string c = Path.Combine(d, "brave.exe");
                    if (File.Exists(c)) return c;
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

        private static bool IsProcessAlive(int pid)
        {
            if (pid <= 0) return false;
            try
            {
                return !Process.GetProcessById(pid).HasExited;
            }
            catch
            {
                return false;
            }
        }

        private static bool TryGetRunningKlyp(out int port, out int pid, out string token)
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

            if (pid > 0 && !IsProcessAlive(pid)) return false;

            int healthPid;
            if (CheckHealth(port, out healthPid))
            {
                if (healthPid > 0) pid = healthPid;
                return true;
            }
            return false;
        }

        private static bool CheckHealth(int port, out int pid)
        {
            pid = 0;
            try
            {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/healthz?after_alert=" + _lastAlertId);
                req.Method = "GET";
                req.Proxy = null;
                req.Timeout = 1000;
                req.ReadWriteTimeout = 1000;
                using (var resp = (HttpWebResponse)req.GetResponse())
                using (var sr = new StreamReader(resp.GetResponseStream()))
                {
                    string body = sr.ReadToEnd();
                    Match pm = Regex.Match(body, @"""pid""\s*:\s*(\d+)");
                    if (pm.Success) int.TryParse(pm.Groups[1].Value, out pid);
                    Match vm = Regex.Match(body, @"""videos""\s*:\s*(\d+)");
                    if (vm.Success) int.TryParse(vm.Groups[1].Value, out _activeVideos);
                    Match cm = Regex.Match(body, @"""clips_waiting""\s*:\s*(\d+)");
                    if (cm.Success) int.TryParse(cm.Groups[1].Value, out _activeClips);
                    Match sm = Regex.Match(body, @"""alert_seq""\s*:\s*(\d+)");
                    if (sm.Success)
                    {
                        int newSeq;
                        if (int.TryParse(sm.Groups[1].Value, out newSeq) && newSeq > _lastAlertId)
                        {
                            DispatchHealthAlerts(body);
                            _lastAlertId = newSeq;
                        }
                    }
                    UpdateTrayStatus();
                    return resp.StatusCode == HttpStatusCode.OK && body.Contains("\"ok\"") && (body.Contains("klyp-studio") || body.Contains("pullr"));
                }
            }
            catch
            {
                return false;
            }
        }

        private static void DispatchHealthAlerts(string healthJson)
        {
            try
            {
                foreach (Match m in Regex.Matches(healthJson, @"""title""\s*:\s*""([^""]*)""\s*,\s*""body""\s*:\s*""([^""]*)"""))
                {
                    string title = Regex.Unescape(m.Groups[1].Value);
                    string msg = Regex.Unescape(m.Groups[2].Value);
                    ShowNotification(title, msg);
                }
            }
            catch { }
        }

        private static void ShowNotification(string title, string body)
        {
            if (Environment.GetEnvironmentVariable("KLYP_NOTIFICATIONS") != "1")
                return;
            string t = string.IsNullOrEmpty(title) ? "KLYP STUDIO" : title;
            string b = string.IsNullOrEmpty(body) ? "Task update" : body;
            try
            {
                if (_trayIcon != null && _trayIcon.Visible)
                {
                    _trayIcon.BalloonTipTitle = t;
                    _trayIcon.BalloonTipText = b;
                    _trayIcon.BalloonTipIcon = ToolTipIcon.Info;
                    _trayIcon.ShowBalloonTip(6000);
                }
            }
            catch { }
            // Native Windows 10/11 Toast Notification in background thread (non-blocking)
            ThreadPool.QueueUserWorkItem(_ =>
            {
                try
                {
                    string safeT = t.Replace("'", "''").Replace("<", "").Replace(">", "").Replace("&", "and");
                    string safeB = b.Replace("'", "''").Replace("<", "").Replace(">", "").Replace("&", "and");
                    string ps = "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; " +
                                "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null; " +
                                "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; " +
                                "$xml.LoadXml('<toast><visual><binding template=\"ToastText02\"><text id=\"1\">" + safeT + "</text><text id=\"2\">" + safeB + "</text></binding></visual></toast>'); " +
                                "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); " +
                                "$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'; " +
                                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)";
                    var psi = new ProcessStartInfo
                    {
                        FileName = "powershell.exe",
                        Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -Command \"" + ps.Replace("\"", "\\\"") + "\"",
                        UseShellExecute = false,
                        CreateNoWindow = true,
                    };
                    using (var p = Process.Start(psi))
                    {
                        if (p != null) p.WaitForExit(3500);
                    }
                }
                catch { }
            });
        }

        private static bool StartBackend(string pythonExe, string sitePackages, string ffmpegDir, int port, string controlToken, bool headless)
        {
            _backendPyPid = 0;
            _cmdPid = 0;

            ProcessStartInfo psi;
            if (headless)
            {
                psi = new ProcessStartInfo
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
            }
            else
            {
                // Independent independent Windows CMD process displaying live backend startup and runtime logs
                string cmdArgs = "/d /c \"title KLYP STUDIO Backend Console (127.0.0.1:" + port + ") && \"" + pythonExe + "\" -m studio.server\"";
                psi = new ProcessStartInfo
                {
                    FileName = Environment.GetEnvironmentVariable("COMSPEC") ?? "cmd.exe",
                    Arguments = cmdArgs,
                    WorkingDirectory = _appRoot,
                    UseShellExecute = false,
                    CreateNoWindow = false,
                    WindowStyle = ProcessWindowStyle.Normal,
                };
            }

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
            psi.EnvironmentVariables["PULLR_CONSOLE_TEE"] = "1";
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
            if (headless)
            {
                _backendProc.OutputDataReceived += (s, e) =>
                {
                    if (!string.IsNullOrEmpty(e.Data)) AppendBackendLog(_backendLog, e.Data);
                };
                _backendProc.ErrorDataReceived += (s, e) =>
                {
                    if (!string.IsNullOrEmpty(e.Data)) AppendBackendLog(_backendErrLog, e.Data);
                };
            }

            Log("INFO", "Launching backend (" + (headless ? "headless" : "CMD console") + "): " + pythonExe + " -m studio.server on 127.0.0.1:" + port);
            if (!_backendProc.Start()) return false;

            if (headless)
            {
                _backendProc.BeginOutputReadLine();
                _backendProc.BeginErrorReadLine();
            }
            else
            {
                _cmdPid = _backendProc.Id;
            }

            for (int i = 0; i < 300; i++)
            {
                if (_backendProc.HasExited)
                {
                    Log("ERROR", "Backend process exited during startup with code " + _backendProc.ExitCode);
                    return false;
                }
                int healthPid;
                if (CheckHealth(port, out healthPid))
                {
                    _backendPyPid = healthPid > 0 ? healthPid : _backendProc.Id;
                    return true;
                }
                Thread.Sleep(100);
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

        private static bool LaunchBraveWindow(string url, out string err)
        {
            err = "";
            string brave = FindBraveExecutable();
            if (string.IsNullOrEmpty(brave))
            {
                err = "Brave Browser is required to open KLYP STUDIO.\n\n" +
                      "Install Brave from https://brave.com or set KLYP_BRAVE_PATH to brave.exe.\n" +
                      "Microsoft Edge and Internet Explorer fallbacks are disabled.";
                return false;
            }

            Directory.CreateDirectory(_browserProfileDir);
            string args = "--app=\"" + url + "\" --user-data-dir=\"" + _browserProfileDir + "\" --window-size=1440,920 --no-first-run --no-default-browser-check --class=KLYPSTUDIO";

            var psi = new ProcessStartInfo
            {
                FileName = brave,
                Arguments = args,
                UseShellExecute = false,
                CreateNoWindow = false,
            };

            _browserProc = Process.Start(psi);
            if (_browserProc == null)
            {
                err = "Brave failed to start from: " + brave;
                return false;
            }
            return true;
        }

        private static bool IsKlypBraveWindowOpen()
        {
            try
            {
                foreach (Process p in Process.GetProcessesByName("brave"))
                {
                    if (p.MainWindowHandle != IntPtr.Zero && !string.IsNullOrEmpty(p.MainWindowTitle))
                    {
                        if (p.MainWindowTitle.IndexOf("KLYP", StringComparison.OrdinalIgnoreCase) >= 0 || p.MainWindowTitle.IndexOf("PULLR", StringComparison.OrdinalIgnoreCase) >= 0)
                            return true;
                    }
                }
            }
            catch { }
            return false;
        }

        private static bool FocusExistingWindow()
        {
            try
            {
                foreach (Process p in Process.GetProcessesByName("brave"))
                {
                    if (p.MainWindowHandle != IntPtr.Zero && !string.IsNullOrEmpty(p.MainWindowTitle))
                    {
                        if (p.MainWindowTitle.IndexOf("KLYP", StringComparison.OrdinalIgnoreCase) >= 0 || p.MainWindowTitle.IndexOf("PULLR", StringComparison.OrdinalIgnoreCase) >= 0)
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
                string icoPath = Path.Combine(_installDir, "klyp-studio.ico");
                Icon icon = File.Exists(icoPath) ? new Icon(icoPath) : SystemIcons.Application;

                var menu = new ContextMenuStrip();
                _statusTrayItem = new ToolStripMenuItem("Backend Running (Idle)") { Enabled = false };
                menu.Items.Add(_statusTrayItem);
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Open KLYP STUDIO (Brave)", null, (s, e) =>
                {
                    if (!FocusExistingWindow())
                    {
                        string err;
                        if (!LaunchBraveWindow("http://127.0.0.1:" + _activePort + "/app/videos", out err))
                            MessageBox.Show(err, "Brave Browser Required", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    }
                });
                menu.Items.Add("Minimize to Tray (Keep Running)", null, (s, e) =>
                {
                    try
                    {
                        if (_browserProc != null && !_browserProc.HasExited) _browserProc.CloseMainWindow();
                    }
                    catch { }
                    ShowNotification("KLYP STUDIO Running in Tray", "Jobs keep rendering cleanly in the background. Double-click tray icon to reopen.");
                });
                _keepTrayItem = new ToolStripMenuItem("Keep Running in Tray on Window Close") { Checked = _minimizeToTrayOnClose, CheckOnClick = true };
                _keepTrayItem.CheckedChanged += (s, e) => { _minimizeToTrayOnClose = _keepTrayItem.Checked; };
                menu.Items.Add(_keepTrayItem);
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Open Data Folder", null, (s, e) =>
                {
                    Process.Start(new ProcessStartInfo("explorer.exe", _dataDir) { UseShellExecute = true });
                });
                menu.Items.Add("Open Logs Folder", null, (s, e) =>
                {
                    Process.Start(new ProcessStartInfo("explorer.exe", _logDir) { UseShellExecute = true });
                });
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Quit KLYP STUDIO (Stop Backend)", null, (s, e) => ShutdownAndExit());

                _trayIcon = new NotifyIcon
                {
                    Icon = icon,
                    Text = "KLYP STUDIO (" + _backendState + " :" + _activePort + ")",
                    ContextMenuStrip = menu,
                    Visible = true,
                };
                _trayIcon.BalloonTipClicked += (s, e) =>
                {
                    if (!FocusExistingWindow())
                    {
                        string err;
                        LaunchBraveWindow("http://127.0.0.1:" + _activePort + "/app/videos", out err);
                    }
                };
                _trayIcon.DoubleClick += (s, e) =>
                {
                    if (!FocusExistingWindow())
                    {
                        string err;
                        LaunchBraveWindow("http://127.0.0.1:" + _activePort + "/app/videos", out err);
                    }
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
            SetState("Stopping", _activePort);
            ShutdownGracefully();
            if (_trayIcon != null)
            {
                _trayIcon.Visible = false;
                _trayIcon.Dispose();
            }
            Log("INFO", "Application closed.");
            Application.Exit();
        }

        private static void KillOwnedBackendProcesses()
        {
            if (_backendPyPid > 0)
            {
                try
                {
                    var py = Process.GetProcessById(_backendPyPid);
                    if (!py.HasExited && py.ProcessName.ToLowerInvariant().Contains("python"))
                        py.Kill();
                }
                catch { }
            }
            if (_cmdPid > 0)
            {
                try
                {
                    var cmd = Process.GetProcessById(_cmdPid);
                    if (!cmd.HasExited && cmd.ProcessName.ToLowerInvariant() == "cmd")
                        cmd.Kill();
                }
                catch { }
            }
            if (_backendProc != null && !_backendProc.HasExited)
            {
                try
                {
                    string pn = _backendProc.ProcessName.ToLowerInvariant();
                    if (pn.Contains("python") || pn == "cmd")
                        _backendProc.Kill();
                }
                catch { }
            }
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

            SendShutdownRequest(_activePort, _controlToken);
            for (int i = 0; i < 24; i++)
            {
                bool pyAlive = _backendPyPid > 0 && IsProcessAlive(_backendPyPid);
                bool wrapAlive = _backendProc != null && !_backendProc.HasExited;
                if (!pyAlive && !wrapAlive) break;
                Thread.Sleep(250);
            }

            if ((_backendPyPid > 0 && IsProcessAlive(_backendPyPid)) || (_backendProc != null && !_backendProc.HasExited))
            {
                Log("WARN", "Owned backend did not exit gracefully in time; terminating owned PID " + _backendPyPid);
                KillOwnedBackendProcesses();
            }

            CleanupFiles();
        }

        private static bool SendShutdownRequest(int port, string token)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/app/shutdown");
                req.Method = "POST";
                req.Proxy = null;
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
            try { File.WriteAllText(_stopFlagFile, DateTime.UtcNow.ToString("o"), new UTF8Encoding(false)); } catch { }
            int port, pid;
            string token;
            int cmdPid = 0;
            if (File.Exists(_lockFile))
            {
                try
                {
                    string json = File.ReadAllText(_lockFile, Encoding.UTF8);
                    Match cm = Regex.Match(json, @"""cmd_pid""\s*:\s*(\d+)");
                    if (cm.Success) int.TryParse(cm.Groups[1].Value, out cmdPid);
                }
                catch { }
            }

            if (!TryGetRunningKlyp(out port, out pid, out token))
            {
                CleanStaleLockAndPid();
                return 0;
            }
            SendShutdownRequest(port, token);
            for (int i = 0; i < 24; i++)
            {
                Thread.Sleep(250);
                if (pid > 0 && !IsProcessAlive(pid)) break;
            }
            if (pid > 0 && IsProcessAlive(pid))
            {
                try
                {
                    var p = Process.GetProcessById(pid);
                    if (!p.HasExited && p.ProcessName.ToLowerInvariant().Contains("python"))
                        p.Kill();
                }
                catch { }
            }
            if (cmdPid > 0 && IsProcessAlive(cmdPid))
            {
                try
                {
                    var cp = Process.GetProcessById(cmdPid);
                    if (!cp.HasExited && cp.ProcessName.ToLowerInvariant() == "cmd")
                        cp.Kill();
                }
                catch { }
            }
            try { if (File.Exists(_pidFile)) File.Delete(_pidFile); } catch { }
            try { if (File.Exists(_lockFile)) File.Delete(_lockFile); } catch { }
            Log("INFO", "Application closed via --quit.");
            return 0;
        }

        private static void WriteLockAndPid(int pid, int cmdPid, int port, string token, string state)
        {
            try
            {
                var noBom = new UTF8Encoding(false);
                File.WriteAllText(_pidFile, pid.ToString(), noBom);
                string json = "{\"pid\":" + pid + ",\"cmd_pid\":" + cmdPid + ",\"port\":" + port + ",\"state\":\"" + state + "\",\"token\":\"" + token + "\",\"started_at\":\"" + DateTime.UtcNow.ToString("o") + "\"}";
                File.WriteAllText(_lockFile, json, noBom);
            }
            catch { }
        }

        private static void CleanStaleLockAndPid()
        {
            try
            {
                if (File.Exists(_stopFlagFile)) File.Delete(_stopFlagFile);
                if (File.Exists(_pidFile))
                {
                    string raw = File.ReadAllText(_pidFile, Encoding.UTF8).Trim();
                    int pid;
                    if (!int.TryParse(raw, out pid) || !IsProcessAlive(pid))
                        File.Delete(_pidFile);
                }
                if (File.Exists(_lockFile))
                {
                    int p, id;
                    string tok;
                    if (!TryGetRunningKlyp(out p, out id, out tok))
                        File.Delete(_lockFile);
                }
            }
            catch { }
        }

        private static void CleanupFiles()
        {
            try { if (File.Exists(_pidFile)) File.Delete(_pidFile); } catch { }
            try { if (File.Exists(_lockFile)) File.Delete(_lockFile); } catch { }
            try { if (File.Exists(_stopFlagFile)) File.Delete(_stopFlagFile); } catch { }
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
