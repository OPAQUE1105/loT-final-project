"""实时订阅与消息列表。"""
from collections import deque
import tkinter as tk
from tkinter import ttk

from src.shared.protocol import TYPE_TO_TOPIC
from src.shared.desktop import CHANNEL_SOFT, COLORS, NAMES, PALETTE, ReaderWindow, display_value
from src.subscriber.client import Subscriber


class SubscriberWindow(ReaderWindow):
    def build_header(self, root, title):
        # 顶栏放在外层容器，保证 self.body 纯净可供子类自由 pack。
        header_card = tk.Frame(root, bg=PALETTE["surface"], bd=0,
                               highlightthickness=1, highlightbackground=PALETTE["border"])
        header_card.pack(fill="x", padx=14, pady=(12, 0))

        heading = tk.Frame(header_card, bg=PALETTE["surface"], padx=16, pady=12)
        heading.pack(fill="x")

        title_box = tk.Frame(heading, bg=PALETTE["surface"])
        title_box.pack(side="left")
        ttk.Label(title_box, text=title, style="ObsTitle.TLabel").pack(anchor="w")

        right_head = tk.Frame(heading, bg=PALETTE["surface"])
        right_head.pack(side="right")
        self.status = ttk.Label(right_head, text="未连接", wraplength=380, style="ObsStatus.TLabel")
        self.status.pack(side="left", padx=(0, 8))
        self.button = ttk.Button(right_head, text="连接", command=self.toggle, style="ObsPrimary.TButton")
        self.button.pack(side="left", padx=(0, 6))
        self.settings_button = ttk.Button(right_head, text="设置", style="Obs.TButton",
                                          command=self.open_settings)
        self.settings_button.pack(side="left")

    def __init__(self, root):
        super().__init__(root, "环境数据实时订阅")
        root.geometry("920x620")

        bar = tk.Frame(self.body, bg=PALETTE["surface"], padx=14, pady=10,
                       highlightthickness=1, highlightbackground=PALETTE["border"])
        bar.pack(fill="x", pady=(0, 10))
        ttk.Label(bar, text="订阅主题", style="ObsCardMuted.TLabel").pack(side="left")
        self.selected = {}
        self.checks = {}
        for sensor, name in NAMES.items():
            selected = tk.BooleanVar(value=sensor == "temperature")
            check = ttk.Checkbutton(bar, text=name, variable=selected, command=self.change)
            check.pack(side="left", padx=(12, 0))
            self.selected[sensor] = selected
            self.checks[sensor] = check
        ttk.Button(bar, text="清空列表", command=self.clear, style="Obs.TButton").pack(side="right")
        self.count_label = ttk.Label(bar, style="ObsCardMuted.TLabel")
        self.count_label.pack(side="right", padx=12)

        cards = tk.Frame(self.body, bg=PALETTE["bg"])
        cards.pack(fill="x", pady=(0, 10))
        self.cards = {sensor: ReadingCard(cards, sensor) for sensor in NAMES}
        self.topics = ()
        self.count = 0
        self.sequence = 0

        table_card = tk.Frame(self.body, bg=PALETTE["surface"],
                              highlightthickness=1, highlightbackground=PALETTE["border"])
        table_card.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table_card, columns=("time", "topic", "value", "unit"),
                                  show="headings", style="Obs.Treeview")
        for key, name, width in zip(self.table["columns"], ("测量时间", "主题", "数值", "单位"),
                                    (260, 240, 150, 120)):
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
        return Subscriber(self.topics, **options)

    def change(self):
        sensors = [key for key, var in self.selected.items() if var.get()]
        if not sensors:
            return
        self.topics = tuple(TYPE_TO_TOPIC[key] for key in sensors)
        for key, card in self.cards.items():
            only = sensors == [key]
            self.checks[key].state(["disabled" if only else "!disabled"])
            card.pack_forget()
            if key in sensors:
                card.pack(side="left", fill="both", expand=True, padx=3)
            else:
                card.reset()
                self.table.delete(*self.table.tag_has(key))
        if self.receiver:
            self.receiver.switch(self.topics)
        self.update_count()

    def update_count(self):
        self.count = sum(card.count for card in self.cards.values())
        self.count_label.configure(text=f"已接收 {self.count} 条 · 保留最近 1000 条")

    def clear(self):
        for card in self.cards.values():
            card.reset()
        self.table.delete(*self.table.get_children())
        self.update_count()

    def handle_event(self, kind, row):
        # 切换时网络线程可能已经将上一主题的消息放入队列。
        topic = TYPE_TO_TOPIC[row.type]
        if topic not in self.topics:
            return
        stamp = row.timestamp.replace("T", " ")
        self.cards[row.type].append(row, stamp)
        self.sequence += 1
        tag = "odd" if self.sequence % 2 else "even"
        self.table.insert("", 0, values=(stamp, topic, row.value, row.unit),
                          tags=(tag, row.type))
        oldest = self.table.get_children()
        if len(oldest) > 1000:
            self.table.delete(oldest[-1])
        self.update_count()


class ReadingCard(tk.Frame):
    def __init__(self, parent, sensor):
        super().__init__(parent, bg=PALETTE["surface"], highlightthickness=1,
                         highlightbackground=PALETTE["border"])
        self.sensor = sensor
        self.samples = deque(maxlen=60)
        color = COLORS[sensor]
        tk.Label(self, text=f"{NAMES[sensor]}   {TYPE_TO_TOPIC[sensor]}", anchor="w",
                 bg=CHANNEL_SOFT[sensor], fg=color, padx=12, pady=5,
                 font=("Microsoft YaHei UI", 10, "bold")).pack(fill="x")
        self.latest = tk.Label(self, bg="white", fg=color, font=("Bahnschrift", 20, "bold"))
        self.latest.pack(anchor="w", padx=10, pady=(6, 0))
        self.stamp = ttk.Label(self, style="ObsCardMuted.TLabel")
        self.stamp.pack(anchor="w", padx=12)
        self.chart = tk.Canvas(self, height=58, width=180, bg="white", highlightthickness=0)
        self.chart.pack(fill="x", padx=6, pady=6)
        self.chart.bind("<Configure>", self.draw_trend)
        self.reset()

    def reset(self):
        self.count = 0
        self.samples.clear()
        self.latest.configure(text="—")
        self.stamp.configure(text="尚未收到消息")
        self.draw_trend()

    def append(self, row, stamp):
        self.count += 1
        self.samples.append(row.value)
        self.latest.configure(text=display_value(row.as_dict()))
        self.stamp.configure(text=stamp)
        self.draw_trend()

    def draw_trend(self, event=None):
        chart = self.chart
        chart.delete("all")
        width = max(chart.winfo_width() - 12, 1)
        chart.create_text(6, 8, anchor="w", fill=PALETTE["muted"],
                          text=f"最近 {len(self.samples)} 条读数趋势" if self.samples else "等待实时数据")
        if not self.samples:
            return
        low, high = min(self.samples), max(self.samples)
        points = []
        for i, value in enumerate(self.samples):
            x = 6 + i * width / max(1, len(self.samples) - 1)
            y = 37 if high == low else 52 - 30 * (value - low) / (high - low)
            points.extend((x, y))
        color = COLORS[self.sensor]
        if len(self.samples) > 1:
            chart.create_line(*points, fill=color, width=2)
        chart.create_oval(x-3, y-3, x+3, y+3, fill=color, outline="")
