"""C：溫度預測、真實值對照與 MAE 計算。"""

from __future__ import annotations

from datetime import datetime, timedelta
import math
from typing import Any

from .storage import ReadingStore, normalize_timestamp


METHOD_PREVIOUS_DAY = "previous_day"
METHOD_HOURLY = "hourly"
METHOD_DAILY = "daily"
METHOD_LABELS = {
    METHOD_PREVIOUS_DAY: "前一天同一時刻溫度",
    METHOD_DAILY: "24 小时加权预测",
    METHOD_HOURLY: "1 小时滚动预测",
}
FORECAST_UNIT = "℃"


def _predict(history, target, method):
    """Only use measurements available at the forecast origin."""
    day = timedelta(days=1)
    yesterday = history.get(target - day)
    if method == METHOD_PREVIOUS_DAY:
        return yesterday
    if method == METHOD_DAILY:
        older = [history[target - i * day] for i in (2, 3) if target - i * day in history]
        if yesterday is None or not older:
            return yesterday
        return 0.5 * (yesterday + math.fsum(older) / len(older))

    origin = target - timedelta(hours=1)
    if origin not in history:
        return yesterday
    # Estimate the usual change during this hour from complete past pairs.
    changes = []
    for i in range(1, 8):
        a, b = origin - i * day, target - i * day
        if a in history and b in history:
            changes.append(history[b] - history[a])
    # Shrink the adjustment towards zero when history is sparse.
    return history[origin] + math.fsum(changes) / (len(changes) + 2)


def error_metrics(points):
    """Return MAE, RMSE and R² for a nonempty set of aligned predictions."""
    n = len(points)
    mean = math.fsum(p["actual"] for p in points) / n
    total = math.fsum((p["actual"] - mean) ** 2 for p in points)
    residual = math.fsum(p["absolute_error"] ** 2 for p in points)
    return {
        "mae": math.fsum(p["absolute_error"] for p in points) / n,
        "rmse": math.sqrt(residual / n),
        "r2": 1 - residual / total if total else None,
    }


def forecast_temperature(
    store: ReadingStore,
    start: str | datetime,
    end: str | datetime,
    *,
    method: str = METHOD_PREVIOUS_DAY,
    min_valid_points: int = 1,
) -> dict[str, Any]:
    """以較早的溫度預測後續檢驗時段，回傳 B 介面可用的預測對照。

    檢驗時段是 ``[start, end)``。默认保留前日基线。daily 提前 24 小时预测，
    hourly 提前 1 小时滚动预测，缺少整点偏移参考时回退到前日同期。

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
    lookback = {METHOD_HOURLY: timedelta(days=7, hours=1),
                METHOD_DAILY: 3 * one_day, METHOD_PREVIOUS_DAY: one_day}
    reference_start = start_time - lookback[method]
    reference_end = end_time - (timedelta(hours=1) if method == METHOD_HOURLY else one_day)
    reference_rows = store.query(
        "temperature", start=reference_start, end=reference_end
    )
    references = {datetime.fromisoformat(row["timestamp"]): float(row["value"]) for row in reference_rows}

    points: list[dict[str, str | float]] = []
    missing_reference = 0
    for row in actual_rows:
        measured_at = datetime.fromisoformat(str(row["timestamp"]))
        predicted = _predict(references, measured_at, method)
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
    metrics = {"mae": None, "rmse": None, "r2": None}
    if not actual_rows:
        status = "no_data"
        message = "該時間範圍內暫無溫度資料。"
    elif valid_points < min_valid_points:
        status = "insufficient_data"
        message = (
            f"有效比較點數不足：需要至少 {min_valid_points} 點，"
            f"目前只有 {valid_points} 點；缺少对应的历史参考温度。"
        )
    else:
        status = "ok"
        metrics = error_metrics(points)
        mae = metrics["mae"]
        message = f"共 {valid_points} 個有效比較點，MAE 為 {mae:.4f} ℃。"

    return {
        "status": status,
        "message": message,
        "points": points,
        **metrics,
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
