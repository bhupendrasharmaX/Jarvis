# Autonomous agent engine

Open **Active Tasks → Agent task** in JARVIS Desktop. For a development report, choose **Grant workspace access** and select the project's local repository folder. Select **Prepare a weekly development report** and choose **Run task**. The pane shows the plan, each tool awaiting approval or verification, and the finished report.

| Request | Evidence and output |
|---|---|
| Prepare a weekly development report | Reviews recent local commits and current project checkboxes, then displays the report. |
| Prepare and save a weekly development report | Additionally requests permission to create `weekly-development-report.md` in the granted project. Reads the file back and checks its contents before confirming the save. Choose a new destination through the single-tool interface if a previous report already exists. |
| Prepare and copy a weekly development report | Previews the report and asks before replacing the Windows clipboard. Confirms the clipboard text while it holds the clipboard open. |
| Prepare a system status report | Reads Windows version, architecture, and the bounded process list. Reports the number of processes observed. Requires no project grant. |

The selected workspace identifies the project for the entire run. Weekly commit evidence comes from the most recent 32 KiB of the local HEAD reflog, filtered to commit entries from the last seven days. A clone without local activity, a linked worktree, or a repository without a reflog may have no usable entries. The report labels missing evidence. Project tasks come from checked and unchecked Markdown items in the root `TASKS.md`. A checked box establishes its current state, not its completion date. Each source supplies at most 40 qualifying items. The clipboard option is a local handoff. This release has no email, GitHub publishing, or messaging destination.

## Planning and execution

The planner recognizes the supported report requests and decomposes each into an ordered tool sequence. Tool selection checks the live catalog, required approvals, and step limit before execution. Unsupported requests produce a diagnostic. Chat replies, Git subjects, and document text are data and cannot extend the plan.

The executor calls `Registry.dispatch` for every computer operation. Input validation, standard-user policy, exact-action approvals, and the existing dispatch audit apply to every attempt. The executor validates returned fields and project identity before combining sources. Formatting the local summary requires no additional tool. Changing the workspace grant during execution stops the task.

## Limits, cancellation, and recovery

A task has a 120-second budget including approval time, a six-step maximum, and at most eight dispatch attempts. Each tool keeps its own shorter deadline. **Cancel current operation** signals the worker and any open approval dialog. Native calls return at their next operating-system boundary. A completed write or clipboard operation can survive later cancellation or verification failure.

A Windows sharing or lock violation permits one retry for the affected read after a short, cancellable delay. A sensitive retry requests approval again. Denial, timeout, invalid output, a changed grant, an existing report file, or an uncertain write stops execution. Inspect the target before submitting another save after interruption.

## Inspecting history

Open **Task History** to see the most recent 100 tasks, their verified step counts, and ordered step events. SQLite stores plan labels, tool names, UTC timestamps, and outcomes. Raw requests, report bodies, file paths, and clipboard contents stay out of task history. The registry audit records individual approval and dispatch decisions. A run left open after its deadline appears as interrupted. JARVIS never resumes a write automatically after restart.
