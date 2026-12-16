"""Local NTFS workspace operations. Hold directory handles across preview and use."""

import ctypes
import os
import re
from contextlib import ExitStack
from pathlib import Path, PureWindowsPath
from threading import Lock

from pydantic import Field

from tools.registry import Action, Arguments, Permission, Tool, ToolError

MAX_BYTES = 32768
COMPONENT = re.compile(r"[\w -][\w .-]{0,119}\Z")


class Target(Arguments):
    path: str = Field(min_length=1, max_length=480)


class Content(Target):
    content: str = Field(max_length=MAX_BYTES)


class Search(Arguments):
    query: str = Field(min_length=1, max_length=100)


def parts(value: str) -> tuple[str, ...]:
    segments = value.replace("\\", "/").split("/")
    for part in segments:
        if (
            not COMPONENT.fullmatch(part)
            or part.endswith((" ", "."))
            or (
                os.path.isreserved(part)
                if hasattr(os.path, "isreserved")
                else PureWindowsPath(part).is_reserved()
            )
            or part.startswith(".")
        ):
            raise ToolError("Use relative workspace names without traversal, devices or streams.")
    return tuple(segments)


class Files:
    def __init__(self, root: Path | None):
        self._scope_lock = Lock()
        self.root = None
        self.identity = None
        self.revision = 0
        if root is not None:
            self.grant(root)

    def grant(self, root: Path | None):
        identity = None
        if root is not None:
            import win32file as wf

            with ExitStack() as stack:
                info = wf.GetFileInformationByHandle(self.guard(root, stack, True))
                identity = (info[4], info[8], info[9])
        with self._scope_lock:
            self.root, self.identity = root, identity
            self.revision += 1

    def check_scope(self, revision):
        if self.revision != revision:
            raise ToolError("Workspace permission changed.")

    def guard(self, path: Path, stack: ExitStack, directory: bool, access: int = 0, share: int = 1):
        import win32file as wf

        flags = 0x00200000 | (
            0x02000000 if directory else 0
        )  # open reparse point / backup semantics
        handle = wf.CreateFile(str(path), access, share, None, 3, flags, None)
        stack.callback(handle.Close)
        info = wf.GetFileInformationByHandle(handle)
        final = wf.GetFinalPathNameByHandle(handle, 0)
        if (
            info[0] & 0x400
            or bool(info[0] & 0x10) != directory
            or not directory
            and info[7] != 1
            or os.path.normcase(final) != os.path.normcase("\\\\?\\" + str(path))
        ):
            raise ToolError("Linked, redirected or unexpected workspace object.")
        return handle

    def directory(self, names: tuple[str, ...], stack: ExitStack) -> Path:
        import win32file as wf

        if self.root is None:
            raise ToolError("Choose a dedicated workspace folder first.")
        current = self.root
        # Keep the path to the granted folder stable for operations that create children by name.
        for ancestor in reversed(current.parents):
            if ancestor.parent != ancestor:
                self.guard(ancestor, stack, True, share=3)
        info = wf.GetFileInformationByHandle(self.guard(current, stack, True))
        if self.identity and self.identity != (info[4], info[8], info[9]):
            raise ToolError("Granted workspace changed.")
        for name in names:
            current /= name
            self.guard(current, stack, True)
        return current

    def prepare(self, operation, params, run, stack):
        with self._scope_lock:
            revision = self.revision
            if operation in ("list", "search"):
                base = parts(params.path) if operation == "list" and params.path != "root" else ()
                self.directory(base, stack)
                query = params.query if operation == "search" else ""
                return Action({}, lambda: self.scan(base, run, revision, query))
            action = self.prepare_file(operation, params, run, stack)

        def execute():
            with self._scope_lock:
                self.check_scope(revision)
                run.check()
                return action.execute()

        return Action(action.preview, execute)

    def prepare_file(self, operation, params, run, stack):
        import win32file as wf

        names = parts(params.path)
        parent = self.directory(names[:-1], stack)
        path = parent / names[-1]
        preview = {"target": str(path)}
        if operation == "mkdir":
            return Action(preview, lambda: self.mkdir(path))
        if path.suffix.lower() not in {".txt", ".md", ".csv"}:
            raise ToolError("Only workspace .txt, .md and .csv files are supported.")
        content = getattr(params, "content", "").encode("utf-8")
        if len(content) > MAX_BYTES:
            raise ToolError("Content exceeds the UTF-8 size limit.")
        if operation == "create":
            if os.path.lexists(path):
                raise ToolError("Target already exists.")

            def create():
                new = wf.CreateFile(str(path), 0x40010000, 0, None, 1, 0x80, None)
                try:
                    if content:
                        wf.WriteFile(new, content)
                    wf.FlushFileBuffers(new)
                except Exception:
                    self.mark_deleted(new)
                    raise
                finally:
                    new.Close()
                return str(path)

            return Action(preview | {"new_text": params.content}, create)
        access = 0x80000000 | {"read": 0, "edit": 0x40000000, "delete": 0x10000}[operation]
        handle = self.guard(path, stack, False, access)
        size = wf.GetFileSize(handle)
        if size > MAX_BYTES:
            raise ToolError("File exceeds size limit.")
        old = wf.ReadFile(handle, size)[1] if size else b""
        text = old.decode("utf-8")
        if operation == "read":
            return Action(preview, lambda: text)
        if operation == "delete":

            def remove():
                self.mark_deleted(handle)
                return str(path)

            return Action(preview | {"delete_text": text}, remove)

        def write(data):
            wf.SetFilePointer(handle, 0, 0)
            if data:
                wf.WriteFile(handle, data)
            wf.SetEndOfFile(handle)
            wf.FlushFileBuffers(handle)

        def edit():
            try:
                write(content)
            except Exception:
                write(old)
                raise
            return str(path)

        return Action(preview | {"old_text": text, "new_text": params.content}, edit)

    @staticmethod
    def mark_deleted(handle):
        disposition = ctypes.c_ubyte(1)
        if not ctypes.windll.kernel32.SetFileInformationByHandle(
            ctypes.c_void_p(int(handle)), 4, ctypes.byref(disposition), 1
        ):
            raise ToolError("Windows refused file deletion.")

    @staticmethod
    def mkdir(path):
        path.mkdir()
        return str(path)

    def scan(self, base, run, revision, query):
        results = []
        pending = [()]
        visited = 0
        truncated = False
        while pending:
            run.check()
            rel = pending.pop()
            with ExitStack() as stack:
                with self._scope_lock:
                    self.check_scope(revision)
                    parent = self.directory(base + rel, stack)
                with os.scandir(parent) as entries:
                    for item in entries:
                        run.check()
                        visited += 1
                        if visited > 4096 or len(results) >= 200:
                            truncated = True
                            break
                        try:
                            parts(item.name)
                        except ToolError:
                            continue
                        stat = item.stat(follow_symlinks=False)
                        if stat.st_file_attributes & 0x400:
                            continue
                        sub = (*rel, item.name)
                        if query.casefold() in item.name.casefold():
                            results.append(str(Path(*sub)))
                        if query and stat.st_file_attributes & 0x10 and len(sub) < 8:
                            pending.append(sub)
            if truncated:
                break
        with self._scope_lock:
            self.check_scope(revision)
            run.check()
            return {"entries": results, "truncated": truncated}

    def catalog(self):
        from functools import partial

        tools = []
        for name, desc, schema in (
            ("list", "List a relative folder (root lists workspace).", Target),
            ("read", "Read a small UTF-8 document.", Target),
            ("mkdir", "Create one folder.", Target),
            ("create", "Create a new document.", Content),
            ("edit", "Replace a document's text.", Content),
            ("delete", "Delete one document.", Target),
        ):
            tools.append(
                Tool(
                    "files." + name,
                    desc,
                    schema,
                    Permission.SAFE if name in ("list", "read") else Permission.APPROVAL,
                    partial(self.prepare, name),
                )
            )

        tools.append(
            Tool(
                "files.search",
                "Find names containing a literal substring.",
                Search,
                Permission.SAFE,
                partial(self.prepare, "search"),
            )
        )
        return tuple(tools)
