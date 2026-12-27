"""Session reset, calendar boundaries and subscription-driven forecasts."""
from pathlib import Path
import unittest

from matplotlib.figure import Figure
from src.processor.charts import render
from src.processor.processing.storage import ReadingStore
from src.processor.ui import query
from tests.helpers import temporary_directory


class PeriodTests(unittest.TestCase):
    def setUp(self):
        temp = temporary_directory()
        self.addCleanup(temp.cleanup)
        self.store = ReadingStore(Path(temp.name) / "readings.db")

    def test_clear_only_on_desktop_start(self):
        for sensor in ("temperature", "pressure", "humidity"):
            self.store.save("2025-01-01", sensor, 5)
        reopened = ReadingStore(self.store.db_path)
        self.assertEqual(reopened.count(), 3)
        reopened.clear_readings()
        self.assertEqual(self.store.count(), 0)
        self.assertTrue(self.store.save("2025-01-01", "temperature", 15))

    def test_means_and_one_period_ahead(self):
        for stamp, value in [("2024-11-30T22:00", 6), ("2024-12-30T17:05", 2),
                             ("2024-12-31T22:01", 9), ("2024-12-31T23:04", 3),
                             ("2024-12-31T23:20", 7)]:
            self.store.save(stamp, "temperature", value)
        for unit, mean in [("hour", 5), ("day", 19/3), ("month", 21/4)]:
            with self.subTest(unit=unit):
                rows = query(self.store, "history", "temperature", "2024-11-01", "2025-01-01", unit=unit)
                self.assertAlmostEqual(rows[-1]["value"], mean)
                result = query(self.store, "forecast", "temperature", "2024-11-01", "2025-01-01", unit=unit)
                self.assertEqual(result["forward"]["timestamp"], "2025-01-01T00:00:00")
                self.assertAlmostEqual(result["points"][-1]["actual"], mean)
                self.assertEqual(result["valid_points"], 1)
                ax = Figure().subplots()
                render(ax, "forecast", "temperature", result, unit)
                self.assertEqual(len(ax.lines), 2)
                self.assertTrue(ax.axison)

    def test_leap_year_gap_and_provisional_mean(self):
        self.store.save("2024-02-28", "temperature", 4)
        self.store.save("2024-02-29", "temperature", 8)
        args = self.store, "forecast", "temperature", "2024-02-01", "2024-05-01"
        result = query(*args, unit="day")
        self.assertEqual(result["forward"]["timestamp"], "2024-03-01T00:00:00")
        self.assertEqual(result["points"][-1]["predicted"], 4)
        self.store.save("2024-02-29T01:00", "temperature", 20)
        revised = query(*args, unit="day")
        self.assertEqual(revised["points"][-1]["predicted"], 4)
        self.assertEqual(revised["points"][-1]["actual"], 14)
        self.store.save("2024-04-01", "temperature", 11)
        result = query(*args, unit="month")
        self.assertEqual(result["valid_points"], 0)
        self.assertEqual(result["forward"]["timestamp"], "2024-05-01T00:00:00")
