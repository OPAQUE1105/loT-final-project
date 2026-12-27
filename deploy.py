"""Install project dependencies, deploy Mosquitto and optionally start the UI."""
import argparse
from pathlib import Path
import subprocess
import sys
import time

from src.broker.deploy import lan_address

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lan-ip", type=lan_address, help="Also listen on this host IPv4 address")
    parser.add_argument("--start", action="store_true", help="Start all three desktop applications")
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
    run(python, "-c", "import src.publisher.ui, src.subscriber.ui, src.processor.ui, src.shared.mqtt_check")
    run(python, "src/broker/deploy.py", *([args.lan_ip] if args.lan_ip else []))
    run(python, "-c", "from deploy import verify_broker; verify_broker()")
    apps = [("-m", "src.publisher",), ("-m", "src.subscriber",), ("-m", "src.processor", "--connect")]
    for args_for_app in apps:
        print(subprocess.list2cmdline([str(python), *args_for_app]))
    if args.start:
        processes = []
        try:
            for app in apps:
                processes.append(subprocess.Popen([python, *app], cwd=ROOT))
            codes = [process.wait() for process in processes]
            if any(codes):
                sys.exit(f"Desktop application exit codes: {codes}")
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    process.wait()


def verify_broker():
    from src.shared.mqtt_auth import local_account
    from src.shared.mqtt_check import check_subscriber_connection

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
