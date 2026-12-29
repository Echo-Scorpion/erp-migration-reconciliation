"""Restartable local staging. Batches and cursors commit together.

The indexed backend proves event equality by symmetric difference and balances
by signed aggregation. It never calls the in-memory movement replay.
"""

from __future__ import annotations

import sqlite3
from contextlib import ExitStack, closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .exports import Balance, Movement, Profile, ReadStats, facts
from .inventory import Divergence
from .reference import State
from .validation import InputError, canonical, decode

CHECKPOINT_VERSION = "stock-index/6"
SCHEMA = """
CREATE TABLE checkpoint(signature TEXT PRIMARY KEY);
CREATE TABLE progress(role TEXT PRIMARY KEY, n INTEGER, ignored INTEGER, transformed INTEGER, done INTEGER);
CREATE TABLE events(
    part TEXT, side TEXT, id TEXT, at TEXT, lot TEXT,
    src TEXT, dst TEXT, ea INTEGER, ref TEXT, ordinal INTEGER,
    PRIMARY KEY(part,side,id)
) WITHOUT ROWID;
CREATE INDEX chronology ON events(part,side,at,id);
CREATE TABLE stock(
    part TEXT, side TEXT, lot TEXT, location TEXT, ea INTEGER, ref TEXT, ordinal INTEGER,
    PRIMARY KEY(part,side,lot,location)
) WITHOUT ROWID;
CREATE TABLE partitions(part TEXT PRIMARY KEY, body BLOB, checksum TEXT);
"""


class CheckpointError(InputError):
    """A restart is unsafe. Keep the old checkpoint intact."""


def _row(role, n, part, item):
    if isinstance(item, Movement):
        return (part, role, item.event, item.at, item.lot, item.src, item.dst, item.ea, item.ref, n)
    if item is not None:
        return (part, role, item.lot, item.location, item.ea, item.ref, n)
    return None


