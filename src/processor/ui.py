"""数据处理端窗口。"""
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import tkinter as tk
from tkinter import ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from src.processor.processing import MQTTReceiver, analyze_correlation, forecast_temperature
from src.processor.processing.forecast import METHOD_ADAPTIVE, METHOD_LABELS
from src.processor.charts import render
from src.shared.desktop import COLORS, NAMES, SENSORS, ReaderWindow, display_value


def date_range(first, last):
    try:
        start = date.fromisoformat(first.strip())
        end = date.fromisoformat(last.strip()) + timedelta(days=1)
    except (ValueError, OverflowError):
        raise ValueError("请输入有效日期，格式为 YYYY-MM-DD") from None
    if start >= end:
        raise ValueError("开始日期不能晚于结束日期")
    return start.isoformat() + "T00:00:00", end.isoformat() + "T00:00:00"


def query(store, mode, sensor, start, end, method=METHOD_ADAPTIVE):
    if mode == "forecast":
        return forecast_temperature(store, start, end, method=method)
    if mode == "correlation":
        return analyze_correlation(store, start, end)
    return store.query(sensor, start, end)


class ProcessorWindow(ReaderWindow):
    def build_header(self, root, title):
        navy = "#192C48"
        header = tk.Frame(root, bg=navy, padx=20, pady=14)
        header.pack(fill="x")
        tk.Label(header, text=title, bg=navy, fg="white",
                 font=("Microsoft YaHei UI", 15, "bold")).pack(side="left")
        ttk.Button(header, text="设置", style="Obs.TButton",
                   command=self.open_settings).pack(side="right")
        self.button = ttk.Button(header, text="连接", command=self.toggle, style="ObsPrimary.TButton")
        self.button.pack(side="right", padx=8)
        self.status = ttk.Label(header, text="未连接", style="ObsStatus.TLabel", wraplength=380)
        self.status.pack(side="right", padx=6)

    def __init__(self, root, store):
        super().__init__(root, "环境数据分析")
        root.geometry("1080x720")
        root.minsize(940, 640)
        self.store = store
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.request = 0
        cards = ttk.Frame(self.body, style="Obs.TFrame")
        cards.pack(fill="x", pady=(0, 12))
        self.cards = {}
        for sensor, name in NAMES.items():
            card = ttk.Frame(cards, style="ObsCard.TFrame", padding=(16, 10))
            ttk.Label(card, text=name, style="ObsCardMuted.TLabel").pack(anchor="w")
            card.pack(side="left", expand=True, fill="x", padx=3)
            value = ttk.Label(card, text="—", style="ObsCard.TLabel", font=("Bahnschrift", 19, "bold"),
                              foreground=COLORS[sensor])
            value.pack(anchor="w")
            stamp = ttk.Label(card, text="暂无记录", style="ObsCardMuted.TLabel")
            stamp.pack(anchor="w")
            self.cards[sensor] = value, stamp
        self.refresh_timer = None
        self.latest_dates = {}
        for row in store.latest_by_type().values():
            if row:
                self.update_card(row, "已保存")

        rail = ttk.Frame(self.body, style="ObsCard.TFrame", padding=14)
        rail.pack(side="left", fill="y", padx=(3, 12))
        panel = ttk.Frame(self.body, style="ObsCard.TFrame", padding=12)
        panel.pack(side="right", expand=True, fill="both", padx=(0, 3))
        self.mode = tk.StringVar(value="history")
        self.tabs = {}
        ttk.Label(rail, text="分析视图", style="ObsCardMuted.TLabel").pack(anchor="w", pady=(0, 6))
        for key, label in (("history", "历史数据"), ("forecast", "温度预测"),
                           ("correlation", "温湿度关联")):
            button = ttk.Button(rail, text=label, command=lambda k=key: self.select_mode(k))
            button.pack(fill="x", pady=3)
            self.tabs[key] = button
        ttk.Separator(rail).pack(fill="x", pady=14)
        self.follow = tk.BooleanVar(value=True)
        ttk.Checkbutton(rail, text="跟随最新 7 天", variable=self.follow,
                        command=self.search).pack(anchor="w", pady=(0, 8))
        self.first = tk.StringVar()
        self.last = tk.StringVar()
        self.date_entries = []
        for name, var in (("开始日期", self.first), ("结束日期（含）", self.last)):
            ttk.Label(rail, text=name, style="ObsCardMuted.TLabel").pack(anchor="w")
            entry = ttk.Entry(rail, textvariable=var, width=16, style="Obs.TEntry")
            entry.pack(fill="x", pady=(3, 10))
            self.date_entries.append(entry)
            entry.bind("<Return>", self.search)
        ttk.Button(rail, text="查询 / 刷新", command=self.search,
                   style="Obs.TButton").pack(fill="x", pady=4)
        bar = ttk.Frame(panel, style="ObsCard.TFrame")
        bar.pack(fill="x")
        self.title = ttk.Label(bar, style="ObsTitle.TLabel")
        self.title.pack(side="left")
        self.sensor = ttk.Combobox(bar, values=list(SENSORS), state="readonly", width=8,
                                   style="Obs.TCombobox")
        self.sensor.current(0)
        self.sensor.bind("<<ComboboxSelected>>", self.search)
        self.method = ttk.Combobox(bar, values=list(METHOD_LABELS.values()),
                                   state="readonly", width=24, style="Obs.TCombobox")
        self.method.set(METHOD_LABELS[METHOD_ADAPTIVE])
        self.method.bind("<<ComboboxSelected>>", self.search)
        self.outlook = ttk.Label(panel, style="ObsCard.TLabel", foreground="#255C99",
                                 font=("Microsoft YaHei UI", 10, "bold"), wraplength=630)
        self.outlook.pack(anchor="w")
        self.summary = ttk.Label(panel, style="ObsCardMuted.TLabel", wraplength=630)
        self.summary.pack(anchor="w", pady=(8, 6))
        self.detail = ttk.Label(panel, style="ObsCard.TLabel", wraplength=630)
        self.detail.pack(side="bottom", anchor="w")
        figure = Figure(figsize=(8, 3), dpi=100, layout="constrained")
        self.ax = figure.subplots()
        self.canvas = FigureCanvasTkAgg(figure, master=panel)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.mpl_connect("motion_notify_event", self.inspect_point)
        self.search()

    def follow_latest(self, sensor):
        for entry in self.date_entries:
            entry.configure(state="readonly" if self.follow.get() else "normal")
        if self.follow.get():
            last = self.latest_dates.get(sensor, date.today())
            self.first.set((last - timedelta(days=6)).isoformat())
            self.last.set(last.isoformat())

    def refresh_readings(self):
        self.refresh_timer = None
        if self.job and not self.job.done():
            self.refresh_timer = self.root.after(500, self.refresh_readings)
        else:
            self.search(automatic=True)

    def select_mode(self, mode):
        self.mode.set(mode)
        self.search()

    def inspect_point(self, event):
        if event.inaxes != self.ax or not self.ax.lines or event.xdata is None:
            return
        line = self.ax.lines[0]
        times = line.get_xdata(orig=False)
        index = min(bisect_left(times, event.xdata), len(times) - 1)
        if index and event.xdata - times[index - 1] < times[index] - event.xdata:
            index -= 1
        stamp = line.get_xdata()[index].isoformat(sep=" ")
        value = line.get_ydata()[index]
        if len(self.ax.lines) == 2:
            predicted = self.ax.lines[1].get_ydata()[index]
            text = f"真实 {value:g} ℃    预测 {predicted:.2f} ℃    绝对误差 {abs(value - predicted):.3f} ℃"
        else:
            text = display_value({"type": SENSORS[self.sensor.get()], "value": value})
        self.detail.configure(text=f"{stamp}    {text}")

    def make_receiver(self, **options):
        return MQTTReceiver(self.store, **options)

    def update_card(self, row, source):
        measured = date.fromisoformat(row["timestamp"][:10])
        sensor = row["type"]
        self.latest_dates[sensor] = max(measured, self.latest_dates.get(sensor, measured))
        value, stamp = self.cards[sensor]
        value.configure(text=display_value(row))
        stamp.configure(text=source + " · " + row["timestamp"].replace("T", " "))

    def search(self, event=None, *, automatic=False):
        if self.refresh_timer is not None:
            self.root.after_cancel(self.refresh_timer)
            self.refresh_timer = None
        self.request += 1
        if self.job:
            self.job.cancel()
        mode = self.mode.get()
        title = self.tabs[mode].cget("text")
        if mode == "forecast":
            title += " · MQTT 订阅记录"
        self.title.configure(text=title)
        for key, tab in self.tabs.items():
            tab.configure(style="ObsPrimary.TButton" if key == mode else "Obs.TButton")
        if mode == "history":
            self.sensor.pack(side="right")
        else:
            self.sensor.pack_forget()
        if mode == "forecast":
            self.method.pack(side="right")
        else:
            self.method.pack_forget()
        sensor = SENSORS[self.sensor.get()] if mode == "history" else "temperature"
        self.follow_latest(sensor)
        if not automatic:
            self.detail.configure(text="")
            self.outlook.configure(text="")
            self.ax.clear()
            self.ax.set_axis_off()
            self.canvas.draw_idle()
        try:
            start, end = date_range(self.first.get(), self.last.get())
        except ValueError as exc:
            self.summary.configure(text=str(exc))
            return
        if not automatic:
            self.summary.configure(text="正在查询…")
        ticket = self.request
        events = self.events

        def complete(future):
            events.put((None, "result", (ticket, mode, sensor, start, end, future)))

        self.job = self.worker.submit(query, self.store, mode, sensor, start, end,
                                      list(METHOD_LABELS)[self.method.current()])
        self.job.add_done_callback(complete)

    def handle_event(self, kind, payload):
        if kind == "reading":
            self.update_card(payload, "收到")
            mode = self.mode.get()
            relevant = {"history": (SENSORS[self.sensor.get()],), "forecast": ("temperature",),
                        "correlation": ("temperature", "humidity")}
            if self.follow.get() and payload["type"] in relevant[mode] and self.refresh_timer is None:
                self.refresh_timer = self.root.after(1500, self.refresh_readings)
            return
        ticket, mode, sensor, start, end, future = payload
        if ticket != self.request:
            return
        try:
            result = future.result()
            summary = render(self.ax, mode, sensor, result)
            self.detail.configure(text="")
            self.outlook.configure(text="")
            if mode == "forecast" and result["forward"]:
                point = result["forward"]
                target = point["timestamp"].replace("T", " ")
                model = METHOD_LABELS[point["method"]]
                self.outlook.configure(text=f'区间末次测量推算  ·  {target}    {point["predicted"]:.2f} ℃    {model}')
            if mode == "forecast" and result["status"] != "ok":
                hint = ("请连接 MQTT，等待温度消息或调整日期" if not result["actual_points"]
                        else "历史配对不足，收到更多温度记录后可对比预测与实测")
                self.ax.text(0.5, 0.5, hint, ha="center", va="center",
                             transform=self.ax.transAxes, color="#566E85")
            last = date.fromisoformat(end[:10]) - timedelta(days=1)
            self.summary.configure(text=f"{start[:10]} 至 {last}    {summary}")
            if not self.ax.has_data():
                self.ax.set_axis_off()
        except Exception as exc:
            self.summary.configure(text=f"查询失败：{exc}")
        self.canvas.draw_idle()

    def close(self):
        if self.refresh_timer is not None:
            self.root.after_cancel(self.refresh_timer)
        self.worker.shutdown(wait=False, cancel_futures=True)
        super().close()
