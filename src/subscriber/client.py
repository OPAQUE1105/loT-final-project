"""单主题 MQTT 订阅与重连。"""
from threading import RLock
from uuid import uuid4

import paho.mqtt.client as mqtt

from src.shared.protocol import MessageError, parse_message


class Subscriber:
    def __init__(self, topic, host, port, username, password, on_status, on_error, on_reading):
        self.topic = topic
        self.host, self.port = host, port
        self.status, self.error, self.reading = on_status, on_error, on_reading
        self.lock = RLock()
        self.pending = None
        self.online = False
        self.auth_failed = False
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"iot-subscriber-{uuid4().hex[:12]}")
        if username:
            self.client.username_pw_set(username, password)
        self.client.on_connect = self.connected
        self.client.on_connect_fail = lambda client, userdata: self.status(
            "reconnecting", f"无法连接 {self.host}:{self.port}，正在重试")
        self.client.on_disconnect = self.disconnected
        self.client.on_subscribe = self.subscribed
        self.client.on_message = self.message

    def start(self):
        self.status("connecting", "正在连接…")
        self.client.connect_async(self.host, self.port)
        self.client.loop_start()

    def stop(self):
        self.client.disconnect()
        self.client.loop_stop()

    def connected(self, client, userdata, flags, reason, properties):
        with self.lock:
            if reason.is_failure:
                if reason.value in (134, 135):
                    self.auth_failed = True
                    self.status("error", "认证失败，请在设置中检查 reader 账号和密码")
                    client.disconnect()
                    return
                self.status("error", f"连接失败：{reason}")
                return
            self.online = True
            self.subscribe()

    def disconnected(self, client, userdata, flags, reason, properties):
        with self.lock:
            self.online = False
            self.pending = None
            if self.auth_failed:
                return
            self.status("reconnecting", "已断开，正在重连…")

    def subscribe(self):
        rc, mid = self.client.subscribe(self.topic, qos=1)
        self.pending = mid
        if rc != mqtt.MQTT_ERR_SUCCESS:
            self.status("error", f"订阅失败：{mqtt.error_string(rc)}")
        else:
            self.status("connecting", f"正在订阅 {self.topic}")

    def switch(self, topic):
        with self.lock:
            if topic == self.topic:
                return
            old, self.topic = self.topic, topic
            if self.online:
                rc, _ = self.client.unsubscribe(old)
                if rc != mqtt.MQTT_ERR_SUCCESS:
                    self.error(f"取消订阅失败：{mqtt.error_string(rc)}")
                self.subscribe()

    def subscribed(self, client, userdata, mid, reasons, properties):
        with self.lock:
            if mid != self.pending:
                return
            if any(reason.is_failure for reason in reasons):
                self.status("error", f"订阅被拒绝：{self.topic}")
            else:
                self.status("connected", f"已订阅 {self.topic}")

    def message(self, client, userdata, message):
        with self.lock:
            if message.topic != self.topic:
                return
            try:
                self.reading(parse_message(message.topic, message.payload))
            except MessageError as exc:
                self.error(str(exc))
