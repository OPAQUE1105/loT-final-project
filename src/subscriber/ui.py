"""实时订阅与消息列表。"""
from collections import deque
import tkinter as tk
from tkinter import ttk

from src.shared.protocol import TYPE_TO_TOPIC
from src.shared.desktop import CHANNEL_SOFT, COLORS, NAMES, PALETTE, SENSORS, ReaderWindow, display_value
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
        self.status = ttk.Label(right_head, text="未连接", style="ObsStatus.TLabel")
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
        left.pack(side="left")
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

        self.samples = deque(maxlen=60)
        self.trend = tk.Canvas(hero_inner, height=58, width=200, bg="white", highlightthickness=0)
        self.trend.pack(side="left", fill="x", expand=True, padx=16)
        self.trend.bind("<Configure>", self.draw_trend)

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

    def draw_trend(self, event=None):
        chart = self.trend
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

    def clear(self):
        self.samples.clear()
        self.draw_trend()
        self.table.delete(*self.table.get_children())
        self.count = 0
        self.count_label.configure(text="已接收 0 条")
        self.stamp_badge.configure(text="等待读数到达…")
        self.latest.configure(text="等待读数…", fg=COLORS[self.sensor])

    def handle_event(self, kind, row):
        # 切换时网络线程可能已经将上一主题的消息放入队列。
        if row.type != self.sensor:
            return
        self.samples.append(row.value)
        self.draw_trend()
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
