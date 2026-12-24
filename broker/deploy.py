"""Start authenticated Mosquitto on localhost and one chosen IPv4 interface."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "runtime" / "broker"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lan_ip", type=ipaddress.IPv4Address)
    ip = parser.parse_args().lan_ip
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast:
        parser.error("Select a specific LAN interface address.")
    with socket.socket() as probe:
        probe.bind((str(ip), 0))

    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    credentials = STATE / "accounts.json"
    if not credentials.exists():
        accounts = {user: secrets.token_urlsafe(24) for user in ("publisher", "reader")}
        with credentials.open("x", encoding="utf-8") as out:
            credentials.chmod(0o600)
            json.dump(accounts, out, indent=2)
    accounts = json.loads(credentials.read_text(encoding="utf-8"))
    # Keep plaintext out of process arguments, the container environment and logs.
    records = "".join(f"{user}:{accounts[user]}\n" for user in ("publisher", "reader"))
    env = dict(os.environ, LAN_IP=str(ip))
    compose = ["docker", "compose", "--project-directory", str(ROOT)]
    image = subprocess.check_output(compose + ["config", "--images"], env=env, text=True).strip()
    hashed = subprocess.run(
        ["docker", "run", "--rm", "-i", "--tmpfs", "/tmp", "--entrypoint", "sh",
         image, "-ec", "umask 077; cat > /tmp/pw; mosquitto_passwd -U /tmp/pw; cat /tmp/pw"],
        input=records.encode(), stdout=subprocess.PIPE, check=True,
    ).stdout
    (STATE / "passwd").write_bytes(hashed)
    subprocess.run(compose + ["up", "-d", "--force-recreate", "--wait", "broker"],
                   env=env, check=True)
    print(f"MQTT 127.0.0.1:1883 / {ip}:1883 | {credentials}")


if __name__ == "__main__":
    main()
