"""Opt-in per-user Windows sign-in launch for the installed application."""

import os
import subprocess
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "Project JARVIS"


class StartupError(RuntimeError):
    pass


def startup(action: str, bundle: Path | None) -> str:
    if os.name != "nt":
        raise StartupError("Sign-in startup is available on Windows.")
    import winreg

    executable = bundle / "JARVIS.exe" if bundle else None
    expected = subprocess.list2cmdline([str(executable)]) if executable else None
    if action == "enable" and (executable is None or not executable.is_file()):
        raise StartupError("Use the packaged JARVIS command to enable sign-in startup.")
    if action == "enable" and len(expected) > 260:
        raise StartupError("The executable path is too long for the Windows startup entry.")
    access = winreg.KEY_QUERY_VALUE
    if action != "status":
        access |= winreg.KEY_SET_VALUE
    open_key = winreg.CreateKeyEx if action == "enable" else winreg.OpenKey
    try:
        key = open_key(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access)
    except FileNotFoundError:
        if action == "enable":
            raise
        return "disabled"
    with key:
        try:
            current, kind = winreg.QueryValueEx(key, VALUE)
        except FileNotFoundError:
            current = kind = None
        if action == "enable":
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, expected)
        elif action == "disable" and kind is not None:
            winreg.DeleteValue(key, VALUE)
        elif action == "status":
            if kind is None:
                return "disabled"
            return "configured" if current == expected else "configured for another installation"
    return "configured" if action == "enable" else "disabled"
