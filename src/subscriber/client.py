"""多主题 MQTT 订阅与重连。"""
from threading import RLock
from uuid import uuid4

import paho.mqtt.client as mqtt

from src.shared.protocol import DEFAULT_TOPICS, MessageError, parse_message


def normalize_topics(topic):
    selected = (topic,) if isinstance(topic, str) else tuple(dict.fromkeys(topic))
    if not selected or any(item not in DEFAULT_TOPICS for item in selected):
        raise ValueError("请至少选择一个有效的传感器主题")
    return selected


class Subscriber:
    def __init__(self, topic, host, port, username, password, on_status, on_error, on_reading):
        self.topics = normalize_topics(topic)
        self.host, self.port = host, port
        self.status, self.error, self.reading = on_status, on_error, on_reading
        self.lock = RLock()
        self.pending = {}
        self.failed = set()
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
            self.pending.clear()
            self.failed.clear()
            self.subscribe(self.topics)

    def disconnected(self, client, userdata, flags, reason, properties):
        with self.lock:
            self.online = False
            self.pending.clear()
            self.failed.clear()
            if self.auth_failed:
                return
            self.status("reconnecting", "已断开，正在重连…")

    def report_subscription(self):
        if self.failed:
            self.status("error", "订阅失败：" + "、".join(sorted(self.failed)))
        elif self.pending:
            self.status("connecting", "正在订阅 " + "、".join(self.topics))
        else:
            self.status("connected", "已订阅 " + "、".join(self.topics))

    def subscribe(self, topics):
        for topic in topics:
            rc, mid = self.client.subscribe(topic, qos=1)
            if rc == mqtt.MQTT_ERR_SUCCESS:
                self.pending[topic] = mid
            else:
                self.failed.add(topic)
                self.error(f"订阅 {topic} 失败：{mqtt.error_string(rc)}")
        self.report_subscription()

    def switch(self, topic):
        selected = normalize_topics(topic)
        with self.lock:
            old, self.topics = self.topics, selected
            if not self.online or old == selected:
                return
            for removed in set(old) - set(selected):
                self.pending.pop(removed, None)
                self.failed.discard(removed)
                rc, _ = self.client.unsubscribe(removed)
                if rc != mqtt.MQTT_ERR_SUCCESS:
                    self.error(f"取消订阅 {removed} 失败：{mqtt.error_string(rc)}")
            self.subscribe(item for item in selected if item not in old)

    def subscribed(self, client, userdata, mid, reasons, properties):
        with self.lock:
            # 快速取消再勾选时，旧订阅的确认可能晚到。
            topic = next((key for key, packet in self.pending.items() if packet == mid), None)
            if topic is None:
                return
            del self.pending[topic]
            if any(reason.is_failure for reason in reasons):
                self.failed.add(topic)
            self.report_subscription()

    def message(self, client, userdata, message):
        with self.lock:
            if message.topic not in self.topics:
                return
            try:
                self.reading(parse_message(message.topic, message.payload))
            except MessageError as exc:
                self.error(str(exc))
