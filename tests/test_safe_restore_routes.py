import base64
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from flask import Flask

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from safe_restore.routes import create_blueprint, SIGNING_PREFIX
from safe_restore.device_schema import ensure_device_table
from safe_restore.challenge_store import ensure_challenge_table
from safe_restore.rate_limit import ensure_rate_limit_table


class SafeRestoreRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "test.sqlite3"

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE customers (
                    id INTEGER PRIMARY KEY,
                    account_status TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE merchants (
                    id INTEGER PRIMARY KEY,
                    status TEXT NOT NULL,
                    account_status TEXT NOT NULL
                )
            """)
            conn.executemany(
                "INSERT INTO customers VALUES (?, ?)",
                [(1, "active"), (2, "active"), (3, "disabled")],
            )
            conn.executemany(
                "INSERT INTO merchants VALUES (?, ?, ?)",
                [
                    (1, "approved", "active"),
                    (2, "pending", "active"),
                ],
            )
            ensure_device_table(conn)
            ensure_challenge_table(conn)
            ensure_rate_limit_table(conn)

        @contextmanager
        def get_db():
            conn = sqlite3.connect(self.db_path, timeout=5)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
            finally:
                conn.close()

        self.app = Flask(__name__)
        self.app.secret_key = "test-only-secret"
        self.app.register_blueprint(create_blueprint(get_db))
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def identity(self, role="customer", account_id=1):
        with self.client.session_transaction() as sess:
            sess.clear()
            if role == "customer":
                sess["customer_id"] = account_id
            elif role == "merchant":
                sess["merchant_id"] = account_id
            elif role == "owner":
                sess["owner"] = True

    def key_pair(self):
        private = ec.generate_private_key(ec.SECP256R1())
        public_der = private.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        public_b64 = base64.b64encode(public_der).decode("ascii")
        return private, public_b64

    def sign(self, private, challenge):
        der = private.sign(
            SIGNING_PREFIX + challenge.encode("utf-8"),
            ec.ECDSA(hashes.SHA256()),
        )
        r, s = decode_dss_signature(der)
        raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        return base64.b64encode(raw).decode("ascii")

    def register(self, device_id, public_key):
        return self.client.post(
            "/api/safe-restore/register",
            json={"device_id": device_id, "public_key": public_key},
        )

    def verify(self, device_id, challenge, signature):
        return self.client.post(
            "/api/safe-restore/verify",
            json={
                "device_id": device_id,
                "challenge": challenge,
                "signature": signature,
            },
        )

    def test_register_verify_and_replay_rejected(self):
        self.identity()
        private, public = self.key_pair()
        device = "a" * 64

        response = self.register(device, public)
        self.assertEqual(response.status_code, 200)
        challenge = response.get_json()["challenge"]

        signature = self.sign(private, challenge)
        verified = self.verify(device, challenge, signature)
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(verified.get_json()["status"], "verified")

        replay = self.verify(device, challenge, signature)
        self.assertEqual(replay.status_code, 401)
        print("REGISTER / VERIFY / REPLAY: PASS")

    def test_forged_signature_rejected(self):
        self.identity()
        private, public = self.key_pair()
        attacker, _ = self.key_pair()
        device = "b" * 64

        response = self.register(device, public)
        challenge = response.get_json()["challenge"]
        forged = self.sign(attacker, challenge)

        result = self.verify(device, challenge, forged)
        self.assertEqual(result.status_code, 401)
        print("FORGED SIGNATURE: REJECTED")

    def test_other_account_cannot_verify_device(self):
        self.identity(account_id=1)
        private, public = self.key_pair()
        device = "c" * 64

        response = self.register(device, public)
        challenge = response.get_json()["challenge"]
        signature = self.sign(private, challenge)

        self.identity(account_id=2)
        result = self.verify(device, challenge, signature)
        self.assertEqual(result.status_code, 403)
        print("ACCOUNT ISOLATION: PASS")

    def test_revoked_device_rejected(self):
        self.identity()
        private, public = self.key_pair()
        device = "d" * 64

        response = self.register(device, public)
        self.assertEqual(response.status_code, 200)

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE safe_restore_devices SET status='revoked' "
                "WHERE device_id=?",
                (device,),
            )

        result = self.client.post(
            "/api/safe-restore/challenge",
            json={"device_id": device},
        )
        self.assertEqual(result.status_code, 403)
        print("REVOKED DEVICE: REJECTED")

    def test_disabled_customer_rejected(self):
        self.identity(account_id=3)
        _, public = self.key_pair()
        result = self.register("e" * 64, public)
        self.assertEqual(result.status_code, 401)
        print("DISABLED CUSTOMER: REJECTED")

    def test_unapproved_merchant_rejected(self):
        self.identity(role="merchant", account_id=2)
        _, public = self.key_pair()
        result = self.register("f" * 64, public)
        self.assertEqual(result.status_code, 401)
        print("UNAPPROVED MERCHANT: REJECTED")

    def test_device_rate_limit(self):
        self.identity()
        _, public = self.key_pair()
        device = "1" * 64

        statuses = [
            self.register(device, public).status_code
            for _ in range(6)
        ]
        self.assertEqual(statuses[:5], [200] * 5)
        self.assertEqual(statuses[5], 429)
        print("DEVICE RATE LIMIT: PASS")


if __name__ == "__main__":
    unittest.main(verbosity=2)
