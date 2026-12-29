"""Fictional read-side for the G1 desk test. This reads only the target CSV.

The tiny projection is independent of both stock replay implementations. Its
only write is to the disposable QA database supplied by the rehearsal.
"""

import csv
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def display(export, db_path, *, restart=False):
    if restart and not db_path.is_file():
        raise ValueError("Restart requires a persisted receipt")
    # The second process opens the same file read-only. An empty or wrong
    # database must never reconstruct the expected result from the export.
    uri = db_path.resolve().as_uri() + ("?mode=ro" if restart else "?mode=rwc")
    with closing(sqlite3.connect(uri, uri=True)) as db, db:
        if restart:
            if db.execute("SELECT pieces FROM receipt WHERE id='G1'").fetchone() is None:
                raise ValueError("Restart requires a persisted receipt")
        else:
            db.execute("CREATE TABLE IF NOT EXISTS receipt(id TEXT PRIMARY KEY, pieces INTEGER)")
        with export.open(encoding="utf-8-sig", newline="") as stream:
            seen = set()
            for row in csv.DictReader(stream, strict=True):
                if row["document"] != "G1":
                    continue
                if row["document"] in seen:
                    raise ValueError("Repeated G1 in this export")
                seen.add(row["document"])
                if (row["sku"], row["batch"], row["from_bin"], row["to_bin"], row["uom"]) != (
                    "0007",
                    "L2",
                    "",
                    "North/Stores",
                    "EA",
                ):
                    raise ValueError("Unexpected receipt identity")
                n = int(row["quantity"])
                previous = db.execute("SELECT pieces FROM receipt WHERE id='G1'").fetchone()
                if previous and previous[0] != n:
                    raise ValueError("Conflicting receipt after restart")
                if not restart and previous is None:
                    db.execute("INSERT INTO receipt VALUES('G1',?)", (n,))
        if not seen:
            raise ValueError("No G1 receipt available to check")
        return db.execute("SELECT SUM(pieces) FROM receipt WHERE id='G1'").fetchone()[0]


if __name__ == "__main__":
    print(display(Path(sys.argv[1]), Path(sys.argv[2]), restart=sys.argv[3:] == ["--restart"]))
