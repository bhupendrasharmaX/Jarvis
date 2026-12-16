"""Application-facing gateway for structured action proposals, isolated from text generation."""

import ctypes
import os
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from threading import Event

from agents import report_tools
from agents.commands import Commands
from agents.engine import AgentExecutor
from agents.sharing import COPY_REPORT
from ai.conversation import Approval, Conversation
from automation.android import Android
from automation.files import Files
from automation.windows import Windows
from config.settings import Settings
from database.conversations import Conversations
from database.store import Database
from integrations import documents
from integrations.catalog import network_tools
from scheduler.local import LocalSchedules
from tools.registry import Denied, Registry, ToolError
from vision.session import VisionSession


class Orchestrator:
    def __init__(self, db: Database, approve, settings=None):
        self.files = Files(None)
        self.windows = Windows()
        self.schedules = LocalSchedules(db)
        self.phone = Android(settings or Settings)
        self.registry = Registry(
            db,
            self.files.catalog()
            + self.windows.catalog()
            + self.phone.catalog()
            + report_tools.catalog(self.files)
            + (COPY_REPORT,)
            + documents.catalog(self.files)
            + self.schedules.catalog()
            + network_tools(db, settings or Settings),
            approve,
            self.standard_user,
        )
        self.agent = AgentExecutor(self.registry, self.files)
        self.commands = Commands(self.registry)
        self.vision = VisionSession(Conversations(db).reserve)

    @staticmethod
    def standard_user() -> None:
        if os.name != "nt" or ctypes.windll.shell32.IsUserAnAdmin():
            raise Denied("Automation requires a standard Windows user process.")

    def grant_workspace(self, path: Path) -> None:
        import win32api
        import win32file
        from win32com.shell import shell, shellcon

        if (
            not path.is_absolute()
            or path.anchor.startswith("\\\\")
            or path == Path(path.anchor)
            or not path.is_dir()
            or path.resolve() != path
            or win32file.GetDriveType(path.anchor) != 3
            or win32api.GetVolumeInformation(path.anchor)[4] != "NTFS"
        ):
            raise ToolError("Choose a dedicated directory on a fixed local drive.")
        protected = [Path(win32api.GetWindowsDirectory()), Path.home()]
        if any(p.is_relative_to(path) for p in protected):
            raise ToolError("Choose a dedicated workspace subfolder.")
        for folder in (
            shellcon.CSIDL_PROGRAM_FILES,
            shellcon.CSIDL_APPDATA,
            shellcon.CSIDL_LOCAL_APPDATA,
            shellcon.CSIDL_COMMON_APPDATA,
            shellcon.CSIDL_PROGRAM_FILESX86,
        ):
            value = shell.SHGetFolderPath(0, folder, 0, 0)
            if value and (path.is_relative_to(Path(value)) or Path(value).is_relative_to(path)):
                raise ToolError("System and application data directories are restricted.")
        if path.is_relative_to(protected[0]) or any(p.startswith(".") for p in path.parts):
            raise ToolError("System and hidden directories are restricted.")
        self.files.grant(path)

    def revoke_workspace(self) -> None:
        self.files.grant(None)

    def converse(
        self,
        conversation: Conversation,
        prompt: str,
        cloud: bool,
        approve: Approval,
        cancel: Event,
        on_text: Callable[[str], None],
    ) -> bool:
        """A text delta is display data, never a tool proposal."""
        with closing(
            conversation.stream(prompt, request_cloud=cloud, private=not cloud, approve=approve)
        ) as stream:
            for chunk in stream:
                if cancel.is_set():
                    return False
                on_text(chunk)
        return True

    def execute(self, name: str, arguments: dict, cancel: Event):
        return self.registry.dispatch(name, arguments, cancel)
