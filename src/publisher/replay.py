"""回放课程提供的温度、湿度和气压数据。"""

from dataclasses import dataclass, replace
from datetime import datetime
import json
from math import isfinite
from pathlib import Path
import sys
from threading import Event
from time import monotonic
from uuid import uuid4

from paho.mqtt import client as mqtt

from src.shared.mqtt_auth import local_account
from src.shared.protocol import TYPE_TO_TOPIC


DATA_DIR = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[2]) / "data"
SENSORS = tuple((f"{sensor}.txt", topic) for sensor, topic in TYPE_TO_TOPIC.items())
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
    sensors = (("temperature.txt", TYPE_TO_TOPIC["temperature"]),) if mode == "temperature" else SENSORS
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
