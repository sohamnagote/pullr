PULLR — Standalone Windows Desktop Application
==============================================

Quick Start
-----------
1. Run PULLR-Setup.exe (or Install-PULLR.ps1) to install PULLR to:
   %LOCALAPPDATA%\Programs\PULLR
2. Double-click the "PULLR" icon on your Desktop to launch PULLR.
3. Closing the PULLR application window or choosing "Quit PULLR" from the
   system tray cleanly stops the local PULLR background server.

Paths
-----
- Application binaries : %LOCALAPPDATA%\Programs\PULLR
- User data & database : %LOCALAPPDATA%\PULLR\data
- Application logs     : %LOCALAPPDATA%\PULLR\logs
- Pre-install backups  : %LOCALAPPDATA%\PULLR\backups

Utilities
---------
- Install-PULLR.ps1   : Install or repair PULLR while preserving user data.
- Stop-PULLR.ps1      : Gracefully stop PULLR background processes.
- Uninstall-PULLR.ps1 : Remove PULLR binaries and shortcuts (preserves user data by default).
