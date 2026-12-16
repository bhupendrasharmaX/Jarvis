"""Bounded local workflows. All access to the computer goes through Registry.dispatch."""

import re
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from time import monotonic

from agents.history import TaskHistory
from tools.registry import Denied, Permission, ResourceBusy, Run, ToolError

MAX_STEPS = 6
MAX_ATTEMPTS = 8
TASK_SECONDS = 120
REPORT_FILE = "weekly-development-report.md"


@dataclass(frozen=True)
class Plan:
    intent: str
    tools: tuple[str, ...]


class TaskPlanner:
    def plan(self, request: str) -> Plan:
        if not isinstance(request, str) or len(request) > 256:
            raise ToolError("Enter a short supported task.")
        phrase = " ".join(request.casefold().strip().rstrip(".!").split())
        if re.fullmatch(
            r"(?:(?:prepare|generate|create) (?:a |the )?)?system status report", phrase
        ):
            return self.decompose("System status report")
        match = re.fullmatch(
            r"(?:(?:prepare|generate|create)(?: and (save|copy))? (?:a |the )?)?"
            r"weekly development report",
            phrase,
        )
        if not match:
            raise ToolError("Choose a weekly development report or a system status report.")
        intent = {
            None: "Weekly development report",
            "save": "Save weekly development report",
            "copy": "Copy weekly development report",
        }[match[1]]
        return self.decompose(intent)

    @staticmethod
    def decompose(intent: str) -> Plan:
        if intent == "System status report":
            return Plan(intent, ("system.info", "process.list"))
        tail = {
            "Save weekly development report": ("files.create", "files.read"),
            "Copy weekly development report": ("reports.copy",),
            "Weekly development report": (),
        }[intent]
        return Plan(intent, ("project.weekly_commits", "project.tasks", *tail))


def text_list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def verify(tool, result, report, sources):
    valid = False
    if tool in ("project.weekly_commits", "project.tasks") and isinstance(result, dict):
        fields = ("commits",) if tool == "project.weekly_commits" else ("completed", "outstanding")
        valid = (
            isinstance(result.get("project"), str)
            and bool(result["project"])
            and isinstance(result.get("note"), str)
            and all(text_list(result.get(field)) for field in fields)
        )
        if valid and tool == "project.tasks":
            valid = result["project"] == sources["project.weekly_commits"]["project"]
    elif tool == "system.info" and isinstance(result, dict):
        valid = all(
            isinstance(result.get(k), str) and result[k] for k in ("system", "release", "machine")
        )
    elif tool == "process.list" and isinstance(result, list):
        valid = bool(result) and all(
            isinstance(p, dict) and type(p.get("pid")) is int and isinstance(p.get("name"), str)
            for p in result
        )
    elif tool == "files.create":
        valid = isinstance(result, str) and Path(result).name == REPORT_FILE
    elif tool == "files.read":
        valid = result == report
    elif tool == "reports.copy":
        valid = result == {"verified_characters": len(report)}
    if not valid:
        raise ToolError(f"Could not verify the result of {tool}.")


def render(sources):
    if "system.info" in sources:
        system = sources["system.info"]
        return (
            f"{system['system']} {system['release']} ({system['machine']})\n"
            f"Processes observed: {len(sources['process.list'])}"
        )
    git = sources["project.weekly_commits"]
    tasks = sources["project.tasks"]
    lines = [f"# Weekly development report — {tasks['project']}"]
    for heading, items in (
        ("Recent local commits", git["commits"]),
        ("Tasks marked complete", tasks["completed"]),
        ("Outstanding tasks", tasks["outstanding"]),
    ):
        lines.extend(["", f"## {heading}", *(f"- {item}" for item in items or ["None observed."])])
    lines.extend(["", *(note for note in (git["note"], tasks["note"]) if note)])
    return "\n".join(lines).rstrip()


class AgentExecutor:
    def __init__(self, registry, files):
        self.registry = registry
        self.files = files
        self.history = TaskHistory(registry.db)
        self.planner = TaskPlanner()

    def run(self, request: str, cancel: Event, progress=lambda _: None) -> str:
        plan = self.planner.plan(request)
        catalog = self.registry.catalog()
        sensitive = {"project.weekly_commits", "files.create", "reports.copy"}
        if not 1 <= len(plan.tools) <= MAX_STEPS or any(
            name not in catalog
            or catalog[name]["permission"] == Permission.RESTRICTED
            or (name in sensitive and catalog[name]["permission"] != Permission.APPROVAL)
            for name in plan.tools
        ):
            raise Denied("Plan exceeds its limits or requires an unavailable tool.")
        revision = self.files.revision

        def scope():
            if self.files.revision != revision:
                raise Denied("Workspace grant changed. Start a new task.")

        run = Run(
            cancel, monotonic() + TASK_SECONDS, scope if "project.tasks" in plan.tools else None
        )
        task = self.history.start(plan.intent, len(plan.tools), TASK_SECONDS)
        sources = {}
        report = ""
        done = attempts = step = 0
        try:
            progress(f"{plan.intent}: " + " → ".join(plan.tools))
            for step, tool in enumerate(plan.tools, 1):
                run.check()
                args = {}
                if tool == "files.create":
                    args = {"path": REPORT_FILE, "content": report}
                elif tool == "files.read":
                    args = {"path": REPORT_FILE}
                elif tool == "reports.copy":
                    args = {"content": report}
                for attempt in range(2):
                    run.check()
                    attempts += 1
                    if attempts > MAX_ATTEMPTS:
                        raise ToolError("Task reached its execution limit.")
                    review = catalog[tool]["permission"] == Permission.APPROVAL
                    status = "approval required" if review else "running"
                    self.history.event(task, step, tool, status)
                    progress(f"{step}/{len(plan.tools)}  {tool}  ·  {status}")
                    try:
                        result = self.registry.dispatch(tool, args, cancel, parent=run)
                        break
                    except ResourceBusy:
                        if attempt or tool not in (
                            "project.tasks",
                            "project.weekly_commits",
                            "files.read",
                        ):
                            raise
                        self.history.event(task, step, tool, "retrying")
                        progress(f"{tool} is busy. Retrying once.")
                        cancel.wait(0.15)
                run.check()
                verify(tool, result, report, sources)
                sources[tool] = result
                if tool in ("project.tasks", "process.list"):
                    report = render(sources)
                self.history.event(task, step, tool, "verified")
                done += 1
                progress(f"{step}/{len(plan.tools)}  {tool}  ·  verified")
            run.check()
            summary = f"Verified {done}/{len(plan.tools)} steps."
            if "files.read" in sources:
                report += f"\n\nSaved and verified {REPORT_FILE}."
            elif "reports.copy" in sources:
                report += "\n\nVerified clipboard copy."
        except Exception as error:
            status = error.event if isinstance(error, ToolError) else "failed"
            if step > done:
                self.history.event(task, step, plan.tools[step - 1], status)
            self.history.finish(task, status, f"Verified {done}/{len(plan.tools)} steps.")
            raise
        self.history.finish(task, "completed", summary)
        return report
