r"""
Windows Setup Wizard for IDS SOR Microscope Studio v2.0.
Installs the standalone executable to %LOCALAPPDATA%\IDS_SOR_Microscope (no admin needed),
creates Desktop & Start Menu shortcuts, registers Windows Uninstall entry, and checks
whether the IDS Software Suite uEye driver (uEye_api_64.dll) is present.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser
import winreg

APP_NAME = "IDS SOR Microscope Studio"
APP_VERSION = "2.0.0"
EXE_NAME = "IDS_SOR_Microscope.exe"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\IDS_SOR_Microscope"
IDS_DOWNLOAD_URL = "https://en.ids-imaging.com/download-ueye.html"


def resource_path(rel_path: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


def check_ueye_driver() -> bool:
    try:
        ctypes.WinDLL("uEye_api_64.dll")
        return True
    except OSError:
        return False


def create_shortcut(lnk_path: str, target_path: str, work_dir: str, icon_path: str, desc: str):
    ps = (
        "$s = (New-Object -COM WScript.Shell).CreateShortcut($env:LNK_PATH);"
        "$s.TargetPath = $env:TARGET_PATH;"
        "$s.WorkingDirectory = $env:WORK_DIR;"
        "$s.IconLocation = $env:ICON_PATH;"
        "$s.Description = $env:DESC_TEXT;"
        "$s.Save()"
    )
    env = os.environ.copy()
    env["LNK_PATH"] = lnk_path
    env["TARGET_PATH"] = target_path
    env["WORK_DIR"] = work_dir
    env["ICON_PATH"] = icon_path
    env["DESC_TEXT"] = desc
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
    )


def register_uninstaller(install_dir: str, uninstall_bat: str, icon_path: str, size_kb: int):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Operando ALD / SOR Research Lab")
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, install_dir)
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, icon_path)
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'cmd.exe /c "{uninstall_bat}"')
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)


def write_uninstall_script(install_dir: str, desktop_lnk: str, start_dir: str) -> str:
    bat_path = os.path.join(install_dir, "Uninstall.bat")
    lines = [
        "@echo off",
        f"echo Uninstalling {APP_NAME}...",
        f"taskkill /F /IM {EXE_NAME} >nul 2>&1",
        f'if exist "{desktop_lnk}" del /F /Q "{desktop_lnk}"',
        f'if exist "{start_dir}" rmdir /S /Q "{start_dir}"',
        f'reg delete "HKCU\\{UNINSTALL_KEY}" /f >nul 2>&1',
        f'start "" /B cmd /c "timeout /t 2 /nobreak >nul & rmdir /S /Q \\"{install_dir}\\""',
        "echo Uninstall complete.",
    ]
    with open(bat_path, "w", encoding="utf-8") as f:
        f.write("\r\n".join(lines) + "\r\n")
    return bat_path


class InstallerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} v{APP_VERSION} — Setup")
        self.geometry("560x430")
        self.resizable(False, False)

        ico = resource_path(os.path.join("assets", "icon.ico"))
        if os.path.isfile(ico):
            try:
                self.iconbitmap(ico)
            except Exception:
                pass

        self.driver_ok = check_ueye_driver()
        default_dir = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "IDS_SOR_Microscope")
        self.install_dir = tk.StringVar(value=default_dir)
        self.var_desktop = tk.BooleanVar(value=True)
        self.var_startmenu = tk.BooleanVar(value=True)
        self.var_launch = tk.BooleanVar(value=True)

        self._build_ui()

    def _build_ui(self):
        hdr = tk.Frame(self, bg="#0f1c2e", height=74)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(hdr, text=f"{APP_NAME}  v{APP_VERSION}", fg="#ffffff", bg="#0f1c2e", font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=20, pady=(14, 2))
        tk.Label(hdr, text="Operando ALD & 2D Surface Optical Reflectometry Suite (Windows 64-bit)", fg="#9cb4d0", bg="#0f1c2e", font=("Segoe UI", 9)).pack(anchor="w", padx=20)

        body = tk.Frame(self, padx=20, pady=14)
        body.pack(fill="both", expand=True)

        # Driver check card
        drv_frame = tk.LabelFrame(body, text="System & Camera Driver Check", padx=10, pady=8, font=("Segoe UI", 9, "bold"))
        drv_frame.pack(fill="x", pady=(0, 12))
        if self.driver_ok:
            tk.Label(drv_frame, text="IDS Software Suite (uEye_api_64.dll): Detected — Ready for live IDS cameras.", fg="#127a43", font=("Segoe UI", 9)).pack(anchor="w")
        else:
            tk.Label(
                drv_frame,
                text="IDS Software Suite (uEye_api_64.dll): Not detected on this PC.\nThe app will install and run in Demo Mode until you install the IDS uEye driver.",
                fg="#b85d00",
                justify="left",
                font=("Segoe UI", 9),
            ).pack(anchor="w")
            ttk.Button(drv_frame, text="Open IDS Software Suite Download Page", command=lambda: webbrowser.open(IDS_DOWNLOAD_URL)).pack(anchor="w", pady=(6, 0))

        # Install location
        tk.Label(body, text="Installation Folder (no administrator password required):", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        row = tk.Frame(body)
        row.pack(fill="x", pady=(4, 12))
        ttk.Entry(row, textvariable=self.install_dir).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse...", command=self._browse).pack(side="left", padx=(6, 0))

        # Options
        ttk.Checkbutton(body, text="Create Desktop shortcut", variable=self.var_desktop).pack(anchor="w", pady=2)
        ttk.Checkbutton(body, text="Create Start Menu shortcut", variable=self.var_startmenu).pack(anchor="w", pady=2)
        ttk.Checkbutton(body, text=f"Launch {APP_NAME} when finished", variable=self.var_launch).pack(anchor="w", pady=2)

        # Progress
        self.status_lbl = tk.Label(body, text="Ready to install.", fg="#445566", font=("Segoe UI", 9))
        self.status_lbl.pack(anchor="w", pady=(14, 4))
        self.progress = ttk.Progressbar(body, mode="determinate", maximum=100)
        self.progress.pack(fill="x")

        # Footer buttons
        foot = tk.Frame(self, padx=20, pady=12)
        foot.pack(fill="x")
        self.btn_install = ttk.Button(foot, text="Install", command=self._start_install)
        self.btn_install.pack(side="right")
        self.btn_cancel = ttk.Button(foot, text="Cancel", command=self.destroy)
        self.btn_cancel.pack(side="right", padx=(0, 8))

    def _browse(self):
        chosen = filedialog.askdirectory(initialdir=self.install_dir.get(), title="Select Installation Folder")
        if chosen:
            self.install_dir.set(chosen)

    def _set_progress(self, pct: int, msg: str):
        self.progress["value"] = pct
        self.status_lbl.config(text=msg)
        self.update_idletasks()

    def _start_install(self):
        self.btn_install.config(state="disabled")
        self.btn_cancel.config(state="disabled")
        threading.Thread(target=self._do_install, daemon=True).start()

    def _do_install(self):
        try:
            dest_dir = self.install_dir.get().strip()
            os.makedirs(dest_dir, exist_ok=True)
            self.after(0, self._set_progress, 20, "Copying application executable...")

            src_exe = resource_path(os.path.join("payload", EXE_NAME))
            dst_exe = os.path.join(dest_dir, EXE_NAME)
            shutil.copy2(src_exe, dst_exe)

            src_ico = resource_path(os.path.join("assets", "icon.ico"))
            dst_ico = os.path.join(dest_dir, "icon.ico")
            if os.path.isfile(src_ico):
                shutil.copy2(src_ico, dst_ico)

            self.after(0, self._set_progress, 55, "Creating shortcuts...")
            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(0, 0x0010, 0, 0, buf)
            desktop_dir = buf.value if buf.value and os.path.isdir(buf.value) else os.path.join(os.path.expanduser("~"), "Desktop")
            desktop_lnk = os.path.join(desktop_dir, f"{APP_NAME}.lnk")

            start_dir = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", APP_NAME)
            start_lnk = os.path.join(start_dir, f"{APP_NAME}.lnk")

            if self.var_desktop.get() and os.path.isdir(desktop_dir):
                create_shortcut(desktop_lnk, dst_exe, dest_dir, dst_ico, APP_NAME)
            if self.var_startmenu.get():
                os.makedirs(start_dir, exist_ok=True)
                create_shortcut(start_lnk, dst_exe, dest_dir, dst_ico, APP_NAME)

            self.after(0, self._set_progress, 80, "Registering uninstaller...")
            uninstall_bat = write_uninstall_script(dest_dir, desktop_lnk, start_dir)
            size_kb = os.path.getsize(dst_exe) // 1024
            register_uninstaller(dest_dir, uninstall_bat, dst_ico, size_kb)

            self.after(0, self._set_progress, 100, "Installation complete!")
            self.after(0, self._finish_ok, dst_exe)
        except Exception as exc:
            self.after(0, self._finish_err, str(exc))

    def _finish_ok(self, dst_exe: str):
        messagebox.showinfo("Setup Complete", f"{APP_NAME} v{APP_VERSION} has been installed successfully!")
        if self.var_launch.get():
            subprocess.Popen([dst_exe], cwd=os.path.dirname(dst_exe))
        self.destroy()

    def _finish_err(self, err: str):
        messagebox.showerror("Installation Error", f"Installation failed:\n{err}")
        self.btn_install.config(state="normal")
        self.btn_cancel.config(state="normal")


if __name__ == "__main__":
    app = InstallerApp()
    app.mainloop()
