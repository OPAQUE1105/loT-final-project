"""基于单一传感器的历史观测进行滚动回测和下一期预测。"""

from __future__ import annotations

from bisect import bisect_left
from datetime import datetime, timedelta
import math
from typing import Any

from .storage import UNITS, ReadingStore, normalize_timestamp


METHOD_PREVIOUS_DAY = "previous_day"
METHOD_HOURLY = "hourly"
METHOD_DAILY = "daily"
METHOD_ADAPTIVE = "adaptive"
METHOD_LABELS = {
    METHOD_ADAPTIVE: "自适应 1 小时滚动预测",
    METHOD_PREVIOUS_DAY: "前一天同一时刻读数",
    METHOD_DAILY: "24 小时加权预测",
    METHOD_HOURLY: "1 小时滚动预测",
}


def bound_prediction(sensor, value):
    if sensor == "humidity":
        return min(100.0, max(0.0, value))
    return value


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


def _adaptive_predictions(history, targets):
    """每天零点前用已观测的温差训练岭回归，预测下一小时的温差。"""
    import numpy as np

    hour = timedelta(hours=1)
    day = timedelta(days=1)
    times = sorted(history)
    lags = [hour * n for n in (1, 2, 3, 6, 12, 24)]

    def features(origin):
        now = history[origin]
        angle = math.tau * (origin.hour + origin.minute / 60) / 24
        sin, cos = math.sin(angle), math.cos(angle)
        trend = [now - history.get(origin - lag, now) for lag in lags]
        # 采样间隔不固定，短期均值只取起报时刻之前 40 分钟的观测。
        left = bisect_left(times, origin - timedelta(minutes=40))
        recent = times[left:bisect_left(times, origin)]
        deviation = now - math.fsum(history[t] for t in recent) / len(recent) if recent else 0
        return [1, sin, cos, math.sin(2 * angle), math.cos(2 * angle),
                deviation, *trend, trend[0] * sin, trend[0] * cos]

    # 以标签时间索引训练集，保证用于拟合的结果在起报前已知。
    labels = [t for t in times if t - hour in history]
    if not labels:
        return {}
    x = np.asarray([features(t - hour) for t in labels])
    y = np.asarray([history[t] - history[t - hour] for t in labels])
    penalty = 10 * np.eye(x.shape[1])
    predictions = {}
    last_day = None
    weights = None
    for target in targets:
        origin = target - hour
        if origin not in history:
            continue
        if last_day != origin.date():
            last_day = origin.date()
            midnight = datetime.combine(last_day, datetime.min.time())
            start = bisect_left(labels, midnight - 30 * day)
            stop = bisect_left(labels, midnight)
            if stop - start >= 72:
                train = x[start:stop]
                weights = np.linalg.solve(train.T @ train + penalty, train.T @ y[start:stop])
            else:
                weights = None
        if weights is not None:
            predictions[target] = history[origin] + float(weights @ features(origin))
    return predictions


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


def forecast_sensor(
    store: ReadingStore,
    sensor: str,
    start: str | datetime,
    end: str | datetime,
    *,
    method: str = METHOD_PREVIOUS_DAY,
    min_valid_points: int = 1,
) -> dict[str, Any]:
    """以較早的觀測值預測後續檢驗時段，回傳 B 介面可用的預測對照。

    檢驗時段是 ``[start, end)``。默认保留前日基线。daily 提前 24 小时预测，
    adaptive 使用过去 30 天的日周期和短期趋势，样本不足时使用 hourly。
    hourly 提前 1 小时滚动预测，缺少整点偏移参考时回退到前日同期。

    回傳字典的 ``status`` 是 ``ok``、``no_data`` 或 ``insufficient_data``。
    成功時 ``mae`` 為平均絕對誤差（单位随传感器变化），``points`` 每筆包含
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

    one_day = timedelta(days=1)
    # 30 天训练窗口 + 不足一天的对齐余量 + 24 小时特征及起报偏移。
    lookback = {METHOD_ADAPTIVE: timedelta(days=32, hours=2),
                METHOD_HOURLY: timedelta(days=7, hours=1),
                METHOD_DAILY: 3 * one_day, METHOD_PREVIOUS_DAY: one_day}
    reference_start = start_time - lookback[method]
    horizon = timedelta(hours=1) if method in (METHOD_HOURLY, METHOD_ADAPTIVE) else one_day
    reference_end = end_time - horizon
    # One consistent SQLite snapshot, even while new MQTT readings are arriving.
    rows = store.query(sensor, start=reference_start, end=end_text)
    actual_rows = [row for row in rows if row["timestamp"] >= start_text]
    references = {datetime.fromisoformat(row["timestamp"]): float(row["value"]) for row in rows}

    adaptive = {}
    forward = None
    if actual_rows:
        targets = [datetime.fromisoformat(row["timestamp"]) for row in actual_rows]
        origin = targets[-1]
        target = origin + horizon
        if method == METHOD_ADAPTIVE:
            adaptive = _adaptive_predictions(references, [*targets, target])
        value = adaptive.get(target)
        model = method
        if value is None:
            value = _predict(references, target, method)
            if method == METHOD_ADAPTIVE:
                model = METHOD_HOURLY
        value = bound_prediction(sensor, value)
        forward = {"origin": origin.isoformat(), "timestamp": target.isoformat(),
                   "predicted": value, "method": model}

    points: list[dict[str, str | float]] = []
    missing_reference = 0
    for row in actual_rows:
        measured_at = datetime.fromisoformat(str(row["timestamp"]))
        predicted = adaptive.get(measured_at)
        if predicted is None:
            predicted = _predict(references, measured_at, method)
        if predicted is None:
            missing_reference += 1
            continue
        predicted = bound_prediction(sensor, predicted)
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
        message = "该时间范围内暂无读数。"
    elif valid_points < min_valid_points:
        status = "insufficient_data"
        message = (
            f"有效比較點數不足：需要至少 {min_valid_points} 點，"
            f"目前只有 {valid_points} 點；缺少对应的历史参考读数。"
        )
    else:
        status = "ok"
        metrics = error_metrics(points)
        mae = metrics["mae"]
        message = f"共 {valid_points} 個有效比較點，MAE 為 {mae:.4f} {UNITS[sensor]}。"

    return {
        "status": status,
        "message": message,
        "points": points,
        "forward": forward,
        **metrics,
        "unit": UNITS[sensor],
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


def forecast_temperature(store, start, end, *, method=METHOD_PREVIOUS_DAY, min_valid_points=1):
    """兼容原有温度预测接口。"""
    return forecast_sensor(store, "temperature", start, end, method=method,
                           min_valid_points=min_valid_points)
