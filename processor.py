"""数据处理端窗口。"""
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox, ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from processing import MQTTReceiver, ReadingStore, StorageError, analyze_correlation, forecast_temperature
from processing.forecast import METHOD_HOURLY, METHOD_LABELS
from ui.charts import render
from ui.common import COLORS, NAMES, SENSORS, Window, display_value


def date_range(first, last):
    try:
        start = date.fromisoformat(first.strip())
        end = date.fromisoformat(last.strip()) + timedelta(days=1)
    except (ValueError, OverflowError):
        raise ValueError("请输入有效日期，格式为 YYYY-MM-DD") from None
    if start >= end:
        raise ValueError("开始日期不能晚于结束日期")
    return start.isoformat() + "T00:00:00", end.isoformat() + "T00:00:00"


def query(store, mode, sensor, start, end, method=METHOD_HOURLY):
    if mode == "forecast":
        return forecast_temperature(store, start, end, method=method)
    if mode == "correlation":
        return analyze_correlation(store, start, end)
    return store.query(sensor, start, end)


class ProcessorWindow(Window):
    def __init__(self, root, store):
        super().__init__(root, "环境数据分析")
        root.geometry("960x720")
        root.minsize(860, 620)
        self.store = store
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.request = 0
        cards = ttk.Frame(self.body)
        cards.pack(fill="x", pady=(0, 12))
        self.cards = {}
        for sensor, name in NAMES.items():
            card = ttk.LabelFrame(cards, text=name, padding=10)
            card.pack(side="left", expand=True, fill="x", padx=3)
            value = ttk.Label(card, text="—", font=("TkDefaultFont", 19, "bold"),
                              foreground=COLORS[sensor])
            value.pack(anchor="w")
            stamp = ttk.Label(card, text="暂无记录")
            stamp.pack(anchor="w")
            self.cards[sensor] = value, stamp
        for row in store.latest_by_type().values():
            if row:
                self.update_card(row, "已保存")

        bar = ttk.Frame(self.body)
        bar.pack(fill="x")
        self.mode = tk.StringVar(value="history")
        for key, label in (("history", "历史数据"), ("forecast", "温度预测"),
                           ("correlation", "温湿度关联")):
            ttk.Radiobutton(bar, text=label, value=key, variable=self.mode,
                            command=self.search).pack(side="left", padx=6)
        self.sensor = ttk.Combobox(bar, values=list(SENSORS), state="readonly", width=8)
        self.sensor.current(0)
        self.sensor.pack(side="right")
        self.sensor.bind("<<ComboboxSelected>>", self.search)
        self.method = ttk.Combobox(bar, values=list(METHOD_LABELS.values()),
                                   state="readonly", width=22)
        self.method.set(METHOD_LABELS[METHOD_HOURLY])
        self.method.bind("<<ComboboxSelected>>", self.search)
        filters = ttk.Frame(self.body)
        filters.pack(fill="x", pady=10)
        self.first = tk.StringVar(value="2014-02-13")
        self.last = tk.StringVar(value="2014-06-08")
        for name, var in (("开始日期", self.first), ("结束日期（含）", self.last)):
            ttk.Label(filters, text=name).pack(side="left")
            entry = ttk.Entry(filters, textvariable=var, width=13)
            entry.pack(side="left", padx=(5, 14))
            entry.bind("<Return>", self.search)
        ttk.Button(filters, text="查询 / 刷新", command=self.search).pack(side="right")
        self.summary = ttk.Label(self.body, wraplength=820)
        self.summary.pack(anchor="w", pady=(0, 6))
        figure = Figure(figsize=(8, 3), dpi=100, layout="constrained")
        self.ax = figure.subplots()
        self.canvas = FigureCanvasTkAgg(figure, master=self.body)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.detail = ttk.Label(self.body)
        self.detail.pack(anchor="w")
        self.canvas.mpl_connect("motion_notify_event", self.inspect_point)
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
            text = f"真实 {value} ℃    预测 {predicted} ℃    绝对误差 {abs(value - predicted):.3f} ℃"
        else:
            text = display_value({"type": SENSORS[self.sensor.get()], "value": value})
        self.detail.configure(text=f"{stamp}    {text}")

    def make_receiver(self, **options):
        return MQTTReceiver(self.store, **options)

    def update_card(self, row, source):
        value, stamp = self.cards[row["type"]]
        value.configure(text=display_value(row))
        stamp.configure(text=source + " · " + row["timestamp"].replace("T", " "))

    def search(self, event=None):
        self.request += 1
        if self.job:
            self.job.cancel()
        mode = self.mode.get()
        if mode == "history":
            self.sensor.pack(side="right")
        else:
            self.sensor.pack_forget()
        if mode == "forecast":
            self.method.pack(side="right")
        else:
            self.method.pack_forget()
        sensor = SENSORS[self.sensor.get()] if mode == "history" else "temperature"
        self.detail.configure(text="")
        self.ax.clear()
        self.ax.set_axis_off()
        self.canvas.draw_idle()
        try:
            start, end = date_range(self.first.get(), self.last.get())
        except ValueError as exc:
            self.summary.configure(text=str(exc))
            return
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
            return
        ticket, mode, sensor, start, end, future = payload
        if ticket != self.request:
            return
        try:
            summary = render(self.ax, mode, sensor, future.result())
            last = date.fromisoformat(end[:10]) - timedelta(days=1)
            self.summary.configure(text=f"{start[:10]} 至 {last}    {summary}")
            if not self.ax.has_data():
                self.ax.set_axis_off()
        except Exception as exc:
            self.summary.configure(text=f"查询失败：{exc}")
        self.canvas.draw_idle()

    def close(self):
        self.worker.shutdown(wait=False, cancel_futures=True)
        super().close()


if __name__ == "__main__":
    root = tk.Tk()
    db = Path(sys.executable).parent / "runtime/readings.db" if getattr(sys, "frozen", False) else None
    try:
        window = ProcessorWindow(root, ReadingStore(db))
    except StorageError as exc:
        messagebox.showerror("数据库打开失败", str(exc), parent=root)
        root.destroy()
    else:
        if "--connect" in sys.argv:
            root.after_idle(window.toggle)
        root.mainloop()
