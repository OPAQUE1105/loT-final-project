"""真實 Mosquitto 的 C 接收器整合測試（需先啟動 Broker）。

設定環境變數後才執行，避免一般單元測試在沒有 Broker 的機器上失敗：
    IOT_TEST_MQTT=1
可選擇設定 IOT_TEST_MQTT_HOST、IOT_TEST_MQTT_PORT。
測試會呼叫 A 的 python -m src.publisher --cli，以三個聯調樣例回放，再用 C 的
MQTTReceiver 接收；請只對測試用途的 Broker 和暫存資料庫執行。
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

from src.processor.processing import MQTTReceiver, ReadingStore
from tests.helpers import PROJECT_ROOT, temporary_directory


RUN_MQTT_TESTS = os.environ.get("IOT_TEST_MQTT") == "1"
MQTT_HOST = os.environ.get("IOT_TEST_MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("IOT_TEST_MQTT_PORT", "1883"))
EXPECTED = {
    "temperature": 3.0,
    "humidity": 93.0,
    "pressure": 989.0,
}
SAMPLE_TIME = "2014-02-13T06:20:00"


def wait_until(predicate, timeout=15.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


@unittest.skipUnless(
    RUN_MQTT_TESTS,
    "需要真實 Mosquitto；設定 IOT_TEST_MQTT=1 後執行整合測試。",
)
class MosquittoIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.db_path = Path(self.temporary.name) / "readings.db"
        self.store = ReadingStore(self.db_path)
        self.receiver = None
        self.received = []
        self.errors = []
        self.statuses = []
        self.addCleanup(self.stop_receiver)

    def stop_receiver(self):
        if self.receiver is not None:
            self.receiver.stop()
            self.receiver = None

    def start_receiver(self):
        self.receiver = MQTTReceiver(
            self.store,
            host=MQTT_HOST,
            port=MQTT_PORT,
            username=os.getenv("IOT_TEST_READER", ""),
            password=os.getenv("IOT_TEST_READER_PASSWORD", ""),
            on_reading=lambda reading: self.received.append(reading),
            on_status=lambda state, detail: self.statuses.append((state, detail)),
            on_error=lambda message: self.errors.append(message),
        )
        self.receiver.start()
        self.assertTrue(
            wait_until(lambda: self.receiver.state == "connected"),
            f"接收器未能連上 {MQTT_HOST}:{MQTT_PORT}；狀態={self.statuses}；錯誤={self.errors}",
        )

    def run_publisher(self, mode="sample"):
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        command = [
            sys.executable, "-X", "utf8", "-m", "src.publisher",
            "--cli", "--mode", mode, "--host", MQTT_HOST,
            "--port", str(MQTT_PORT), "--interval", "0",
        ]
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(
            result.returncode, 0,
            f"A 的發布端回放失敗：stdout={result.stdout!r} stderr={result.stderr!r}",
        )
        return result

    def test_real_mqtt_sample_replay_deduplicates_and_persists(self):
        self.start_receiver()

        self.run_publisher("sample")
        self.assertTrue(
            wait_until(lambda: self.store.count() == 3),
            f"等待三類讀數逾時；收到={self.received}；錯誤={self.errors}",
        )
        rows = {row["type"]: row for row in self.store.query("temperature")}
        rows.update({row["type"]: row for row in self.store.query("humidity")})
        rows.update({row["type"]: row for row in self.store.query("pressure")})
        self.assertEqual(set(rows), set(EXPECTED))
        self.assertEqual({kind: row["value"] for kind, row in rows.items()}, EXPECTED)
        self.assertTrue(all(row["timestamp"] == SAMPLE_TIME for row in rows.values()))
        self.assertEqual(self.errors, [])

        # 重複回放同一段：每則有效訊息仍會通知介面，但 SQLite 只保留三筆。
        self.run_publisher("sample")
        self.assertTrue(
            wait_until(lambda: len(self.received) >= 6),
            f"重複回放後未收到第二輪訊息；已收到={self.received}；錯誤={self.errors}",
        )
        self.assertEqual(self.store.count(), 3)
        self.assertEqual(self.store.count("temperature"), 1)
        self.assertEqual(self.store.count("humidity"), 1)
        self.assertEqual(self.store.count("pressure"), 1)
        self.assertEqual(len(self.received), 6)

        # 關閉接收器並重新建立 ReadingStore，資料仍可查。
        self.stop_receiver()
        reopened = ReadingStore(self.db_path)
        self.assertEqual(reopened.count(), 3)
        self.assertEqual(
            {row["type"]: row["value"] for row in reopened.query("temperature")},
            {"temperature": 3.0},
        )
        self.assertEqual(reopened.latest("humidity")["value"], 93.0)
        self.assertEqual(reopened.latest("pressure")["value"], 989.0)


if __name__ == "__main__":
    unittest.main()
