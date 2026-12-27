"""溫度預測：時間對齊、資料切分、MAE 與不足資料測試。"""

from datetime import datetime, timedelta
from pathlib import Path
import unittest

from tests.helpers import temporary_directory
from src.processor.processing.forecast import forecast_temperature
from src.processor.processing.storage import ReadingStore


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.store = ReadingStore(Path(self.temporary.name) / "readings.db")
        self.start = "2014-03-02T00:00:00"
        self.end = "2014-03-03T00:00:00"

    def add_temperatures(self, values, *, first="2014-03-01T00:00:00", step=timedelta(hours=1)):
        time = datetime.fromisoformat(first)
        for value in values:
            self.store.save(time, "temperature", value)
            time += step

    def test_previous_day_baseline_pairs_actual_and_predicted_with_mae(self):
        # 3 月 1 日參考值，3 月 2 日真實值；只有檢驗區間應該出現在回傳點。
        self.add_temperatures([1, 2, 3, 4, 5, 6], first="2014-03-01T00:00:00")
        self.add_temperatures([2, 2, 6, 4, 5, 8], first="2014-03-02T00:00:00")

        result = forecast_temperature(self.store, self.start, self.end)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["valid_points"], 6)
        self.assertEqual(result["actual_points"], 6)
        self.assertEqual(result["missing_reference"], 0)
        self.assertEqual(result["method"], "previous_day")
        self.assertEqual(result["method_label"], "前一天同一时刻读数")
        self.assertEqual(result["unit"], "℃")
        self.assertEqual(result["analysis_start"], self.start)
        self.assertEqual(result["analysis_end"], self.end)
        self.assertEqual(result["reference_start"], "2014-03-01T00:00:00")
        self.assertEqual(result["reference_end"], "2014-03-02T00:00:00")
        self.assertEqual(result["points"][0], {
            "timestamp": "2014-03-02T00:00:00",
            "actual": 2.0,
            "predicted": 1.0,
            "absolute_error": 1.0,
        })
        self.assertEqual([point["actual"] for point in result["points"]], [2, 2, 6, 4, 5, 8])
        self.assertEqual([point["predicted"] for point in result["points"]], [1, 2, 3, 4, 5, 6])
        self.assertEqual([point["timestamp"] for point in result["points"]], [
            "2014-03-02T00:00:00", "2014-03-02T01:00:00", "2014-03-02T02:00:00",
            "2014-03-02T03:00:00", "2014-03-02T04:00:00", "2014-03-02T05:00:00",
        ])
        self.assertAlmostEqual(result["mae"], 1.0)

    def test_missing_reference_is_skipped_and_counted(self):
        self.store.save("2014-03-01T00:00:00", "temperature", 1)
        self.store.save("2014-03-01T02:00:00", "temperature", 3)
        self.store.save("2014-03-02T00:00:00", "temperature", 2)
        self.store.save("2014-03-02T01:00:00", "temperature", 9)
        self.store.save("2014-03-02T02:00:00", "temperature", 4)

        result = forecast_temperature(self.store, self.start, self.end)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["actual_points"], 3)
        self.assertEqual(result["valid_points"], 2)
        self.assertEqual(result["missing_reference"], 1)
        self.assertEqual([point["timestamp"] for point in result["points"]], [
            "2014-03-02T00:00:00", "2014-03-02T02:00:00"
        ])
        self.assertAlmostEqual(result["mae"], 1.0)
        self.assertEqual(result["missing_reference"], result["actual_points"] - result["valid_points"])

    def test_reference_at_exact_start_is_used_and_interval_is_half_open(self):
        for timestamp, value in [
            ("2014-03-01T00:00:00", 1),
            ("2014-03-01T23:59:59", 2),
            ("2014-03-02T00:00:00", 4),
            ("2014-03-02T23:59:59", 5),
            ("2014-03-03T00:00:00", 999),
        ]:
            self.store.save(timestamp, "temperature", value)

        result = forecast_temperature(self.store, self.start, self.end)

        self.assertEqual(result["actual_points"], 2)
        self.assertEqual(result["valid_points"], 2)
        self.assertEqual(result["points"][0]["timestamp"], "2014-03-02T00:00:00")
        self.assertEqual(result["points"][0]["predicted"], 1.0)
        self.assertEqual(result["mae"], 3.0)

    def test_does_not_use_other_types_or_future_values_as_reference(self):
        self.store.save("2014-03-01T00:00:00", "humidity", 93)
        self.store.save("2014-03-02T00:00:00", "temperature", 2)
        self.store.save("2014-03-02T00:00:00", "humidity", 93)

        result = forecast_temperature(self.store, self.start, self.end)

        self.assertEqual(result["status"], "insufficient_data")
        self.assertIsNone(result["mae"])
        self.assertEqual(result["valid_points"], 0)
        self.assertEqual(result["missing_reference"], 1)
        self.assertEqual(result["points"], [])

    def test_no_actual_data_reports_no_data(self):
        result = forecast_temperature(self.store, self.start, self.end)
        self.assertEqual(result["status"], "no_data")
        self.assertIsNone(result["mae"])
        self.assertEqual(result["points"], [])
        self.assertEqual(result["valid_points"], 0)
        self.assertEqual(result["missing_reference"], 0)

    def test_min_valid_points_reports_insufficient_data(self):
        self.add_temperatures([1], first="2014-03-01T00:00:00")
        self.add_temperatures([2], first="2014-03-02T00:00:00")

        result = forecast_temperature(self.store, self.start, self.end, min_valid_points=2)

        self.assertEqual(result["status"], "insufficient_data")
        self.assertIsNone(result["mae"])
        self.assertEqual(result["valid_points"], 1)
        self.assertEqual(len(result["points"]), 1)
        self.assertIn("至少 2", result["message"])

    def test_same_timestamp_duplicate_does_not_double_count(self):
        self.add_temperatures([1, 2], first="2014-03-01T00:00:00")
        self.add_temperatures([4, 4], first="2014-03-02T00:00:00")
        self.store.save("2014-03-02T00:00:00", "temperature", 999)

        result = forecast_temperature(self.store, self.start, self.end)

        self.assertEqual(result["valid_points"], 2)
        self.assertAlmostEqual(result["mae"], 2.5)

    def test_accepts_datetime_bounds(self):
        result = forecast_temperature(
            self.store,
            datetime(2014, 3, 2),
            datetime(2014, 3, 3),
        )
        self.assertEqual(result["status"], "no_data")
        self.assertEqual(result["analysis_start"], self.start)
        self.assertEqual(result["analysis_end"], self.end)

    def test_hourly_uses_only_known_pairs_and_ignores_newer_measurements(self):
        self.store.save("2014-03-01T00:00:00", "temperature", 2)
        self.store.save("2014-03-01T01:00:00", "temperature", 5)
        self.store.save(self.start, "temperature", 10)
        self.store.save("2014-03-02T00:50:00", "temperature", 99)
        self.store.save("2014-03-02T01:00:00", "temperature", 12)
        result = forecast_temperature(self.store, "2014-03-02T01:00:00", self.end, method="hourly")
        self.assertEqual(result["points"][0]["predicted"], 11)
        self.assertEqual(result["rmse"], 1)
        self.assertIsNone(result["r2"])

    def test_daily_weighting_and_metrics(self):
        for day, value in [(1, 2), (2, 4), (3, 7), (4, 6), (5, 8)]:
            self.store.save(f"2014-03-0{day}T00:00:00", "temperature", value)
        result = forecast_temperature(self.store, "2014-03-04", "2014-03-06", method="daily")
        self.assertEqual([p["predicted"] for p in result["points"]], [5, 5.75])
        self.assertAlmostEqual(result["rmse"], ((1 + 2.25**2) / 2)**0.5)
        self.assertAlmostEqual(result["r2"], 1 - (1 + 2.25**2) / 2)

    def test_hourly_fallback_and_missing_hour(self):
        self.add_temperatures([3])
        self.add_temperatures([5], first=self.start)
        self.store.save("2014-03-02T00:20:00", "temperature", 7)
        result = forecast_temperature(self.store, self.start, self.end, method="hourly")
        self.assertEqual(result["points"][0]["predicted"], 3)
        self.assertEqual(result["missing_reference"], 1)

    def test_adaptive_uses_only_settled_labels_and_past_features(self):
        self.add_temperatures([i % 24 for i in range(121)])
        target = "2014-03-06T01:00:00"
        self.store.save(target, "temperature", 1)
        first = forecast_temperature(self.store, target, "2014-03-06T01:01:00", method="adaptive")
        self.store.save("2014-03-06T00:50:00", "temperature", 999)
        self.store.save("2014-03-06T02:00:00", "temperature", 999)
        extended = forecast_temperature(self.store, target, "2014-03-07", method="adaptive")
        self.assertAlmostEqual(first["points"][0]["predicted"], extended["points"][0]["predicted"])
        self.assertEqual(first["valid_points"], 1)

    def test_adaptive_sparse_history_falls_back_to_hourly(self):
        self.add_temperatures([3, 4, 6], first=self.start)
        for method in ("adaptive", "hourly"):
            result = forecast_temperature(self.store, self.start, self.end, method=method)
            self.assertEqual([p["predicted"] for p in result["points"]], [3, 4])
            self.assertEqual(result["missing_reference"], 1)

    def test_validates_method_bounds_and_store(self):
        with self.assertRaises(ValueError):
            forecast_temperature(self.store, self.start, self.end, method="magic")
        with self.assertRaises(ValueError):
            forecast_temperature(self.store, self.end, self.start)
        with self.assertRaises(ValueError):
            forecast_temperature(self.store, self.start, self.start)
        with self.assertRaises(ValueError):
            forecast_temperature(self.store, self.start, self.end, min_valid_points=0)
        with self.assertRaises(ValueError):
            forecast_temperature(self.store, self.start, self.end, min_valid_points=True)
        with self.assertRaises(ValueError):
            forecast_temperature(self.store, "bad", self.end)
        with self.assertRaises(TypeError):
            forecast_temperature({}, self.start, self.end)


if __name__ == "__main__":
    unittest.main()
