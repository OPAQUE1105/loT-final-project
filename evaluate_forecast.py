"""Compare rolling forecasts using the processor's MQTT subscription database."""
import argparse
from datetime import datetime, timedelta
from pathlib import Path

from src.processor.processing.forecast import METHOD_LABELS, error_metrics, forecast_temperature
from src.processor.processing.storage import DEFAULT_DB_PATH, ReadingStore


def compare(store, start, end):
    results = {}
    for method in METHOD_LABELS:
        result = forecast_temperature(store, start, end, method=method)
        results[method] = {point["timestamp"]: point for point in result["points"]}
    common = set.intersection(*(set(points) for points in results.values()))
    print(f"{start} to {end} (exclusive), n={len(common)}")
    if not common:
        print("没有四种算法共有的预测点，分别报告各方法的有效时间点。")
    for method, points in results.items():
        if not points:
            print(method, "历史配对不足")
            continue
        metrics = error_metrics([points[t] for t in sorted(common or points)])
        print(method, {k: round(v, 4) if v is not None else None for k, v in metrics.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("找不到订阅数据库，请先运行数据处理端或通过 --db 指定路径")
    db = ReadingStore(args.db)
    rows = db.query("temperature")
    if not rows:
        parser.error("尚未收到温度消息")
    first = datetime.fromisoformat(rows[0]["timestamp"]).date()
    end = datetime.fromisoformat(rows[-1]["timestamp"]).date() + timedelta(days=1)
    compare(db, first.isoformat(), end.isoformat())
    if (end - first).days > 14:
        compare(db, (end - timedelta(days=14)).isoformat(), end.isoformat())
