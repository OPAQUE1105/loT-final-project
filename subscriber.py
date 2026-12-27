"""单主题订阅窗口。"""
import sys
import tkinter as tk
from threading import RLock
from tkinter import ttk
from uuid import uuid4

import paho.mqtt.client as mqtt

from processing import MessageError, parse_message
from processing.receiver import TYPE_TO_TOPIC
from ui.common import CHANNEL_SOFT, COLORS, NAMES, PALETTE, SENSORS, Window, display_value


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
        super().__init__(root, "环境数据实时订阅", web_url="http://127.0.0.1:8765/subscriber")
        root.geometry("920x620")

        bar = tk.Frame(self.body, bg=PALETTE["surface"], padx=14, pady=10,
                       highlightthickness=1, highlightbackground=PALETTE["border"])
        bar.pack(fill="x", pady=(0, 10))
        ttk.Label(bar, text="订阅主题", style="ObsCardMuted.TLabel").pack(side="left")
        self.choice = ttk.Combobox(bar, values=list(SENSORS), state="readonly", width=10,
                                   style="Obs.TCombobox")
        self.choice.current(0)
        self.choice.pack(side="left", padx=(8, 10))
        self.choice.bind("<<ComboboxSelected>>", self.change)
        self.topic_label = tk.Label(bar, text="", font=("Consolas", 10, "bold"),
                                    padx=10, pady=3)
        self.topic_label.pack(side="left")
        ttk.Button(bar, text="清空列表", command=self.clear, style="Obs.TButton").pack(side="right")

        hero = tk.Frame(self.body, bg=PALETTE["surface"],
                        highlightthickness=1, highlightbackground=PALETTE["border"])
        hero.pack(fill="x", pady=(0, 10))
        self.accent_bar = tk.Frame(hero, bg=COLORS["temperature"], height=4)
        self.accent_bar.pack(fill="x")
        hero_inner = tk.Frame(hero, bg=PALETTE["surface"], padx=16, pady=12)
        hero_inner.pack(fill="x")

        left = tk.Frame(hero_inner, bg=PALETTE["surface"])
        left.pack(side="left", fill="x", expand=True)
        self.hero_caption = tk.Label(left, text="最新温度读数", bg=PALETTE["surface"],
                                     fg=PALETTE["muted"], font=("Microsoft YaHei UI", 9, "bold"))
        self.hero_caption.pack(anchor="w")
        self.latest = tk.Label(left, text="等待读数…", bg=PALETTE["surface"],
                               fg=COLORS["temperature"],
                               font=("Bahnschrift", 26, "bold"))
        self.latest.pack(anchor="w", pady=(2, 0))

        right = tk.Frame(hero_inner, bg=PALETTE["surface"])
        right.pack(side="right", anchor="s")
        self.stamp_badge = tk.Label(right, text="尚未收到消息", bg=PALETTE["surface_2"],
                                    fg=PALETTE["ink"], font=("Consolas", 9),
                                    padx=10, pady=4)
        self.stamp_badge.pack(anchor="e")
        self.count_label = tk.Label(right, text="已接收 0 条", bg=PALETTE["surface"],
                                    fg=PALETTE["muted"], font=("Microsoft YaHei UI", 9))
        self.count_label.pack(anchor="e", pady=(6, 0))

        table_card = tk.Frame(self.body, bg=PALETTE["surface"],
                              highlightthickness=1, highlightbackground=PALETTE["border"])
        table_card.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table_card, columns=("time", "topic", "value", "unit"),
                                  show="headings", style="Obs.Treeview")
        for key, name, width in zip(self.table["columns"], ("测量时间", "主题", "数值", "单位"),
                                    (240, 220, 120, 90)):
            self.table.heading(key, text=name)
            self.table.column(key, width=width, anchor="center")
        self.table.tag_configure("odd", background="#F8FBFD")
        self.table.tag_configure("even", background="#FFFFFF")
        scroll = ttk.Scrollbar(table_card, command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill="both", expand=True)
        self.change()

    def make_receiver(self, **options):
        return Subscriber(self.topic, **options)

    def change(self, event=None):
        self.sensor = SENSORS[self.choice.get()]
        self.topic = TYPE_TO_TOPIC[self.sensor]
        accent = COLORS[self.sensor]
        soft = CHANNEL_SOFT[self.sensor]
        self.topic_label.configure(text=self.topic, bg=soft, fg=accent)
        self.accent_bar.configure(bg=accent)
        self.hero_caption.configure(text=f"最新{NAMES[self.sensor]}读数")
        if self.receiver:
            self.receiver.switch(self.topic)
        self.clear()

    def clear(self):
        self.table.delete(*self.table.get_children())
        self.count = 0
        self.count_label.configure(text="已接收 0 条")
        self.stamp_badge.configure(text="等待读数到达…")
        self.latest.configure(text="等待读数…", fg=COLORS[self.sensor])

    def handle_event(self, kind, row):
        # 切换时网络线程可能已经将上一主题的消息放入队列。
        if row.type != self.sensor:
            return
        self.count += 1
        stamp = row.timestamp.replace("T", " ")
        self.latest.configure(text=display_value(row.as_dict()), fg=COLORS[self.sensor])
        self.stamp_badge.configure(text=stamp)
        tag = "odd" if self.count % 2 else "even"
        self.table.insert("", 0, iid=str(self.count),
                          values=(stamp, self.topic, row.value, row.unit), tags=(tag,))
        if self.count > 1000:
            self.table.delete(str(self.count - 1000))
        self.count_label.configure(text=f"已接收 {self.count} 条 · 保留最近 1000 条")


if __name__ == "__main__":
    root = tk.Tk()
    window = SubscriberWindow(root)
    if '--smoke-test' in sys.argv:
        root.withdraw()
        root.after_idle(window.close)
    root.mainloop()
