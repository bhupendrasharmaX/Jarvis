# JARVIS desktop hierarchy

[Open the interactive visual proposal](index.html)

Compare **Sidebar** with **Top navigation**, then select **Compact** to check the layout at the current app’s minimum width. The preview compares Home, AI Conversation and Settings. Its host inputs come from a captured JARVIS session. Product actions are described where a browser preview cannot perform them.

The current interface gives voice activity the largest region on Home, uses a fixed two-column status grid, and places every conversation action in a single horizontal row. The proposal moves service health to the first row, puts system monitoring and task state directly below, and keeps voice lower in the page. Conversation dedicates more space to the transcript and gives the composer a separate footer. Settings groups the existing controls by purpose.

## Proposed desktop behavior

- Keep the existing PySide6 page stack, navigation destinations, approval dialogs, signal handlers and provider data.
- Use 16 px body text, 13–14 px labels, a 36 px page heading and a consistent 8 px spacing scale. Use Segoe UI for native Windows text and tabular figures for measurements.
- Reflow the dashboard with the space available after navigation. At the 740 px window width, keep the complete page names in a native page selector and stack the dashboard sections. Wrap conversation actions at narrow widths and keep the status area available with larger text.
- Give the sidebar, composer, transcript, status regions and settings controls accessible names. Keep visual focus visible and use status text alongside color. Let the native Windows high-contrast palette take precedence.
- Limit motion to a short content fade on manual page changes, if keyboard focus and repaint behavior remain reliable. Respect the Windows animation preference. Keep streamed text, approval dialogs and status updates immediate.

**Recommendation:** Sidebar for wide windows, with the compact selector behavior shown in both variants. It keeps the page destinations recognizable and is the smallest change to the Qt shell.
