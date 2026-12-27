"""SQLite 入庫、去重與歷史查詢測試。"""

from datetime import datetime
from pathlib import Path
import sqlite3
import unittest

from tests.helpers import temporary_directory
from src.processor.processing.storage import (
    Reading,
    ReadingStore,
    StorageError,
    UNITS,
    normalize_timestamp,
)


class ReadingTests(unittest.TestCase):
    def test_reading_normalizes_time_and_value(self):
        reading = Reading(timestamp="2014-02-13T06:20:00", type="temperature", value="3.0")

        self.assertEqual(reading.timestamp, "2014-02-13T06:20:00")
        self.assertEqual(reading.value, 3.0)
        self.assertEqual(reading.unit, "℃")
        self.assertEqual(reading.as_dict(), {
            "timestamp": "2014-02-13T06:20:00",
            "type": "temperature",
            "value": 3.0,
        })

    def test_reading_rejects_invalid_type_value_and_timezone(self):
        with self.assertRaises(ValueError):
            Reading("2014-02-13T06:20:00", "wind", 3.0)
        with self.assertRaises(ValueError):
            Reading("2014-02-13T06:20:00", "temperature", "not-a-number")
        with self.assertRaises(ValueError):
            Reading("2014-02-13T06:20:00", "temperature", "nan")
        with self.assertRaises(ValueError):
            Reading("2014-02-13T06:20:00+08:00", "temperature", 3.0)
        with self.assertRaises(ValueError):
            Reading("2014-02-13T06:20:00", "temperature", True)

    def test_normalize_timestamp_accepts_datetime_and_rejects_empty_text(self):
        self.assertEqual(normalize_timestamp(datetime(2014, 2, 13, 6, 20)), "2014-02-13T06:20:00")
        with self.assertRaises(ValueError):
            normalize_timestamp("  ")

    def test_units_cover_all_sensor_types(self):
        self.assertEqual(UNITS, {"temperature": "℃", "humidity": "%RH", "pressure": "hPa"})


class ReadingStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.db_path = Path(self.temporary.name) / "nested" / "readings.db"
        self.store = ReadingStore(self.db_path)

    def test_database_and_parent_are_created(self):
        self.assertTrue(self.db_path.is_file())
        self.assertEqual(self.store.db_path, self.db_path.resolve())
        self.assertEqual(self.store.count(), 0)

    def test_save_deduplicates_by_type_and_timestamp(self):
        first = self.store.save("2014-02-13T06:20:00", "temperature", "3.0")
        duplicate = self.store.save("2014-02-13T06:20:00", "temperature", "99")
        other_type = self.store.save("2014-02-13T06:20:00", "humidity", "93")

        self.assertTrue(first)
        self.assertFalse(duplicate)
        self.assertTrue(other_type)
        self.assertEqual(self.store.count(), 2)
        self.assertEqual(self.store.query("temperature")[0]["value"], 3.0)
        self.assertEqual(self.store.query("humidity")[0]["value"], 93.0)

    def test_save_many_counts_only_new_rows(self):
        readings = [
            Reading("2014-02-13T06:20:00", "temperature", "3.0"),
            Reading("2014-02-13T06:20:00", "humidity", "93"),
            Reading("2014-02-13T06:20:00", "temperature", "3.0"),
        ]
        self.assertEqual(self.store.save_many(readings), 2)
        self.assertEqual(self.store.save_many(readings), 0)
        self.assertEqual(self.store.count(), 2)

    def test_save_many_requires_readings(self):
        with self.assertRaises(TypeError):
            self.store.save_many([("2014-02-13T06:20:00", "temperature", 3.0)])

    def test_query_sorts_ascending_filters_type_and_is_half_open(self):
        for timestamp, value in [
            ("2014-02-13T07:00:00", 4),
            ("2014-02-13T06:20:00", 3),
            ("2014-02-13T07:00:01", 5),
            ("2014-02-13T06:20:01", 3.5),
        ]:
            self.store.save(timestamp, "temperature", value)
        self.store.save("2014-02-13T06:20:00", "humidity", 93)

        rows = self.store.query(
            "temperature", start="2014-02-13T06:20:00", end="2014-02-13T07:00:01"
        )

        self.assertEqual([row["timestamp"] for row in rows], [
            "2014-02-13T06:20:00", "2014-02-13T06:20:01", "2014-02-13T07:00:00"
        ])
        self.assertEqual([row["value"] for row in rows], [3.0, 3.5, 4.0])
        self.assertTrue(all(row["type"] == "temperature" for row in rows))
        self.assertEqual(len(self.store.query("temperature")), 4)
        self.assertEqual(len(self.store.query("temperature", start="2014-02-13T07:00:00")), 2)

    def test_query_without_matches_and_latest_by_type(self):
        self.assertEqual(self.store.query("pressure"), [])
        self.assertEqual(self.store.latest("pressure"), None)
        self.store.save("2014-02-13T06:20:00", "humidity", 93)
        self.store.save("2014-02-13T07:20:00", "humidity", 90)
        self.store.save("2014-02-13T06:20:00", "pressure", 989)

        self.assertEqual(self.store.latest("humidity"), {
            "timestamp": "2014-02-13T07:20:00", "type": "humidity", "value": 90.0
        })
        latest = self.store.latest_by_type()
        self.assertEqual(set(latest), {"temperature", "humidity", "pressure"})
        self.assertEqual(latest["pressure"]["value"], 989.0)
        self.assertIsNone(latest["temperature"])

    def test_data_survives_closing_and_reopening_store(self):
        self.store.save("2014-02-13T06:20:00", "pressure", 989)
        del self.store

        reopened = ReadingStore(self.db_path)

        self.assertEqual(reopened.count("pressure"), 1)
        self.assertEqual(reopened.query("pressure")[0]["value"], 989.0)

    def test_rejects_invalid_type_and_bounds(self):
        with self.assertRaises(ValueError):
            self.store.save("2014-02-13T06:20:00", "wind", 3)
        with self.assertRaises(ValueError):
            self.store.query("wind")
        with self.assertRaises(ValueError):
            self.store.query("temperature", start="not a date")
        with self.assertRaises(ValueError):
            self.store.count("wind")

    def test_unwritable_database_location_raises_storage_error(self):
        directory_as_database = Path(self.temporary.name) / "directory"
        directory_as_database.mkdir()

        with self.assertRaises(StorageError):
            ReadingStore(directory_as_database)

    def test_database_enforces_primary_key_at_sqlite_level(self):
        self.store.save("2014-02-13T06:20:00", "temperature", 3)
        connection = sqlite3.connect(self.db_path)
        self.addCleanup(connection.close)
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                'INSERT INTO readings ("timestamp", "type", "value") VALUES (?, ?, ?)',
                ("2014-02-13T06:20:00", "temperature", 99),
            )


if __name__ == "__main__":
    unittest.main()
