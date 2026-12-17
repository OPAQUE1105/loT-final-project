"""C：連接 Broker、訂閱三類資料並解析、保存讀數。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable
from uuid import uuid4

from .storage import (
    DEFAULT_DB_PATH,
    UNITS,
    Reading,
    ReadingStore,
    StorageError,
)


TOPIC_TO_TYPE = {
    "iot/temperature": "temperature",
    "iot/humidity": "humidity",
    "iot/pressure": "pressure",
}
TYPE_TO_TOPIC = {sensor_type: topic for topic, sensor_type in TOPIC_TO_TYPE.items()}
DEFAULT_TOPICS = tuple(TOPIC_TO_TYPE)
SUBSCRIBE_QOS = 1

STATE_DISCONNECTED = "disconnected"
STATE_CONNECTING = "connecting"
STATE_CONNECTED = "connected"
STATE_RECONNECTING = "reconnecting"
STATE_ERROR = "error"


class MessageError(ValueError):
    """MQTT 主題、訊息格式或讀數無效。"""


class ReceiverError(RuntimeError):
    """MQTT 接收器無法啟動或停止。"""


def parse_message(topic: str, payload: bytes | bytearray | str) -> Reading:
    """解析一則單筆讀數訊息；無效訊息會拋出 MessageError。"""
    sensor_type = TOPIC_TO_TYPE.get(topic)
    if sensor_type is None:
        raise MessageError(f"不支援的 MQTT 主題：{topic!r}。")
    if isinstance(payload, (bytes, bytearray)):
        try:
            text = bytes(payload).decode("utf-8")
        except UnicodeDecodeError as error:
            raise MessageError("訊息內容不是有效的 UTF-8。") from error
    elif isinstance(payload, str):
        text = payload
    else:
        raise MessageError("訊息內容應為 UTF-8 文字或位元組。")
    try:
        records = json.loads(text)
    except (json.JSONDecodeError, ValueError) as error:
        raise MessageError(f"訊息不是有效的 JSON：{error}") from error
    if not isinstance(records, dict):
        raise MessageError("訊息應為一個 JSON 物件。")
    if len(records) != 1:
        raise MessageError("每則訊息應只包含一筆讀數。")
    timestamp, value = next(iter(records.items()))
    if isinstance(value, (dict, list)):
        raise MessageError("讀數應為數字或數字字串。")
    try:
        return Reading(timestamp=timestamp, type=sensor_type, value=value)
    except (TypeError, ValueError) as error:
        raise MessageError(str(error)) from error


class MQTTReceiver:
    """非阻塞接收器：網路回呼在 MQTT 執行緒觸發，介面應自行排回主執行緒。"""

    def __init__(
        self,
        store: ReadingStore,
        host: str = "127.0.0.1",
        port: int = 1883,
        client_id: str | None = None,
        username: str = "",
        password: str = "",
        keepalive: int = 60,
        on_reading: Callable[[dict[str, str | float]], None] | None = None,
        on_status: Callable[[str, str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        if not isinstance(store, ReadingStore):
            raise TypeError("store 應為 ReadingStore。")
        host = host.strip()
        if not host:
            raise ValueError("請填寫 Broker 地址。")
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("Broker 端口應為 1 到 65535 的整數。")
        if isinstance(keepalive, bool) or not isinstance(keepalive, int) or keepalive <= 0:
            raise ValueError("keepalive 應為正整數。")
        if password and not username:
            raise ValueError("填寫密碼時也請填寫使用者名稱。")
        self.store = store
        self.host = host
        self.port = port
        self.client_id = client_id or f"iot-processor-{uuid4().hex[:12]}"
        self.username = username
        self.password = password
        self.keepalive = keepalive
        self.on_reading = on_reading
        self.on_status = on_status
        self.on_error = on_error
        self._client_factory = client_factory or self._default_client_factory
        self._lock = threading.RLock()
        self._client: Any | None = None
        self._state = STATE_DISCONNECTED
        self._state_detail = "尚未啟動。"
        self._last_error: str | None = None
        self._closing = False

    @staticmethod
    def _default_client_factory(client_id: str) -> Any:
        try:
            from paho.mqtt import client as mqtt
        except ImportError as error:
            raise ReceiverError(
                "缺少 paho-mqtt，請執行 pip install -r requirements.txt。"
            ) from error
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
            reconnect_on_failure=True,
        )
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        return client

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def state_detail(self) -> str:
        with self._lock:
            return self._state_detail

    @property
    def last_error(self) -> str | None:
        with self._lock:
            return self._last_error

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._client is not None

    def _set_state(self, state: str, detail: str) -> None:
        with self._lock:
            if state == self._state and detail == self._state_detail:
                return
            self._state = state
            self._state_detail = detail
            callback = self.on_status
        if callback is not None:
            try:
                callback(state, detail)
            except Exception:  # noqa: BLE001 - 介面回呼不可中斷網路執行緒
                import logging

                logging.getLogger(__name__).exception("on_status 回呼失敗")

    def _report_error(self, message: str) -> None:
        with self._lock:
            self._last_error = message
            callback = self.on_error
        if callback is not None:
            try:
                callback(message)
            except Exception:  # noqa: BLE001 - 介面回呼不可中斷網路執行緒
                import logging

                logging.getLogger(__name__).exception("on_error 回呼失敗")

    def _emit_reading(self, reading: Reading) -> None:
        callback = self.on_reading
        if callback is not None:
            try:
                callback(reading.as_dict())
            except Exception:  # noqa: BLE001 - 介面回呼不可中斷網路執行緒
                import logging

                logging.getLogger(__name__).exception("on_reading 回呼失敗")

    def start(self) -> bool:
        """在背景執行緒啟動接收；已在執行時不做任何事並回傳 False。"""
        with self._lock:
            if self._client is not None:
                return False
            self._closing = False
            self._last_error = None
        try:
            client = self._client_factory(self.client_id)
        except Exception as error:
            message = f"無法建立 MQTT 用戶端：{error}"
            self._set_state(STATE_ERROR, message)
            self._report_error(message)
            if isinstance(error, ReceiverError):
                raise
            raise ReceiverError(message) from error
        try:
            client.on_connect = self._on_connect
            client.on_connect_fail = self._on_connect_fail
            client.on_subscribe = self._on_subscribe
            client.on_message = self._on_message
            client.on_disconnect = self._on_disconnect
            if self.username:
                client.username_pw_set(self.username, self.password or None)
            client.connect_async(self.host, self.port, keepalive=self.keepalive)
            with self._lock:
                self._client = client
            self._set_state(STATE_CONNECTING, f"正在連線 {self.host}:{self.port}…")
            client.loop_start()
        except Exception as error:
            with self._lock:
                if self._client is client:
                    self._client = None
            message = f"無法啟動 MQTT 接收：{error}"
            self._set_state(STATE_ERROR, message)
            self._report_error(message)
            raise ReceiverError(message) from error
        return True

    def stop(self) -> bool:
        """中斷連線並停止背景執行緒；未執行時回傳 False。"""
        with self._lock:
            client = self._client
            if client is None:
                return False
            self._closing = True
        try:
            try:
                client.disconnect()
            except Exception as error:  # noqa: BLE001 - 仍需停止背景執行緒
                self._report_error(f"中斷 MQTT 連線時發生錯誤：{error}")
            finally:
                try:
                    client.loop_stop()
                except Exception as error:  # noqa: BLE001 - 仍需重設狀態
                    self._report_error(f"停止 MQTT 執行緒時發生錯誤：{error}")
        finally:
            with self._lock:
                if self._client is client:
                    self._client = None
                self._closing = False
            self._set_state(STATE_DISCONNECTED, "已停止接收。")
        return True

    def _on_connect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        if reason_code.is_failure:
            message = f"Broker 拒絕連線：{reason_code}"
            self._set_state(STATE_ERROR, message)
            self._report_error(message)
            return
        try:
            result, _message_id = client.subscribe(
                [(topic, SUBSCRIBE_QOS) for topic in DEFAULT_TOPICS]
            )
            if result != 0:
                raise ReceiverError(f"訂閱請求失敗，錯誤碼 {result}")
        except Exception as error:  # noqa: BLE001 - 回報到介面而非結束網路執行緒
            message = f"無法訂閱 MQTT 主題：{error}"
            self._set_state(STATE_ERROR, message)
            self._report_error(message)
            return
        self._set_state(
            STATE_CONNECTING,
            f"已連上 {self.host}:{self.port}，正在等待 Broker 確認訂閱…",
        )

    def _on_connect_fail(self, client: Any, userdata: Any) -> None:
        message = (
            f"無法連線 {self.host}:{self.port}，請檢查 Broker、地址和端口；"
            "背景執行緒會繼續嘗試重連。"
        )
        self._set_state(STATE_RECONNECTING, message)
        self._report_error(message)

    def _on_subscribe(
        self,
        client: Any,
        userdata: Any,
        message_id: int,
        reason_code_list: list[Any],
        properties: Any,
    ) -> None:
        failed = [
            str(reason_code)
            for reason_code in reason_code_list
            if getattr(reason_code, "is_failure", False)
        ]
        if failed:
            message = f"Broker 拒絕部分主題訂閱：{'、'.join(failed)}"
            self._set_state(STATE_ERROR, message)
            self._report_error(message)
            return
        self._set_state(
            STATE_CONNECTED,
            f"已連線 {self.host}:{self.port}，已訂閱 {len(DEFAULT_TOPICS)} 個主題。",
        )

    def _on_message(self, client: Any, userdata: Any, message: Any) -> None:
        """保存有效讀數；on_reading 對每則有效訊息觸發，重複回放不會重複入庫。"""
        try:
            reading = parse_message(message.topic, message.payload)
            self.store.save_reading(reading)
        except MessageError as error:
            self._report_error(f"忽略 {message.topic} 的無效訊息：{error}")
            return
        except StorageError as error:
            self._report_error(f"保存 {message.topic} 讀數失敗：{error}")
            return
        except Exception as error:  # noqa: BLE001 - 網路回呼不可中斷執行緒
            self._report_error(f"處理 {message.topic} 訊息時發生錯誤：{error}")
            return
        self._emit_reading(reading)

    def _on_disconnect(
        self,
        client: Any,
        userdata: Any,
        disconnect_flags: Any,
        reason_code: Any,
        properties: Any,
    ) -> None:
        with self._lock:
            closing = self._closing
        if closing:
            self._set_state(STATE_DISCONNECTED, "已停止接收。")
        elif reason_code.is_failure:
            self._set_state(STATE_RECONNECTING, "MQTT 連線中斷，正在自動重連…")
            self._report_error(f"MQTT 連線中斷：{reason_code}")
        else:
            self._set_state(STATE_DISCONNECTED, "MQTT 連線已關閉。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="接收並保存溫度、濕度與氣壓 MQTT 讀數")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="SQLite 資料庫檔案")
    parser.add_argument("--host", default="127.0.0.1", help="Broker 地址")
    parser.add_argument("--port", type=int, default=1883, help="Broker 端口")
    parser.add_argument("--username", default="", help="MQTT 使用者名稱")
    parser.add_argument("--password", default="", help="MQTT 密碼")
    args = parser.parse_args(argv)

    store = ReadingStore(args.db)

    def show_reading(reading: dict[str, str | float]) -> None:
        unit = UNITS[str(reading["type"])]
        print(f"{reading['timestamp']}  {reading['type']}  {reading['value']} {unit}", flush=True)

    receiver = MQTTReceiver(
        store,
        host=args.host,
        port=args.port,
        username=args.username,
        password=args.password,
        on_reading=show_reading,
        on_status=lambda state, detail: print(f"[{state}] {detail}", flush=True),
        on_error=lambda message: print(f"[錯誤] {message}", file=sys.stderr, flush=True),
    )
    print(f"資料庫：{store.db_path}", flush=True)
    try:
        receiver.start()
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n正在停止接收…", flush=True)
    finally:
        receiver.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
