"""回放课程提供的温度、湿度和气压数据。"""

import argparse
from dataclasses import dataclass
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
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("物联网数据发布端")
    root.minsize(620, 0)
    panel = ttk.Frame(root, padding=16)
    panel.grid(sticky="nsew")
    root.columnconfigure(0, weight=1)
    panel.columnconfigure(1, weight=1)

    entries = {
        "数据目录": tk.StringVar(value=str(args.data_dir)),
        "Broker 地址": tk.StringVar(value=args.host),
        "端口": tk.StringVar(value=str(args.port)),
        "发送间隔（秒）": tk.StringVar(value=str(args.interval)),
        "用户名": tk.StringVar(value=os.getenv("MQTT_USERNAME", "")),
        "密码": tk.StringVar(value=os.getenv("MQTT_PASSWORD", "")),
    }
    for row, (label, variable) in enumerate(entries.items()):
        ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
        ttk.Entry(panel, textvariable=variable, show="*" if label == "密码" else "").grid(
            row=row, column=1, sticky="ew", pady=4)

    def choose_directory():
        directory = filedialog.askdirectory(parent=root, initialdir=entries["数据目录"].get())
        if directory:
            entries["数据目录"].set(directory)

    ttk.Button(panel, text="浏览…", command=choose_directory).grid(row=0, column=2, padx=(8, 0))
    mode = tk.StringVar(value=next(label for label, value in MODES.items() if value == args.mode))
    ttk.Label(panel, text="回放方式").grid(row=6, column=0, sticky="w")
    ttk.Combobox(panel, textvariable=mode, values=tuple(MODES), state="readonly").grid(
        row=6, column=1, sticky="ew", pady=4)
    status = tk.StringVar(value="未连接")
    latest = tk.StringVar(value="暂无")
    for row, label, variable in ((8, "状态", status), (9, "最近发送", latest)):
        ttk.Label(panel, text=label).grid(row=row, column=0, sticky="nw", pady=4)
        ttk.Label(panel, textvariable=variable, wraplength=520).grid(
            row=row, column=1, columnspan=2, sticky="w", pady=4)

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
        latest.set("暂无")
        status.set("正在准备回放…")

        def work():
            try:
                replay(settings, stop, lambda kind, text: updates.put((kind, text)))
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

    buttons = ttk.Frame(panel)
    buttons.grid(row=7, column=1, sticky="w", pady=8)
    start_button = ttk.Button(buttons, text="开始", command=start)
    start_button.pack(side="left", padx=(0, 8))
    stop_button = ttk.Button(buttons, text="停止", command=request_stop, state="disabled")
    stop_button.pack(side="left")
    root.protocol("WM_DELETE_WINDOW", close_window)
    root.after(70, update_window)
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description="回放温度、湿度和气压 MQTT 数据")
    parser.add_argument("--cli", action="store_true", help="在命令行运行")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="数据目录")
    parser.add_argument("--host", default="127.0.0.1", help="Broker 地址")
    parser.add_argument("--port", type=int, default=1883, help="Broker 端口")
    parser.add_argument("--interval", type=float, default=0.5, help="每条消息间隔秒数")
    parser.add_argument("--mode", choices=MODES.values(), default="sample", help="回放方式")
    args = parser.parse_args()
    if not args.cli:
        open_window(args)
        return 0

    settings = ReplaySettings(args.data_dir, args.host, args.port, args.interval, args.mode,
                              os.getenv("MQTT_USERNAME", ""), os.getenv("MQTT_PASSWORD", ""))
    try:
        replay(settings, Event(), lambda _kind, text: print(text, flush=True))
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
