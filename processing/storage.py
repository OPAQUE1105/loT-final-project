"""C：SQLite 入庫、去重與歷史查詢。"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from pathlib import Path
import sqlite3
from typing import Any, Iterable


SENSOR_TYPES = ("temperature", "humidity", "pressure")
UNITS = {"temperature": "℃", "humidity": "%RH", "pressure": "hPa"}
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "runtime" / "readings.db"


class StorageError(RuntimeError):
    """資料庫無法開啟或操作失敗。"""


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


class ReadingStore:
    """SQLite 讀數倉庫，依「資料類型＋測量時間」去重。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(DEFAULT_DB_PATH if db_path is None else db_path).expanduser().resolve()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.db_path, timeout=5.0)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout = 5000")
            return connection
        except (OSError, sqlite3.Error) as error:
            raise StorageError(f"無法開啟資料庫 {self.db_path}：{error}") from error

    def _initialize(self) -> None:
        schema = """
            CREATE TABLE IF NOT EXISTS readings (
                "type" TEXT NOT NULL CHECK ("type" IN ('temperature', 'humidity', 'pressure')),
                "timestamp" TEXT NOT NULL,
                "value" REAL NOT NULL,
                PRIMARY KEY ("type", "timestamp")
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS idx_readings_timestamp ON readings("timestamp");
        """
        try:
            with closing(self._connect()) as connection, connection:
                connection.executescript(schema)
        except sqlite3.Error as error:
            raise StorageError(f"無法初始化資料庫 {self.db_path}：{error}") from error

    def save(self, timestamp: str | datetime, sensor_type: str, value: Any) -> bool:
        """寫入一筆讀數；新增成功回傳 True，重複的類型與時間回傳 False。"""
        return self.save_reading(Reading(timestamp=timestamp, type=sensor_type, value=value))

    def save_reading(self, reading: Reading) -> bool:
        """寫入 Reading；新增成功回傳 True，重複的類型與時間回傳 False。"""
        if not isinstance(reading, Reading):
            raise TypeError("save_reading() 需要 Reading 物件。")
        try:
            with closing(self._connect()) as connection, connection:
                cursor = connection.execute(
                    'INSERT OR IGNORE INTO readings ("timestamp", "type", "value") VALUES (?, ?, ?)',
                    (reading.timestamp, reading.type, reading.value),
                )
                return cursor.rowcount == 1
        except sqlite3.Error as error:
            raise StorageError(f"寫入資料庫失敗：{error}") from error

    def save_many(self, readings: Iterable[Reading]) -> int:
        """在同一交易寫入多筆 Reading，回傳實際新增的筆數。"""
        items = list(readings)
        if any(not isinstance(reading, Reading) for reading in items):
            raise TypeError("save_many() 的每個項目都必須是 Reading。")
        inserted = 0
        try:
            with closing(self._connect()) as connection, connection:
                for reading in items:
                    cursor = connection.execute(
                        'INSERT OR IGNORE INTO readings ("timestamp", "type", "value") VALUES (?, ?, ?)',
                        (reading.timestamp, reading.type, reading.value),
                    )
                    inserted += cursor.rowcount
        except sqlite3.Error as error:
            raise StorageError(f"寫入資料庫失敗：{error}") from error
        return inserted

    def query(
        self,
        sensor_type: str,
        start: str | datetime | None = None,
        end: str | datetime | None = None,
    ) -> list[dict[str, str | float]]:
        """依類型查歷史，回傳按時間升序的欄位；含 start、不含 end。"""
        sensor_type = validate_sensor_type(sensor_type)
        conditions = ['"type" = ?']
        parameters: list[str] = [sensor_type]
        if start is not None:
            conditions.append('"timestamp" >= ?')
            parameters.append(normalize_timestamp(start))
        if end is not None:
            conditions.append('"timestamp" < ?')
            parameters.append(normalize_timestamp(end))
        sql = (
            'SELECT "timestamp", "type", "value" FROM readings WHERE '
            + " AND ".join(conditions)
            + ' ORDER BY "timestamp" ASC'
        )
        try:
            with closing(self._connect()) as connection:
                rows = connection.execute(sql, parameters).fetchall()
        except sqlite3.Error as error:
            raise StorageError(f"查詢資料庫失敗：{error}") from error
        return [
            {"timestamp": row["timestamp"], "type": row["type"], "value": row["value"]}
            for row in rows
        ]

    def latest(self, sensor_type: str) -> dict[str, str | float] | None:
        """回傳某類型最新的一筆讀數；沒有資料時回傳 None。"""
        sensor_type = validate_sensor_type(sensor_type)
        sql = (
            'SELECT "timestamp", "type", "value" FROM readings '
            'WHERE "type" = ? ORDER BY "timestamp" DESC LIMIT 1'
        )
        try:
            with closing(self._connect()) as connection:
                row = connection.execute(sql, (sensor_type,)).fetchone()
        except sqlite3.Error as error:
            raise StorageError(f"查詢資料庫失敗：{error}") from error
        if row is None:
            return None
        return {"timestamp": row["timestamp"], "type": row["type"], "value": row["value"]}

    def latest_by_type(self) -> dict[str, dict[str, str | float] | None]:
        """回傳三類資料各自最新的一筆，供介面顯示最近讀數。"""
        return {sensor_type: self.latest(sensor_type) for sensor_type in SENSOR_TYPES}

    def count(self, sensor_type: str | None = None) -> int:
        """回傳總筆數，或指定類型的筆數。"""
        sql = 'SELECT COUNT(*) FROM readings'
        parameters: tuple[str, ...] = ()
        if sensor_type is not None:
            sensor_type = validate_sensor_type(sensor_type)
            sql += ' WHERE "type" = ?'
            parameters = (sensor_type,)
        try:
            with closing(self._connect()) as connection:
                return int(connection.execute(sql, parameters).fetchone()[0])
        except sqlite3.Error as error:
            raise StorageError(f"查詢資料庫失敗：{error}") from error
