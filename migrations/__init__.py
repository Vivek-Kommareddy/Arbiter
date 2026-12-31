"""Changes to rows that already exist, one numbered module each, run once by the setup job.

`Store.ensure_schema` creates tables and adds columns. What it cannot do is fill a new column, or move data to a new
table: that is a migration. Each module here is named `mNNNN_what.py` and has one function, `run(store) -> int`, which
gives the same result when it runs twice (a setup job can be cut short) and returns how many rows it changed.

What was applied is recorded in the `migrations` table with a checksum of the module. A module that has been applied
is history: to change its effect, add another one. An edited one stops the setup job, because two installations
would otherwise hold different data under the same number.
"""
from __future__ import annotations

import hashlib
import importlib
from pathlib import Path

from core import util

HERE = Path(__file__).resolve().parent


class MigrationError(RuntimeError):
    pass


def available() -> list[tuple[str, str]]:
    """(name, checksum) of every migration, in the order they run."""
    return [(p.stem, hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()) for p in sorted(HERE.glob("m[0-9][0-9][0-9][0-9]_*.py"))]


def pending(store) -> list[str]:
    have = {r["migration_id"] for r in store.select("migrations", columns=["migration_id"])}
    return [name for name, _ in available() if name not in have]


def run(store) -> list[str]:
    """Apply what has not been applied yet, in order. Returns the names."""
    have = {r["migration_id"]: r["checksum"] for r in store.select("migrations")}
    steps = available()
    edited = [name for name, checksum in steps if name in have and have[name] != checksum]
    if edited:
        raise MigrationError(f"{edited[0]} was changed after it was applied. Restore the file, and put the change in a new migration.")
    done = []
    for name, checksum in steps:
        if name not in have:
            rows = importlib.import_module(f"migrations.{name}").run(store)
            store.insert_absent("migrations", [{"migration_id": name, "checksum": checksum, "applied_at": util.iso(), "rows": int(rows)}])
            done.append(name)
    return done
