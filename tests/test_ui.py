"""无需启动 GUI 或 Broker 的 B 模块测试。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from matplotlib.figure import Figure

from src.processor.processing import ReadingStore
from src.processor.ui import date_range, query
from src.subscriber.client import Subscriber
from tests.helpers import temporary_directory
from src.processor.charts import render


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        factory = patch("src.subscriber.client.mqtt.Client")
        client = factory.start().return_value
        self.addCleanup(factory.stop)
        client.subscribe.side_effect = [(0, 1), (0, 2), (0, 3)]
        client.unsubscribe.return_value = (0, 4)
        self.sub = Subscriber("iot/temperature", "localhost", 1883, "", "", Mock(), Mock(), Mock())
        self.ok = SimpleNamespace(is_failure=False)
        self.sub.connected(client, None, None, self.ok, None)

    def test_auth_failure_survives_disconnect(self):
        client = self.sub.client
        for code in (134, 135):
            self.sub.status.reset_mock()
            self.sub.connected(client, None, None, SimpleNamespace(is_failure=True, value=code), None)
            self.sub.disconnected(client, None, None, None, None)
            self.sub.status.assert_called_once()
            self.assertEqual(self.sub.status.call_args.args[0], "error")
            self.assertTrue(self.sub.auth_failed)
            self.assertFalse(self.sub.online)

    def test_switch_and_reconnect(self):
        sub = self.sub
        sub.switch("iot/humidity")
        sub.client.unsubscribe.assert_called_once_with("iot/temperature")
        sub.status.reset_mock()
        sub.subscribed(None, None, 1, [self.ok], None)
        sub.status.assert_not_called()
        sub.subscribed(None, None, 2, [self.ok], None)
        sub.status.assert_called_once_with("connected", "已订阅 iot/humidity")
        sub.disconnected(None, None, None, None, None)
        sub.switch("iot/pressure")
        sub.connected(None, None, None, self.ok, None)
        sub.client.subscribe.assert_called_with("iot/pressure", qos=1)

    def test_multi_topic_changes_and_reconnect(self):
        sub = self.sub
        t, h, p = "iot/temperature", "iot/humidity", "iot/pressure"
        sub.switch([t, h, h, p])
        self.assertEqual(sub.client.subscribe.call_count, 3)
        sub.client.unsubscribe.assert_not_called()
        sub.subscribed(None, None, 3, [self.ok], None)
        self.assertEqual(sub.status.call_args.args[0], "connecting")
        sub.switch([h, p])
        sub.client.unsubscribe.assert_called_once_with(t)
        sub.subscribed(None, None, 1, [self.ok], None)
        sub.subscribed(None, None, 2, [self.ok], None)
        self.assertEqual(sub.status.call_args.args[0], "connected")
        for topic in (t, h, p):
            sub.message(None, None, SimpleNamespace(topic=topic, payload='{"2014-02-13T06:20:00":1}'))
        self.assertEqual([c.args[0].type for c in sub.reading.call_args_list], ["humidity", "pressure"])
        with self.assertRaises(ValueError):
            sub.switch([])
        sub.disconnected(None, None, None, None, None)
        sub.client.subscribe.reset_mock()
        sub.client.subscribe.side_effect = [(0, 5), (0, 6)]
        sub.connected(None, None, None, self.ok, None)
        self.assertEqual([c.args[0] for c in sub.client.subscribe.call_args_list], [h, p])
        sub.subscribed(None, None, 5, [SimpleNamespace(is_failure=True)], None)
        sub.subscribed(None, None, 6, [self.ok], None)
        self.assertEqual(sub.status.call_args.args[0], "error")
        self.assertIn(h, sub.status.call_args.args[1])

    def test_filter_and_recover_after_bad_message(self):
        sub = self.sub
        sub.switch("iot/humidity")
        payload = b'{"2014-02-13T06:20:00":"93"}'
        for topic, body in [("iot/temperature", payload), ("iot/humidity", b"?"),
                            ("iot/humidity", payload)]:
            sub.message(None, None, SimpleNamespace(topic=topic, payload=body))
        sub.error.assert_called_once()
        sub.reading.assert_called_once()
        self.assertEqual(sub.reading.call_args.args[0].unit, "%RH")


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        temp = temporary_directory()
        self.addCleanup(temp.cleanup)
        self.db = ReadingStore(Path(temp.name) / "test.db")
        self.ax = Figure().subplots()
        self.bounds = date_range("2014-02-13", "2014-02-14")

    def draw(self, mode):
        result = query(self.db, mode, "temperature", *self.bounds)
        return render(self.ax, mode, "temperature", result)

    def test_range(self):
        self.assertEqual(self.bounds, ("2014-02-13T00:00:00", "2014-02-15T00:00:00"))
        for bad in ("2014-02-30", "2014-02-12", ""):
            with self.assertRaises(ValueError):
                date_range("2014-02-13", bad)

    def test_charts(self):
        for day, temp, humidity in [(13, 3, 93), (14, 6, 87), (15, 8, 85)]:
            time = f"2014-02-{day}T06:20:00"
            self.db.save(time, "temperature", temp)
            self.db.save(time, "humidity", humidity)
        self.assertIn("2 条", self.draw("history"))
        self.assertEqual(list(self.ax.lines[0].get_ydata()), [3, 6])
        summary = self.draw("forecast")
        self.assertIn("MAE 3.000", summary)
        self.assertIn("1 小时滚动预测", summary)
        self.assertIn("RMSE 3.000", summary)
        self.assertIn("R² 无定义", summary)
        self.assertEqual(len(self.ax.lines), 2)

    def test_both_views_use_selected_readings_and_units_at_all_scales(self):
        sensors = {"temperature": (12, "℃"), "humidity": (65, "%RH"), "pressure": (1012, "hPa")}
        times = ("2025-01-01T00:00", "2025-01-01T01:00", "2025-01-02T00:00", "2025-02-01T00:00")
        for sensor, (value, _) in sensors.items():
            for stamp in times:
                self.db.save(stamp, sensor, value)
        for sensor, (value, symbol) in sensors.items():
            for unit in (None, "hour", "day", "month"):
                with self.subTest(sensor=sensor, unit=unit):
                    args = (sensor, "2025-01-01", "2025-03-01")
                    rows = query(self.db, "history", *args, unit=unit)
                    self.assertEqual({row["value"] for row in rows}, {value})
                    result = query(self.db, "forecast", *args, unit=unit)
                    self.assertEqual(result["unit"], symbol)
                    self.assertEqual(result["forward"]["predicted"], value)
                    self.assertEqual({p["actual"] for p in result["points"]}, {value})
                    summary = render(self.ax, "forecast", sensor, result, unit)
                    self.assertIn(symbol, self.ax.get_ylabel())
                    self.assertIn(symbol, summary)

    def test_humidity_trend_stays_in_range(self):
        self.db.save("2025-01-01", "humidity", 40)
        self.db.save("2025-01-02", "humidity", 99)
        result = query(self.db, "forecast", "humidity", "2025-01-01", "2025-01-03", unit="day")
        self.assertEqual(result["forward"]["predicted"], 100)

    def test_mqtt_readings_drive_backtest_and_next_hour(self):
        from src.processor.processing import MQTTReceiver
        receiver = MQTTReceiver(self.db)
        args = self.db, "forecast", "temperature", "2026-11-01", "2026-11-02"
        self.assertIsNone(query(*args)["forward"])
        for hour, value in enumerate((17, 19, 24)):
            message = SimpleNamespace(topic="iot/temperature",
                                      payload=f'{{"2026-11-01T{hour:02d}:00:00":"{value}"}}')
            receiver._on_message(None, None, message)
        result = query(*args)
        self.assertEqual(result["valid_points"], 2)
        self.assertEqual(result["forward"]["timestamp"], "2026-11-01T03:00:00")
        self.assertEqual(result["forward"]["predicted"], 24)
        self.assertEqual(self.db.count(), 3)
        render(self.ax, "forecast", "temperature", result)
        self.assertEqual(list(self.ax.lines[0].get_ydata()), [19, 24])
        self.assertEqual(list(self.ax.lines[1].get_ydata()), [17, 19])

    def test_empty_and_insufficient(self):
        self.assertIn("暂无数据", self.draw("history"))
        self.db.save(self.bounds[0], "temperature", 3)
        self.draw("history")
        self.assertTrue(self.ax.has_data())
        self.assertIn("不足", self.draw("forecast"))
        self.assertFalse(self.ax.has_data())
