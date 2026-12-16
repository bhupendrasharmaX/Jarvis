"""Build a portable Windows x64 release and optionally compile its per-user installer."""

import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
import platform
import runpy
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
VERSION = runpy.run_path(str(ROOT / "app/version.py"))["__version__"]
CORE = (
    "annotated-types",
    "anyio",
    "certifi",
    "greenlet",
    "h11",
    "httpcore",
    "httpx",
    "idna",
    "psutil",
    "pydantic",
    "pydantic-core",
    "pydantic-settings",
    "python-dotenv",
    "SQLAlchemy",
    "typing-extensions",
    "typing-inspection",
    "shiboken6",
    "PySide6",
    "PySide6-Essentials",
    "PySide6-Addons",
)
OPTIONAL = (
    "PySide6-Pdf",
    "pywin32",
    "Pillow",
    "opencv-python-headless",
    "numpy",
    "openai",
    "distro",
    "jiter",
    "sniffio",
    "tqdm",
    "colorama",
)
QT_MODULES = {"QtCore", "QtGui", "QtWidgets", "QtPdf", "QtNetwork", "QtSvg", "QtOpenGL"}
MODEL_SUFFIXES = {".gguf", ".onnx", ".safetensors", ".tflite", ".pt", ".bin", ".piper"}


def copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def include_qt(relative: Path) -> bool:
    _, *parts = relative.parts
    name = relative.name
    if len(parts) == 1:
        if relative.suffix == ".py":
            return True
        if relative.suffix == ".pyd":
            return relative.stem in QT_MODULES
        if relative.suffix == ".dll":
            return name.startswith(("pyside6.", "msvcp", "vcruntime", "concrt")) or (
                name.replace("Qt6", "Qt", 1).removesuffix(".dll") in QT_MODULES
            )
    if parts[0] == "plugins":
        return len(parts) == 3 and (
            (parts[1] == "platforms" and name in {"qwindows.dll", "qoffscreen.dll"})
            or parts[1] in {"imageformats", "styles", "iconengines"}
        )
    return parts[0] in {"support", "scripts"} and relative.suffix == ".py"


def collect_wheel(name: str, site: Path) -> str:
    dist = metadata.distribution(name)
    root = Path(dist.locate_file("")).resolve()
    for entry in dist.files or ():
        relative = Path(entry)
        if relative.is_absolute() or ".." in relative.parts or "__pycache__" in relative.parts:
            continue
        if relative.name.lower().startswith(".env") or relative.suffix.lower() in MODEL_SUFFIXES:
            continue
        if relative.suffix.lower() in {".key", ".p12", ".pfx", ".pem"} and relative != Path(
            "certifi/cacert.pem"
        ):
            continue
        if relative.suffix in {".pyc", ".pyi", ".chm"} or (
            relative.suffix == ".pth" and name != "pywin32"
        ):
            continue
        if relative.parts[0] == "PySide6" and not include_qt(relative):
            continue
        source = Path(dist.locate_file(entry)).resolve()
        if source.is_file() and source.is_relative_to(root):
            copy(source, site / relative)
    return dist.version


def collect_runtime(bundle: Path) -> dict[str, str]:
    runtime = bundle / f"runtime-{VERSION}"
    base = Path(sys.base_prefix)
    for name in (
        "python.exe",
        "pythonw.exe",
        "python312.dll",
        "python3.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "LICENSE.txt",
    ):
        copy(base / name, runtime / name)
    shutil.copytree(
        base / "Lib",
        runtime / "Lib",
        ignore=shutil.ignore_patterns(
            "site-packages",
            "__pycache__",
            "test",
            "tests",
            "ensurepip",
            "idlelib",
            "tkinter",
            "turtledemo",
            ".env*",
            "*.pyc",
        ),
    )
    shutil.copytree(
        base / "DLLs",
        runtime / "DLLs",
        ignore=shutil.ignore_patterns("_test*", "_tkinter*", "tcl*.dll", "tk*.dll"),
    )
    (runtime / "python312._pth").write_text(
        "Lib\nDLLs\nLib/site-packages\nimport site\n", encoding="ascii"
    )
    site = runtime / "Lib/site-packages"
    packages = {name: collect_wheel(name, site) for name in CORE}
    for name in OPTIONAL:
        try:
            packages[name] = collect_wheel(name, site)
        except metadata.PackageNotFoundError:
            pass
    with (ROOT / "pyproject.toml").open("rb") as config:
        source_packages = tomllib.load(config)["tool"]["setuptools"]["packages"]
    for package in source_packages:
        for source in (ROOT / package).glob("*.py"):
            copy(source, site / package / source.name)
    copy(ROOT / "app/jarvis.ico", site / "app/jarvis.ico")
    return packages


