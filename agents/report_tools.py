"""Read-only report sources inside the user-selected NTFS workspace."""

import re
from functools import partial
from time import time

from automation.files import MAX_BYTES, Files
from security.private_text import sensitive
from tools.registry import Action, Arguments, Permission, Tool, ToolError

MAX_ITEMS = 40
REFLOG = (".git", "logs", "HEAD")
TASKS = ("TASKS.md",)
COMMIT = re.compile(
    r"(?:[a-f0-9]{40}|[a-f0-9]{64}) (?P<sha>[a-f0-9]{40}|[a-f0-9]{64}) "
    r"[^\t]+ (?P<stamp>[0-9]{1,12}) [+-][0-9]{4}\t"
    r"commit(?: \((?:initial|amend|merge)\))?: (?P<title>.+)"
)
CHECKBOX = re.compile(r"\s*[-*+]\s+\[([ xX])\]\s+(.+)")


def _commits(data, partial_file, run):
    commits = []
    notes = ["Local HEAD reflog commit entries from the last seven days."]
    if data is None:
        return [], "Local HEAD reflog unavailable."
    if partial_file:
        notes.append("Only the latest 32 KiB were examined.")
    now = int(time())
    seen = set()
    for line in reversed(data.splitlines()):
        run.check()
        match = COMMIT.fullmatch(line)
        if not match or not now - 7 * 86400 <= int(match["stamp"]) <= now:
            continue
        if match["sha"] in seen or sensitive(match["title"]):
            continue
        if len(commits) == MAX_ITEMS:
            notes.append("Showing the latest 40 qualifying commits.")
            break
        seen.add(match["sha"])
        commits.append(f"{match['sha'][:12]} {match['title'][:200]}")
    if not commits:
        notes.append("No qualifying entries found in the examined data.")
    return commits, " ".join(notes)


def _tasks(data, run):
    completed, outstanding = [], []
    if data is None:
        return completed, outstanding, "TASKS.md unavailable."
    note = "Current checkboxes from TASKS.md. Completion dates are unknown."
    fence = ""
    for line in data.splitlines():
        run.check()
        stripped = line.lstrip()
        if fence:
            if stripped.rstrip().startswith(fence) and set(stripped.rstrip()) == {fence[0]}:
                fence = ""
            continue
        marker = re.match(r"^`{3,}|^~{3,}", stripped)
        if marker:
            fence = marker[0]
            continue
        match = CHECKBOX.fullmatch(line)
        if not match or sensitive(match[2]):
            continue
        if len(completed) + len(outstanding) == MAX_ITEMS:
            note += " Showing the first 40 qualifying items."
            break
        target = outstanding if match[1] == " " else completed
        target.append(match[2].strip()[:200])
    return completed, outstanding, note


def _prepare(files, components, _params, run, stack):
    import pywintypes
    import win32file as wf

    with files._scope_lock:
        revision = files.revision
        root = files.directory((), stack)
        if sensitive(root.name):
            raise ToolError("Select a workspace with a non-sensitive project name.")

    def read():
        with files._scope_lock:
            files.check_scope(revision)
            run.check()
            data = None
            partial_file = False
            directory = root
            try:
                for name in components[:-1]:
                    directory /= name
                    files.guard(directory, stack, True)
                handle = files.guard(directory / components[-1], stack, False, 0x80000000)
            except pywintypes.error as error:
                if error.winerror not in (2, 3):
                    raise
            else:
                size = wf.GetFileSize(handle)
                if size > MAX_BYTES:
                    if components == TASKS:
                        raise ToolError("TASKS.md exceeds the 32 KiB document limit.")
                    wf.SetFilePointer(handle, -MAX_BYTES, 2)
                    partial_file = True
                raw = wf.ReadFile(handle, min(size, MAX_BYTES))[1] if size else b""
                if partial_file:
                    raw = raw.partition(b"\n")[2]
                try:
                    data = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    raise ToolError("The report source contains invalid UTF-8.") from None
            if components == REFLOG:
                commits, note = _commits(data, partial_file, run)
                return {"project": root.name, "commits": commits, "note": note}
            completed, outstanding, note = _tasks(data, run)
            return {
                "project": root.name,
                "completed": completed,
                "outstanding": outstanding,
                "note": note,
            }

    return Action({"workspace": str(root), "source": "/".join(components)}, read)


def catalog(files: Files) -> tuple[Tool, ...]:
    return (
        Tool(
            "project.weekly_commits",
            "Read recent local commit activity from the workspace HEAD reflog.",
            Arguments,
            Permission.APPROVAL,
            partial(_prepare, files, REFLOG),
        ),
        Tool(
            "project.tasks",
            "Read completed and outstanding checkboxes from the workspace TASKS.md.",
            Arguments,
            Permission.SAFE,
            partial(_prepare, files, TASKS),
        ),
    )
