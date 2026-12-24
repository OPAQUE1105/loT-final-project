"""回放课程提供的温度、湿度和气压数据。"""

import argparse
from dataclasses import dataclass, replace
from datetime import datetime
import json
from math import isfinite
import os
from pathlib import Path
from queue import Empty, Queue
import sys
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from paho.mqtt import client as mqtt

from mqtt_auth import local_account


DATA_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent / "data"
SENSORS = (
    ("temperature.txt", "iot/temperature"),
    ("humidity.txt", "iot/humidity"),
    ("pressure.txt", "iot/pressure"),
)
SAMPLE_TIME = "2014-02-13T06:20:00"
MODES = {"联调样例（三条）": "sample", "温度样例（一条）": "temperature", "完整数据": "all"}


@dataclass(frozen=True)
class Reading:
    measured_at: datetime
    timestamp: str
    topic: str
    value: str

    def payload(self):
        return json.dumps({self.timestamp: self.value}, separators=(",", ":"))


def load_readings(directory, mode):
    readings = []
    missing = 0
    sensors = SENSORS[:1] if mode == "temperature" else SENSORS
    for filename, topic in sensors:
        path = directory / filename
        initial_count = len(readings)
        try:
            with path.open(encoding="utf-8-sig") as file:
                for line_number, line in enumerate(file, 1):
                    if not line.strip():
                        continue
                    try:
                        records = json.loads(line)
                        if not isinstance(records, dict):
                            raise ValueError("每行应为一个 JSON 对象")
                        for timestamp, value in records.items():
                            if mode != "all" and timestamp != SAMPLE_TIME:
                                continue
                            if isinstance(value, str) and not value.strip():
                                missing += 1
                                continue
                            measured_at = datetime.fromisoformat(timestamp)
                            if measured_at.tzinfo is not None:
                                raise ValueError("测量时间应与源数据一样省略时区")
                            if not isinstance(value, str) or not isfinite(float(value)):
                                raise ValueError(f"{timestamp} 的读数应为有效的数字字符串")
                            readings.append(Reading(measured_at, timestamp, topic, value))
                    except ValueError as error:
                        raise ValueError(f"{filename} 第 {line_number} 行读取失败：{error}") from error
        except (OSError, UnicodeError) as error:
            raise ValueError(f"无法读取 {path}：{error}") from error
        if len(readings) == initial_count:
            raise ValueError(f"{filename} 没有可回放的读数" if mode == "all"
                             else f"{filename} 找不到 {SAMPLE_TIME} 的联调样例")
    readings.sort(key=lambda reading: reading.measured_at)
    return readings, missing


@dataclass(frozen=True)
class ReplaySettings:
    directory: Path
    host: str
    port: int
    interval: float
    mode: str
    username: str
    password: str

    def with_local_account(self):
        username, password = local_account(self.host, self.port, self.username, self.password, "publisher")
        return replace(self, username=username, password=password)

    def validate(self):
        if not self.host:
            raise ValueError("请填写 Broker 地址。")
        if not 1 <= self.port <= 65535:
            raise ValueError("端口应在 1 到 65535 之间。")
        if not isfinite(self.interval) or self.interval < 0:
            raise ValueError("发送间隔应为非负秒数。")
        if self.password and not self.username:
            raise ValueError("填写密码时也请填写用户名。")


def replay(settings, stop, report):
    settings.validate()
    report("status", "正在读取数据…")
    readings, missing = load_readings(settings.directory, settings.mode)
    if stop.is_set():
        return

    report("status", f"正在连接 {settings.host}:{settings.port}…")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"iot-pub-{uuid4().hex[:12]}",
                         reconnect_on_failure=False)
    client.connect_timeout = 4.0
    if settings.username:
        client.username_pw_set(settings.username, settings.password)

    connection_ready = Event()
    connection_result = None

    def on_connect(_client, _userdata, _flags, reason, _properties):
        nonlocal connection_result
        connection_result = reason
        connection_ready.set()

    client.on_connect = on_connect
    try:
        try:
            client.connect(settings.host, settings.port)
        except OSError as error:
            raise RuntimeError(f"无法连接 {settings.host}:{settings.port}，请检查 Broker、地址和端口。") from error
        client.loop_start()
        deadline = monotonic() + client.connect_timeout
        while not connection_ready.wait(0.1):
            if stop.is_set():
                return
            if monotonic() >= deadline:
                raise RuntimeError("等待 Broker 确认连接超时。")
        if connection_result.is_failure:
            raise RuntimeError(f"Broker 拒绝连接：{connection_result}")
        status = f"已连接 {settings.host}:{settings.port}，共 {len(readings)} 条读数"
        if missing:
            status += f"，已跳过 {missing} 条空读数"
        report("status", status)

        total = len(readings)
        for index, reading in enumerate(readings, 1):
            if stop.is_set():
                break
            if not client.is_connected():
                raise RuntimeError("Broker 连接已断开，请检查后重新开始。")
            payload = reading.payload()
            message = client.publish(reading.topic, payload, qos=1)
            try:
                message.wait_for_publish(timeout=4)
            except RuntimeError as error:
                raise RuntimeError(f"发送 {reading.topic} 失败：{error}") from error
            if not message.is_published():
                raise RuntimeError(f"Broker 未确认 {reading.topic} 的消息。")
            report("reading", f"[{index}/{total}] {reading.topic} {payload}")
            if index < total and stop.wait(settings.interval):
                break
    finally:
        client.disconnect()
        client.loop_stop()


