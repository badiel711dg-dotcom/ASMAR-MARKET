import hashlib
import secrets
import time


CHALLENGE_TTL_SECONDS = 120


def ensure_challenge_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS safe_restore_challenges (
            challenge_hash TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            role TEXT NOT NULL
                CHECK (role IN ('customer', 'merchant', 'owner')),
            device_id TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL,
            used_at INTEGER
        )
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS
        idx_safe_restore_challenges_expiry
        ON safe_restore_challenges(expires_at)
    """)

    conn.commit()


def issue_challenge(conn, account_id, role, device_id):
    if (
        not isinstance(account_id, str)
        or not account_id.strip()
        or len(account_id) > 200
        or role not in ("customer", "merchant", "owner")
        or not isinstance(device_id, str)
        or not device_id.strip()
        or len(device_id) > 200
    ):
        raise ValueError("Invalid challenge identity")

    now = int(time.time())
    challenge = secrets.token_urlsafe(32)
    digest = hashlib.sha256(challenge.encode("utf-8")).hexdigest()

    conn.execute("""
        INSERT INTO safe_restore_challenges (
            challenge_hash, account_id, role, device_id,
            created_at, expires_at, used_at
        )
        VALUES (?, ?, ?, ?, ?, ?, NULL)
    """, (
        digest,
        account_id,
        role,
        device_id,
        now,
        now + CHALLENGE_TTL_SECONDS
    ))
    conn.commit()

    return {
        "challenge": challenge,
        "expires_in": CHALLENGE_TTL_SECONDS
    }


def consume_challenge(
    conn, challenge, account_id, role, device_id
):
    """
    Call ONLY after the challenge signature has been verified.
    Atomically marks a matching, unexpired challenge as used.
    """

    if (
        not isinstance(challenge, str)
        or not challenge
        or len(challenge) > 200
        or not isinstance(account_id, str)
        or not isinstance(role, str)
        or not isinstance(device_id, str)
    ):
        return False

    digest = hashlib.sha256(
        challenge.encode("utf-8")
    ).hexdigest()

    now = int(time.time())

    cursor = conn.execute("""
        UPDATE safe_restore_challenges
        SET used_at = ?
        WHERE challenge_hash = ?
          AND account_id = ?
          AND role = ?
          AND device_id = ?
          AND used_at IS NULL
          AND expires_at > ?
    """, (
        now,
        digest,
        account_id,
        role,
        device_id,
        now
    ))

    conn.commit()
    return cursor.rowcount == 1
