"""Open the small SQLite store and apply local migrations atomically."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading
import time

from runtime.errors import BusinessError

BASE = Path(__file__).resolve().parents[1]
DOMAIN = BASE / "domain"

# SQLite permits a single writer.  A process-wide write lock makes write
# transactions queue in an orderly, fair way instead of racing for the WAL lock
# and surfacing SQLITE_BUSY to the caller.  Read transactions stay concurrent.
_WRITE_LOCK = threading.RLock()

# Schema migrations run once per database file; later connections must not reopen
# an unscoped write transaction on every request.
_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS = set()


def location():
    return Path(os.environ.get("SERVICE_DATABASE", "./data/service.sqlite3"))


def statements(path):
    buffer = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer.append(line)
        value = "".join(buffer)
        if sqlite3.complete_statement(value):
            yield value.strip()
            buffer.clear()
    if any(line.strip() and not line.lstrip().startswith("--") for line in buffer):
        raise RuntimeError(f"Incomplete SQL in {path.name}")


def initialize(conn):
    schema = DOMAIN / "schema.sql"
    migrations = sorted((DOMAIN / "migrations").glob("*.sql"))
    known = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_metadata'"
    ).fetchone()
    if known and not migrations and conn.execute(
        "SELECT 1 FROM service_metadata WHERE name='schema:domain'"
    ).fetchone():
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sql in statements(BASE / "runtime" / "schema.sql"):
            conn.execute(sql)
        for key, path in [("schema:domain", schema), *((f"schema:{p.name}", p) for p in migrations)]:
            if not path.is_file() or conn.execute(
                "SELECT 1 FROM service_metadata WHERE name=?", (key,),
            ).fetchone():
                continue
            for sql in statements(path):
                conn.execute(sql)
            conn.execute("INSERT INTO service_metadata VALUES (?, 'applied')", (key,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def connect(path=None):
    path = Path(path) if path is not None else location()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA foreign_keys=ON")
        # WAL is a persistent database property; re-asserting it on every connection
        # contends for a checkpoint lock, so only switch modes when not already in WAL.
        if conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
            conn.execute("PRAGMA journal_mode=WAL")
        # Migrations are applied once per file; skipping them on later connections
        # avoids an extra write lock on every request.
        if str(path) == ":memory:" or str(path.resolve()) not in _INITIALIZED_DBS:
            with _INIT_LOCK:
                key = str(path) if str(path) == ":memory:" else str(path.resolve())
                if key not in _INITIALIZED_DBS:
                    initialize(conn)
                    _INITIALIZED_DBS.add(key)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def transaction(path=None, *, write=True):
    conn = connect(path)
    if write:
        # One writer at a time process-wide; the lock is held across the whole
        # transaction so concurrent writers queue deterministically without errors.
        _WRITE_LOCK.acquire()
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise BusinessError("This record conflicts with persistent constraints", code="constraint") from error
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
        if write:
            _WRITE_LOCK.release()


def retry_write(path, work, attempts=6):
    """Run ``work(conn)`` inside a write transaction, retrying on a transient lock.

    A WAL checkpoint can report SQLITE_BUSY even on an otherwise idle connection.
    Re-running the whole unit with backoff turns that into orderly queueing instead
    of surfacing a 500.  The callback must be safe to run more than once.
    """
    last_error = None
    for attempt in range(attempts):
        try:
            with transaction(path, write=True) as conn:
                return work(conn)
        except sqlite3.OperationalError as error:
            last_error = error
            if "locked" not in str(error).lower() or attempt == attempts - 1:
                raise
            time.sleep(0.02 * (attempt + 1))
    raise last_error
