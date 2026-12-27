"""按测量时间分组。回测只用目标周期之前的观测，缺失周期不补零。"""
from datetime import datetime, timedelta
from itertools import groupby
from statistics import fmean

from .forecast import (METHOD_ADAPTIVE, METHOD_HOURLY, METHOD_LABELS,
                       _adaptive_predictions, _predict, bound_prediction, error_metrics)
from .storage import UNITS

PERIODS = {"hour": "小时", "day": "天", "month": "月"}
FORMATS = {"hour": "%Y-%m-%d %H:00", "day": "%Y-%m-%d", "month": "%Y-%m"}
TREND = "trend"
LAST = "last"
MODELS = {TREND: "近期趋势拟合", LAST: "上一周期均值"}


def period_start(stamp, unit):
    time = datetime.fromisoformat(stamp).replace(minute=0, second=0, microsecond=0)
    if unit == "hour":
        return time
    if unit == "day":
        return time.replace(hour=0)
    if unit == "month":
        return time.replace(day=1, hour=0)
    raise ValueError("未知时间单位")


def advance(time, unit, count=1):
    if unit == "month":
        year, month = divmod(time.year * 12 + time.month - 1 + count, 12)
        return time.replace(year=year, month=month + 1, day=1)
    return time + timedelta(hours=count) if unit == "hour" else time + timedelta(days=count)


def aggregate(rows, unit):
    """ReadingStore.query returns rows in ascending measurement time."""
    result = []
    for time, group in groupby(rows, key=lambda row: period_start(row["timestamp"], unit)):
        values = [row["value"] for row in group]
        result.append(dict(timestamp=time.isoformat(), value=fmean(values), count=len(values)))
    return result


def trend(history, origin, unit):
    # Damped least-squares slope over up to six consecutive periods.
    values = []
    for i in range(6):
        time = advance(origin, unit, -i)
        if time not in history:
            break
        values.append(history[time])
    if len(values) < 2:
        return history[origin]
    mid = (len(values) - 1) / 2
    slope = sum((mid - i) * v for i, v in enumerate(values)) / sum(
        (mid - i) ** 2 for i in range(len(values)))
    return values[0] + 0.5 * slope


def forecast_periods(rows, unit, method, start, sensor):
    history = {datetime.fromisoformat(r["timestamp"]): r["value"] for r in aggregate(rows, unit)}
    targets = [time for time in history if time.isoformat() >= start]
    label = METHOD_LABELS[method] if method in METHOD_LABELS else MODELS[method]
    result = dict(status="no_data", message="等待该时段的订阅读数", points=[], forward=None,
                  actual_points=len(targets), valid_points=0, missing_reference=0,
                  method_label=label, unit=UNITS[sensor], mae=None, rmse=None, r2=None)
    if not targets:
        return result
    future = advance(targets[-1], unit)
    fitted = (_adaptive_predictions(history, [*targets, future])
              if method == METHOD_ADAPTIVE else {})
    valid = []
    for target in [*targets, future]:
        origin = advance(target, unit, -1)
        predicted = None
        model = method
        if origin in history:
            if method == TREND:
                predicted = trend(history, origin, unit)
            elif method == LAST:
                predicted = history[origin]
            elif target in fitted:
                predicted = fitted[target]
            else:
                model = METHOD_HOURLY
                predicted = _predict(history, target, model)
            predicted = bound_prediction(sensor, predicted)
        if target == future:
            result["forward"] = dict(origin=origin.isoformat(), timestamp=target.isoformat(),
                                     predicted=predicted, method=model)
            break
        point = dict(timestamp=target.isoformat(), actual=history[target], predicted=predicted)
        if predicted is not None:
            point["absolute_error"] = abs(history[target] - predicted)
            valid.append(point)
        result["points"].append(point)
    result.update(valid_points=len(valid), missing_reference=len(targets) - len(valid))
    if valid:
        result.update(status="ok", message="", **error_metrics(valid))
    else:
        result.update(status="insufficient_data", message="等待连续两个周期的读数，当前预测仅供参考")
    return result
