"""单主题订阅窗口。"""
import tkinter as tk
from threading import RLock
from tkinter import ttk
from uuid import uuid4

import paho.mqtt.client as mqtt

from processing import MessageError, parse_message
from processing.receiver import TYPE_TO_TOPIC
from ui.common import COLORS, SENSORS, Window, display_value


class Subscriber:
    def __init__(self, topic, host, port, username, password, on_status, on_error, on_reading):
        self.topic = topic
        self.host, self.port = host, port
        self.status, self.error, self.reading = on_status, on_error, on_reading
        self.lock = RLock()
        self.pending = None
        self.online = False
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"iot-subscriber-{uuid4().hex[:12]}")
        if username:
            self.client.username_pw_set(username, password)
        self.client.on_connect = self.connected
        self.client.on_connect_fail = lambda client, userdata: self.status(
            "reconnecting", "连接失败，正在重试")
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
                self.status("error", f"连接失败：{reason}")
                return
            self.online = True
            self.subscribe()

    def disconnected(self, client, userdata, flags, reason, properties):
        with self.lock:
            self.online = False
            self.pending = None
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


class SubscriberWindow(Window):
    def __init__(self, root):
        super().__init__(root, "环境数据实时订阅")
        bar = ttk.Frame(self.body)
        bar.pack(fill="x", pady=10)
        ttk.Label(bar, text="订阅主题").pack(side="left")
        self.choice = ttk.Combobox(bar, values=list(SENSORS), state="readonly", width=9)
        self.choice.current(0)
        self.choice.pack(side="left", padx=10)
        self.choice.bind("<<ComboboxSelected>>", self.change)
        self.topic_label = ttk.Label(bar)
        self.topic_label.pack(side="left")
        ttk.Button(bar, text="清空列表", command=self.clear).pack(side="right")
        self.latest = ttk.Label(self.body, font=("TkDefaultFont", 22, "bold"))
        self.latest.pack(anchor="w", pady=(0, 12))
        self.count_label = ttk.Label(self.body)
        self.count_label.pack(side="bottom", anchor="w", pady=(8, 0))
        self.table = ttk.Treeview(self.body, columns=("time", "topic", "value", "unit"),
                                  show="headings")
        for key, name, width in zip(self.table["columns"], ("测量时间", "主题", "数值", "单位"),
                                    (240, 220, 120, 90)):
            self.table.heading(key, text=name)
            self.table.column(key, width=width, anchor="center")
        scroll = ttk.Scrollbar(self.body, command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill="both", expand=True)
        self.change()

    def make_receiver(self, **options):
        return Subscriber(self.topic, **options)

    def change(self, event=None):
        self.sensor = SENSORS[self.choice.get()]
        self.topic = TYPE_TO_TOPIC[self.sensor]
        self.topic_label.configure(text=self.topic)
        if self.receiver:
            self.receiver.switch(self.topic)
        self.clear()

    def clear(self):
        self.table.delete(*self.table.get_children())
        self.count = 0
        self.count_label.configure(text="已接收 0 条")
        self.latest.configure(text="等待读数…", foreground=COLORS[self.sensor])

    def handle_event(self, kind, row):
        # 切换时网络线程可能已经将上一主题的消息放入队列。
        if row.type != self.sensor:
            return
        self.count += 1
        stamp = row.timestamp.replace("T", " ")
        self.latest.configure(text=f"{display_value(row.as_dict())}    {stamp}")
        self.table.insert("", 0, iid=str(self.count), values=(stamp, self.topic, row.value, row.unit))
        if self.count > 1000:
            self.table.delete(str(self.count - 1000))
        self.count_label.configure(text=f"已接收 {self.count} 条 · 保留最近 1000 条")


if __name__ == "__main__":
    root = tk.Tk()
    window = SubscriberWindow(root)
    root.mainloop()
