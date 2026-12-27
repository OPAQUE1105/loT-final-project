"""Install project dependencies, deploy Mosquitto and optionally start the UI."""
import argparse
from pathlib import Path
import subprocess
import sys
import time

from broker.deploy import lan_address

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lan-ip", type=lan_address, help="Also listen on this host IPv4 address")
    parser.add_argument("--start", action="store_true", help="Open Web UI and processor")
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        parser.error("Python 3.10+ required")

    def run(*cmd):
        subprocess.run(cmd, cwd=ROOT, check=True)

    run("docker", "info", "--format", "{{.ServerVersion}}")
    run("docker", "compose", "version")
    env = ROOT / ".venv"
    python = env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.is_file():
        run(sys.executable, "-m", "venv", env)
    run(python, "-m", "pip", "install", "-r", "requirements.txt")
    run(python, "-c", "import tkinter, web_server, processor")
    run(python, "broker/deploy.py", *([args.lan_ip] if args.lan_ip else []))
    run(python, "-c", "from deploy import verify_broker; verify_broker()")
    print(f"Web: {python} web_server.py --open")
    print(f"Processor: {python} processor.py --connect")
    if args.start:
        with subprocess.Popen([python, "web_server.py", "--open"], cwd=ROOT) as web:
            try:
                run(python, "processor.py", "--connect")
                web.wait()
            finally:
                if web.poll() is None:
                    web.terminate()


def verify_broker():
    from mqtt_auth import local_account
    from web_server import check_subscriber_connection

    for role in ("reader", "publisher"):
        user, password = local_account("127.0.0.1", 1883, "", "", role)
        if not password:
            sys.exit("Missing local MQTT credentials")
        for attempt in range(5):
            try:
                check_subscriber_connection(dict(host="127.0.0.1", port=1883,
                                                 username=user, password=password))
                break
            except ValueError as exc:
                if attempt == 4:
                    sys.exit(f"MQTT check failed ({role}): {exc}")
                time.sleep(1)
        print(f"MQTT login OK: {role}")


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError as exc:
        sys.exit(f"Missing executable or file: {exc}")
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Deployment step failed: {exc}")
    except KeyboardInterrupt:
        sys.exit(130)
