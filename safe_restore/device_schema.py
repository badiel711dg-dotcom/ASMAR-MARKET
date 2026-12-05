def ensure_device_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS safe_restore_devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id TEXT NOT NULL,
            role TEXT NOT NULL
                CHECK (role IN ('customer', 'merchant', 'owner')),
            device_id TEXT NOT NULL UNIQUE,
            public_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'verified', 'revoked')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_verified_at TEXT,
            revoked_at TEXT
        )
    """)

    conn.execute("""
        CREATE INDEX IF NOT EXISTS
        idx_safe_restore_devices_account
        ON safe_restore_devices(role, account_id)
    """)

    conn.commit()
