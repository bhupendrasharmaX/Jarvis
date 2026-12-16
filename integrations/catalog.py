"""Local-only and per-service policy shared by all external registry entry points."""

from dataclasses import replace
from functools import partial

from integrations import accounts, browser, mcp
from tools.registry import Action, Denied, Run


def _prepare(tool, settings, params, run, stack):
    service = (params.capability if tool.name == "accounts.connect" else tool.name).split(".")[0]

    def check():
        if run.validate_scope:
            run.validate_scope()
        current = settings()
        if current.local_only or not getattr(current, f"{service}_enabled", False):
            raise Denied(f"Enable {service} and disable local-only mode in Settings.")

    guarded = Run(run.cancel, run.deadline, check)
    guarded.check()
    action = tool.prepare(params, guarded, stack)

    def execute():
        guarded.check()
        return action.execute()

    return Action(action.preview, execute)


def network_tools(db, settings):
    tools = accounts.catalog(db) + browser.catalog() + mcp.catalog()
    return tuple(
        tool
        if tool.name in {"accounts.status", "accounts.disconnect"}
        else replace(tool, prepare=partial(_prepare, tool, settings))
        for tool in tools
    )
