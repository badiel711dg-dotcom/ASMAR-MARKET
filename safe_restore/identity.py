from flask import session

OWNER_ACCOUNT_ID = "platform-owner"

def _valid_id(value):
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, int):
        return value > 0
    return isinstance(value, str) and bool(value.strip())

def get_authenticated_identity(expected_role=None):
    roles = []

    if session.get("owner") is True:
        roles.append(("owner", OWNER_ACCOUNT_ID))

    customer_id = session.get("customer_id")
    if _valid_id(customer_id):
        roles.append(("customer", str(customer_id)))

    merchant_id = session.get("merchant_id")
    if _valid_id(merchant_id):
        roles.append(("merchant", str(merchant_id)))

    if len(roles) != 1:
        return None

    role, account_id = roles[0]

    if expected_role is not None and expected_role != role:
        return None

    return {
        "role": role,
        "account_id": account_id,
    }
