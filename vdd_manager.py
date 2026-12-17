"""Manage a Windows Indirect Display Driver (VDD) virtual monitor.

This module tries several common helpers (devcon/nefconw/Virtual Display
Driver control tools, Parsec VDD). If none is available it fails gracefully
and points the user to install one.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import time
import webbrowser

VDD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "drivers", "vdd")


def _monitor_count():
    try:
        import mss

        with mss.mss() as s:
            return len(s.monitors)
    except Exception:
        return 0


def _find_tool(names):
    for n in names:
        if os.path.isdir(VDD_DIR):
            for root, _, files in os.walk(VDD_DIR):
                for f in files:
                    if f.lower() == n.lower():
                        return os.path.join(root, f)
        p = shutil.which(n)
        if p:
            return p
    return None


def _run(cmd, elevated=False, timeout=30):
    try:
        if elevated and sys.platform == "win32":
            ctypes.windll.shell32.ShellExecuteW(None, "runas", cmd[0], " ".join(cmd[1:]), None, 1)
            return True, "elevated launch requested"
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out = (r.stdout or "") + (r.stderr or "")
        return r.returncode == 0, out.strip()
    except Exception as e:
        return False, str(e)


def is_driver_installed():
    try:
        out = subprocess.run(
            ["pnputil", "/enum-devices"], capture_output=True, text=True, timeout=20
        )
        text = ((out.stdout or "") + (out.stderr or "")).lower()
        for key in ("parsec vdd", "virtual display", "iddsample", "virtual-display"):
            if key in text:
                return True
    except Exception:
        pass
    if os.path.isdir(VDD_DIR):
        for f in os.listdir(VDD_DIR):
            if f.lower().endswith((".inf", ".sys", ".cat")):
                return True
    return False


def apply_extend_topology():
    try:
        user32 = ctypes.windll.user32
        SDC_TOPOLOGY_EXTEND = 0x00000004
        SDC_APPLY = 0x00000080
        user32.SetDisplayConfig(0, None, 0, None, SDC_APPLY | SDC_TOPOLOGY_EXTEND)
    except Exception:
        pass


def attach_virtual_display(width=1920, height=1080, refresh=60, timeout=3.0):
    baseline = _monitor_count()
    tools = ["VirtualDisplayDriverControl.exe", "vdd_control.exe", "devcon.exe", "nefconw.exe"]
    tool = _find_tool(tools)
    if tool:
        for args in (["add", f"{width}x{height}@{refresh}"], ["enable"], ["install"]):
            ok, _ = _run([tool] + args)
            if ok:
                break
    apply_extend_topology()
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _monitor_count() > baseline:
            return True
        time.sleep(0.25)
    return _monitor_count() > baseline


def detach_virtual_display(timeout=3.0):
    baseline = _monitor_count()
    tools = ["VirtualDisplayDriverControl.exe", "vdd_control.exe", "devcon.exe", "nefconw.exe"]
    tool = _find_tool(tools)
    if tool:
        for args in (["remove"], ["disable"], ["uninstall"]):
            ok, _ = _run([tool] + args)
            if ok:
                break
    apply_extend_topology()
    deadline = time.time() + timeout
    while time.time() < deadline and _monitor_count() >= baseline:
        time.sleep(0.25)
    return True


def setup_driver():
    installers = []
    if os.path.isdir(VDD_DIR):
        for f in os.listdir(VDD_DIR):
            if f.lower().endswith((".exe", ".msi")):
                installers.append(os.path.join(VDD_DIR, f))
    if installers:
        _run([installers[0]], elevated=True)
        return True, "Launched installer with administrator rights."
    try:
        webbrowser.open("https://github.com/nomi-san/parsec-vdd/releases")
    except Exception:
        pass
    return False, (
        "No VDD installer found in drivers/vdd/. Opened Parsec VDD download page: "
        "https://github.com/nomi-san/parsec-vdd/releases\n"
        "Direct installer: https://builds.parsec.app/vdd/parsec-vdd-0.46.0.0.exe\n"
        "Install a Virtual Display Driver, then restart this app."
    )