def compile_launchers(bundle: Path, work: Path) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    version = work / "Version.cs"
    version.write_text(
        "using System.Reflection;\n"
        f'[assembly: AssemblyTitle("JARVIS")]\n[assembly: AssemblyProduct("Project JARVIS")]\n'
        f'[assembly: AssemblyFileVersion("{VERSION}.0")]\n'
        f'[assembly: AssemblyInformationalVersion("{VERSION}")]\n'
        f'internal static class Build {{ internal const string Version = "{VERSION}"; }}\n',
        encoding="utf-8",
    )
    for name, target in (("JARVIS", "winexe"), ("jarvis-cli", "exe")):
        command = [
            str(compiler),
            "/nologo",
            "/platform:x64",
            "/optimize+",
            f"/target:{target}",
            f"/out:{bundle / (name + '.exe')}",
            f"/win32icon:{ROOT / 'app/jarvis.ico'}",
            str(ROOT / "scripts/Launcher.cs"),
            str(version),
        ]
        if target == "winexe":
            command.append("/define:DESKTOP")
        subprocess.run(command, check=True)


def validate_bundle(bundle: Path, work: Path) -> dict:
    environment = {
        key: value for key, value in os.environ.items() if not key.upper().startswith("JARVIS_")
    }
    environment["JARVIS_PROFILE_DIR"] = str(work / "validation-profile")
    runner = [str(bundle / "jarvis-cli.exe")]
    subprocess.run(runner + ["--check"], env=environment, check=True, cwd=work, timeout=30)
    result = subprocess.run(
        runner + ["--validate", "--offline"],
        env=environment,
        check=True,
        cwd=work,
        timeout=60,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return json.loads(result.stdout)


def checksum(path: Path) -> None:
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    path.with_name(path.name + ".sha256").write_text(f"{digest}  {path.name}\n", encoding="ascii")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preview", action="store_true", help="allow unavailable optional features"
    )
    parser.add_argument("--installer", type=Path, metavar="ISCC.EXE", help="compile Inno installer")
    args = parser.parse_args()
    if sys.platform != "win32" or platform.machine() != "AMD64" or sys.version_info[:2] != (3, 12):
        parser.error("Build on Windows x64 with CPython 3.12.")
    if args.preview and args.installer:
        parser.error("Installer compilation requires a release build.")
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    name = f"JARVIS-{VERSION}-win-x64" + ("-preview" if args.preview else "")
    if (output / name).exists() or (output / (name + ".zip")).exists():
        parser.error("Move the existing artifact before building this version again.")
    with TemporaryDirectory(dir=output) as directory:
        work = Path(directory)
        bundle = work / name
        packages = collect_runtime(bundle)
        compile_launchers(bundle, work)
        report = validate_bundle(bundle, work)
        statuses = report["dependencies"]
        required = {"desktop", "pdf", "windows_tools", "image_files", "camera", "cloud_chat"}
        missing = {
            feature
            for feature, modules in statuses.items()
            if any(status != "ready" for status in modules.values())
        }
        blocked = required & missing if not args.preview else {"desktop", "pdf"} & missing
        if blocked:
            parser.error("Unavailable bundled capabilities: " + ", ".join(sorted(blocked)))
        (bundle / "release-manifest.json").write_text(
            json.dumps(
                {
                    "version": VERSION,
                    "preview": args.preview,
                    "python": platform.python_version(),
                    "distributions": packages,
                    "unavailable_capabilities": sorted(missing),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        for name_of_doc in (
            "INSTALLATION.md",
            "USER_MANUAL.md",
            "TROUBLESHOOTING.md",
            "RELEASE_NOTES.md",
        ):
            copy(ROOT / "docs" / name_of_doc, bundle / "docs" / name_of_doc)
        final = bundle.rename(output / name)
    archive = Path(shutil.make_archive(str(final), "zip", root_dir=output, base_dir=final.name))
    checksum(archive)
    if args.installer:
        subprocess.run(
            [
                str(args.installer.resolve()),
                f"/DAppVersion={VERSION}",
                f"/DBundle={final}",
                f"/DOutput={output}",
                str(ROOT / "scripts/JARVIS.iss"),
            ],
            check=True,
        )
        checksum(output / f"JARVIS-{VERSION}-Setup-x64.exe")
    print(archive)


if __name__ == "__main__":
    main()
