"""Create or restore a SQLite snapshot without replacing an existing database."""

import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import mkstemp
from time import monotonic


def snapshot(source: Path, destination: Path) -> None:
    source = source.resolve(strict=True)
    if not source.is_file():
        raise ValueError("The source must be an existing SQLite file.")
    if source.stat().st_size == 0:
        raise ValueError("The source database is empty.")
    if os.path.lexists(destination):
        raise FileExistsError("The destination already exists.")
    if any(os.path.lexists(f"{destination}{suffix}") for suffix in ("-wal", "-shm", "-journal")):
        raise FileExistsError("The destination has existing SQLite journal files.")

    # Keep the copy private and unpublished until SQLite has finished verifying it.
    fd, filename = mkstemp(prefix=".sqlite-snapshot-", dir=destination.parent)
    os.close(fd)
    temp = Path(filename)
    try:
        deadline = monotonic() + 30

        def check_deadline(_status: int, _remaining: int, _total: int) -> None:
            if monotonic() > deadline:
                raise TimeoutError("SQLite backup exceeded its time limit.")

        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
            with closing(sqlite3.connect(temp)) as copied:
                original.backup(copied, pages=128, progress=check_deadline)
                if copied.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ValueError("The snapshot failed SQLite's integrity check.")
                if copied.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                    raise ValueError("The snapshot could not be finalized as a standalone file.")
        # A hard link publishes the verified file atomically and fails if the path already exists.
        os.link(temp, destination)
    finally:
        temp.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Existing SQLite database or backup")
    parser.add_argument("destination", type=Path, help="New file in an existing private directory")
    args = parser.parse_args()
    try:
        snapshot(args.source, args.destination)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Snapshot failed ({type(error).__name__}). Check the paths and SQLite file.\n")
    print("SQLite snapshot verified and saved.")


if __name__ == "__main__":
    main()
