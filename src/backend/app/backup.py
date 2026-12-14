"""Back up (and restore) everything StudyAI stores: the database and the uploaded files.

    python -m app.backup                      # write backups/studyai-backup-<time>.tar.gz, keep the newest 14
    python -m app.backup restore <file> --yes # put a backup back (replaces the current data)

One archive holds both halves, taken together, so a restore never pairs a database with the wrong files:
  database.sqlite or database.pgdump, and uploads/ (originals and rendered slide images).

SQLite is copied with SQLite's own online backup, so it's safe while the app runs. Postgres uses pg_dump and
pg_restore, which must be installed and the same major version as the server (or newer). On a host with
managed Postgres, also turn on its automatic backups; this archive is then mainly for the uploaded files.

Run it on a schedule (cron on Linux, Task Scheduler on Windows; see README "Backups"), copy the archives
somewhere other than the server's disk, and try a restore once so you know it works."""
import argparse
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import db
from .config import Settings, get_settings


class BackupError(RuntimeError):
    pass


def _pg_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise BackupError(f"{name} isn't installed. Install the PostgreSQL client tools (same major version as "
                          "the server), or use your host's managed database backups.")
    return path


def backup(s: Settings) -> Path:
    s.backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = s.backup_dir / f"studyai-backup-{stamp}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        if db.is_postgres(s.db_target):
            dump = work / "database.pgdump"
            r = subprocess.run([_pg_tool("pg_dump"), "--format=custom", "--no-owner", "--file", str(dump),
                                str(s.db_target)], capture_output=True, text=True)
            if r.returncode:
                raise BackupError(f"pg_dump failed: {r.stderr.strip()}")
        else:
            dump = work / "database.sqlite"
            if s.db_path.exists():
                src = sqlite3.connect(s.db_path)
                dst = sqlite3.connect(dump)
                with dst:
                    src.backup(dst)
                src.close()
                dst.close()
        partial = out.with_suffix(".partial")
        with tarfile.open(partial, "w:gz") as tar:
            if dump.exists():
                tar.add(dump, dump.name)
            if s.uploads_dir.is_dir():
                tar.add(s.uploads_dir, "uploads")
        partial.replace(out)  # a half-written archive never looks like a finished backup
    _prune(s)
    return out


def _prune(s: Settings) -> None:
    old = sorted(s.backup_dir.glob("studyai-backup-*.tar.gz"))[:-max(1, s.backup_keep)]
    for f in old:
        f.unlink(missing_ok=True)


def _safe_members(tar: tarfile.TarFile):
    for m in tar.getmembers():
        p = Path(m.name)
        if p.is_absolute() or ".." in p.parts or not (m.isfile() or m.isdir()):
            raise BackupError(f"Unexpected entry in the archive: {m.name}")
        yield m


def restore(s: Settings, archive: Path) -> None:
    """Replace the current database and uploaded files with the backup's. Stop the app first."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        with tarfile.open(archive, "r:gz") as tar:
            extra = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
            tar.extractall(work, members=list(_safe_members(tar)), **extra)
        if db.is_postgres(s.db_target):
            dump = work / "database.pgdump"
            if not dump.exists():
                raise BackupError("This backup holds a SQLite database, but DATABASE_URL points at Postgres. "
                                  "Unset DATABASE_URL to restore it, then start the app with Postgres to move it over.")
            r = subprocess.run([_pg_tool("pg_restore"), "--clean", "--if-exists", "--no-owner",
                                "--dbname", str(s.db_target), str(dump)], capture_output=True, text=True)
            if r.returncode:
                raise BackupError(f"pg_restore failed: {r.stderr.strip()}")
        else:
            dump = work / "database.sqlite"
            if not dump.exists():
                raise BackupError("This backup holds a Postgres database; set DATABASE_URL to restore it.")
            s.db_path.parent.mkdir(parents=True, exist_ok=True)
            for extra in ("-wal", "-shm"):
                Path(f"{s.db_path}{extra}").unlink(missing_ok=True)
            shutil.copyfile(dump, s.db_path)
        if s.uploads_dir.exists():
            shutil.rmtree(s.uploads_dir)
        if (work / "uploads").is_dir():
            shutil.copytree(work / "uploads", s.uploads_dir)
        else:
            s.uploads_dir.mkdir(parents=True, exist_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.backup", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("restore", help="put a backup back (replaces the current data; stop the app first)")
    r.add_argument("archive", type=Path)
    r.add_argument("--yes", action="store_true", help="confirm replacing the current data")
    args = ap.parse_args(argv)
    s = get_settings()
    try:
        if args.cmd == "restore":
            if not args.yes:
                print("This replaces the current database and uploaded files. Run again with --yes to go ahead.")
                return 2
            restore(s, args.archive)
            print(f"Restored {args.archive}")
        else:
            print(f"Wrote {backup(s)}")
    except BackupError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
