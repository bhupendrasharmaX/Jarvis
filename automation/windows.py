import platform
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field

from tools.registry import Action, Arguments, Permission, Tool, ToolError


class ApplicationName(Arguments):
    app: Literal["notepad", "paint"]


class Command(Arguments):
    command: Literal["hostname", "identity"]


class WindowTarget(Arguments):
    pid: int = Field(gt=0)
    mode: Literal["minimize", "restore"]


def system_binary(filename):
    import win32api

    return Path(win32api.GetSystemDirectory()) / filename


def terminal(argv, run):
    run.check()
    # Each allowlisted program has fixed, small output and creates no child processes.
    with subprocess.Popen(
        argv,
        cwd=argv[0].parent,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        try:
            while True:
                run.check()
                try:
                    output, _ = process.communicate(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        if process.returncode:
            raise ToolError(f"Command exited with code {process.returncode}.")
        return output[:4096].decode("oem", errors="replace").strip()


class Windows:
    apps = {"notepad": "notepad.exe", "paint": "mspaint.exe"}
    commands = {"hostname": "hostname.exe", "identity": "whoami.exe"}

    def __init__(self):
        self.launched = {}

    def activity(self):
        return [
            {"pid": pid, "application": name, "exit_code": process.poll()}
            for pid, (name, process) in self.launched.items()
        ]

    def catalog(self):
        def system(p, r, s):
            return Action(
                {},
                lambda: {
                    "system": platform.system(),
                    "release": platform.release(),
                    "machine": platform.machine(),
                },
            )

        def processes(p, r, s):
            def collect():
                import psutil

                result = []
                for process in psutil.process_iter(["pid", "name"]):
                    r.check()
                    result.append(process.info)
                    if len(result) >= 512:
                        break
                return result

            return Action({}, collect)

        def discover(p, r, s):
            return Action(
                {},
                lambda: [name for name, exe in self.apps.items() if system_binary(exe).is_file()],
            )

        def launch(p, r, s):
            exe = system_binary(self.apps[p.app])
            if not exe.is_file():
                raise ToolError("Application is unavailable.")

            def start():
                if len(self.launched) >= 256:
                    raise ToolError("Session launch limit reached.")
                process = subprocess.Popen(
                    [str(exe)],
                    cwd=exe.parent,
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self.launched[process.pid] = (p.app, process)
                return {"created_pid": process.pid}

            return Action({"executable": str(exe), "arguments": []}, start)

        def command(p, r, s):
            exe = system_binary(self.commands[p.command])
            return Action({"executable": str(exe), "arguments": []}, lambda: terminal([exe], r))

        def window(p, r, s):
            import win32gui
            import win32process

            entry = self.launched.get(p.pid)
            if not entry or entry[1].poll() is not None:
                raise ToolError("Select a running application launched by this session.")
            handles = []

            def collect(hwnd, _):
                if (
                    win32gui.IsWindowVisible(hwnd)
                    and win32process.GetWindowThreadProcessId(hwnd)[1] == p.pid
                ):
                    handles.append(hwnd)
                return True

            win32gui.EnumWindows(collect, None)
            if not handles:
                raise ToolError("The launched process has no visible window.")
            hwnd = handles[0]

            def change():
                import ctypes

                if (
                    entry[1].poll() is not None
                    or win32process.GetWindowThreadProcessId(hwnd)[1] != p.pid
                ):
                    raise ToolError("Window ownership changed.")
                if not ctypes.windll.user32.ShowWindowAsync(
                    ctypes.c_void_p(hwnd), 6 if p.mode == "minimize" else 9
                ):
                    raise ToolError("Window request refused.")
                return {"requested": p.mode, "hwnd": hwnd}

            return Action(
                {"pid": p.pid, "app": entry[0], "window": hwnd, "operation": p.mode}, change
            )

        def clipboard(p, r, s):
            import win32clipboard as cb

            version = cb.GetClipboardSequenceNumber()

            def read():
                cb.OpenClipboard()
                try:
                    if cb.GetClipboardSequenceNumber() != version:
                        raise ToolError("Clipboard changed. Submit a new request.")
                    if not cb.IsClipboardFormatAvailable(13):
                        raise ToolError("Clipboard has no Unicode text.")
                    import ctypes

                    size = ctypes.windll.kernel32.GlobalSize
                    size.restype = ctypes.c_size_t
                    if not 0 < size(ctypes.c_void_p(cb.GetClipboardDataHandle(13))) <= 65536:
                        raise ToolError("Clipboard text exceeds the size limit.")
                    return cb.GetClipboardData(13)[:4096]
                finally:
                    cb.CloseClipboard()

            return Action(
                {
                    "scope": "Display up to 4096 characters of current clipboard text locally",
                    "clipboard_revision": version,
                },
                read,
            )

        safe, ask = Permission.SAFE, Permission.APPROVAL
        return (
            Tool("system.info", "Windows release and architecture.", Arguments, safe, system),
            Tool("process.list", "List process names and IDs.", Arguments, safe, processes),
            Tool(
                "apps.list",
                "Discover installed launchable system applications.",
                Arguments,
                safe,
                discover,
            ),
            Tool(
                "apps.launch",
                "Launch a catalog application without arguments.",
                ApplicationName,
                ask,
                launch,
            ),
            Tool(
                "apps.activity",
                "Show session launches, PIDs and observed exit codes.",
                Arguments,
                safe,
                lambda p, r, s: Action({}, self.activity),
            ),
            Tool(
                "windows.manage",
                "Minimize or restore a session-owned window.",
                WindowTarget,
                ask,
                window,
            ),
            Tool(
                "clipboard.read",
                "Read current clipboard text into the desktop result pane.",
                Arguments,
                ask,
                clipboard,
            ),
            Tool(
                "terminal.run",
                "Run a fixed informational Windows executable.",
                Command,
                ask,
                command,
            ),
        )