def open_window(args):
    import re
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    import webbrowser

    bg = "#0F1B29"
    surface = "#162638"
    surface_2 = "#1E324A"
    screen = "#0A131D"
    border = "#2B4460"
    ink = "#ECF3FA"
    muted = "#8CA5C0"
    accent = "#E8923A"
    ok = "#2AB398"

    root = tk.Tk()
    root.title("物联网数据发布端")
    root.geometry("740x470")
    root.minsize(660, 430)
    root.configure(background=bg)

    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    style.configure("Pub.TEntry", fieldbackground=screen, foreground=ink,
                    insertcolor=ink, bordercolor=border, lightcolor=border,
                    darkcolor=border, padding=(7, 5))
    style.map("Pub.TEntry", fieldbackground=[("disabled", "#111E2D")],
              foreground=[("disabled", muted)])
    style.configure("Pub.TCombobox", fieldbackground=screen, foreground=ink,
                    bordercolor=border, arrowcolor=muted, padding=(7, 5))
    style.configure("Pub.TButton", background=surface_2, foreground=ink,
                    bordercolor=border, padding=(12, 6), font=("Microsoft YaHei UI", 9, "bold"))
    style.map("Pub.TButton", background=[("active", "#28415E"), ("disabled", "#142233")],
              foreground=[("disabled", "#5E7690")])
    style.configure("PubPrimary.TButton", background=accent, foreground="#101924",
                    bordercolor="#F4A44F", padding=(18, 7), font=("Microsoft YaHei UI", 9, "bold"))
    style.map("PubPrimary.TButton", background=[("active", "#F3A14C"), ("disabled", "#6C4C2F")],
              foreground=[("disabled", "#2A241E")])
    style.configure("Pub.Horizontal.TProgressbar",
                    troughcolor=screen, background=accent, bordercolor=border,
                    lightcolor=accent, darkcolor="#B8661F", thickness=12)

    shell = tk.Frame(root, bg=bg, padx=18, pady=14)
    shell.pack(fill="both", expand=True)

    # 顶部标题与网页入口
    header = tk.Frame(shell, bg=bg)
    header.pack(fill="x", pady=(0, 12))
    title_box = tk.Frame(header, bg=bg)
    title_box.pack(side="left")
    tk.Label(title_box, text="物联网数据发布端", bg=bg, fg=ink,
             font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
    head_actions = tk.Frame(header, bg=bg)
    head_actions.pack(side="right")

    def open_settings():
        dialog = tk.Toplevel(root)
        dialog.title("发布端连接设置")
        dialog.configure(background=surface)
        dialog.resizable(False, False)
        dialog.transient(root)
        dialog.grab_set()

        frame = tk.Frame(dialog, bg=surface, padx=18, pady=14)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        draft = {
            key: tk.StringVar(value=entries[key].get())
            for key in ("Broker 地址", "端口", "用户名", "密码")
        }
        for row_i, label in enumerate(("Broker 地址", "端口", "用户名", "密码")):
            tk.Label(frame, text=label, bg=surface, fg=muted,
                     font=("Microsoft YaHei UI", 9)).grid(
                row=row_i, column=0, sticky="w", padx=(0, 12), pady=5)
            entry = ttk.Entry(frame, textvariable=draft[label], width=24,
                              show="*" if label == "密码" else "",
                              style="Pub.TEntry")
            entry.grid(row=row_i, column=1, sticky="ew", pady=5)
            if active:
                entry.configure(state="disabled")

        hint_var = tk.StringVar(
            value="回放进行中，请先停止后再修改设置。" if active else "本机 127.0.0.1:1883 留空账号密码可自动使用项目发布账号。"
        )
        hint_label = tk.Label(frame, textvariable=hint_var, bg=surface, fg=muted,
                              font=("Microsoft YaHei UI", 8), wraplength=280, justify="left")
        hint_label.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 10))

        def save():
            try:
                settings = ReplaySettings(
                    Path(entries["数据目录"].get()),
                    draft["Broker 地址"].get().strip(),
                    int(draft["端口"].get()),
                    float(entries["发送间隔（秒）"].get()),
                    MODES[mode.get()],
                    draft["用户名"].get(),
                    draft["密码"].get(),
                )
                settings.validate()
            except ValueError:
                hint_var.set("请检查 Broker 地址、端口（1-65535）及用户名。")
                hint_label.configure(fg="#FF9C8E")
                return
            for key, var in draft.items():
                entries[key].set(var.get().strip() if key == "Broker 地址" else var.get())
            dialog.destroy()

        btns = tk.Frame(frame, bg=surface)
        btns.grid(row=5, column=0, columnspan=2, sticky="e")
        ttk.Button(btns, text="取消", style="Pub.TButton", command=dialog.destroy).pack(side="left", padx=(0, 8))
        save_btn = ttk.Button(btns, text="保存设置", style="PubPrimary.TButton", command=save)
        save_btn.pack(side="left")
        if active:
            save_btn.state(["disabled"])

    ttk.Button(head_actions, text="设置", style="Pub.TButton",
               command=open_settings).pack(side="left", padx=(0, 8))
    ttk.Button(head_actions, text="打开网页发布端 ↗", style="Pub.TButton",
               command=lambda: webbrowser.open("http://127.0.0.1:8765/publisher")).pack(side="left")

    def make_card(parent, title_text):
        card = tk.Frame(parent, bg=surface, highlightthickness=1,
                        highlightbackground=border, padx=14, pady=11)
        card.pack(fill="x", pady=(0, 10))
        tk.Label(card, text=title_text, bg=surface, fg=ink,
                 font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w", pady=(0, 8))
        return card

    entries = {
        "数据目录": tk.StringVar(value=str(args.data_dir)),
        "Broker 地址": tk.StringVar(value=args.host),
        "端口": tk.StringVar(value=str(args.port)),
        "发送间隔（秒）": tk.StringVar(value=str(args.interval)),
        "用户名": tk.StringVar(value=os.getenv("MQTT_USERNAME", "")),
        "密码": tk.StringVar(value=os.getenv("MQTT_PASSWORD", "")),
    }

    # 卡片 1：回放控制
    data_card = make_card(shell, "回放控制")
    data_grid = tk.Frame(data_card, bg=surface)
    data_grid.pack(fill="x")
    data_grid.columnconfigure(1, weight=1)

    tk.Label(data_grid, text="数据目录", bg=surface, fg=muted,
             font=("Microsoft YaHei UI", 9)).grid(row=0, column=0, sticky="w", padx=(0, 10), pady=4)
    ttk.Entry(data_grid, textvariable=entries["数据目录"], style="Pub.TEntry").grid(
        row=0, column=1, columnspan=2, sticky="ew", pady=4)

    def choose_directory():
        directory = filedialog.askdirectory(parent=root, initialdir=entries["数据目录"].get())
        if directory:
            entries["数据目录"].set(directory)

    ttk.Button(data_grid, text="浏览…", style="Pub.TButton", command=choose_directory).grid(
        row=0, column=3, padx=(8, 0), pady=4)

    mode = tk.StringVar(value=next(label for label, value in MODES.items() if value == args.mode))
    tk.Label(data_grid, text="回放方式", bg=surface, fg=muted,
             font=("Microsoft YaHei UI", 9)).grid(row=1, column=0, sticky="w", padx=(0, 10), pady=4)
    ttk.Combobox(data_grid, textvariable=mode, values=tuple(MODES), state="readonly",
                 style="Pub.TCombobox").grid(row=1, column=1, sticky="ew", pady=4)
    tk.Label(data_grid, text="发送间隔（秒）", bg=surface, fg=muted,
             font=("Microsoft YaHei UI", 9)).grid(row=1, column=2, sticky="e", padx=(14, 8), pady=4)
    ttk.Entry(data_grid, textvariable=entries["发送间隔（秒）"], width=10,
              style="Pub.TEntry").grid(row=1, column=3, sticky="ew", pady=4)

    # 卡片 2：发送进度
    monitor_card = make_card(shell, "发送进度")
    prog_row = tk.Frame(monitor_card, bg=surface)
    prog_row.pack(fill="x", pady=(0, 6))
    status = tk.StringVar(value="未连接")
    progress_text = tk.StringVar(value="0 / 0 · 0%")
    tk.Label(prog_row, textvariable=status, bg=surface, fg=ok,
             font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
    tk.Label(prog_row, textvariable=progress_text, bg=surface, fg=muted,
             font=("Consolas", 9)).pack(side="right")

    progress_bar = ttk.Progressbar(monitor_card, style="Pub.Horizontal.TProgressbar",
                                   maximum=100, value=0)
    progress_bar.pack(fill="x", pady=(0, 10))

    screen_box = tk.Frame(monitor_card, bg=screen, highlightthickness=1,
                          highlightbackground="#243951", padx=12, pady=10)
    screen_box.pack(fill="x")
    latest = tk.StringVar(value="暂无")
    tk.Label(screen_box, textvariable=latest, bg=screen, fg="#F8BF76",
             font=("Consolas", 11), wraplength=660, justify="left").pack(anchor="w")

    progress_re = re.compile(r"^\[(\d+)/(\d+)\]")
    updates = Queue()
    stop = Event()
    active = False
    closing = False

    def start():
        nonlocal active
        values = {label: variable.get() for label, variable in entries.items()}
        try:
            settings = ReplaySettings(
                Path(values["数据目录"]), values["Broker 地址"].strip(),
                int(values["端口"]), float(values["发送间隔（秒）"]),
                MODES[mode.get()], values["用户名"], values["密码"],
            )
            settings.validate()
        except ValueError:
            messagebox.showerror("设置有误", "请检查地址、端口、发送间隔和用户名。", parent=root)
            return
        stop.clear()
        active = True
        start_button.state(["disabled"])
        stop_button.state(["!disabled"])
        progress_bar.configure(value=0)
        progress_text.set("准备中…")
        latest.set("暂无")
        status.set("正在准备回放…")

        def work():
            try:
                replay(settings.with_local_account(), stop, lambda kind, text: updates.put((kind, text)))
                result = "已停止，连接已断开" if stop.is_set() else "回放完成，连接已断开"
            except (ValueError, RuntimeError, OSError) as error:
                result = f"回放失败：{error}"
            updates.put(("done", result))

        Thread(target=work, daemon=True).start()

    def request_stop():
        stop.set()
        stop_button.state(["disabled"])
        status.set("正在停止…")

    def update_window():
        nonlocal active
        try:
            while True:
                kind, text = updates.get_nowait()
                if kind == "reading":
                    latest.set(text)
                    match = progress_re.match(text)
                    if match:
                        idx, tot = int(match.group(1)), int(match.group(2))
                        pct = (idx / tot) * 100 if tot else 0
                        progress_bar.configure(value=pct)
                        progress_text.set(f"{idx} / {tot} 条 · {pct:.1f}%")
                elif kind == "done":
                    active = False
                    if closing:
                        root.destroy()
                        return
                    start_button.state(["!disabled"])
                    stop_button.state(["disabled"])
                    status.set(text)
                elif not stop.is_set():
                    status.set(text)
        except Empty:
            root.after(70, update_window)

    def close_window():
        nonlocal closing
        if active:
            closing = True
            request_stop()
        else:
            root.destroy()

    buttons = tk.Frame(shell, bg=bg)
    buttons.pack(fill="x", pady=(4, 0))
    start_button = ttk.Button(buttons, text="▶ 开始回放", style="PubPrimary.TButton", command=start)
    start_button.pack(side="left", padx=(0, 10))
    stop_button = ttk.Button(buttons, text="■ 停止", style="Pub.TButton",
                             command=request_stop, state="disabled")
    stop_button.pack(side="left")
    root.protocol("WM_DELETE_WINDOW", close_window)
    root.after(70, update_window)
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description="回放温度、湿度和气压 MQTT 数据")
    parser.add_argument("--cli", action="store_true", help="在命令行运行")
    parser.add_argument("--web", action="store_true", help="启动本机网页版并自动在浏览器打开")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="数据目录")
    parser.add_argument("--host", default="127.0.0.1", help="Broker 地址")
    parser.add_argument("--port", type=int, default=1883, help="Broker 端口")
    parser.add_argument("--interval", type=float, default=0.5, help="每条消息间隔秒数")
    parser.add_argument("--mode", choices=MODES.values(), default="sample", help="回放方式")
    args = parser.parse_args()
    if args.web:
        import web_server
        return web_server.main(["--open"])
    if not args.cli:
        open_window(args)
        return 0

    settings = ReplaySettings(args.data_dir, args.host, args.port, args.interval, args.mode,
                              os.getenv("MQTT_USERNAME", ""), os.getenv("MQTT_PASSWORD", ""))
    try:
        replay(settings.with_local_account(), Event(), lambda _kind, text: print(text, flush=True))
    except KeyboardInterrupt:
        print("已停止，连接已断开。")
        return 130
    except (ValueError, RuntimeError, OSError) as error:
        print(f"回放失败：{error}", file=sys.stderr)
        return 1
    print("回放完成，连接已断开。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
