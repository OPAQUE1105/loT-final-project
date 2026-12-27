"""Exercise desktop workflows without a running MQTT server."""
from pathlib import Path
from types import SimpleNamespace
from time import monotonic, sleep
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from src.processor.processing import ReadingStore
from src.processor.ui import ProcessorWindow
from src.publisher.replay import DATA_DIR, load_readings
from src.publisher.ui import open_window
from src.shared.protocol import parse_message
from src.subscriber.ui import SubscriberWindow
from tests.helpers import temporary_directory


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        samples, _ = load_readings(DATA_DIR, "sample")
        self.rows = [parse_message(item.topic, item.payload()) for item in samples]
        self.assertEqual(len(self.rows), 3)

    def test_publisher_controls(self):
        args = SimpleNamespace(data_dir=DATA_DIR, host="localhost", port=1883,
                               interval=0.1, mode="sample")
        with patch("tkinter.Tk", return_value=self.root), patch.object(self.root, "mainloop"), \
                patch("src.publisher.ui.Thread"):
            open_window(args)
            widgets = list(descendants(self.root))
            start = next(w for w in widgets if isinstance(w, ttk.Button) and "开始" in w["text"])
            mode = next(w for w in widgets if isinstance(w, ttk.Combobox))
            start.invoke()
            self.assertTrue(start.instate(["disabled"]))
            self.assertTrue(mode.instate(["disabled"]))
            for timer in self.root.tk.call("after", "info"):
                self.root.after_cancel(timer)

    def test_multiple_topics_and_independent_trends(self):
        window = SubscriberWindow(self.root)
        self.addCleanup(self.root.after_cancel, window.timer)
        for row in self.rows:
            window.handle_event("reading", row)
        self.assertEqual(list(window.cards["temperature"].samples), [3.0])
        window.checks["temperature"].invoke()
        self.assertEqual(window.topics, ("iot/temperature",))
        window.checks["humidity"].invoke()
        window.checks["pressure"].invoke()
        for row in self.rows:
            window.handle_event("reading", row)
        self.assertEqual(window.count, 4)
        self.assertEqual(window.table["columns"], ("time", "topic", "value", "unit"))
        for item in window.table.get_children():
            self.assertEqual(len(window.table.item(item, "values")), 4)
        self.assertEqual(list(window.cards["temperature"].samples), [3.0, 3.0])
        self.assertEqual(list(window.cards["pressure"].samples), [989.0])
        self.assertEqual({window.table.set(i, "topic") for i in window.table.get_children()},
                         set(window.topics))
        window.checks["temperature"].invoke()
        window.checks["pressure"].invoke()
        self.assertEqual(window.count, 1)
        self.assertEqual(len(window.table.get_children()), 1)
        self.assertFalse(window.cards["temperature"].samples)
        window.clear()
        self.assertEqual(window.count, 0)
        for row in self.rows:
            window.handle_event("reading", row)
        self.assertEqual(list(window.cards["humidity"].samples), [93.0])
        self.assertEqual(len(window.table.get_children()), 1)

    def test_processor_views(self):
        with temporary_directory() as directory:
            store = ReadingStore(Path(directory) / "test.db")
            store.save_many(self.rows)
            window = ProcessorWindow(self.root, store)
            try:
                self.assertEqual(list(window.tabs), ["history", "forecast", "correlation"])
                window.select_mode("correlation")
                window.job.result(timeout=5)
                deadline = monotonic() + 3
                while "Pearson" not in window.ax.get_xlabel() and monotonic() < deadline:
                    self.root.update()
                    sleep(0.01)
                self.assertFalse(window.sensor.winfo_manager())
                self.assertEqual([text.get_text() for text in window.ax.texts], ["样本不足"] * 3)
                for mode in ("history", "forecast"):
                    window.tabs[mode].invoke()
                    window.job.result(timeout=5)
                    self.assertEqual(window.mode.get(), mode)
                    self.assertTrue(window.sensor.winfo_manager())
                    self.assertEqual(bool(window.method.winfo_manager()), mode == "forecast")
                    for name, symbol in (("湿度", "%RH"), ("气压", "hPa"), ("温度", "℃")):
                        window.sensor.set(name)
                        window.sensor.event_generate("<<ComboboxSelected>>")
                        window.job.result(timeout=5)
                        deadline = monotonic() + 3
                        while symbol not in window.ax.get_ylabel() and monotonic() < deadline:
                            self.root.update()
                            sleep(0.01)
                        self.assertIn(symbol, window.ax.get_ylabel())
                        if mode == "forecast":
                            self.assertIn(symbol, window.outlook.cget("text"))
                window.sensor.set("气压")
                window.search()
                window.handle_event("reading", dict(type="humidity", timestamp="2025-01-01T00:00:00", value=90))
                self.assertIsNone(window.refresh_timer)
                window.handle_event("reading", dict(type="pressure", timestamp="2025-01-01T00:00:00", value=1010))
                self.assertIsNotNone(window.refresh_timer)
                self.root.after_cancel(window.refresh_timer)
            finally:
                window.worker.shutdown()
                self.root.after_cancel(window.timer)
                self.root.update_idletasks()

    def test_forecast_follows_mqtt_timestamp_and_keeps_manual_range(self):
        with temporary_directory() as directory:
            store = ReadingStore(Path(directory) / "test.db")
            window = ProcessorWindow(self.root, store)
            try:
                window.select_mode("forecast")
                receiver = window.make_receiver(on_reading=lambda row: window.handle_event("reading", row))
                for hour, value in enumerate((11, 13, 14)):
                    receiver._on_message(None, None, SimpleNamespace(
                        topic="iot/temperature", payload=f'{{"2025-01-02T{hour:02d}:00:00":{value}}}'))
                self.assertIsNotNone(window.refresh_timer)
                window.job.result(timeout=5)
                deadline = monotonic() + 5
                while "下一期预测" not in window.outlook.cget("text") and monotonic() < deadline:
                    self.root.update()
                    sleep(0.02)
                self.assertIn("2025-01-02 03:00", window.outlook.cget("text"))
                self.assertEqual(list(window.ax.lines[0].get_ydata()), [11, 13, 14])
                result = window.job.result(timeout=5)
                self.assertEqual(result["valid_points"], 2)
                self.assertEqual(window.last.get(), "2025-01-02")
                self.assertEqual(window.first.get(), "2025-01-02")
                window.follow.set(False)
                window.search()
                window.handle_event("reading", dict(type="temperature", timestamp="2025-01-03T00:00:00", value=15))
                self.assertIsNone(window.refresh_timer)
                self.assertEqual(window.last.get(), "2025-01-02")
            finally:
                window.worker.shutdown()
                self.root.after_cancel(window.timer)
                self.root.update_idletasks()
