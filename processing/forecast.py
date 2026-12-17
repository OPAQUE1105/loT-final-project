"""C：溫度預測、真實值對照與 MAE 計算。"""

from __future__ import annotations

from datetime import datetime, timedelta
import math
from typing import Any

from .storage import ReadingStore, normalize_timestamp


METHOD_PREVIOUS_DAY = "previous_day"
METHOD_LABELS = {METHOD_PREVIOUS_DAY: "前一天同一時刻溫度"}
FORECAST_UNIT = "℃"


def forecast_temperature(
    store: ReadingStore,
    start: str | datetime,
    end: str | datetime,
    *,
    method: str = METHOD_PREVIOUS_DAY,
    min_valid_points: int = 1,
) -> dict[str, Any]:
    """以較早的溫度預測後續檢驗時段，回傳 B 介面可用的預測對照。

    檢驗時段是 ``[start, end)``。目前支援前一天同一時刻的持續性基線：
    對每個檢驗時刻 t，預測值取實際量測的 t - 1 天溫度。這個參考值在 t
    之前已經觀測到，不會使用 t 或之後的資料。

    回傳字典的 ``status`` 是 ``ok``、``no_data`` 或 ``insufficient_data``。
    成功時 ``mae`` 為平均絕對誤差（單位 ℃），``points`` 每筆包含
    ``timestamp``、``actual``、``predicted`` 與 ``absolute_error``。
    """
    if not isinstance(store, ReadingStore):
        raise TypeError("store 應為 ReadingStore。")
    if method not in METHOD_LABELS:
        choices = "、".join(METHOD_LABELS)
        raise ValueError(f"不支援的預測方法：{method!r}；可用方法為 {choices}。")
    if isinstance(min_valid_points, bool) or not isinstance(min_valid_points, int) or min_valid_points < 1:
        raise ValueError("min_valid_points 應為至少 1 的整數。")

    start_text = normalize_timestamp(start)
    end_text = normalize_timestamp(end)
    start_time = datetime.fromisoformat(start_text)
    end_time = datetime.fromisoformat(end_text)
    if start_time >= end_time:
        raise ValueError("檢驗開始時間必須早於結束時間。")

    actual_rows = store.query("temperature", start=start_text, end=end_text)
    one_day = timedelta(days=1)
    reference_start = start_time - one_day
    reference_end = end_time - one_day
    reference_rows = store.query(
        "temperature", start=reference_start, end=reference_end
    )
    references = {row["timestamp"]: float(row["value"]) for row in reference_rows}

    points: list[dict[str, str | float]] = []
    missing_reference = 0
    for row in actual_rows:
        measured_at = datetime.fromisoformat(str(row["timestamp"]))
        reference_timestamp = (measured_at - one_day).isoformat()
        predicted = references.get(reference_timestamp)
        if predicted is None:
            missing_reference += 1
            continue
        actual = float(row["value"])
        points.append({
            "timestamp": row["timestamp"],
            "actual": actual,
            "predicted": predicted,
            "absolute_error": abs(actual - predicted),
        })

    valid_points = len(points)
    if not actual_rows:
        status = "no_data"
        mae: float | None = None
        message = "該時間範圍內暫無溫度資料。"
    elif valid_points < min_valid_points:
        status = "insufficient_data"
        mae = None
        message = (
            f"有效比較點數不足：需要至少 {min_valid_points} 點，"
            f"目前只有 {valid_points} 點；缺少前一天同一時刻的參考溫度。"
        )
    else:
        status = "ok"
        mae = math.fsum(float(point["absolute_error"]) for point in points) / valid_points
        message = f"共 {valid_points} 個有效比較點，MAE 為 {mae:.4f} ℃。"

    return {
        "status": status,
        "message": message,
        "points": points,
        "mae": mae,
        "unit": FORECAST_UNIT,
        "valid_points": valid_points,
        "actual_points": len(actual_rows),
        "missing_reference": missing_reference,
        "min_valid_points": min_valid_points,
        "method": method,
        "method_label": METHOD_LABELS[method],
        "analysis_start": start_text,
        "analysis_end": end_text,
        "reference_start": reference_start.isoformat(),
        "reference_end": reference_end.isoformat(),
    }
