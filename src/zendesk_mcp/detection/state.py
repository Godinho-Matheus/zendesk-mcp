from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from .engine import Fact

RETENTION_SECONDS = 86400
CURSOR_SECONDS = 3300
MAX_JOBS = 64
MAX_DB_BYTES = 64 * 1024 * 1024
LEASE_SECONDS = 90

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id TEXT PRIMARY KEY, context TEXT NOT NULL, profile TEXT NOT NULL,
    expires REAL NOT NULL, owner TEXT, lease REAL NOT NULL DEFAULT 0,
    stop TEXT, resets INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS slices (
    scan TEXT NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    n INTEGER NOT NULL, kind TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL,
    status INTEGER NOT NULL DEFAULT 0, cursor TEXT, cursor_until REAL,
    pages INTEGER NOT NULL DEFAULT 0, received INTEGER NOT NULL DEFAULT 0,
    invalid INTEGER NOT NULL DEFAULT 0, outside INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (scan,n)
);
CREATE TABLE IF NOT EXISTS seen_cursors (
    scan TEXT, n INTEGER, fingerprint BLOB, PRIMARY KEY (scan,n,fingerprint),
    FOREIGN KEY (scan,n) REFERENCES slices(scan,n) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS facts (
    scan TEXT, n INTEGER, ticket_id INTEGER, created_at REAL NOT NULL, updated_at REAL NOT NULL,
    organization TEXT, signature TEXT NOT NULL,
    PRIMARY KEY (scan,n,ticket_id),
    FOREIGN KEY (scan,n) REFERENCES slices(scan,n) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS candidates (
    scan TEXT REFERENCES scans(id) ON DELETE CASCADE, n INTEGER, body TEXT NOT NULL,
    PRIMARY KEY (scan,n)
);
CREATE TABLE IF NOT EXISTS pacing (host TEXT PRIMARY KEY, ready REAL NOT NULL);
"""


class ScanStateError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__("Estado da varredura indisponível.")
        self.code = code


class ScanStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def transaction(self, *, initialize: bool = False) -> Iterator[sqlite3.Connection]:
        if initialize:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.path, timeout=0.2)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={MAX_DB_BYTES // page_size}")
            if initialize:
                db.executescript(SCHEMA)
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def acquire(
        self, scan: str | None, context: str, profile: str | None,
        intervals: list[tuple[str, float, float]], now: float,
    ) -> tuple[str, str, str, float]:
        owner = secrets.token_urlsafe(18)
        with self.transaction(initialize=True) as db:
            db.execute("DELETE FROM scans WHERE expires <= ? AND lease <= ?", (now, now))
            db.execute("DELETE FROM pacing WHERE ready <= ?", (now - RETENTION_SECONDS,))
            if scan is None:
                if db.execute("SELECT COUNT(*) FROM scans").fetchone()[0] >= MAX_JOBS:
                    raise ScanStateError("scan_capacity")
                scan = secrets.token_urlsafe(24)
                db.execute("INSERT INTO scans(id, context, profile, expires) VALUES (?, ?, ?, ?)",
                           (scan, context, profile, now + RETENTION_SECONDS))
                db.executemany("INSERT INTO slices(scan,n,kind,start,end) VALUES (?,?,?,?,?)",
                               ((scan, index, *bounds) for index, bounds in enumerate(intervals)))
            row = db.execute("SELECT * FROM scans WHERE id=? AND context=? AND expires>?",
                             (scan, context, now)).fetchone()
            if row is None:
                raise ScanStateError("invalid_resume_token")
            if row["lease"] > now:
                raise ScanStateError("scan_busy")
            db.execute("UPDATE scans SET owner=?, lease=? WHERE id=?", (owner, now + LEASE_SECONDS, scan))
            return scan, owner, row["profile"], row["expires"]

    def release(self, scan: str, owner: str) -> None:
        with self.transaction() as db:
            db.execute("UPDATE scans SET owner=NULL, lease=0 WHERE id=? AND owner=?", (scan, owner))

    @staticmethod
    def _owns(db: sqlite3.Connection, scan: str, owner: str) -> None:
        if db.execute("SELECT 1 FROM scans WHERE id=? AND owner=?", (scan, owner)).fetchone() is None:
            raise ScanStateError("scan_busy")

    def intervals(self, scan: str) -> tuple[list[sqlite3.Row], sqlite3.Row]:
        with self.transaction() as db:
            rows = list(db.execute("SELECT * FROM slices WHERE scan=? ORDER BY n", (scan,)))
            scan_row = db.execute("SELECT stop,resets FROM scans WHERE id=?", (scan,)).fetchone()
        return rows, scan_row

    def interval(self, scan: str, n: int) -> sqlite3.Row:
        with self.transaction() as db:
            return db.execute("SELECT * FROM slices WHERE scan=? AND n=?", (scan, n)).fetchone()

    def counts(self, scan: str) -> dict[str, tuple[int, int]]:
        with self.transaction() as db:
            return {row[0]: (row[1], row[2]) for row in db.execute(
                "SELECT kind,COUNT(*),SUM(signature='') FROM (" + FACTS_QUERY + ") GROUP BY kind", (scan,),
            )}

    def reset_slice(self, scan: str, owner: str, n: int) -> None:
        with self.transaction() as db:
            self._owns(db, scan, owner)
            db.execute("DELETE FROM facts WHERE scan=? AND n=?", (scan, n))
            db.execute("DELETE FROM seen_cursors WHERE scan=? AND n=?", (scan, n))
            db.execute("""UPDATE slices SET cursor=NULL,cursor_until=NULL,pages=0,received=0,
                       invalid=0,outside=0 WHERE scan=? AND n=?""", (scan, n))
            db.execute("UPDATE scans SET resets=resets+1 WHERE id=?", (scan,))

    def page(
        self, scan: str, owner: str, n: int, facts: list[Fact], received: int,
        invalid: int, outside: int, cursor: str | None, fingerprint: bytes | None, now: float,
    ) -> None:
        with self.transaction() as db:
            self._owns(db, scan, owner)
            if fingerprint is not None:
                if not db.execute("INSERT OR IGNORE INTO seen_cursors VALUES (?,?,?)",
                                  (scan, n, fingerprint)).rowcount:
                    raise ScanStateError("cursor_cycle")
            db.executemany("""
                INSERT INTO facts VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(scan,n,ticket_id) DO UPDATE SET
                  created_at=excluded.created_at, updated_at=excluded.updated_at,
                  organization=excluded.organization, signature=excluded.signature
                WHERE (excluded.updated_at, excluded.created_at, coalesce(excluded.organization,''),
                       excluded.signature) > (facts.updated_at, facts.created_at,
                                              coalesce(facts.organization,''), facts.signature)
                """, ((scan, n, f.ticket_id, f.created_at, f.updated_at, f.organization, f.signature)
                      for f in facts))
            db.execute("""
                UPDATE slices SET pages=pages+1,received=received+?,invalid=invalid+?,outside=outside+?,
                cursor=?,cursor_until=?,
                status=CASE WHEN ? IS NOT NULL THEN 0 WHEN invalid+?=0 THEN 1 ELSE 2 END
                WHERE scan=? AND n=?
                """, (received, invalid, outside, cursor, now + CURSOR_SECONDS if cursor else None,
                      cursor, invalid, scan, n))

    def finish(self, scan: str, owner: str, stop: str, candidates: list[dict]) -> None:
        with self.transaction() as db:
            self._owns(db, scan, owner)
            db.executemany("INSERT INTO candidates VALUES (?,?,?)",
                           ((scan, index, json.dumps(row, separators=(",", ":")))
                            for index, row in enumerate(candidates)))
            db.execute("UPDATE scans SET stop=? WHERE id=?", (stop, scan))
            db.execute("UPDATE slices SET cursor=NULL,cursor_until=NULL WHERE scan=?", (scan,))
            db.execute("DELETE FROM seen_cursors WHERE scan=?", (scan,))

    def facts(self, scan: str) -> tuple[list[Fact], list[Fact]]:
        target, baseline = [], []
        with self.transaction() as db:
            for row in db.execute(FACTS_QUERY, (scan,)):
                group = target if row["kind"] == "target" else baseline
                group.append(Fact(row["ticket_id"], row["created_at"], row["updated_at"], row["organization"],
                                  row["signature"]))
        return target, baseline

    def results(self, scan: str, offset: int, limit: int) -> tuple[int, list[dict]]:
        with self.transaction() as db:
            total = db.execute("SELECT COUNT(*) FROM candidates WHERE scan=?", (scan,)).fetchone()[0]
            rows = db.execute("SELECT body FROM candidates WHERE scan=? AND n>=? ORDER BY n LIMIT ?",
                              (scan, offset, limit))
            return total, [json.loads(row["body"]) for row in rows]

    def pace(self, host: str, now: float, interval: float, *, defer: bool = False) -> float:
        with self.transaction() as db:
            row = db.execute("SELECT ready FROM pacing WHERE host=?", (host,)).fetchone()
            ready = row["ready"] if row else 0.0
            if defer or ready <= now:
                db.execute("""INSERT INTO pacing VALUES (?,?) ON CONFLICT(host)
                              DO UPDATE SET ready=MAX(pacing.ready,excluded.ready)""", (host, now + interval))
                return 0.0
            return ready - now


FACTS_QUERY = """
SELECT kind,ticket_id,created_at,updated_at,organization,signature FROM (
  SELECT s.kind,f.ticket_id,f.created_at,f.updated_at,f.organization,f.signature,
         row_number() OVER (PARTITION BY f.ticket_id ORDER BY f.updated_at DESC, f.created_at DESC,
                            coalesce(f.organization,'') DESC, f.signature DESC, f.n DESC) AS rank
  FROM facts f JOIN slices s ON s.scan=f.scan AND s.n=f.n WHERE f.scan=?
) WHERE rank=1
"""
