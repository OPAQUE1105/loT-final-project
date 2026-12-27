"""本机 Web 服务：复用真实发布端、订阅端与消息解析模块，提供双通道联调与 SSE 实时流。"""

from __future__ import annotations

import argparse
import errno
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
from queue import Empty, Full, Queue
import re
import socket
import sys
from threading import Event, RLock, Thread
from time import monotonic
from typing import Any, Callable
from urllib.parse import urlparse
from uuid import uuid4
import webbrowser
import paho.mqtt.client as mqtt

from processing import MessageError, UNITS, parse_message
from processing.receiver import TOPIC_TO_TYPE, TYPE_TO_TOPIC
import publisher as pub_mod
from mqtt_auth import local_account
from subscriber import Subscriber
from ui.common import NAMES


WEB_DIR = Path(__file__).resolve().parent / "web"
ASSETS_DIR = WEB_DIR / "assets"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_BROKER_HOST = "127.0.0.1"
DEFAULT_BROKER_PORT = 1883
MAX_MESSAGES = 1000
MAX_SERIES = 60
MAX_RECENT_PUBLISHED = 30
READING_LINE_RE = re.compile(r"^\[(\d+)/(\d+)\]\s+(\S+)\s+(.+)$")

CHANNEL_META = [
    {
        "key": "temperature",
        "label": "温度",
        "topic": TYPE_TO_TOPIC["temperature"],
        "unit": UNITS["temperature"],
        "filename": "temperature.txt",
        "color": "#C84B31",
        "soft": "#FCEEEB",
    },
    {
        "key": "humidity",
        "label": "湿度",
        "topic": TYPE_TO_TOPIC["humidity"],
        "unit": UNITS["humidity"],
        "filename": "humidity.txt",
        "color": "#0B7A75",
        "soft": "#E6F5F4",
    },
    {
        "key": "pressure",
        "label": "气压",
        "topic": TYPE_TO_TOPIC["pressure"],
        "unit": UNITS["pressure"],
        "filename": "pressure.txt",
        "color": "#255C99",
        "soft": "#E8F0FA",
    },
]
MODE_ITEMS = [
    {"value": value, "label": label}
    for label, value in pub_mod.MODES.items()
]
LABEL_TO_MODE = dict(pub_mod.MODES)
VALID_MODES = set(pub_mod.MODES.values())
VALID_TRANSPORTS = ("auto", "local", "mqtt")

mimetypes.add_type("text/css; charset=utf-8", ".css")
mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("image/svg+xml", ".svg")


def _now_time() -> str:
    return datetime.now().strftime("%H:%M:%S")


def check_subscriber_connection(config):
    """Verify MQTT CONNACK without replacing the active subscription."""
    host = str(config.get("host") or "").strip()
    port = config.get("port")
    if not host or re.search(r"[\s/@?#]", host) or (host.count(":") == 1):
        raise ValueError("请单独填写 Broker 主机名或 IP 地址")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("端口范围 1–65535")
    if config.get("transport") == "local":
        raise ValueError("本机联调总线不使用 MQTT Broker")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"test-{uuid4().hex[:12]}")
    if config.get("username"):
        client.username_pw_set(config["username"], config.get("password") or "")
    elif config.get("password"):
        raise ValueError("填写密码时需填写用户名")
    result = None

    def connected(client, userdata, flags, reason, properties):
        nonlocal result
        result = reason

    client.on_connect = connected
    client.connect_timeout = 4
    try:
        client.connect(host, port)
        deadline = monotonic() + 4
        while result is None:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            rc = client.loop(timeout=remaining)
            if result is None and rc != mqtt.MQTT_ERR_SUCCESS:
                raise ValueError("未收到有效的 MQTT 应答，请检查端口和协议")
        if result.is_failure:
            raise ValueError(f"Broker 拒绝连接，请检查账号和密码（{result}）")
    except socket.gaierror:
        raise ValueError("无法解析 Broker 地址") from None
    except TimeoutError:
        raise ValueError("MQTT 连接超时，请检查地址、端口和网络") from None
    except OSError:
        raise ValueError("无法连接 Broker，请检查服务是否启动及端口是否开放") from None
    finally:
        client.disconnect()


def probe_mqtt_broker(host: str, port: int, timeout: float = 0.4) -> bool:
    """快速探测目标 MQTT Broker 是否可连接。"""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def resolve_sensor_key(raw: Any) -> str:
    """把传感器 key、中文名或 MQTT 主题统一解析为 sensor key。"""
    text = str(raw or "").strip()
    if text in TYPE_TO_TOPIC:
        return text
    if text in TOPIC_TO_TYPE:
        return TOPIC_TO_TYPE[text]
    for key, label in NAMES.items():
        if text == label:
            return key
    raise ValueError(f"不支持的订阅主题：{text or '空'}")


