import base64
import binascii

CURVE_ORDER = int(
    "FFFFFFFF00000000FFFFFFFFFFFFFFFF"
    "BCE6FAADA7179E84F3B9CAC2FC632551", 16
)


def verify_ecdsa_p256_signature(public_key_b64, message, signature_b64):
    if not isinstance(public_key_b64, str) or len(public_key_b64) > 4096:
        return False

    if not isinstance(signature_b64, str) or len(signature_b64) > 512:
        return False

    if isinstance(message, str):
        message = message.encode("utf-8")

    if not isinstance(message, bytes) or not 1 <= len(message) <= 4096:
        return False

    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import (
            encode_dss_signature,
        )
        from cryptography.hazmat.primitives.serialization import (
            load_der_public_key,
        )

        public_der = base64.b64decode(public_key_b64, validate=True)
        signature_raw = base64.b64decode(signature_b64, validate=True)

        if not 1 <= len(public_der) <= 2048:
            return False

        if len(signature_raw) != 64:
            return False

        r = int.from_bytes(signature_raw[:32], "big")
        s = int.from_bytes(signature_raw[32:], "big")

        if not (1 <= r < CURVE_ORDER and 1 <= s < CURVE_ORDER):
            return False

        public_key = load_der_public_key(public_der)

        if not isinstance(public_key, ec.EllipticCurvePublicKey):
            return False

        if not isinstance(public_key.curve, ec.SECP256R1):
            return False

        signature_der = encode_dss_signature(r, s)

        public_key.verify(
            signature_der,
            message,
            ec.ECDSA(hashes.SHA256()),
        )

        return True

    except Exception:
        return False
