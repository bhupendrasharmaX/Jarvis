# JARVIS 0.2.0

Phase 10 introduces a Windows x64 portable package, native launchers and icon, per-user installer preparation and optional Windows sign-in startup. The maintenance CLI now reports the version, validates dependencies, checks providers, and backs up or restores the SQLite profile. An interrupted session triggers an integrity check and marks unfinished agent tasks for review. The desktop now shows JARVIS process measurements.

## Upgrade

Close JARVIS and make a database snapshot with the maintenance CLI before upgrading when available. Use a separate extraction directory for each portable release. Keep using the existing profile. Installer builds use a stable installation identity and a versioned runtime folder. A portable package can be removed by deleting its extracted folder. To roll back, open the earlier release against a separate test profile first and restore a compatible pre-upgrade snapshot if required.

Updates are manual. Release builds should publish signed executables or installers, a distribution manifest, SHA-256 digests and release notes. The app checks neither for updates nor downloads them in the background.

The installed AI runtimes and model assets are provisioned separately. A preview package reports disabled or unavailable capabilities in its release manifest. Live OpenAI access requires your own account configuration and explicit authorization.
