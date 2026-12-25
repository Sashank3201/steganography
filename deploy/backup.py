"""Copy everything that matters to the storage of another company, encrypted. Runs on the server.

Every night, cron calls: python3 backup.py
Get everything back, on this server or on a new one: python3 backup.py restore 2026-12-24

Copies are kept for a week. They are useless without the settings in deploy/.env, which contain the
master key and the password of the backup. Keep a copy of that file somewhere else.
"""

import re
import subprocess
import sys
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import IO

HERE = Path(__file__).resolve().parent
KEEP = timedelta(days=7)


def main() -> None:
    if not re.search("^BACKUP_URL=.", (HERE / ".env").read_text(), re.MULTILINE):
        print("There is no backup, because BACKUP_URL is not set. See docs/operations.md.")
    elif sys.argv[1:2] == ["restore"] and len(sys.argv) == 3:
        restore(date.fromisoformat(sys.argv[2]))
    elif not sys.argv[1:]:
        back_up(datetime.now(UTC).date())
    else:
        sys.exit("Usage: backup.py, or backup.py restore 2026-12-24")


def back_up(today: date) -> None:
    with tempfile.TemporaryFile() as dump:
        database("pg_dump", "--format", "custom", "steg", output=dump)
        dump.seek(0)
        rclone("rcat", f"backup:database/{today}.dump", source=dump)
    # Files never change, so only new ones are copied. Those that were deleted here move to a folder
    # with the date of today, because the older copies of the database still need them.
    since = ("--size-only", "--backup-dir", f"backup:deleted/{today}")
    rclone("sync", "storage:steg", "backup:files", *since)

    for kind, day, path in kept():
        if day < today - KEEP:
            rclone("deletefile" if kind == "database" else "purge", path)

    # The service reports how old this entry is, and an alert goes off when it gets too old.
    entry = "INSERT INTO audit_logs (action) VALUES ('backup.finished')"
    database("psql", "--quiet", "--command", entry, "steg")
    print(f"The backup of {today} is complete.")


def restore(day: date) -> None:
    days = [str(when) for kind, when, _ in kept() if kind == "database"]
    if str(day) not in days:
        sys.exit(f"There is no backup of {day}, but of {', '.join(days) or 'no other day either'}.")

    with tempfile.TemporaryFile() as dump:
        rclone("cat", f"backup:database/{day}.dump", output=dump)
        dump.seek(0)
        database("pg_restore", "--list", source=dump, output=subprocess.DEVNULL)  # Is it complete?

        compose("stop", "web", "api", "worker", "scheduler")
        for command in ("DROP DATABASE IF EXISTS steg WITH (FORCE)", "CREATE DATABASE steg"):
            database("psql", "--quiet", "--command", command, "postgres")
        dump.seek(0)
        database("pg_restore", "--exit-on-error", "--dbname", "steg", source=dump)
    deleted_later = [path for kind, when, path in kept() if kind == "deleted" and when >= day]
    for folder in ("backup:files", *deleted_later):
        rclone("copy", folder, "storage:steg", "--size-only")
    compose("up", "--detach", "--wait")
    print(f"Everything is back as it was on {day}.")


def kept() -> list[tuple[str, date, str]]:
    """List the copies of the database and the folders with deleted files, with their dates."""
    names = rclone("lsf", "backup:", "--recursive", "--max-depth", "2", "--exclude", "/files/**")
    found = re.findall(r"^((database|deleted)/(\d{4}-\d\d-\d\d)\S*)$", names, re.MULTILINE)
    return [(kind, date.fromisoformat(day), f"backup:{path}") for path, kind, day in found]


def rclone(
    *arguments: str, source: IO[bytes] | None = None, output: IO[bytes] | None = None
) -> str:
    return compose("run", "--rm", "--no-TTY", "backup", *arguments, source=source, output=output)


def database(
    program: str,
    *arguments: str,
    source: IO[bytes] | None = None,
    output: IO[bytes] | int | None = None,
) -> str:
    user = ("--username", "steg")
    command = ("exec", "--no-TTY", "database", program, *user, *arguments)
    return compose(*command, source=source, output=output)


def compose(
    *arguments: str, source: IO[bytes] | None = None, output: IO[bytes] | int | None = None
) -> str:
    done = subprocess.run(
        ["docker", "compose", "--progress", "quiet", *arguments],
        cwd=HERE,
        stdin=source or subprocess.DEVNULL,
        stdout=output or subprocess.PIPE,
        check=True,
    )
    return done.stdout.decode() if done.stdout else ""


if __name__ == "__main__":
    main()
