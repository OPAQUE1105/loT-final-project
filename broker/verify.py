"""Run the project suite with the deployed Broker, including MQTT persistence."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", nargs="?", default="127.0.0.1")
    args = parser.parse_args()
    accounts = json.loads((ROOT / "runtime/broker/accounts.json").read_text(encoding="utf-8"))
    env = dict(os.environ, IOT_TEST_MQTT="1", IOT_TEST_MQTT_HOST=args.host,
               IOT_TEST_MQTT_PORT="1883", MQTT_USERNAME="publisher",
               MQTT_PASSWORD=accounts["publisher"], IOT_TEST_READER="reader",
               IOT_TEST_READER_PASSWORD=accounts["reader"])
    subprocess.run([sys.executable, "-X", "utf8", "-m", "unittest", "discover"],
                   cwd=ROOT, env=env, check=True)


if __name__ == "__main__":
    main()
