"""溫濕度配對、Pearson 相關係數與缺值處理測試。"""

from datetime import datetime
from pathlib import Path
import unittest

from tests.helpers import temporary_directory
from src.processor.processing.correlation import analyze_correlation, pearson_correlation
from src.processor.processing.storage import ReadingStore


class PearsonTests(unittest.TestCase):
    def test_perfect_positive_and_negative_correlation(self):
        self.assertEqual(pearson_correlation([(1, 2), (2, 4), (3, 6)]), 1.0)
        self.assertEqual(pearson_correlation([(1, 6), (2, 4), (3, 2)]), -1.0)

    def test_known_correlation_value(self):
        # x 與 y 的樣本平均為 2、4；r = 4 / sqrt(4 * 4) = 1，換一組非線性關係。
        r = pearson_correlation([(1, 1), (2, 3), (3, 2)])
        self.assertAlmostEqual(r, 0.5)

    def test_insufficient_or_constant_input_is_undefined(self):
        self.assertIsNone(pearson_correlation([]))
        self.assertIsNone(pearson_correlation([(1, 2)]))
        self.assertIsNone(pearson_correlation([(1, 2), (1, 3)]))
        self.assertIsNone(pearson_correlation([(1, 2), (2, 2)]))


class CorrelationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.store = ReadingStore(Path(self.temporary.name) / "readings.db")

    def test_pairs_only_matching_timestamps_and_reports_skipped_counts(self):
        for timestamp, value in [
            ("2014-02-13T06:20:00", 3.0),
            ("2014-02-13T06:30:00", 4.0),
            ("2014-02-13T06:40:00", 5.0),
            ("2014-02-13T06:50:00", 6.0),
            ("2014-02-13T07:00:00", 7.0),
        ]:
            self.store.save(timestamp, "temperature", value)
        for timestamp, value in [
            ("2014-02-13T06:20:00", 90.0),
            ("2014-02-13T06:30:00", 80.0),
            ("2014-02-13T06:40:00", 70.0),
            ("2014-02-13T06:50:00", 60.0),
            ("2014-02-13T07:10:00", 50.0),
        ]:
            self.store.save(timestamp, "humidity", value)

        result = analyze_correlation(self.store)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sample_count"], 4)
        self.assertEqual(result["coefficient"], -1.0)
        self.assertEqual(result["skipped"], {"temperature_only": 1, "humidity_only": 1})
        self.assertEqual(result["method"], "pearson")
        self.assertEqual(result["points"], [
            {"timestamp": "2014-02-13T06:20:00", "temperature": 3.0, "humidity": 90.0},
            {"timestamp": "2014-02-13T06:30:00", "temperature": 4.0, "humidity": 80.0},
            {"timestamp": "2014-02-13T06:40:00", "temperature": 5.0, "humidity": 70.0},
            {"timestamp": "2014-02-13T06:50:00", "temperature": 6.0, "humidity": 60.0},
        ])
        self.assertIn("4 對", result["message"])

    def test_time_range_is_half_open_and_points_are_sorted(self):
        for timestamp in [
            "2014-02-13T06:00:00", "2014-02-13T06:20:00",
            "2014-02-13T06:10:00", "2014-02-13T07:00:00",
        ]:
            self.store.save(timestamp, "temperature", 3)
            self.store.save(timestamp, "humidity", 90)

        result = analyze_correlation(
            self.store, "2014-02-13T06:00:00", "2014-02-13T07:00:00"
        )

        self.assertEqual(result["sample_count"], 3)
        self.assertEqual([point["timestamp"] for point in result["points"]], [
            "2014-02-13T06:00:00", "2014-02-13T06:10:00", "2014-02-13T06:20:00"
        ])
        self.assertEqual(result["start"], "2014-02-13T06:00:00")
        self.assertEqual(result["end"], "2014-02-13T07:00:00")

    def test_other_data_type_at_same_timestamp_is_not_a_substitute(self):
        self.store.save("2014-02-13T06:20:00", "temperature", 3)
        self.store.save("2014-02-13T06:20:00", "pressure", 989)
        self.store.save("2014-02-13T06:30:00", "temperature", 4)

        result = analyze_correlation(self.store)

        self.assertEqual(result["status"], "no_data")
        self.assertIsNone(result["coefficient"])
        self.assertEqual(result["sample_count"], 0)
        self.assertEqual(result["skipped"], {"temperature_only": 2, "humidity_only": 0})
        self.assertEqual(result["points"], [])

    def test_single_pair_is_insufficient_and_min_pairs_is_configurable(self):
        self.store.save("2014-02-13T06:20:00", "temperature", 3)
        self.store.save("2014-02-13T06:20:00", "humidity", 90)

        result = analyze_correlation(self.store)
        self.assertEqual(result["status"], "insufficient_data")
        self.assertEqual(result["sample_count"], 1)
        self.assertIsNone(result["coefficient"])
        self.assertEqual(len(result["points"]), 1)

        with self.assertRaises(ValueError):
            analyze_correlation(self.store, min_pairs=1)

    def test_no_matching_data_reports_no_data(self):
        result = analyze_correlation(self.store)
        self.assertEqual(result["status"], "no_data")
        self.assertIsNone(result["coefficient"])
        self.assertEqual(result["sample_count"], 0)
        self.assertEqual(result["skipped"], {"temperature_only": 0, "humidity_only": 0})

    def test_constant_values_report_undefined_coefficient(self):
        for hour in (0, 1, 2):
            timestamp = f"2014-02-13T0{hour}:00:00"
            self.store.save(timestamp, "temperature", 3)
            self.store.save(timestamp, "humidity", 90 + hour)

        result = analyze_correlation(self.store)

        self.assertEqual(result["status"], "undefined")
        self.assertIsNone(result["coefficient"])
        self.assertEqual(result["sample_count"], 3)
        self.assertEqual(len(result["points"]), 3)

    def test_duplicate_save_does_not_inflate_sample_count(self):
        self.store.save("2014-02-13T06:20:00", "temperature", 3)
        self.store.save("2014-02-13T06:20:00", "humidity", 90)
        self.store.save("2014-02-13T06:20:00", "temperature", 3)
        self.store.save("2014-02-13T06:30:00", "temperature", 4)
        self.store.save("2014-02-13T06:30:00", "humidity", 80)

        result = analyze_correlation(self.store)
        self.assertEqual(result["sample_count"], 2)
        self.assertEqual(result["coefficient"], -1.0)

    def test_datetime_bounds_and_invalid_arguments(self):
        result = analyze_correlation(self.store, datetime(2014, 2, 13), datetime(2014, 2, 14))
        self.assertEqual(result["status"], "no_data")
        self.assertEqual(result["start"], "2014-02-13T00:00:00")
        with self.assertRaises(ValueError):
            analyze_correlation(self.store, "2014-02-14T00:00:00", "2014-02-13T00:00:00")
        with self.assertRaises(ValueError):
            analyze_correlation(self.store, min_pairs=0)
        with self.assertRaises(ValueError):
            analyze_correlation(self.store, start="invalid")
        with self.assertRaises(TypeError):
            analyze_correlation(None)


if __name__ == "__main__":
    unittest.main()
