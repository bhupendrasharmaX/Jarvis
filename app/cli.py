import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from threading import Event
from uuid import uuid4

from pydantic import ValidationError

from app.lifecycle import Application
from app.profile import ProfileBusy, profile_lock, session_marker
from app.startup import StartupError, startup
from app.version import __version__
from config.settings import Settings, default_profile
from core.logging import application_log
from database.store import Database


def _error(message: str) -> None:
    if os.name == "nt" and os.environ.get("JARVIS_WINDOWED") == "1":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "JARVIS", 0x10)
    else:
        print(message, file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Start or maintain the local JARVIS application")
    parser.add_argument("--version", action="version", version=f"JARVIS {__version__}")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--desktop", action="store_true", help="open the native desktop dashboard")
    mode.add_argument("--check", action="store_true", help="check readiness and exit")
    mode.add_argument("--validate", action="store_true", help="validate settings and dependencies")
    mode.add_argument("--diagnostics", action="store_true", help="include local AI health")
    mode.add_argument("--backup", type=Path, metavar="FILE", help="create a SQLite snapshot")
    mode.add_argument("--restore", type=Path, metavar="FILE", help="restore a SQLite snapshot")
    mode.add_argument("--startup", choices=("status", "enable", "disable"), help="sign-in launch")
    mode.add_argument("--models", action="store_true", help="list installed local model tags")
    mode.add_argument("--chat", action="store_true", help="start a text conversation")
    mode.add_argument("--voice", action="store_true", help="open interactive voice controls")
    mode.add_argument("--audio-devices", action="store_true", help="list audio devices")
    persistence = parser.add_mutually_exclusive_group()
    persistence.add_argument("--save", action="store_true", help="save this chat to SQLite")
    persistence.add_argument("--resume", metavar="ID", help="resume a saved chat")
    parser.add_argument("--cloud", action="store_true", help="request cloud approval each turn")
    parser.add_argument("--check-cloud", action="store_true", help="approve one OpenAI model check")
    parser.add_argument("--offline", action="store_true", help="force local-only for this launch")
    parser.add_argument("--yes", action="store_true", help="confirm replacing the live database")
    parser.add_argument("--complex", action="store_true", help="prefer the complex-task model")
    parser.add_argument("--project", default="", help="scope chat memory to this project")
    return parser


def _run(args: argparse.Namespace, settings: Settings, application: Application, recovered: bool):
    health = application.health()
    db = application.database
    if not health.healthy:
        print(json.dumps(asdict(health)), flush=True)
        application.logger.error("database.unhealthy")
        return 1
    if args.desktop:
        try:
            from ui.desktop import run_desktop
        except ImportError:
            _error("Desktop dependencies are unavailable. Run the JARVIS dependency check.")
            return 1
        return run_desktop(
            settings, db, offline=args.offline, recovered=recovered, logger=application.logger
        )
    if args.validate or args.diagnostics:
        from app.desktop import desktop_settings
        from app.diagnostics import report

        effective = desktop_settings(settings, db)
        if args.offline:
            effective = effective.model_copy(update={"local_only": True})
        diagnostics = report(effective, cloud=args.check_cloud, local=args.diagnostics)
        print(json.dumps(asdict(health) | diagnostics, indent=2))
        return int(args.check_cloud and diagnostics["openai"] not in {"ready", "disabled"})
    if args.voice or args.audio_devices:
        from app.voice import run_voice

        return run_voice(settings, db, devices=args.audio_devices)
    if args.models or args.chat:
        from app.chat import run_chat

        return run_chat(
            settings,
            db,
            models=args.models,
            save=args.save,
            resume=args.resume,
            cloud=args.cloud,
            complex_task=args.complex,
            project=args.project,
        )
    print(json.dumps(asdict(health)), flush=True)
    if not args.check:
        stop = Event()
        while not stop.wait(0.5):
            pass
    return 0


def _snapshot(args, settings, logger) -> int:
    from database.snapshots import SnapshotError, backup, restore

    try:
        if args.backup:
            backup(settings.database_path, args.backup)
            logger.info("database.backup.created")
            print(json.dumps({"backup": str(args.backup)}))
        else:
            safety = restore(settings.database_path, args.restore, settings.profile_dir / "backups")
            logger.info("database.backup.restored")
            print(json.dumps({"restored": True, "safety_backup": str(safety) if safety else None}))
    except SnapshotError as error:
        _error(str(error))
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if any((args.save, args.resume, args.cloud, args.complex, args.project)) and not args.chat:
        parser.error("conversation options require --chat")
    if args.check_cloud and not args.diagnostics:
        parser.error("--check-cloud requires --diagnostics")
    if args.yes and not args.restore:
        parser.error("--yes requires --restore")
    if args.restore and not args.yes:
        parser.error("--restore requires --yes after you review the snapshot path")

    bundle = os.environ.get("JARVIS_BUNDLE_ROOT")
    try:
        if args.startup:
            print(startup(args.startup, Path(bundle) if bundle else None))
            return 0
        if bundle:
            profile = Path(os.environ.get("JARVIS_PROFILE_DIR") or default_profile())
            settings = Settings(_env_file=profile / ".env")
        else:
            settings = Settings()
        if args.offline and not (args.desktop or args.diagnostics or args.validate):
            settings = settings.model_copy(update={"local_only": True})
        with (
            profile_lock(settings.profile_dir),
            application_log(settings.profile_dir / "logs", settings.log_level) as logger,
        ):
            try:
                if args.backup or args.restore:
                    return _snapshot(args, settings, logger)
                application = Application(Database(settings.database_path), logger)
                with session_marker(settings.profile_dir) as recovered, application.run():
                    if recovered:
                        application.recover()
                    return _run(args, settings, application, recovered)
            except Exception as error:
                incident = uuid4().hex[:12]
                logger.error(
                    "application.failed",
                    extra={"error_type": type(error).__name__, "incident": incident},
                )
                _error(
                    "JARVIS startup or runtime failure. "
                    f"Check profile logs for incident {incident}."
                )
                return 1
    except KeyboardInterrupt:
        return 0
    except ValidationError as error:
        fields = {
            str(item["loc"][0])
            if item["loc"] and item["loc"][0] in Settings.model_fields
            else "unrecognized setting"
            for item in error.errors(include_input=False)
        }
        _error("Invalid settings: " + ", ".join(sorted(fields)))
        return 2
    except (ProfileBusy, StartupError) as error:
        _error(str(error))
        return 1
    except (OSError, RuntimeError):
        _error("JARVIS could not access the profile or change startup settings.")
        return 1
