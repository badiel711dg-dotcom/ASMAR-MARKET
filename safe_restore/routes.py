"""Independent device-authentication API for MODR ONE SAFE RESTORE."""

import base64
import re
import sqlite3

from flask import Blueprint, jsonify, request, session

from safe_restore.identity import get_authenticated_identity
from safe_restore.verification import verify_authenticated_identity
from safe_restore.challenge_store import issue_challenge, consume_challenge
from safe_restore.signature_verifier import verify_ecdsa_p256_signature
from safe_restore.rate_limit import consume_rate_limit


SIGNING_PREFIX = b"MODR-ONE-DEVICE-AUTH:v1\n"
DEVICE_ID_RE = re.compile(r"^[0-9a-f]{64}$")


def _json_error(message, status):
    return jsonify({"ok": False, "error": message}), status


def _identity(conn):
    identity = get_authenticated_identity()
    if not identity:
        return None

    if not verify_authenticated_identity(
        conn,
        identity,
        owner_authenticated=(session.get("owner") is True),
    ):
        return None

    return identity


def _valid_public_key(value):
    if not isinstance(value, str) or len(value) > 512:
        return False

    try:
        der = base64.b64decode(value, validate=True)
        from cryptography.hazmat.primitives.serialization import load_der_public_key
        from cryptography.hazmat.primitives.asymmetric import ec

        key = load_der_public_key(der)
        return (
            isinstance(key, ec.EllipticCurvePublicKey)
            and isinstance(key.curve, ec.SECP256R1)
        )
    except Exception:
        return False


def _rate(conn, identity, device_id, action):
    account_limit = consume_rate_limit(
        conn,
        identity["account_id"],
        identity["role"],
        "__ACCOUNT_WIDE__",
        "device_auth_all",
        max_attempts=10,
        window_seconds=600,
    )

    device_limit = consume_rate_limit(
        conn,
        identity["account_id"],
        identity["role"],
        device_id,
        action,
        max_attempts=5,
        window_seconds=600,
    )

    return {
        "allowed": account_limit["allowed"] and device_limit["allowed"],
        "retry_after": max(
            account_limit["retry_after"],
            device_limit["retry_after"],
        ),
    }


def create_blueprint(get_db):
    bp = Blueprint("safe_restore_api", __name__)

    @bp.post("/api/safe-restore/register")
    def register_device():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _json_error("Invalid request", 400)

        device_id = data.get("device_id")
        public_key = data.get("public_key")

        if not isinstance(device_id, str) or not DEVICE_ID_RE.fullmatch(device_id):
            return _json_error("Invalid device identifier", 400)

        if not _valid_public_key(public_key):
            return _json_error("Invalid public key", 400)

        with get_db() as conn:
            identity = _identity(conn)
            if not identity:
                return _json_error("Authentication required", 401)

            limit = _rate(conn, identity, device_id, "register")
            if not limit["allowed"]:
                return _json_error("Too many requests", 429)

            existing = conn.execute(
                """
                SELECT public_key, status
                FROM safe_restore_devices
                WHERE device_id = ?
                """,
                (device_id,),
            ).fetchone()

            if existing:
                if existing["status"] == "revoked":
                    return _json_error("Device revoked", 403)
                device_status = existing["status"]

                row = conn.execute(
                    """
                    SELECT account_id, role
                    FROM safe_restore_devices
                    WHERE device_id = ?
                    """,
                    (device_id,),
                ).fetchone()

                if (
                    row["account_id"] != identity["account_id"]
                    or row["role"] != identity["role"]
                    or existing["public_key"] != public_key
                ):
                    return _json_error("Device already registered", 409)

            else:
                try:
                    conn.execute(
                        """
                        INSERT INTO safe_restore_devices
                            (account_id, role, device_id, public_key, status)
                        VALUES (?, ?, ?, ?, 'pending')
                        """,
                        (
                            identity["account_id"],
                            identity["role"],
                            device_id,
                            public_key,
                        ),
                    )
                    conn.commit()
                    device_status = "pending"
                except sqlite3.IntegrityError:
                    conn.rollback()
                    return _json_error("Device registration conflict", 409)

            challenge = issue_challenge(
                conn,
                identity["account_id"],
                identity["role"],
                device_id,
            )

            return jsonify({
                "ok": True,
                "status": device_status,
                "challenge": challenge["challenge"],
                "expires_in": challenge["expires_in"],
            })

    @bp.post("/api/safe-restore/challenge")
    def request_challenge():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _json_error("Invalid request", 400)

        device_id = data.get("device_id")
        if not isinstance(device_id, str) or not DEVICE_ID_RE.fullmatch(device_id):
            return _json_error("Invalid device identifier", 400)

        with get_db() as conn:
            identity = _identity(conn)
            if not identity:
                return _json_error("Authentication required", 401)

            limit = _rate(conn, identity, device_id, "challenge")
            if not limit["allowed"]:
                return _json_error("Too many requests", 429)

            device = conn.execute(
                """
                SELECT status FROM safe_restore_devices
                WHERE account_id = ? AND role = ? AND device_id = ?
                """,
                (
                    identity["account_id"],
                    identity["role"],
                    device_id,
                ),
            ).fetchone()

            if not device or device["status"] == "revoked":
                return _json_error("Device not available", 403)

            challenge = issue_challenge(
                conn,
                identity["account_id"],
                identity["role"],
                device_id,
            )

            return jsonify({
                "ok": True,
                "challenge": challenge["challenge"],
                "expires_in": challenge["expires_in"],
            })

    @bp.post("/api/safe-restore/verify")
    def verify_device():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return _json_error("Invalid request", 400)

        device_id = data.get("device_id")
        challenge_value = data.get("challenge")
        signature = data.get("signature")

        if (
            not isinstance(device_id, str)
            or not DEVICE_ID_RE.fullmatch(device_id)
            or not isinstance(challenge_value, str)
            or not 20 <= len(challenge_value) <= 256
            or not isinstance(signature, str)
            or len(signature) > 256
        ):
            return _json_error("Invalid verification data", 400)

        with get_db() as conn:
            identity = _identity(conn)
            if not identity:
                return _json_error("Authentication required", 401)

            limit = _rate(conn, identity, device_id, "verify")
            if not limit["allowed"]:
                return _json_error("Too many requests", 429)

            device = conn.execute(
                """
                SELECT public_key, status
                FROM safe_restore_devices
                WHERE account_id = ? AND role = ? AND device_id = ?
                """,
                (
                    identity["account_id"],
                    identity["role"],
                    device_id,
                ),
            ).fetchone()

            if not device or device["status"] == "revoked":
                return _json_error("Device not available", 403)

            message = SIGNING_PREFIX + challenge_value.encode("utf-8")

            if not verify_ecdsa_p256_signature(
                device["public_key"],
                message,
                signature,
            ):
                return _json_error("Signature rejected", 401)

            consumed = consume_challenge(
                conn,
                challenge_value,
                identity["account_id"],
                identity["role"],
                device_id,
            )

            if not consumed:
                return _json_error("Challenge expired or already used", 401)

            cursor = conn.execute(
                """
                UPDATE safe_restore_devices
                SET status = 'verified',
                    last_verified_at = CURRENT_TIMESTAMP
                WHERE account_id = ? AND role = ? AND device_id = ?
                AND status IN ('pending', 'verified')
                """,
                (
                    identity["account_id"],
                    identity["role"],
                    device_id,
                ),
            )

            if cursor.rowcount != 1:
                conn.rollback()
                return _json_error("Device state changed; verify again", 409)

            conn.commit()
            return jsonify({"ok": True, "status": "verified"})

    return bp
