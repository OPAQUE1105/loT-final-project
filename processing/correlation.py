"""C：溫濕度按同一測量時間配對與 Pearson 相關係數。"""

from __future__ import annotations

from datetime import datetime
import math
from typing import Any, Iterable

from .storage import ReadingStore, normalize_timestamp


def pearson_correlation(pairs: Iterable[tuple[float, float]]) -> float | None:
    """回傳成對數值的 Pearson 相關係數；少於兩對或變異數為零時回傳 None。"""
    values = [(float(first), float(second)) for first, second in pairs]
    if len(values) < 2:
        return None
    mean_first = math.fsum(first for first, _ in values) / len(values)
    mean_second = math.fsum(second for _, second in values) / len(values)
    covariance = math.fsum(
        (first - mean_first) * (second - mean_second)
        for first, second in values
    )
    variance_first = math.fsum(
        (first - mean_first) ** 2 for first, _ in values
    )
    variance_second = math.fsum(
        (second - mean_second) ** 2 for _, second in values
    )
    if variance_first == 0 or variance_second == 0:
        return None
    coefficient = covariance / math.sqrt(variance_first * variance_second)
    return max(-1.0, min(1.0, coefficient))


def analyze_correlation(
    store: ReadingStore,
    start: str | datetime | None = None,
    end: str | datetime | None = None,
    *,
    min_pairs: int = 2,
) -> dict[str, Any]:
    """配對同一測量時間的溫度與濕度，回傳散點資料、樣本數和相關係數。

    查詢區間是 ``[start, end)``；省略邊界代表不限制。只保留溫度和濕度
    都有讀數的時間點，缺少其中一類的時刻會跳過，並在 ``skipped`` 中
    分別記錄 ``temperature_only`` 與 ``humidity_only`` 的數量。

    ``status`` 為 ``ok``、``no_data``、``insufficient_data`` 或
    ``undefined``（有足夠配對但其中一類數值沒有變化，Pearson 相關係數
    無法定義）。``coefficient`` 是無單位的 Pearson r，範圍 -1 到 1。
    """
    if not isinstance(store, ReadingStore):
        raise TypeError("store 應為 ReadingStore。")
    if isinstance(min_pairs, bool) or not isinstance(min_pairs, int) or min_pairs < 2:
        raise ValueError("min_pairs 應為至少 2 的整數。")

    start_text = normalize_timestamp(start) if start is not None else None
    end_text = normalize_timestamp(end) if end is not None else None
    if start_text is not None and end_text is not None:
        if datetime.fromisoformat(start_text) >= datetime.fromisoformat(end_text):
            raise ValueError("查詢開始時間必須早於結束時間。")

    temperatures = {
        row["timestamp"]: float(row["value"])
        for row in store.query("temperature", start=start_text, end=end_text)
    }
    humidities = {
        row["timestamp"]: float(row["value"])
        for row in store.query("humidity", start=start_text, end=end_text)
    }
    matched_timestamps = sorted(temperatures.keys() & humidities.keys())
    points = [
        {
            "timestamp": timestamp,
            "temperature": temperatures[timestamp],
            "humidity": humidities[timestamp],
        }
        for timestamp in matched_timestamps
    ]
    sample_count = len(points)
    skipped = {
        "temperature_only": len(temperatures.keys() - humidities.keys()),
        "humidity_only": len(humidities.keys() - temperatures.keys()),
    }

    if sample_count == 0:
        status = "no_data"
        coefficient: float | None = None
        message = "該時間範圍內沒有同一時刻的溫度與濕度配對。"
    elif sample_count < min_pairs:
        status = "insufficient_data"
        coefficient = None
        message = f"有效配對樣本不足：需要至少 {min_pairs} 對，目前只有 {sample_count} 對。"
    else:
        coefficient = pearson_correlation(
            (point["temperature"], point["humidity"]) for point in points
        )
        if coefficient is None:
            status = "undefined"
            message = "樣本數足夠，但溫度或濕度沒有變化，無法計算 Pearson 相關係數。"
        else:
            status = "ok"
            message = (
                f"共 {sample_count} 對同一時刻的溫濕度資料，"
                f"Pearson 相關係數 r = {coefficient:.4f}。"
            )

    return {
        "status": status,
        "message": message,
        "coefficient": coefficient,
        "sample_count": sample_count,
        "points": points,
        "skipped": skipped,
        "min_pairs": min_pairs,
        "method": "pearson",
        "start": start_text,
        "end": end_text,
    }
