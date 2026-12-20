"""两个窗口共用的连接栏和主线程事件调度。"""
import os
from queue import Empty, Queue
from tkinter import ttk

from processing import UNITS

NAMES = {"temperature": "温度", "humidity": "湿度", "pressure": "气压"}
SENSORS = {label: key for key, label in NAMES.items()}
COLORS = {"temperature": "#bf542d", "humidity": "#087c72", "pressure": "#3466ad"}


def display_value(row):
    sensor = row["type"]
    return f'{row["value"]} {UNITS[sensor]}'


class Window:
    def __init__(self, root, title):
        self.root = root
        root.title(title)
        root.minsize(820, 540)
        self.receiver = None
        self.events = Queue()
        self.session = 0
        self.body = ttk.Frame(root, padding=16)
        self.body.pack(fill="both", expand=True)
        heading = ttk.Frame(self.body)
        heading.pack(fill="x")
        ttk.Label(heading, text=title, font=("TkDefaultFont", 17, "bold")).pack(side="left")
        self.status = ttk.Label(heading, text="未连接")
        self.status.pack(side="right")
        bar = ttk.Frame(self.body)
        bar.pack(fill="x", pady=(12, 4))
        self.fields = {}
        for key, label, value, width in (
            ("host", "Broker 地址", "127.0.0.1", 16), ("port", "端口", "1883", 6),
            ("username", "用户名", os.getenv("MQTT_USERNAME", ""), 10),
            ("password", "密码", os.getenv("MQTT_PASSWORD", ""), 10),
        ):
            ttk.Label(bar, text=label).pack(side="left")
            entry = ttk.Entry(bar, width=width, show="*" if key == "password" else "")
            entry.insert(0, value)
            entry.pack(side="left", padx=(4, 10), expand=key == "host", fill="x")
            self.fields[key] = entry
        self.button = ttk.Button(bar, text="连接", command=self.toggle)
        self.button.pack(side="right")
        self.notice = ttk.Label(self.body, foreground="#b34226", wraplength=760)
        self.notice.pack(fill="x")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.timer = root.after(50, self.poll)

    def toggle(self):
        self.session += 1
        self.notice.configure(text="")
        if self.receiver:
            self.receiver.stop()
            self.receiver = None
            self.status.configure(text="已断开", foreground="#586477")
        else:
            options = {key: entry.get() for key, entry in self.fields.items()}
            options["host"] = options["host"].strip()
            if not options["host"]:
                return self.notice.configure(text="请输入 Broker 地址")
            if options["password"] and not options["username"]:
                return self.notice.configure(text="使用密码时请填写用户名")
            try:
                options["port"] = int(options["port"])
                if not 1 <= options["port"] <= 65535:
                    raise ValueError
            except ValueError:
                return self.notice.configure(text="端口应为 1 到 65535 的整数")
            session = self.session
            events = self.events
            try:
                self.receiver = self.make_receiver(
                    **options,
                    on_status=lambda state, detail: events.put((session, "status", (state, detail))),
                    on_error=lambda error: events.put((session, "error", error)),
                    on_reading=lambda row: events.put((session, "reading", row)),
                )
                self.receiver.start()
            except Exception as exc:
                if self.receiver:
                    self.receiver.stop()
                self.receiver = None
                self.session += 1
                return self.notice.configure(text=str(exc))
        for entry in self.fields.values():
            entry.configure(state="disabled" if self.receiver else "normal")
        self.button.configure(text="断开连接" if self.receiver else "连接")

    def poll(self):
        for _ in range(250):
            try:
                session, kind, payload = self.events.get_nowait()
            except Empty:
                break
            if session is not None and session != self.session:
                continue
            if kind == "status":
                state, detail = payload
                color = {"connected": "#087c72", "error": "#b34226"}.get(state, "#586477")
                self.status.configure(text=detail, foreground=color)
                if state == "connected":
                    self.notice.configure(text="")
            elif kind == "error":
                self.notice.configure(text=payload)
            else:
                self.handle_event(kind, payload)
        self.timer = self.root.after(50, self.poll)

    def close(self):
        self.root.after_cancel(self.timer)
        if self.receiver:
            self.receiver.stop()
        self.root.destroy()