def resolve_mode(raw: Any) -> str:
    text = str(raw or "").strip()
    if text in VALID_MODES:
        return text
    if text in LABEL_TO_MODE:
        return LABEL_TO_MODE[text]
    raise ValueError(f"不支持的回放方式：{text or '空'}")


def inspect_data_dir(directory: Path) -> dict[str, Any]:
    """检查数据目录及三个课程数据文件的存在与体积信息。"""
    resolved = directory.expanduser()
    files = []
    all_ready = True
    for filename, topic in pub_mod.SENSORS:
        path = resolved / filename
        sensor = TOPIC_TO_TYPE[topic]
        exists = path.is_file()
        size = path.stat().st_size if exists else 0
        if not exists:
            all_ready = False
        files.append({
            "filename": filename,
            "topic": topic,
            "sensor": sensor,
            "label": NAMES[sensor],
            "unit": UNITS[sensor],
            "exists": exists,
            "size_bytes": size,
        })
    return {
        "path": str(resolved),
        "exists": resolved.is_dir(),
        "all_ready": all_ready,
        "files": files,
    }


def parse_reading_payload(topic: str, payload: str | bytes, index: int, total: int) -> dict[str, Any]:
    """解析发布或接收的一条单读数报文，输出前端展示字典。"""
    reading = parse_message(topic, payload)
    payload_text = payload.decode("utf-8") if isinstance(payload, (bytes, bytearray)) else str(payload)
    sensor = reading.type
    return {
        "index": index,
        "total": total,
        "topic": topic,
        "sensor": sensor,
        "label": NAMES[sensor],
        "timestamp": reading.timestamp,
        "display_time": reading.timestamp.replace("T", " "),
        "value": reading.value,
        "unit": reading.unit,
        "payload": payload_text,
        "sent_at": _now_time(),
    }


class EventHub:
    """线程安全的 SSE 事件广播中心。"""

    def __init__(self) -> None:
        self._lock = RLock()
        self._clients: list[Queue[tuple[str, Any]]] = []

    def register(self) -> Queue[tuple[str, Any]]:
        queue: Queue[tuple[str, Any]] = Queue(maxsize=512)
        with self._lock:
            self._clients.append(queue)
        return queue

    def unregister(self, queue: Queue[tuple[str, Any]]) -> None:
        with self._lock:
            if queue in self._clients:
                self._clients.remove(queue)

    def publish(self, event_type: str, data: Any) -> None:
        with self._lock:
            clients = list(self._clients)
        for queue in clients:
            try:
                queue.put_nowait((event_type, data))
            except Full:
                try:
                    queue.get_nowait()
                except Empty:
                    pass
                try:
                    queue.put_nowait((event_type, data))
                except Full:
                    pass


class LocalTopicBus:
    """线程安全的本机单主题联调总线，模拟 MQTT 按主题精准转发语义。"""

    def __init__(self) -> None:
        self._lock = RLock()
        self._subscriptions: dict[str, tuple[str, Callable[[str, bytes], None]]] = {}

    def subscribe(self, client_id: str, topic: str, callback: Callable[[str, bytes], None]) -> str | None:
        with self._lock:
            previous = self._subscriptions.get(client_id)
            old_topic = previous[0] if previous else None
            self._subscriptions[client_id] = (topic, callback)
            return old_topic

    def unsubscribe(self, client_id: str) -> str | None:
        with self._lock:
            previous = self._subscriptions.pop(client_id, None)
            return previous[0] if previous else None

    def subscriber_count(self, topic: str | None = None) -> int:
        with self._lock:
            if topic is None:
                return len(self._subscriptions)
            return sum(1 for sub_topic, _cb in self._subscriptions.values() if sub_topic == topic)

    def publish(self, topic: str, payload: str | bytes) -> int:
        raw = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
        # 严格复用真实的消息格式校验，防止本机模式绕过协议规则。
        parse_message(topic, raw)
        with self._lock:
            targets = [
                callback
                for sub_topic, callback in self._subscriptions.values()
                if sub_topic == topic
            ]
        for callback in targets:
            callback(topic, raw)
        return len(targets)


