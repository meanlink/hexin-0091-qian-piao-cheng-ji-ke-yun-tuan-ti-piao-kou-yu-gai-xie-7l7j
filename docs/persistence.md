# Persistent state

SQLite uses WAL and foreign keys. Each successful command writes one runtime event inside the same transaction as its domain changes. The audit process appends a deterministic digest to its ordered event chain without storing request bodies.

Read-only commands run against a WAL snapshot and record their audit event in a separate short write transaction, so concurrent reads do not contend for the writer lock. All write transactions pass through one process-wide write lock and retry on a transient checkpoint lock, which matches SQLite's single-writer rule and prevents `database is locked` errors under a full desk of simultaneous calls. Schema migrations run once per database file rather than on every connection.

The storage process creates a consistent SQLite backup and checks its integrity before atomically replacing `latest.snapshot`. Copy it outside the active volume before removing the volume. Restore to a separate database while the service is stopped, open the copy and run `PRAGMA integrity_check` before switching the configured path.

Schema initialization applies the root domain schema once. Ordered migration files are named by their intended application order and are applied under a write lock.
