import json
import unittest
from pathlib import Path

from src.processor.processing import ReadingStore
from src.processor.ui import query, date_range
from src.publisher.replay import DATA_DIR, load_readings
from src.shared.protocol import Location, MessageError, parse_message
from tests.helpers import temporary_directory


class LocationTests(unittest.TestCase):
    def test_replay_roundtrip(self):
        rows, _ = load_readings(DATA_DIR, "sample")
        for row in rows:
            payload = row.payload()
            self.assertEqual(json.loads(payload), {row.timestamp: row.value})
            parsed = parse_message(row.topic, payload)
            self.assertIsNone(parsed.location)
            self.assertEqual(parsed.value, float(row.value))

    def test_legacy_location(self):
        payload = '{"2014-02-13T06:20:00":"3","location":{"name":"A","latitude":0,"longitude":-123.5}}'
        parsed = parse_message("iot/temperature", payload)
        self.assertEqual(parsed.location, Location("A", 0, -123.5))

    def test_invalid_location(self):
        for lat, lon in [(91, 0), (0, -181), (None, 1), ("nan", 1), (True, 2)]:
            with self.assertRaises(ValueError):
                Location("", lat, lon)
        with self.assertRaises(MessageError):
            parse_message("iot/pressure", '{"2014-01-01T00:00:00":1,"location":{"latitude":2}}')


class CorrelationTests(unittest.TestCase):
    def test_time_alignment_and_missing_values(self):
        with temporary_directory() as directory:
            db = ReadingStore(Path(directory) / "test.db")
            t, h, p = "temperature", "humidity", "pressure"
            for hour, values in enumerate([(1, 6, 4), (2, 4, None), (3, 2, 8)]):
                for sensor, value in zip((t, h, p), values):
                    if value is not None:
                        db.save(f"2025-01-01T{hour:02}:00:00", sensor, value)
            db.save("2025-01-01T01:30:00", p, 6)
            db.save("2025-01-02T00:00:00", t, 99)
            args = (db, "correlation", None, *date_range("2025-01-01", "2025-01-01"), None)
            rows = query(db, "history", t, *args[3:5])
            raw = query(*args, None)
            self.assertEqual(len(rows), 3)
            self.assertAlmostEqual(raw[t, h][0], -1)
            self.assertEqual(raw[t, h][1], 3)
            self.assertEqual(raw[t, p][1], 2)
            self.assertAlmostEqual(raw[t, p][0], 1)
            self.assertAlmostEqual(raw[h, p][0], -1)
            self.assertEqual(query(*args, "hour")[t, p][1], 3)
            self.assertEqual(query(*args, "day")[t, p], (None, 1))
            db.save("2025-01-01T02:30:00", p, 4)
            db.save("2025-01-01T00:30:00", p, 8)
            self.assertEqual(query(*args, "hour")[t, p], (None, 3))