class Index:
    def __init__(self, folder: Path, hashes, work, progress, chunk_size, predecessor=None):
        self.folder = folder
        self.signature = sha256(canonical([CHECKPOINT_VERSION, hashes, predecessor])).hexdigest()
        self.work = Path(work) if work is not None else None
        self.progress = progress or (lambda stage, key: None)
        self.chunk_size = chunk_size
        self.stack = ExitStack()

    def __enter__(self):
        try:
            if self.work is None:
                root = Path(self.stack.enter_context(TemporaryDirectory(prefix="stock-index-")))
            else:
                if self.work.is_symlink() or self.work.is_junction():
                    raise CheckpointError("A checkpoint cannot be a directory link")
                root = self.work.resolve()
                if root.is_relative_to(self.folder.resolve()) or self.folder.resolve().is_relative_to(
                    root
                ):
                    raise CheckpointError("Keep the checkpoint and input in separate directories")
                root.mkdir(parents=True, exist_ok=True)
            allowed = {
                "replay.sqlite3",
                "replay.sqlite3-journal",
                "writer.sqlite3",
                "writer.sqlite3-journal",
            }
            if any(
                x.name not in allowed or x.is_symlink() or not x.is_file() or x.stat().st_nlink != 1
                for x in root.iterdir()
            ):
                raise CheckpointError("Use a dedicated, unlinked checkpoint directory")
            # An OS-backed file lock disappears even after an abrupt process exit.
            lease = sqlite3.connect(root / "writer.sqlite3", timeout=0)
            self.stack.callback(lease.close)
            lease.execute("BEGIN EXCLUSIVE")
            path = root / "replay.sqlite3"
            self.db = sqlite3.connect(path, timeout=1, isolation_level=None)
            self.stack.callback(self.db.close)
            self.db.execute("PRAGMA trusted_schema=OFF")
            # Only durable restart directories need persistence across OS failure.
            self.db.execute(
                "PRAGMA synchronous=FULL" if self.work is not None else "PRAGMA synchronous=OFF"
            )
            self.db.execute("PRAGMA cache_size=-24576")
            self.db.execute("PRAGMA temp_store=FILE")
            exists = self.db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
            self.reopened = bool(exists)
            if not exists:
                self.db.executescript("BEGIN IMMEDIATE;" + SCHEMA)
                self.db.execute("INSERT INTO checkpoint VALUES(?)", (self.signature,))
                self.db.commit()
            elif self.db.execute("SELECT signature FROM checkpoint").fetchall() != [(self.signature,)]:
                raise CheckpointError(
                    "Different inputs or policy version. Select a new checkpoint directory"
                )
            elif self.db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise CheckpointError("Invalid checkpoint database. Restart in a clean directory")
            return self
        except sqlite3.Error as exc:
            self.stack.close()
            raise CheckpointError(f"Cannot open checkpoint (busy or invalid): {exc}") from exc
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self, *exc):
        return self.stack.__exit__(*exc)

    def _commit(self, role, rows, stats, done):
        insert = (
            "INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?)"
            if role in ("source", "target")
            else "INSERT INTO stock VALUES(?,?,?,?,?,?,?)"
        )
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.executemany(insert, rows)
                self.db.execute(
                    "INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?)",
                    (role, stats.read, stats.ignored, stats.transformed, done),
                )
        except sqlite3.IntegrityError as exc:
            raise InputError(f"Duplicate {role} identity") from exc
        self.progress("loaded" if done else "chunk", f"{role}/{stats.read}")

    def _validate_prefix(self, role, stream, stats, existing):
        """Page integrity alone cannot detect an altered quantity or cursor."""
        n, ignored, transformed, done = existing
        bad = CheckpointError(f"Invalid {role} checkpoint. Restart in a fresh directory")
        if any(type(v) is not int or v < 0 for v in existing) or done not in (0, 1):
            raise bad
        table = "events" if role in ("source", "target") else "stock"
        stored = self.db.execute(f"SELECT * FROM {table} WHERE side=? ORDER BY ordinal", (role,))
        try:
            for _ in range(n):
                fact = next(stream, None)
                if fact is None:
                    raise bad
                expected = _row(role, *fact)
                if expected is not None and stored.fetchone() != expected:
                    raise bad
            if (
                stored.fetchone() is not None
                or stats != ReadStats(n, ignored, transformed)
                or done
                and next(stream, None) is not None
            ):
                raise bad
        finally:
            stored.close()

    def load(self, folder: Path, profile: Profile, role: str) -> dict:
        existing = self.db.execute(
            "SELECT n,ignored,transformed,done FROM progress WHERE role=?", (role,)
        ).fetchone()
        saved = existing or (0, 0, 0, 0)
        stats = ReadStats()
        # A progress callback can raise while the generator still owns a CSV file.
        # Close before the exception and its traceback leave the staged directory.
        with closing(facts(folder, profile, role, stats=stats)) as stream:
            return self._load_stream(profile, role, saved, stats, stream)

    def _load_stream(self, profile, role, saved, stats, stream):
        n, _, _, done = saved
        if self.reopened:
            self._validate_prefix(role, stream, stats, saved)
        if done:
            return stats.report(profile.files[role])
        rows = []
        start = n
        for n, part, item in stream:
            if item is not None:
                rows.append(_row(role, n, part, item))
            if n - start >= self.chunk_size:
                self._commit(role, rows, stats, False)
                start = n
                rows.clear()
        self._commit(role, rows, stats, True)
        return stats.report(profile.files[role])

    def movements(self, part, role):
        rows = self.db.execute(
            """SELECT at,id,lot,src,dst,ea,ref FROM events
                               WHERE part=? AND side=? ORDER BY ordinal""",
            (part, role),
        )
        return (Movement(*r) for r in rows)

    def event(self, part, role, event):
        row = self.db.execute(
            """SELECT at,id,lot,src,dst,ea,ref FROM events
                               WHERE part=? AND side=? AND id=?""",
            (part, role, event),
        ).fetchone()
        return Movement(*row) if row else None

    def balances(self, part, role):
        return {
            (lot, loc): Balance(lot, loc, ea, ref)
            for lot, loc, ea, ref in self.db.execute(
                "SELECT lot,location,ea,ref FROM stock WHERE part=? AND side=?", (part, role)
            )
        }

    def _ledger(self, part, role, anchor):
        through = anchor.cutoff if anchor else ""
        sql = """SELECT lot,location,SUM(n) FROM (
               SELECT lot,location,ea n FROM stock WHERE part=?1 AND side='opening' AND ?3=''
               UNION ALL SELECT lot,src,-ea FROM events WHERE part=?1 AND side=?2 AND src IS NOT NULL AND at>?3
               UNION ALL SELECT lot,dst,ea FROM events WHERE part=?1 AND side=?2 AND dst IS NOT NULL AND at>?3
               ) GROUP BY lot,location"""
        try:
            values = {(lot, loc): n for lot, loc, n in self.db.execute(sql, (part, role, through))}
        except sqlite3.OperationalError as exc:
            if "integer overflow" not in str(exc):
                raise

            # An intermediate sum may exceed int64 before offsetting issues.
            class Sum:
                def __init__(self):
                    self.n = 0

                def step(self, n):
                    self.n += n

                def finalize(self):
                    return str(self.n)

            self.db.create_aggregate("exact_sum", 1, Sum)
            sql = sql.replace("SUM(n)", "exact_sum(n)")
            values = {(lot, loc): int(n) for lot, loc, n in self.db.execute(sql, (part, role, through))}
        if anchor:
            for key, n in anchor.opening.items():
                values[key] = values.get(key, 0) + n
        return values

    def _first(self, part, through):
        changes = []
        for side, other in (("source", "target"), ("target", "source")):
            key = self.db.execute(
                """SELECT a.at,a.id FROM events a INDEXED BY chronology
                LEFT JOIN events b ON b.part=a.part AND b.side=? AND b.id=a.id
                WHERE a.part=? AND a.side=? AND a.at>? AND (b.id IS NULL
                  OR (a.at,a.lot,a.src,a.dst,a.ea) IS NOT (b.at,b.lot,b.src,b.dst,b.ea))
                ORDER BY a.at,a.id LIMIT 1""",
                (other, part, side, through),
            ).fetchone()
            if key:
                changes.append(key)
        if not changes:
            return None

        def next_event(side):
            row = self.db.execute(
                """SELECT at,id,lot,src,dst,ea,ref FROM events
                WHERE part=? AND side=? AND (at,id)>=(?,?) ORDER BY at,id LIMIT 1""",
                (part, side, *min(changes)),
            ).fetchone()
            return Movement(*row) if row else None

        return Divergence(next_event("source"), next_event("target"))

    def calculate(self, part, history, anchor=None):
        return State(
            self._ledger(part, "source", anchor),
            self._ledger(part, "target", anchor) if history else None,
            {k: b.ea for k, b in self.balances(part, "observed").items()},
            self._first(part, anchor.cutoff if anchor else "") if history else None,
        )

    def first_difference(self, part):
        return self._first(part, "")

    def ledger(self, part, role):
        return self._ledger(part, role, None)

    def partition(self, part, calculate):
        def checksum(data):
            # A complete row restored from another database may have a valid
            # content digest, but it belongs to different inputs or policy.
            return sha256(canonical([self.signature, part]) + data).hexdigest()

        cached = self.db.execute(
            "SELECT body,checksum FROM partitions WHERE part=?", (part,)
        ).fetchone()
        if cached:
            data, digest = cached
            if not isinstance(data, bytes) or checksum(data) != digest:
                raise CheckpointError(f"Invalid checkpoint report for {part}")
            return decode(data)
        result = calculate()
        data = canonical(result)
        self.db.execute("INSERT INTO partitions VALUES(?,?,?)", (part, data, checksum(data)))
        self.progress("partition", part)
        return result
