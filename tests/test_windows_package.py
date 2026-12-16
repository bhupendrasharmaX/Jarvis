import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from zipfile import ZipFile

import pytest

from app.version import __version__

PACKAGE = os.environ.get("JARVIS_TEST_PACKAGE")
pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not PACKAGE, reason="Set JARVIS_TEST_PACKAGE to the Windows ZIP"
)


def test_portable_package_launches_from_extracted_copy(tmp_path):
    package = Path(PACKAGE)
    with package.open("rb") as stream:
        assert (
            hashlib.file_digest(stream, "sha256").hexdigest()
            == package.with_name(package.name + ".sha256").read_text().split()[0]
        )
    with ZipFile(package) as archive:
        assert archive.testzip() is None
        for name in archive.namelist():
            path = Path(name)
            assert not path.name.lower().startswith(".env")
            assert path.suffix.lower() not in {
                ".gguf",
                ".onnx",
                ".safetensors",
                ".sqlite3",
                ".pfx",
                ".p12",
                ".key",
            }
            if path.suffix.lower() == ".pem":
                assert path.parts[-2:] == ("certifi", "cacert.pem")
        archive.extractall(tmp_path / "Portable JARVIS")
    bundle = tmp_path / "Portable JARVIS" / package.stem
    cli = bundle / "jarvis-cli.exe"
    runtime = bundle / f"runtime-{__version__}"
    environment = {
        key: value for key, value in os.environ.items() if not key.upper().startswith("JARVIS_")
    }
    environment.update(
        {
            "JARVIS_PROFILE_DIR": str(tmp_path / "Clean Profile"),
            "JARVIS_LOCAL_ENABLED": "false",
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONPATH": str(tmp_path / "untrusted override"),
            "PATH": str(Path(os.environ["WINDIR"]) / "System32"),
        }
    )

    def run(*args):
        result = subprocess.run(
            [str(cli), *args],
            cwd=tmp_path,
            env=environment,
            check=True,
            timeout=30,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        return result.stdout

    assert run("--version").strip() == f"JARVIS {__version__}"
    assert json.loads(run("--check"))["healthy"]
    report = json.loads(run("--diagnostics", "--check-cloud", "--offline"))
    assert report["offline"] and report["openai"] == "disabled"
    assert report["dependencies"]["desktop"]["PySide6.QtWidgets"] == "ready"
    run("--backup", "User snapshot.sqlite3")
    assert (tmp_path / "User snapshot.sqlite3").is_file()
    assert json.loads(run("--restore", "User snapshot.sqlite3", "--yes"))["restored"]
    assert (bundle / "JARVIS.exe").read_bytes()[:2] == b"MZ"

    # Verify the GUI executable starts the application itself, then simulate abrupt termination.
    marker = tmp_path / "Clean Profile" / "session.unclean"
    launcher = subprocess.Popen(
        [str(bundle / "JARVIS.exe"), "--offline"],
        cwd=tmp_path,
        env=environment,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    profile_database = marker.parent / "data" / "jarvis.sqlite3"

    def desktop_ready():
        with closing(sqlite3.connect(profile_database, timeout=1)) as db:
            return db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='local_schedules'"
            ).fetchone() == (1,)

    try:
        deadline = monotonic() + 15
        while not desktop_ready() and launcher.poll() is None and monotonic() < deadline:
            sleep(0.05)
        assert desktop_ready() and marker.is_file() and launcher.poll() is None
    finally:
        if launcher.poll() is None:
            stop_child = """
from pathlib import Path
from sys import argv
import psutil

parent = psutil.Process(int(argv[1]))
assert Path(parent.exe()).resolve() == Path(argv[2]).resolve()
for child in parent.children():
    assert Path(child.exe()).resolve() == Path(argv[3]).resolve()
    child.kill()
"""
            subprocess.run(
                [
                    str(runtime / "python.exe"),
                    "-I",
                    "-B",
                    "-c",
                    stop_child,
                    str(launcher.pid),
                    str(bundle / "JARVIS.exe"),
                    str(runtime / "pythonw.exe"),
                ],
                cwd=tmp_path,
                env=environment,
                check=True,
                timeout=15,
            )
            launcher.wait(timeout=15)
    assert json.loads(run("--check"))["healthy"]
    assert not marker.exists()

    # Open and close the real desktop from the bundled runtime without displaying a window.
    desktop = """
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from app.cli import main

app = QApplication([])

def close_desktop():
    windows = [window for window in app.topLevelWidgets() if window.isVisible()]
    assert len(windows) == 1 and not app.windowIcon().isNull()
    windows[0].close()

QTimer.singleShot(500, close_desktop)
assert main(['--desktop', '--offline']) == 0
"""
    subprocess.run(
        [str(runtime / "python.exe"), "-I", "-B", "-c", desktop],
        cwd=tmp_path,
        env=environment,
        check=True,
        timeout=30,
    )
    assert not marker.exists()
