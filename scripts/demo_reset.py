"""Reset the demo: back up backend/app_state.db, then restore the 3 sample briefs.

Run from the project folder:  .venv\\Scripts\\python.exe scripts\\demo_reset.py

It always asks first, works on backend/app_state.db only, and never touches data/.
LIVE_* numbers keep counting up after a reset, because they are never reused.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend import db  # noqa: E402

DEMO_DB = REPO_ROOT / "backend" / "app_state.db"
BACKUP_DIR = REPO_ROOT / "backend" / "backups"
CONFIRM_WORD = "RESET"


class ResetRefused(RuntimeError):
    """Raised when the reset must not run. Nothing has been changed."""


def check_target() -> None:
    """Allow only the project's own runtime database, never a link to another file."""
    if Path(db.STATE_DB_PATH).absolute() != DEMO_DB.absolute():
        raise ResetRefused(
            f"STATE_DB_PATH points to {db.STATE_DB_PATH}. This script only resets {DEMO_DB}."
        )
    if DEMO_DB.resolve() != DEMO_DB.absolute():
        raise ResetRefused(f"{DEMO_DB} is a link to another place, so it was left alone.")


def row_counts() -> dict[str, int]:
    """Count what a reset removes, without changing the file."""
    if not DEMO_DB.exists():
        return {}
    with closing(sqlite3.connect(f"{DEMO_DB.as_uri()}?mode=ro", uri=True)) as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' AND name NOT IN ('id_counters', 'audit_log') ORDER BY name"
            )
        ]
        return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


def copy_database(source: Path, target: Path) -> None:
    """Copy with SQLite's backup, which includes changes still in the -wal file."""
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def back_up() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = BACKUP_DIR / f"app_state-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
    copy_database(DEMO_DB, path)
    with closing(sqlite3.connect(path)) as conn:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise ResetRefused(f"The backup {path} failed its check ({result}).")
    return path


def reset() -> Path | None:
    """Back up, build the new database beside it, then swap it in.

    The swap is one SQLite transaction, so a crash or power cut at any point leaves
    either the old data or the finished new data, never an empty database.
    """
    backup = back_up() if DEMO_DB.exists() else None
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BACKUP_DIR, prefix="building-") as folder:
        fresh = Path(folder) / "fresh.db"
        if backup:
            copy_database(backup, fresh)  # keeps the LIVE_* counter
        live_path = db.STATE_DB_PATH
        db.STATE_DB_PATH = fresh  # the match engine reads partner overlays from here
        try:
            db.init_state_db(fresh, seed=False)
            with db.get_state_conn(fresh) as conn:
                db.clear_runtime_data(conn)
            db.init_state_db(fresh, seed=True)
        finally:
            db.STATE_DB_PATH = live_path
        copy_database(fresh, DEMO_DB)
    return backup


def main() -> int:
    try:
        check_target()
        counts = row_counts()
        print(f"This resets {DEMO_DB}")
        for table, count in counts.items():
            if count:
                print(f"  {count:>5}  {table}")
        print("A backup is made first. Then all rows above go, and the 3 sample briefs return.")
        try:
            answer = input(f"Type {CONFIRM_WORD} to continue: ")
        except EOFError:
            answer = ""
        if answer.strip() != CONFIRM_WORD:
            print("Cancelled. Nothing was changed.")
            return 1
        backup = reset()
    except ResetRefused as exc:
        print(f"Refused: {exc}")
        return 2
    except sqlite3.OperationalError as exc:
        print(f"Database busy or unreadable ({exc}). Stop the backend and try again.")
        return 3
    if backup:
        print(f"Backup: {backup}")
    print("Done: 3 sample briefs, no RFQs, quotes or partner overlays.")
    print("In the browser, also clear the shortlist (bin icon on the map).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
