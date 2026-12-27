"""Compare rolling forecasts on identical target timestamps using the supplied files."""
from pathlib import Path
from tempfile import TemporaryDirectory

from src.processor.processing.forecast import METHOD_LABELS, error_metrics, forecast_temperature
from src.processor.processing.storage import Reading, ReadingStore
from src.publisher.replay import DATA_DIR, load_readings


def compare(store, start, end):
    results = {}
    for method in METHOD_LABELS:
        result = forecast_temperature(store, start, end, method=method)
        results[method] = {point["timestamp"]: point for point in result["points"]}
    common = set.intersection(*(set(points) for points in results.values()))
    print(f"{start} to {end} (exclusive), n={len(common)}")
    if not common:
        raise ValueError("No shared forecast targets")
    for method, points in results.items():
        metrics = error_metrics([points[t] for t in sorted(common)])
        print(method, {k: round(v, 4) if v is not None else None for k, v in metrics.items()})


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        db = ReadingStore(Path(folder) / "evaluation.db")
        rows, _ = load_readings(DATA_DIR, "all")
        db.save_many([Reading(r.timestamp, "temperature", float(r.value))
                      for r in rows if r.topic == "iot/temperature"])
        for first in ("2014-02-13", "2014-05-26"):
            compare(db, first, "2014-06-09")
