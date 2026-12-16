# Install JARVIS on Windows 11

## Portable package

Extract the entire Windows x64 ZIP to a folder you control, then open **JARVIS.exe**. Keep `jarvis-cli.exe` and the versioned runtime folder beside it. The package includes Python and Qt. Use `jarvis-cli.exe --version` to identify the build and consult `release-manifest.json` for the bundled distributions and unavailable capabilities. A filename ending in **preview** identifies a build with limited verification or optional dependencies.

When a signed installer is published, run **JARVIS-<version>-Setup-x64.exe** and launch **JARVIS** from Start. The installer is designed for a per-user install in `%LOCALAPPDATA%\Programs\JARVIS`. Verify its signature and compare the SHA-256 digest against the published release record before deployment. Use `Get-FileHash <file> -Algorithm SHA256` for the digest.

## First launch

JARVIS creates its profile at `%LOCALAPPDATA%\JARVIS`. The packaged application reads `.env` from that profile. To use another profile, set an absolute `JARVIS_PROFILE_DIR` in the launch environment. The portable package and installer both use the same default profile. Keep custom profiles outside the installation folder.

In PowerShell, run these checks from the package directory.

```powershell
.\jarvis-cli.exe --version
.\jarvis-cli.exe --check
.\jarvis-cli.exe --validate --offline
.\jarvis-cli.exe --diagnostics --offline
```

Close the desktop before running commands that open the profile. Local AI requires an Ollama service on the configured loopback port and a local GGUF model. Provision Ollama and models through your normal software and model distribution process. Voice, wake detection, semantic memory, OCR language packs and camera support have separate prerequisites. See the [user manual](USER_MANUAL.md) for status checks and selection.

To start at Windows sign-in, deliberately opt in while using the installation you want Windows to launch.

```powershell
.\jarvis-cli.exe --startup enable
.\jarvis-cli.exe --startup status
.\jarvis-cli.exe --startup disable
```

The command changes the current user's startup entry. Windows startup settings can also suppress an entry. For a one-off local-only session, launch `JARVIS.exe --offline` from PowerShell or a shortcut.

## Build and prepare a release

Build on Windows x64 with a clean Python 3.12 virtual environment. Install the project with `pip install -e ".[desktop,vision,cloud,dev]"`, then run the suite and `python scripts/build_windows.py`. The builder verifies imports in the bundled runtime. For an optional installer, pass `--installer "C:\Path\To\ISCC.exe"` to a release build. Use `--preview` to build the limited portable package when release dependencies are unavailable.

The builder uses the Windows .NET Framework C# compiler for the launchers, with a versioned CPython runtime and selected wheel files. Review the release manifest, dependency licenses and redistributable terms. Run the package tests on a clean Windows 11 profile before signing and publishing. Build output and SHA-256 files are written to `dist`.
