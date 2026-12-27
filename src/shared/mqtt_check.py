"""Check an MQTT login independently of the user interface."""
import re
import socket
from time import monotonic
from uuid import uuid4

import paho.mqtt.client as mqtt


def check_subscriber_connection(config):
    """Verify MQTT CONNACK without replacing the active subscription."""
    host = str(config.get("host") or "").strip()
    port = config.get("port")
    if not host or re.search(r"[\s/@?#]", host) or (host.count(":") == 1):
        raise ValueError("请单独填写 Broker 主机名或 IP 地址")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("端口范围 1–65535")
    if config.get("transport") == "local":
        raise ValueError("本机联调总线不使用 MQTT Broker")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"test-{uuid4().hex[:12]}")
    if config.get("username"):
        client.username_pw_set(config["username"], config.get("password") or "")
    elif config.get("password"):
        raise ValueError("填写密码时需填写用户名")
    result = None

    def connected(client, userdata, flags, reason, properties):
        nonlocal result
        result = reason

    client.on_connect = connected
    client.connect_timeout = 4
    try:
        client.connect(host, port)
        deadline = monotonic() + 4
        while result is None:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            rc = client.loop(timeout=remaining)
            if result is None and rc != mqtt.MQTT_ERR_SUCCESS:
                raise ValueError("未收到有效的 MQTT 应答，请检查端口和协议")
        if result.is_failure:
            raise ValueError(f"Broker 拒绝连接，请检查账号和密码（{result}）")
    except socket.gaierror:
        raise ValueError("无法解析 Broker 地址") from None
    except TimeoutError:
        raise ValueError("MQTT 连接超时，请检查地址、端口和网络") from None
    except OSError:
        raise ValueError("无法连接 Broker，请检查服务是否启动及端口是否开放") from None
    finally:
        client.disconnect()
