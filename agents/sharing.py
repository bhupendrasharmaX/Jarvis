from pydantic import Field

from tools.registry import Action, Arguments, Permission, Tool, ToolError


class ReportText(Arguments):
    content: str = Field(min_length=1, max_length=32768)


def prepare_copy(params, run, stack):
    import win32clipboard as clipboard

    def copy():
        run.check()
        clipboard.OpenClipboard()
        try:
            run.check()
            clipboard.EmptyClipboard()
            clipboard.SetClipboardText(params.content, 13)
            if clipboard.GetClipboardData(13) != params.content:
                raise ToolError("Clipboard copy could not be verified.")
            return {"verified_characters": len(params.content)}
        finally:
            clipboard.CloseClipboard()

    return Action({"destination": "Windows clipboard", "replace_with": params.content}, copy)


COPY_REPORT = Tool(
    "reports.copy",
    "Replace clipboard text with a reviewed report.",
    ReportText,
    Permission.APPROVAL,
    prepare_copy,
)
