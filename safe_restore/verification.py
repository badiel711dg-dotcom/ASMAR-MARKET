def verify_authenticated_identity(
    conn,
    identity,
    owner_authenticated=False
):
    """
    Verify a server-derived identity against the current database.

    Never pass account_id or role directly from browser input.
    """

    if not isinstance(identity, dict):
        return None

    role = identity.get("role")
    account_id = identity.get("account_id")

    if role == "owner":
        if (
            account_id == "platform-owner"
            and owner_authenticated is True
        ):
            return {
                "role": "owner",
                "account_id": "platform-owner",
            }
        return None

    if role not in ("customer", "merchant"):
        return None

    if (
        isinstance(account_id, bool)
        or not isinstance(account_id, (int, str))
        or not str(account_id).isdigit()
        or int(account_id) <= 0
    ):
        return None

    account_id = int(account_id)

    try:
        if role == "customer":
            row = conn.execute(
                """
                SELECT id, account_status
                FROM customers
                WHERE id = ?
                """,
                (account_id,)
            ).fetchone()

            if row is None or row["account_status"] == "disabled":
                return None

        else:
            row = conn.execute(
                """
                SELECT id, status, account_status
                FROM merchants
                WHERE id = ?
                """,
                (account_id,)
            ).fetchone()

            if (
                row is None
                or row["status"] != "approved"
                or row["account_status"] == "disabled"
            ):
                return None

    except Exception:
        return None

    return {
        "role": role,
        "account_id": str(account_id),
    }
