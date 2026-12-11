using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Pipes;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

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
        private static KlypMainForm _mainForm;
        private static Mutex _singleInstanceMutex;
        private static NotifyIcon _trayIcon;
        private static ToolStripMenuItem _statusTrayItem;
        private static ToolStripMenuItem _keepTrayItem;
        private static ToolStripMenuItem _startWinTrayItem;
        private static bool _minimizeToTrayOnClose = true;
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

        [DllImport("user32.dll")]
        private static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        private static readonly IntPtr DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (IntPtr)(-4);

        [DllImport("shell32.dll", SetLastError = true)]
        private static extern int SetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] string AppID);

        private const string APP_USER_MODEL_ID = "KLYP.Studio.Desktop";

        private static string FocusPipeName()
        {
            string user = Regex.Replace(Environment.UserName ?? "user", @"[^A-Za-z0-9_]", "_");
            return "KLYP_STUDIO_FOCUS_" + user;
        }

        private static bool SendFocusSignal()
        {
            try
            {
                using (var client = new NamedPipeClientStream(".", FocusPipeName(), PipeDirection.Out))
                {
                    client.Connect(1500);
                    byte[] msg = Encoding.UTF8.GetBytes("FOCUS");
                    client.Write(msg, 0, msg.Length);
                    client.Flush();
                    return true;
                }
            }
            catch
            {
                return false;
            }
        }

        private static void StartFocusPipeServer()
        {
            var t = new Thread(() =>
            {
                while (!_shuttingDown)
                {
                    try
                    {
                        using (var srv = new NamedPipeServerStream(FocusPipeName(), PipeDirection.In, 1, PipeTransmissionMode.Byte, PipeOptions.None))
                        {
                            srv.WaitForConnection();
                            byte[] buf = new byte[16];
                            int n = srv.Read(buf, 0, buf.Length);
                            if (n > 0 && !_shuttingDown)
                            {
                                OpenOrFocusMainWindow();
                            }
                        }
                    }
                    catch
                    {
                        Thread.Sleep(300);
                    }
                }
            }) { IsBackground = true, Name = "FocusPipe" };
            t.Start();
        }

        [STAThread]
        static int Main(string[] args)
        {
            try
            {
                if (!SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
                    SetProcessDPIAware();
            }
            catch
            {
                try { SetProcessDPIAware(); } catch { }
            }
            try { SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID); } catch { }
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

            // Single-instance enforcement: focus existing WebView2 window if already running
            if (!headless)
            {
                bool isFirst = false;
                _singleInstanceMutex = new Mutex(true, @"Local\KLYP_STUDIO_SingleInstance", out isFirst);
                if (!isFirst)
                {
                    if (SendFocusSignal()) return 0;
                    if (FocusExistingWindow()) return 0;
                }
            }

            SetState("Starting", 0);
            Log("INFO", "==================================================");
            Log("INFO", "KLYP STUDIO Desktop Launcher starting (InstallDir=" + _installDir + ")");

            // Check if KLYP STUDIO backend is already running and healthy
            int existingPort;
            int existingPid;
            string existingToken;
            if (TryGetRunningKlyp(out existingPort, out existingPid, out existingToken))
            {
                Log("INFO", "Existing KLYP STUDIO backend detected on 127.0.0.1:" + existingPort + " (PID=" + existingPid + "). Reusing instance.");
                _activePort = existingPort;
                _backendPyPid = existingPid;
                _controlToken = existingToken ?? "";
                if (!headless)
                {
                    if (SendFocusSignal() || FocusExistingWindow()) return 0;
                    StartFocusPipeServer();
                    SetupTrayIcon();
                    OpenOrFocusMainWindow("http://127.0.0.1:" + existingPort + "/app/videos");
                    Application.Run();
                }
                return 0;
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
                            if (!headless) SendFocusSignal();
                            return 0;
                        }
                    }
                }

                if (!FindPythonRuntime(true, out _pythonExe, out _sitePackages))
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
                if (!headless)
                {
                    StartFocusPipeServer();
                    SetupTrayIcon();
                    ShowSplashWindow();
                    var bgThread = new Thread(() =>
                    {
                        if (!StartBackend(_pythonExe, _sitePackages, _ffmpegDir, port, _controlToken, false))
                        {
                            SetState("Failed", port);
                            string errTail = ReadLogTail(_backendErrLog, 18);
                            string msg = "KLYP STUDIO backend failed to start on 127.0.0.1:" + port + ".\n\nCheck logs at:\n" + _backendErrLog +
                                         (string.IsNullOrEmpty(errTail) ? "" : "\n\nDetails:\n" + errTail);
                            Log("ERROR", "Backend startup failed on port " + port);
                            if (_mainForm != null && !_mainForm.IsDisposed)
                            {
                                _mainForm.BeginInvoke(new Action(() =>
                                {
                                    MessageBox.Show(msg, "KLYP STUDIO Startup Failed", MessageBoxButtons.OK, MessageBoxIcon.Error);
                                    ShutdownAndExit();
                                }));
                            }
                            else
                            {
                                MessageBox.Show(msg, "KLYP STUDIO Startup Failed", MessageBoxButtons.OK, MessageBoxIcon.Error);
                                ShutdownAndExit();
                            }
                            return;
                        }
                        SetState("Ready", port);
                        WriteLockAndPid(_backendPyPid > 0 ? _backendPyPid : _backendProc.Id, _cmdPid, port, _controlToken, _backendState);
                        Log("INFO", "Backend ready on http://127.0.0.1:" + port + " (PythonPID=" + _backendPyPid + ", WrapperPID=" + _backendProc.Id + ")");
                        string appUrl = "http://127.0.0.1:" + port + "/app/videos";
                        OpenOrFocusMainWindow(appUrl);
                        SetState("Running", port);
                        WriteLockAndPid(_backendPyPid > 0 ? _backendPyPid : _backendProc.Id, _cmdPid, port, _controlToken, _backendState);
                        Log("INFO", "Frontend loaded in native WebView2 window.");
                    }) { IsBackground = true, Name = "BackendBoot" };
                    bgThread.Start();
                }
                else
                {
                    if (!StartBackend(_pythonExe, _sitePackages, _ffmpegDir, port, _controlToken, true))
                    {
                        SetState("Failed", port);
                        Log("ERROR", "Backend startup failed on port " + port);
                        ShutdownGracefully();
                        return 1;
                    }
                    SetState("Ready", port);
                    WriteLockAndPid(_backendPyPid > 0 ? _backendPyPid : _backendProc.Id, _cmdPid, port, _controlToken, _backendState);
                    Log("INFO", "Backend ready on http://127.0.0.1:" + port + " (PythonPID=" + _backendPyPid + ", WrapperPID=" + _backendProc.Id + ")");
                    SetupTrayIcon();
                    SetState("Running", port);
                    WriteLockAndPid(_backendPyPid > 0 ? _backendPyPid : _backendProc.Id, _cmdPid, port, _controlToken, _backendState);
                }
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

        private static bool IsStartWithWindowsEnabled()
        {
            try
            {
                using (var rk = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", false))
                {
                    return rk != null && rk.GetValue("KLYP STUDIO") != null;
                }
            }
            catch { return false; }
        }

        private static void SetStartWithWindows(bool enable)
        {
            try
            {
                using (var rk = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", true))
                {
                    if (rk == null) return;
                    if (enable)
                    {
                        string exe = Path.Combine(_installDir, "KLYP-STUDIO.exe");
                        rk.SetValue("KLYP STUDIO", "\"" + exe + "\" --headless");
                    }
                    else
                    {
                        rk.DeleteValue("KLYP STUDIO", false);
                    }
                }
            }
            catch { }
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

            Log("INFO", "Launching windowless backend: " + pythonExe + " -m studio.server on 127.0.0.1:" + port);
            if (!_backendProc.Start()) return false;

            _backendProc.BeginOutputReadLine();
            _backendProc.BeginErrorReadLine();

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

        private const long MaxLogBytes = 5 * 1024 * 1024;
        private const int MaxLogBackups = 3;

        private static void RotateLogIfNeeded(string path)
        {
            try
            {
                var fi = new FileInfo(path);
                if (!fi.Exists || fi.Length < MaxLogBytes) return;
                string oldest = path + "." + MaxLogBackups;
                if (File.Exists(oldest)) File.Delete(oldest);
                for (int i = MaxLogBackups - 1; i >= 1; i--)
                {
                    string src = path + "." + i;
                    string dst = path + "." + (i + 1);
                    if (File.Exists(src)) File.Move(src, dst);
                }
                File.Move(path, path + ".1");
            }
            catch { }
        }

        private static void AppendBackendLog(string path, string line)
        {
            try
            {
                lock (_logLock)
                {
                    RotateLogIfNeeded(path);
                    File.AppendAllText(path, line + Environment.NewLine, Encoding.UTF8);
                }
            }
            catch { }
        }

        private static bool IsLocalAppUri(string uri)
        {
            if (string.IsNullOrEmpty(uri)) return true;
            if (uri.StartsWith("about:", StringComparison.OrdinalIgnoreCase) ||
                uri.StartsWith("data:", StringComparison.OrdinalIgnoreCase) ||
                uri.StartsWith("blob:", StringComparison.OrdinalIgnoreCase))
                return true;
            Uri u;
            if (!Uri.TryCreate(uri, UriKind.Absolute, out u)) return true;
            return string.Equals(u.Host, "127.0.0.1", StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(u.Host, "localhost", StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsExternalOAuthUri(string uri)
        {
            Uri u;
            if (!Uri.TryCreate(uri, UriKind.Absolute, out u)) return false;
            string host = (u.Host ?? "").ToLowerInvariant();
            return host.Contains("accounts.google.com") ||
                   host.Contains("facebook.com") ||
                   host.Contains("instagram.com") ||
                   host.Contains("tiktok.com") ||
                   host.Contains("tiktokapis.com");
        }

        private static void OpenExternalUrl(string uri)
        {
            try
            {
                Process.Start(new ProcessStartInfo(uri) { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                Log("WARN", "Could not open external URL " + uri + ": " + ex.Message);
            }
        }

        private const string SPLASH_HTML = "<!doctype html><html><head><meta charset='utf-8'><style>" +
            "html,body{margin:0;height:100%;background:#000;color:#eef2f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;display:grid;place-items:center;overflow:hidden;user-select:none}" +
            ".box{display:flex;flex-direction:column;align-items:center;gap:18px;text-align:center}" +
            ".bar{width:180px;height:3px;background:rgba(255,255,255,0.12);border-radius:99px;overflow:hidden}" +
            ".bar i{display:block;height:100%;width:45%;background:linear-gradient(90deg,#a3e635,#38bdf8);border-radius:99px;animation:s 1.1s ease-in-out infinite}" +
            "@keyframes s{0%{transform:translateX(-110%)}100%{transform:translateX(260%)}}" +
            "p{margin:0;font-size:13px;color:#9ba6b8;letter-spacing:.3px}" +
            "</style></head><body><div class='box'>" +
            "<svg width='72' height='72' viewBox='0 0 128 128' fill='none'><rect x='4' y='4' width='120' height='120' rx='30' fill='#090B10' stroke='rgba(255,255,255,0.22)' stroke-width='3'/><rect x='32' y='28' width='16' height='72' rx='8' fill='#F8FAFC'/><path d='M56 64 L88 30 C92 26 98 28 98 34 L98 44 L72 64 L98 84 L98 94 C98 100 92 102 88 98 Z' fill='#A3E635'/></svg>" +
            "<div style='font-size:20px;font-weight:800;letter-spacing:1.5px'>KLYP <span style='color:#A3E635'>STUDIO</span></div>" +
            "<div class='bar'><i></i></div><p>Starting studio engine…</p></div></body></html>";

        private static void ShowSplashWindow()
        {
            if (_mainForm == null || _mainForm.IsDisposed)
            {
                string wvDir = Path.Combine(_dataRoot, "webview2-profile");
                Directory.CreateDirectory(wvDir);
                string icoPath = Path.Combine(_installDir, "klyp-studio.ico");
                _mainForm = new KlypMainForm(wvDir, icoPath);
                _mainForm.NavigateHtml(SPLASH_HTML);
                _mainForm.Show();
                _mainForm.Activate();
            }
        }

        private sealed class KlypMainForm : Form
        {
            private readonly WebView2 _wv;
            private readonly string _profileDir;
            private string _pendingUrl;
            private string _pendingHtml;
            private bool _wvReady = false;

            public KlypMainForm(string profileDir, string icoPath)
            {
                _profileDir = profileDir;
                AutoScaleMode = AutoScaleMode.Dpi;
                Text = "KLYP STUDIO";
                BackColor = Color.Black;
                Size = new Size(1360, 860);
                MinimumSize = new Size(920, 620);
                StartPosition = FormStartPosition.CenterScreen;
                try { if (File.Exists(icoPath)) Icon = new Icon(icoPath); } catch { }

                _wv = new WebView2
                {
                    Dock = DockStyle.Fill,
                    DefaultBackgroundColor = Color.Black,
                    CreationProperties = new CoreWebView2CreationProperties { UserDataFolder = _profileDir },
                };
                Controls.Add(_wv);
                FormClosing += OnFormClosing;
                InitWebViewAsync();
            }

            private async void InitWebViewAsync()
            {
                try
                {
                    await _wv.EnsureCoreWebView2Async(null);
                    _wvReady = true;
                    _wv.CoreWebView2.Settings.AreDefaultContextMenusEnabled = true;
                    _wv.CoreWebView2.Settings.IsStatusBarEnabled = false;
                    _wv.CoreWebView2.NewWindowRequested += (s, ev) =>
                    {
                        string u = ev.Uri ?? "";
                        ev.Handled = true;
                        if (!IsLocalAppUri(u) || IsExternalOAuthUri(u))
                            OpenExternalUrl(u);
                        else
                            _wv.CoreWebView2.Navigate(u);
                    };
                    _wv.CoreWebView2.NavigationStarting += (s, ev) =>
                    {
                        string u = ev.Uri ?? "";
                        if (!IsLocalAppUri(u) || IsExternalOAuthUri(u))
                        {
                            ev.Cancel = true;
                            OpenExternalUrl(u);
                        }
                    };
                    if (!string.IsNullOrEmpty(_pendingUrl))
                    {
                        _wv.CoreWebView2.Navigate(_pendingUrl);
                        _pendingUrl = null;
                        _pendingHtml = null;
                    }
                    else if (!string.IsNullOrEmpty(_pendingHtml))
                    {
                        _wv.CoreWebView2.NavigateToString(_pendingHtml);
                        _pendingHtml = null;
                    }
                }
                catch (Exception ex)
                {
                    Log("ERROR", "WebView2 initialization failed: " + ex.Message);
                    MessageBox.Show("WebView2 initialization failed:\n" + ex.Message +
                        "\n\nPlease install Microsoft Edge WebView2 Runtime.", "KLYP STUDIO WebView2 Error",
                        MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
            }

            public void NavigateTo(string url)
            {
                if (string.IsNullOrEmpty(url)) return;
                _pendingHtml = null;
                if (_wvReady && _wv.CoreWebView2 != null)
                    _wv.CoreWebView2.Navigate(url);
                else
                    _pendingUrl = url;
            }

            public void NavigateHtml(string html)
            {
                if (string.IsNullOrEmpty(html)) return;
                if (_wvReady && _wv.CoreWebView2 != null)
                    _wv.CoreWebView2.NavigateToString(html);
                else
                    _pendingHtml = html;
            }

            private void OnFormClosing(object sender, FormClosingEventArgs e)
            {
                if (_shuttingDown) return;
                if (e.CloseReason == CloseReason.UserClosing && (_minimizeToTrayOnClose || _activeVideos > 0 || _activeClips > 0))
                {
                    e.Cancel = true;
                    Hide();
                    return;
                }
                ShutdownAndExit();
            }
        }

        private static void OpenOrFocusMainWindow(string url = null)
        {
            string targetUrl = string.IsNullOrEmpty(url) ? ("http://127.0.0.1:" + _activePort + "/app/videos") : url;
            Action act = () =>
            {
                if (_mainForm == null || _mainForm.IsDisposed)
                {
                    string wvDir = Path.Combine(_dataRoot, "webview2-profile");
                    Directory.CreateDirectory(wvDir);
                    string icoPath = Path.Combine(_installDir, "klyp-studio.ico");
                    _mainForm = new KlypMainForm(wvDir, icoPath);
                    _mainForm.NavigateTo(targetUrl);
                    _mainForm.Show();
                }
                else
                {
                    if (!_mainForm.Visible) _mainForm.Show();
                    if (_mainForm.WindowState == FormWindowState.Minimized) _mainForm.WindowState = FormWindowState.Normal;
                    if (!string.IsNullOrEmpty(url)) _mainForm.NavigateTo(targetUrl);
                }
                _mainForm.BringToFront();
                _mainForm.Activate();
                SetForegroundWindow(_mainForm.Handle);
            };
            if (_mainForm != null && !_mainForm.IsDisposed && _mainForm.InvokeRequired)
                _mainForm.BeginInvoke(act);
            else
                act();
        }

        private static bool FocusExistingWindow()
        {
            if (_mainForm != null && !_mainForm.IsDisposed)
            {
                OpenOrFocusMainWindow();
                return true;
            }
            try
            {
                int myPid = Process.GetCurrentProcess().Id;
                foreach (Process p in Process.GetProcessesByName("KLYP-STUDIO"))
                {
                    if (p.Id != myPid && p.MainWindowHandle != IntPtr.Zero)
                    {
                        ShowWindow(p.MainWindowHandle, 9);
                        SetForegroundWindow(p.MainWindowHandle);
                        return true;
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
                menu.Items.Add("Open KLYP STUDIO", null, (s, e) => OpenOrFocusMainWindow());
                menu.Items.Add("Minimize to Tray (Keep Running)", null, (s, e) =>
                {
                    try
                    {
                        if (_mainForm != null && !_mainForm.IsDisposed) _mainForm.Hide();
                    }
                    catch { }
                });
                _keepTrayItem = new ToolStripMenuItem("Keep Running in Tray on Window Close") { Checked = _minimizeToTrayOnClose, CheckOnClick = true };
                _keepTrayItem.CheckedChanged += (s, e) => { _minimizeToTrayOnClose = _keepTrayItem.Checked; };
                menu.Items.Add(_keepTrayItem);
                _startWinTrayItem = new ToolStripMenuItem("Start with Windows") { Checked = IsStartWithWindowsEnabled(), CheckOnClick = true };
                _startWinTrayItem.CheckedChanged += (s, e) => { SetStartWithWindows(_startWinTrayItem.Checked); };
                menu.Items.Add(_startWinTrayItem);
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Open Data Folder", null, (s, e) =>
                {
                    Process.Start(new ProcessStartInfo("explorer.exe", _dataDir) { UseShellExecute = true });
                });
                menu.Items.Add("Open logs", null, (s, e) =>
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
                _trayIcon.BalloonTipClicked += (s, e) => OpenOrFocusMainWindow();
                _trayIcon.DoubleClick += (s, e) => OpenOrFocusMainWindow();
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

        private static void KillProcessTree(int pid)
        {
            if (pid <= 0) return;
            try
            {
                var tk = new ProcessStartInfo
                {
                    FileName = "taskkill.exe",
                    Arguments = "/F /T /PID " + pid,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                using (var p = Process.Start(tk))
                {
                    if (p != null) p.WaitForExit(3000);
                }
            }
            catch { }
            try
            {
                var proc = Process.GetProcessById(pid);
                if (!proc.HasExited) proc.Kill();
            }
            catch { }
        }

        private static void KillOwnedBackendProcesses()
        {
            if (_backendPyPid > 0)
            {
                try
                {
                    var py = Process.GetProcessById(_backendPyPid);
                    if (!py.HasExited && py.ProcessName.ToLowerInvariant().Contains("python"))
                        KillProcessTree(_backendPyPid);
                }
                catch { }
            }
            if (_backendProc != null && !_backendProc.HasExited)
            {
                try
                {
                    string pn = _backendProc.ProcessName.ToLowerInvariant();
                    if (pn.Contains("python"))
                        KillProcessTree(_backendProc.Id);
                }
                catch { }
            }
        }

        private static void ShutdownGracefully()
        {
            try
            {
                if (_mainForm != null && !_mainForm.IsDisposed)
                {
                    try { _mainForm.Close(); } catch { }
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
                        KillProcessTree(pid);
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
