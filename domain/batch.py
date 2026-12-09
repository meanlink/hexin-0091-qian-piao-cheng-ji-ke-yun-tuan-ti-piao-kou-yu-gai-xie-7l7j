"""Bulk processing of call-centre register entries on one database connection.

A batch reuses the existing rewrite and quote entry points per record, but runs
inside a single transaction so hundreds of entries do not pay the cost of opening
and migrating a SQLite connection for each call.  One failing record is reported
in place and never aborts the remaining entries, so an already produced result is
kept while the rest of the batch continues.  Each record runs inside a savepoint,
so a failure rolls back only that record's partial writes.
"""
from domain.fields import bad

# Desk throughput target: a full register page is processed as one batch.
BATCH_LIMIT = 300


def records(body):
    """Validate the bounded batch envelope; per-record ids are checked in run()."""
    entries = body.get("records")
    if not isinstance(entries, list) or not entries:
        bad("records must be a non-empty list")
    if len(entries) > BATCH_LIMIT:
        bad(f"a batch can contain at most {BATCH_LIMIT} records", "batch_too_large")
    return entries


def run(conn, body, handler):
    """Process every record, isolating failures and keeping prior successes.

    A record that returns any structured outcome (including a clarification) is a
    processed record; only a raised error counts as a failed record and never
    aborts the remaining entries.
    """
    entries = records(body)
    results = []
    failed = 0
    seen = set()
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            failed += 1
            results.append({"record_id": None, "state": "failed",
                            "error": "invalid_input", "detail": "each batch record must be an object"})
            continue
        record_id = entry.get("record_id")
        if not isinstance(record_id, str) or not 1 <= len(record_id) <= 64:
            failed += 1
            results.append({"record_id": record_id, "state": "failed",
                            "error": "invalid_input",
                            "detail": "each batch record needs a record_id of 1 to 64 characters"})
            continue
        if record_id in seen:
            failed += 1
            results.append({"record_id": record_id, "state": "failed",
                            "error": "duplicate_record",
                            "detail": f"duplicate batch record_id {record_id}"})
            continue
        seen.add(record_id)
        request = {key: value for key, value in entry.items() if key != "record_id"}
        savepoint = f"batch_{position}"
        conn.execute(f"SAVEPOINT {savepoint}")
        try:
            outcome = handler(conn, request)
        except Exception as error:  # roll back this record; the batch keeps running
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            failed += 1
            results.append({
                "record_id": record_id,
                "state": "failed",
                "error": getattr(error, "code", "invalid_input"),
                "detail": str(error),
            })
            continue
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        results.append({"record_id": record_id, **outcome})
    return {
        "batch_size": len(entries),
        "processed": len(entries) - failed,
        "failed": failed,
        "results": results,
    }
