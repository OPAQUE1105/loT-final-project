"""Use the project Broker accounts only for the fixed local MQTT endpoint."""
import json
from pathlib import Path
import sys

def account_path(directory, frozen):
    relative = Path("runtime/broker/accounts.json")
    direct = directory / relative
    if frozen and directory.name.lower() == "dist" and not direct.exists():
        project = directory.parent
        if (project / "compose.yaml").is_file() and (project / "src/broker/deploy.py").is_file():
            return project / relative
    return direct


FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parents[2]
ACCOUNTS = account_path(ROOT, FROZEN)


def local_account(host, port, username, password, role):
    if (host != "127.0.0.1" or port != 1883 or password
            or username not in ("", role) or role not in ("publisher", "reader")):
        return username, password
    try:
        secret = json.loads(ACCOUNTS.read_text(encoding="utf-8-sig"))[role]
    except FileNotFoundError:
        return username, password
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("无法读取本机 MQTT 账号，请检查 runtime/broker/accounts.json") from None
    if not isinstance(secret, str) or not secret:
        raise ValueError("本机 MQTT 账号缺少有效密码")
    return role, secret
