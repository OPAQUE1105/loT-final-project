"""传感器读数、主题映射和 MQTT 消息校验。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from math import isfinite
from typing import Any

SENSOR_TYPES = ("temperature", "humidity", "pressure")
UNITS = {"temperature": "℃", "humidity": "%RH", "pressure": "hPa"}
TOPIC_TO_TYPE = {
    "iot/temperature": "temperature",
    "iot/humidity": "humidity",
    "iot/pressure": "pressure",
}
TYPE_TO_TOPIC = {sensor_type: topic for topic, sensor_type in TOPIC_TO_TYPE.items()}
DEFAULT_TOPICS = tuple(TOPIC_TO_TYPE)


def validate_sensor_type(sensor_type: str) -> str:
    """確認資料類型是溫度、濕度或氣壓。"""
    if sensor_type not in SENSOR_TYPES:
        choices = "、".join(SENSOR_TYPES)
        raise ValueError(f"不支援的資料類型：{sensor_type!r}；可用值為 {choices}。")
    return sensor_type


def normalize_timestamp(value: str | datetime) -> str:
    """把測量時間正規化為不帶時區的 ISO 8601 字串。"""
    if isinstance(value, datetime):
        measured_at = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("測量時間不可為空。")
        try:
            measured_at = datetime.fromisoformat(text)
        except ValueError as error:
            raise ValueError(f"測量時間格式無效：{value!r}。") from error
    else:
        raise ValueError("測量時間應為 ISO 8601 字串或 datetime。")
    if measured_at.tzinfo is not None:
        raise ValueError("測量時間不應帶時區，請使用來源資料的本地時間。")
    return measured_at.isoformat()


def coerce_value(value: Any) -> float:
    """把數字字串或數值轉成有限浮點數。"""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"讀數不是有效數字：{value!r}。")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"讀數不是有效數字：{value!r}。") from None
    if not isfinite(number):
        raise ValueError(f"讀數不是有限數字：{value!r}。")
    return number


@dataclass(frozen=True)
class Reading:
    """一筆已正規化的感測讀數。"""

    timestamp: str
    type: str
    value: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "timestamp", normalize_timestamp(self.timestamp))
        object.__setattr__(self, "type", validate_sensor_type(self.type))
        object.__setattr__(self, "value", coerce_value(self.value))

    @property
    def unit(self) -> str:
        return UNITS[self.type]

    def as_dict(self) -> dict[str, str | float]:
        """回傳 B 的介面使用的欄位。"""
        return {"timestamp": self.timestamp, "type": self.type, "value": self.value}


class MessageError(ValueError):
    """MQTT 主題、訊息格式或讀數無效。"""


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
