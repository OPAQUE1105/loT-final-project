"""Deployment checks without Docker daemon access or real credentials."""
import os
import sys
import unittest
from unittest.mock import patch

from broker import deploy as broker
import deploy
from tests.helpers import temporary_directory


class DeploymentTests(unittest.TestCase):
    def test_local_deploy_overrides_stale_ip_and_reuses_accounts(self):
        with temporary_directory() as directory, patch.object(broker, "STATE", broker.Path(directory)), \
                patch.dict(os.environ, LAN_IP="192.0.2.10"), patch.object(sys, "argv", ["deploy.py"]), \
                patch("subprocess.check_output", return_value="mosquitto"), patch("subprocess.run") as run:
            run.return_value.stdout = b"hashed"
            broker.main()
            accounts = broker.STATE / "accounts.json"
            initial = accounts.read_bytes()
            broker.main()
            self.assertEqual(initial, accounts.read_bytes())
            self.assertEqual(run.call_args.kwargs["env"]["LAN_IP"], "127.0.0.1")
            self.assertEqual((broker.STATE / "passwd").read_bytes(), b"hashed")

    def test_rejects_unsafe_addresses(self):
        for ip in ("0.0.0.0", "127.0.0.1", "224.0.0.1"):
            with self.assertRaises(broker.argparse.ArgumentTypeError):
                broker.lan_address(ip)

    def test_lan_deployment_passes_address_and_verifies_login(self):
        with patch.object(sys, "argv", ["deploy.py", "--lan-ip", "192.0.2.3"]), \
                patch("broker.deploy.socket.socket"), patch("subprocess.run") as run:
            deploy.main()
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(commands[-2][1:], ("broker/deploy.py", "192.0.2.3"))
            self.assertIn("verify_broker()", commands[-1][-1])

    def test_verifies_both_roles(self):
        with patch("mqtt_auth.local_account", side_effect=lambda *args: (args[-1], "test")), \
                patch("web_server.check_subscriber_connection") as check:
            deploy.verify_broker()
            self.assertEqual([c.args[0]["username"] for c in check.call_args_list], ["reader", "publisher"])
