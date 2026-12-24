import unittest
from unittest.mock import patch
from pathlib import Path
from tests.helpers import temporary_directory
from mqtt_auth import local_account


class LocalAccountTests(unittest.TestCase):
    def setUp(self):
        temp = temporary_directory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "accounts.json"
        self.path.write_text('{"publisher":"write","reader":"read"}')
        override = patch("mqtt_auth.ACCOUNTS", self.path)
        override.start()
        self.addCleanup(override.stop)

    def test_local_role_and_missing_password(self):
        self.assertEqual(local_account("127.0.0.1", 1883, "", "", "publisher"), ("publisher", "write"))
        self.assertEqual(local_account("127.0.0.1", 1883, "reader", "", "reader"), ("reader", "read"))

    def test_remote_or_explicit_settings_unchanged(self):
        for host, port, user, password in [
            ("192.168.1.20", 1883, "", ""), ("127.0.0.1", 2883, "", ""),
            ("127.0.0.1", 1883, "reader", "manual"), ("127.0.0.1", 1883, "other", ""),
        ]:
            self.assertEqual(local_account(host, port, user, password, "reader"), (user, password))

    def test_missing_or_invalid_file(self):
        self.path.write_text("{}")
        with self.assertRaises(ValueError):
            local_account("127.0.0.1", 1883, "", "", "reader")
        self.path.unlink()
        self.assertEqual(local_account("127.0.0.1", 1883, "", "", "reader"), ("", ""))
