"""Persistent SQLite rate limiting for MODR ONE SAFE RESTORE."""

import hashlib
import time


def ensure_rate_limit_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS safe_restore_rate_limits (
            scope_key TEXT PRIMARY KEY,
            window_started_at INTEGER NOT NULL,
            attempts INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_safe_restore_rate_updated
        ON safe_restore_rate_limits(updated_at)
    """)
    conn.commit()


def consume_rate_limit(
    conn,
    account_id,
    role,
    device_id,
    action,
    max_attempts=5,
    window_seconds=600,
    now=None,
):
    if role not in ("customer", "merchant", "owner"):
        raise ValueError("Invalid role")

    if not all(isinstance(v, str) and v.strip()
               for v in (account_id, device_id, action)):
        raise ValueError("Invalid rate-limit identity")

    if (
        isinstance(max_attempts, bool)
        or not isinstance(max_attempts, int)
        or max_attempts < 1
        or isinstance(window_seconds, bool)
        or not isinstance(window_seconds, int)
        or window_seconds < 1
    ):
        raise ValueError("Invalid rate-limit settings")

    current = int(time.time() if now is None else now)

    raw_scope = "\0".join((role, account_id, device_id, action))
    scope_key = hashlib.sha256(raw_scope.encode("utf-8")).hexdigest()

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            """
            SELECT window_started_at, attempts
            FROM safe_restore_rate_limits
            WHERE scope_key = ?
            """,
            (scope_key,),
        ).fetchone()

        if row is None or current - row[0] >= window_seconds:
            conn.execute(
                """
                INSERT INTO safe_restore_rate_limits
                    (scope_key, window_started_at, attempts, updated_at)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(scope_key) DO UPDATE SET
                    window_started_at = excluded.window_started_at,
                    attempts = 1,
                    updated_at = excluded.updated_at
                """,
                (scope_key, current, current),
            )
            allowed = True
            retry_after = 0
        else:
            attempts = row[1] + 1
            conn.execute(
                """
                UPDATE safe_restore_rate_limits
                SET attempts = ?, updated_at = ?
                WHERE scope_key = ?
                """,
                (attempts, current, scope_key),
            )
            allowed = attempts <= max_attempts
            retry_after = max(
                0, window_seconds - (current - row[0])
            )

        conn.commit()
        return {
            "allowed": allowed,
            "retry_after": retry_after,
        }
    except Exception:
        conn.rollback()
        raise
