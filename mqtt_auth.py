"""Use the project Broker accounts only for the fixed local MQTT endpoint."""
import json
from pathlib import Path
import sys

ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
ACCOUNTS = ROOT / "runtime" / "broker" / "accounts.json"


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