class WebPublisherManager:
    """管理网页发布端回放任务与实时状态。"""

    def __init__(self, hub: EventHub, bus: LocalTopicBus) -> None:
        self._hub = hub
        self._bus = bus
        self._lock = RLock()
        self._stop = Event()
        self._thread: Thread | None = None
        self._session = 0
        self._rev = 0
        self._state: dict[str, Any] = {
            "rev": 0,
            "status": "idle",
            "status_text": "就绪",
            "running": False,
            "transport": "mqtt",
            "active_transport": None,
            "host": DEFAULT_BROKER_HOST,
            "port": DEFAULT_BROKER_PORT,
            "interval": 0.5,
            "mode": "sample",
            "data_dir": str(pub_mod.DATA_DIR),
            "sent": 0,
            "total": 0,
            "missing": 0,
            "percent": 0.0,
            "elapsed": 0.0,
            "started_at": None,
            "latest": None,
            "counts": {"temperature": 0, "humidity": 0, "pressure": 0},
            "channel_latest": {"temperature": None, "humidity": None, "pressure": None},
            "recent": [],
            "error": None,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = dict(self._state)
            state["counts"] = dict(self._state["counts"])
            state["channel_latest"] = dict(self._state["channel_latest"])
            state["recent"] = list(self._state["recent"])
            started_at = state.pop("started_at", None)
            if state["running"] and started_at is not None:
                state["elapsed"] = round(monotonic() - started_at, 2)
            return state

    def _bump_rev_locked(self) -> int:
        self._rev += 1
        self._state["rev"] = self._rev
        return self._rev

    def _emit_state(self) -> None:
        self._hub.publish("publisher_state", self.snapshot())

    def start(self, config: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                raise ValueError("发布端正在回放中，请先停止当前任务。")

            data_dir_raw = str(config.get("data_dir") or pub_mod.DATA_DIR).strip()
            host = str(config.get("host") or DEFAULT_BROKER_HOST).strip()
            try:
                port = int(config.get("port", DEFAULT_BROKER_PORT))
            except (TypeError, ValueError):
                raise ValueError("端口应为 1 到 65535 的整数。") from None
            try:
                interval = float(config.get("interval", 0.5))
            except (TypeError, ValueError):
                raise ValueError("发送间隔应为非负秒数。") from None
            mode = resolve_mode(config.get("mode", "sample"))
            username = str(config.get("username") or "")
            password = str(config.get("password") or "")
            transport = str(config.get("transport") or "mqtt").strip().lower()
            if transport not in VALID_TRANSPORTS:
                raise ValueError("传输方式仅支持 auto、local 或 mqtt。")

            settings = pub_mod.ReplaySettings(
                directory=Path(data_dir_raw),
                host=host,
                port=port,
                interval=interval,
                mode=mode,
                username=username,
                password=password,
            )
            settings.validate()

            if transport == "auto":
                active_transport = "mqtt" if probe_mqtt_broker(host, port) else "local"
            else:
                active_transport = transport

            self._session += 1
            session = self._session
            self._stop.clear()
            self._state.update({
                "status": "preparing",
                "status_text": "正在读取并排序数据文件…",
                "running": True,
                "transport": transport,
                "active_transport": active_transport,
                "host": host,
                "port": port,
                "interval": interval,
                "mode": mode,
                "data_dir": str(settings.directory),
                "sent": 0,
                "total": 0,
                "missing": 0,
                "percent": 0.0,
                "elapsed": 0.0,
                "started_at": monotonic(),
                "latest": None,
                "counts": {"temperature": 0, "humidity": 0, "pressure": 0},
                "channel_latest": {"temperature": None, "humidity": None, "pressure": None},
                "recent": [],
                "error": None,
            })
            self._bump_rev_locked()
            thread = Thread(
                target=self._run_worker,
                args=(session, settings, active_transport),
                daemon=True,
                name=f"iot-web-pub-{session}",
            )
            self._thread = thread

        self._emit_state()
        thread.start()
        return self.snapshot()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if not self._state["running"]:
                return self.snapshot()
            self._stop.set()
            self._state["status"] = "stopping"
            self._state["status_text"] = "正在停止回放…"
            self._bump_rev_locked()
            thread = self._thread
        self._emit_state()
        if thread and thread.is_alive():
            thread.join(timeout=1.0)
        return self.snapshot()

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=2.0)

    def _record_reading(self, session: int, entry: dict[str, Any], should_emit: bool) -> None:
        with self._lock:
            if session != self._session:
                return
            sensor = entry["sensor"]
            self._state["sent"] = entry["index"]
            self._state["total"] = entry["total"]
            self._state["percent"] = round((entry["index"] / entry["total"]) * 100.0, 1) if entry["total"] else 0.0
            self._state["latest"] = entry
            self._state["counts"][sensor] = self._state["counts"].get(sensor, 0) + 1
            self._state["channel_latest"][sensor] = {
                "value": entry["value"],
                "unit": entry["unit"],
                "display_time": entry["display_time"],
                "topic": entry["topic"],
            }
            self._state["recent"].insert(0, entry)
            if len(self._state["recent"]) > MAX_RECENT_PUBLISHED:
                del self._state["recent"][MAX_RECENT_PUBLISHED:]
            started_at = self._state.get("started_at")
            elapsed = round(monotonic() - started_at, 2) if started_at is not None else 0.0
            self._state["elapsed"] = elapsed
            counts_copy = dict(self._state["counts"])
            channel_latest_copy = dict(self._state["channel_latest"])
            percent = self._state["percent"]
            status_text = self._state["status_text"]
        if should_emit:
            self._hub.publish("publisher_reading", {
                "entry": entry,
                "sent": entry["index"],
                "total": entry["total"],
                "percent": percent,
                "elapsed": elapsed,
                "counts": counts_copy,
                "channel_latest": channel_latest_copy,
                "status_text": status_text,
            })

    def _run_worker(self, session: int, settings: pub_mod.ReplaySettings, active_transport: str) -> None:
        final_status = "completed"
        final_text = "回放完成"
        error_text: str | None = None
        try:
            readings, missing = pub_mod.load_readings(settings.directory, settings.mode)
            total = len(readings)
            with self._lock:
                if session != self._session:
                    return
                self._state["total"] = total
                self._state["missing"] = missing
                if active_transport == "local":
                    desc = f"本机联调总线已就绪，共 {total} 条读数"
                else:
                    desc = "正在连接外部 MQTT Broker…"
                if missing:
                    desc += f"（已跳过 {missing} 条空读数）"
                self._state["status"] = "running"
                self._state["status_text"] = desc
                self._bump_rev_locked()
            self._emit_state()

            if self._stop.is_set():
                final_status = "stopped"
                final_text = "已停止回放"
            elif active_transport == "local":
                for index, reading in enumerate(readings, 1):
                    if self._stop.is_set():
                        final_status = "stopped"
                        final_text = f"已停止回放（已发送 {index - 1}/{total} 条）"
                        break
                    payload = reading.payload()
                    delivered = self._bus.publish(reading.topic, payload)
                    entry = parse_reading_payload(reading.topic, payload, index, total)
                    entry["delivered"] = delivered
                    should_emit = (
                        total <= 50
                        or settings.interval >= 0.01
                        or index == 1
                        or index == total
                        or index % 20 == 0
                    )
                    self._record_reading(session, entry, should_emit)
                    if index < total and self._stop.wait(settings.interval):
                        final_status = "stopped"
                        final_text = f"已停止回放（已发送 {index}/{total} 条）"
                        break
                else:
                    final_text = f"回放完成，共发送 {total} 条读数"
            else:
                def on_report(kind: str, text: str) -> None:
                    if kind == "status":
                        # 避免主界面状态文案裸露 Broker 地址与端口。
                        sanitized = text.replace(f"{settings.host}:{settings.port}", "外部 Broker")
                        with self._lock:
                            if session != self._session:
                                return
                            self._state["status"] = "running"
                            self._state["status_text"] = sanitized
                        self._emit_state()
                    elif kind == "reading":
                        match = READING_LINE_RE.match(text)
                        if not match:
                            return
                        idx_str, tot_str, topic, payload = match.groups()
                        idx, tot = int(idx_str), int(tot_str)
                        entry = parse_reading_payload(topic, payload, idx, tot)
                        should_emit = (
                            tot <= 50
                            or settings.interval >= 0.01
                            or idx == 1
                            or idx == tot
                            or idx % 20 == 0
                        )
                        self._record_reading(session, entry, should_emit)

                pub_mod.replay(settings, self._stop, on_report)
                if self._stop.is_set():
                    final_status = "stopped"
                    final_text = "已停止回放，MQTT 连接已断开"
                else:
                    final_text = f"回放完成，共发送 {total} 条读数，MQTT 连接已断开"
        except (ValueError, RuntimeError, OSError, MessageError) as error:
            final_status = "error"
            error_text = str(error)
            final_text = f"回放失败：{error}"
        except Exception as error:  # noqa: BLE001
            final_status = "error"
            error_text = str(error)
            final_text = f"回放异常：{error}"
        finally:
            with self._lock:
                if session == self._session:
                    started_at = self._state.get("started_at")
                    self._state["elapsed"] = round(monotonic() - started_at, 2) if started_at is not None else 0.0
                    self._state["started_at"] = None
                    self._state["running"] = False
                    self._state["status"] = final_status
                    self._state["status_text"] = final_text
                    self._state["error"] = error_text
                    self._bump_rev_locked()
            self._emit_state()


class WebSubscriberManager:
    """管理网页订阅端连接、单主题切换、实时统计与消息列表。"""

    def __init__(self, hub: EventHub, bus: LocalTopicBus) -> None:
        self._hub = hub
        self._bus = bus
        self._lock = RLock()
        self._client_id = f"web-sub-{uuid4().hex[:8]}"
        self._mqtt_sub: Subscriber | None = None
        self._session = 0
        self._sensor = "temperature"
        self._topic = TYPE_TO_TOPIC[self._sensor]
        self._connected = False
        self._state = "disconnected"
        self._status_text = "未连接"
        self._transport = "mqtt"
        self._active_transport: str | None = None
        self._host = DEFAULT_BROKER_HOST
        self._port = DEFAULT_BROKER_PORT
        self._switch_trace = f"当前选中主题：{self._topic}（尚未连接）"
        self._error: str | None = None
        self._count = 0
        self._sum = 0.0
        self._min: float | None = None
        self._max: float | None = None
        self._latest: dict[str, Any] | None = None
        self._messages: list[dict[str, Any]] = []
        self._series: list[dict[str, Any]] = []

    def _stats_dict(self) -> dict[str, float | None]:
        if self._count == 0:
            return {"min": None, "max": None, "avg": None}
        return {
            "min": round(self._min, 3) if self._min is not None else None,
            "max": round(self._max, 3) if self._max is not None else None,
            "avg": round(self._sum / self._count, 2),
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "connected": self._connected,
                "state": self._state,
                "status_text": self._status_text,
                "transport": self._transport,
                "active_transport": self._active_transport,
                "host": self._host,
                "port": self._port,
                "sensor": self._sensor,
                "label": NAMES[self._sensor],
                "topic": self._topic,
                "unit": UNITS[self._sensor],
                "switch_trace": self._switch_trace,
                "error": self._error,
                "count": self._count,
                "latest": self._latest,
                "stats": self._stats_dict(),
                "messages": list(self._messages),
                "series": list(self._series),
            }

    def _emit_state(self) -> None:
        self._hub.publish("subscriber_state", self.snapshot())

    def _reset_data_locked(self) -> None:
        self._count = 0
        self._sum = 0.0
        self._min = None
        self._max = None
        self._latest = None
        self._messages = []
        self._series = []

    def _stop_active_locked(self) -> tuple[Subscriber | None, bool]:
        mqtt_sub = self._mqtt_sub
        self._mqtt_sub = None
        had_local = self._active_transport == "local"
        self._bus.unsubscribe(self._client_id)
        return mqtt_sub, had_local

    def connect(self, config: dict[str, Any]) -> dict[str, Any]:
        host = str(config.get("host") or DEFAULT_BROKER_HOST).strip()
        if not host:
            raise ValueError("请输入 Broker 地址。")
        try:
            port = int(config.get("port", DEFAULT_BROKER_PORT))
            if not 1 <= port <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("端口应为 1 到 65535 的整数。") from None
        username = str(config.get("username") or "")
        password = str(config.get("password") or "")
        if password and not username:
            raise ValueError("使用密码时请填写用户名。")
        transport = str(config.get("transport") or "mqtt").strip().lower()
        if transport not in VALID_TRANSPORTS:
            raise ValueError("传输方式仅支持 auto、local 或 mqtt。")
        sensor = resolve_sensor_key(config.get("sensor", self._sensor))

        if transport == "auto":
            active_transport = "mqtt" if probe_mqtt_broker(host, port) else "local"
        else:
            active_transport = transport

        with self._lock:
            old_mqtt, _ = self._stop_active_locked()
            self._session += 1
            session = self._session
            topic_changed = sensor != self._sensor
            self._sensor = sensor
            self._topic = TYPE_TO_TOPIC[sensor]
            if topic_changed:
                self._reset_data_locked()
            self._host = host
            self._port = port
            self._transport = transport
            self._active_transport = active_transport
            self._error = None

        if old_mqtt is not None:
            old_mqtt.stop()

        if active_transport == "local":
            topic = self._topic

            def on_local_message(msg_topic: str, payload: bytes) -> None:
                try:
                    reading = parse_message(msg_topic, payload)
                except MessageError as exc:
                    self._on_error(session, str(exc))
                    return
                self._on_reading(session, reading)

            with self._lock:
                if session != self._session:
                    return self.snapshot()
                self._bus.subscribe(self._client_id, topic, on_local_message)
                self._connected = True
                self._state = "connected"
                self._status_text = f"已订阅 {topic}"
                self._switch_trace = f"已接入本机联调总线 → 当前仅订阅 {topic}"
            self._emit_state()
        else:
            with self._lock:
                topic = self._topic
                self._connected = True
                self._state = "connecting"
                self._status_text = "正在连接外部 Broker…"
                self._switch_trace = f"正在连接外部 Broker → 目标主题 {topic}"
                mqtt_sub = Subscriber(
                    topic,
                    host,
                    port,
                    username,
                    password,
                    on_status=lambda state, detail: self._on_status(session, state, detail),
                    on_error=lambda err: self._on_error(session, err),
                    on_reading=lambda row: self._on_reading(session, row),
                )
                self._mqtt_sub = mqtt_sub
            self._emit_state()
            mqtt_sub.start()

        return self.snapshot()

    def disconnect(self) -> dict[str, Any]:
        with self._lock:
            self._session += 1
            old_mqtt, _ = self._stop_active_locked()
            self._connected = False
            self._state = "disconnected"
            self._active_transport = None
            self._status_text = "已断开"
            self._switch_trace = f"已断开连接 · 下次连接将订阅 {self._topic}"
        if old_mqtt is not None:
            old_mqtt.stop()
        self._emit_state()
        return self.snapshot()

    def switch(self, raw_sensor: Any) -> dict[str, Any]:
        new_sensor = resolve_sensor_key(raw_sensor)
        new_topic = TYPE_TO_TOPIC[new_sensor]
        mqtt_to_switch: Subscriber | None = None
        with self._lock:
            old_topic = self._topic
            self._sensor = new_sensor
            self._topic = new_topic
            self._reset_data_locked()
            self._error = None
            if self._connected and self._active_transport == "local":
                session = self._session

                def on_local_message(msg_topic: str, payload: bytes) -> None:
                    try:
                        reading = parse_message(msg_topic, payload)
                    except MessageError as exc:
                        self._on_error(session, str(exc))
                        return
                    self._on_reading(session, reading)

                self._bus.subscribe(self._client_id, new_topic, on_local_message)
                self._state = "connected"
                self._status_text = f"已订阅 {new_topic}"
                if old_topic != new_topic:
                    self._switch_trace = f"已退订 {old_topic} → 当前仅订阅 {new_topic}"
                else:
                    self._switch_trace = f"保持订阅 {new_topic}（列表已重置）"
            elif self._connected and self._active_transport == "mqtt":
                mqtt_to_switch = self._mqtt_sub
                if old_topic != new_topic:
                    self._switch_trace = f"正在退订 {old_topic} → 切换至 {new_topic}"
                else:
                    self._switch_trace = f"保持订阅 {new_topic}（列表已重置）"
            else:
                if old_topic != new_topic:
                    self._switch_trace = f"主题已切换为 {new_topic}（点击连接后开始接收）"
                else:
                    self._switch_trace = f"当前选中主题：{new_topic}（尚未连接）"
        if mqtt_to_switch is not None:
            mqtt_to_switch.switch(new_topic)
        self._emit_state()
        return self.snapshot()

    def clear(self) -> dict[str, Any]:
        with self._lock:
            self._reset_data_locked()
            self._error = None
        self._emit_state()
        return self.snapshot()

    def close(self) -> None:
        with self._lock:
            self._session += 1
            old_mqtt, _ = self._stop_active_locked()
        if old_mqtt is not None:
            old_mqtt.stop()

    def _on_status(self, session: int, state: str, detail: str) -> None:
        with self._lock:
            if session != self._session:
                return
            self._state = state
            self._status_text = detail
            if state == "connected":
                self._error = None
                self._switch_trace = f"外部 MQTT Broker 已确认 → 当前仅订阅 {self._topic}"
        self._emit_state()

    def _on_error(self, session: int, message: str) -> None:
        with self._lock:
            if session != self._session:
                return
            self._error = message
        self._emit_state()

    def _on_reading(self, session: int, row: Any) -> None:
        with self._lock:
            if session != self._session or not self._connected:
                return
            # 切换主题瞬间可能仍有上一主题的消息留在网络回调里，必须严格过滤。
            if row.type != self._sensor:
                return
            self._count += 1
            value = float(row.value)
            self._sum += value
            self._min = value if self._min is None else min(self._min, value)
            self._max = value if self._max is None else max(self._max, value)
            display_time = row.timestamp.replace("T", " ")
            item = {
                "seq": self._count,
                "timestamp": row.timestamp,
                "display_time": display_time,
                "topic": self._topic,
                "sensor": row.type,
                "label": NAMES[row.type],
                "value": value,
                "unit": row.unit,
                "received_at": _now_time(),
            }
            self._latest = item
            self._messages.insert(0, item)
            if len(self._messages) > MAX_MESSAGES:
                del self._messages[MAX_MESSAGES:]
            self._series.append({
                "seq": item["seq"],
                "display_time": display_time,
                "value": value,
                "unit": row.unit,
            })
            if len(self._series) > MAX_SERIES:
                del self._series[0]
            stats = self._stats_dict()
            count = self._count
            topic = self._topic
        self._hub.publish("subscriber_reading", {
            "item": item,
            "count": count,
            "stats": stats,
            "topic": topic,
        })


class TelemetryWebApp:
    """聚合本机总线、发布端管理器、订阅端管理器与 SSE 广播中心。"""

    def __init__(self) -> None:
        self.hub = EventHub()
        self.bus = LocalTopicBus()
        self.publisher = WebPublisherManager(self.hub, self.bus)
        self.subscriber = WebSubscriberManager(self.hub, self.bus)

    def meta(self) -> dict[str, Any]:
        broker_online = probe_mqtt_broker(DEFAULT_BROKER_HOST, DEFAULT_BROKER_PORT)
        return {
            "project_name": "区域气象数据发布与实时订阅系统",
            "default_broker_host": DEFAULT_BROKER_HOST,
            "default_broker_port": DEFAULT_BROKER_PORT,
            "broker_online": broker_online,
            "sample_time": pub_mod.SAMPLE_TIME,
            "data_dir": inspect_data_dir(pub_mod.DATA_DIR),
            "channels": CHANNEL_META,
            "modes": MODE_ITEMS,
        }

    def state_snapshot(self) -> dict[str, Any]:
        return {
            "meta": self.meta(),
            "publisher": self.publisher.snapshot(),
            "subscriber": self.subscriber.snapshot(),
        }

    def close(self) -> None:
        self.publisher.close()
        self.subscriber.close()


def _make_handler(app: TelemetryWebApp) -> type[BaseHTTPRequestHandler]:
    class TelemetryHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # 保持控制台输出清爽，仅在需要排错时查看错误响应。
            return

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", data)

        def _send_file(self, path: Path) -> None:
            if not path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "页面或资源不存在"})
                return
            mime, _ = mimetypes.guess_type(str(path))
            if not mime:
                mime = "application/octet-stream"
            elif mime.startswith("text/") or mime in ("application/javascript", "application/json"):
                if "charset" not in mime:
                    mime = f"{mime}; charset=utf-8"
            self._send_bytes(HTTPStatus.OK, mime, path.read_bytes())

        def _read_json_body(self) -> dict[str, Any]:
            length_header = self.headers.get("Content-Length")
            if not length_header:
                return {}
            try:
                length = int(length_header)
            except ValueError:
                raise ValueError("请求体长度无效。") from None
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"请求 JSON 格式有误：{exc}") from None
            if not isinstance(data, dict):
                raise ValueError("请求 JSON 必须是对象。")
            return data

        def _handle_sse(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            queue = app.hub.register()
            try:
                init_payload = json.dumps(app.state_snapshot(), ensure_ascii=False)
                self.wfile.write(f"event: snapshot\ndata: {init_payload}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        event_type, data = queue.get(timeout=12.0)
                        payload = json.dumps(data, ensure_ascii=False)
                        chunk = f"event: {event_type}\ndata: {payload}\n\n".encode("utf-8")
                    except Empty:
                        chunk = b": heartbeat\n\n"
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                app.hub.unregister(queue)

        def do_GET(self) -> None:  # noqa: N802
            route = urlparse(self.path).path
            if route in ("/", "/index.html"):
                return self._send_file(WEB_DIR / "index.html")
            if route in ("/publisher", "/publisher/", "/publisher.html"):
                return self._send_file(WEB_DIR / "publisher.html")
            if route in ("/subscriber", "/subscriber/", "/subscriber.html"):
                return self._send_file(WEB_DIR / "subscriber.html")
            if route.startswith("/assets/"):
                rel = route[len("/assets/"):]
                candidate = (ASSETS_DIR / rel).resolve()
                try:
                    candidate.relative_to(ASSETS_DIR.resolve())
                except ValueError:
                    return self._send_json(HTTPStatus.FORBIDDEN, {"error": "禁止访问"})
                return self._send_file(candidate)
            if route == "/api/meta":
                return self._send_json(HTTPStatus.OK, app.meta())
            if route == "/api/state":
                return self._send_json(HTTPStatus.OK, app.state_snapshot())
            if route == "/api/events":
                return self._handle_sse()
            if route == "/favicon.ico":
                return self._send_bytes(HTTPStatus.NO_CONTENT, "image/x-icon", b"")
            return self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到对应接口"})

        def do_POST(self) -> None:  # noqa: N802
            route = urlparse(self.path).path
            try:
                body = self._read_json_body()
                # Never use local accounts for remote HTTP clients or cross-origin requests.
                authority = self.headers.get("Host", "")
                origin = self.headers.get("Origin")
                if origin and origin != f"http://{authority}":
                    return self._send_json(HTTPStatus.FORBIDDEN, {"error": "不允许跨站操作"})
                roles = {"/api/publisher/start": "publisher", "/api/subscriber/connect": "reader",
                         "/api/subscriber/test": "reader"}
                if (route in roles and self.client_address[0] == "127.0.0.1"
                        and authority in (f"127.0.0.1:{self.server.server_port}",
                                          f"localhost:{self.server.server_port}")
                        and body.get("transport") != "local"):
                    body["username"], body["password"] = local_account(
                        str(body.get("host") or DEFAULT_BROKER_HOST).strip(),
                        int(body.get("port", DEFAULT_BROKER_PORT)),
                        str(body.get("username") or ""), str(body.get("password") or ""),
                        roles[route],
                    )
                if route == "/api/publisher/start":
                    return self._send_json(HTTPStatus.OK, {"publisher": app.publisher.start(body)})
                if route == "/api/publisher/stop":
                    return self._send_json(HTTPStatus.OK, {"publisher": app.publisher.stop()})
                if route == "/api/subscriber/test":
                    check_subscriber_connection(body)
                    return self._send_json(HTTPStatus.OK, {"connected": True})
                if route == "/api/subscriber/connect":
                    return self._send_json(HTTPStatus.OK, {"subscriber": app.subscriber.connect(body)})
                if route == "/api/subscriber/disconnect":
                    return self._send_json(HTTPStatus.OK, {"subscriber": app.subscriber.disconnect()})
                if route == "/api/subscriber/switch":
                    return self._send_json(HTTPStatus.OK, {"subscriber": app.subscriber.switch(body.get("sensor") or body.get("topic"))})
                if route == "/api/subscriber/clear":
                    return self._send_json(HTTPStatus.OK, {"subscriber": app.subscriber.clear()})
                return self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到对应接口"})
            except ValueError as exc:
                return self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"操作失败：{exc}"})

    return TelemetryHandler


class TelemetryHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows SO_REUSEADDR can route new requests to an older server.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self) -> None:
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, server_address: tuple[str, int], app: TelemetryWebApp) -> None:
        self.app = app
        super().__init__(server_address, _make_handler(app))

    def server_close(self) -> None:
        self.app.close()
        super().server_close()


def create_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> TelemetryHTTPServer:
    app = TelemetryWebApp()
    return TelemetryHTTPServer((host, port), app)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动物联网气象数据发布端与订阅端本机 Web 服务")
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口（默认 8765）")
    parser.add_argument("--open", action="store_true", help="启动后自动在默认浏览器打开网页")
    args = parser.parse_args(argv)

    try:
        server = create_server(args.host, args.port)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) in (10048, 10013):
            print(f"无法监听 {args.host}:{args.port}，端口已占用或被系统保留。"
                  "请先关闭旧服务，或用 --port 指定其他端口。", file=sys.stderr)
            return 1
        raise
    bound_host, bound_port = server.server_address
    url = f"http://{bound_host}:{bound_port}"
    print(f"本机联调总览页：{url}/", flush=True)
    print(f"发布端独立页面：{url}/publisher", flush=True)
    print(f"订阅端独立页面：{url}/subscriber", flush=True)
    if args.open:
        webbrowser.open(f"{url}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭 Web 服务…", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
