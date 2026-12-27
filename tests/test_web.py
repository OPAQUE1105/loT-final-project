"""无需外部 Broker 或浏览器的本机 Web 服务与双通道总线测试。"""
from __future__ import annotations

import json
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from web_server import create_server


def wait_until(predicate, timeout=5.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class WebServerTests(unittest.TestCase):
    def setUp(self):
        self.server = create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)

    def get(self, path):
        with urlopen(f"{self.base}{path}", timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8")

    def post(self, path, payload=None):
        data = json.dumps(payload or {}).encode("utf-8")
        req = Request(
            f"{self.base}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_second_server_cannot_take_over_live_port(self):
        with self.assertRaises(OSError):
            with create_server("127.0.0.1", self.port):
                self.fail("duplicate listener")
        self.assertEqual(self.get("/api/state")[0], 200)

    def test_pages_and_assets(self):
        for route, marker in (
            ("/", "id=\"publisher-root\""),
            ("/", "id=\"subscriber-root\""),
            ("/publisher", "物联网数据发布端"),
            ("/subscriber", "环境数据实时订阅端"),
            ("/assets/styles.css", ".obs-modal-backdrop"),
            ("/assets/app.js", "pub-settings-modal"),
            ("/assets/app.js", "sub-settings-modal"),
        ):
            status, _ctype, body = self.get(route)
            self.assertEqual(status, 200)
            self.assertIn(marker, body)

    def test_connection_check_does_not_replace_subscription(self):
        self.post("/api/subscriber/connect", {"transport": "local"})
        with patch("web_server.check_subscriber_connection") as check:
            cfg = {"host": "broker.example", "port": 2883, "transport": "mqtt"}
            self.assertTrue(self.post("/api/subscriber/test", cfg)[1]["connected"])
            check.assert_called_once_with(dict(cfg, username="", password=""))
        sub = json.loads(self.get("/api/state")[2])["subscriber"]
        self.assertTrue(sub["connected"])
        self.assertEqual(sub["active_transport"], "local")

    def test_invalid_broker_settings(self):
        for host, port in [("", 1883), ("mqtt://example", 1883), ("localhost", 0),
                           ("localhost", 65536), ("localhost", 1.5)]:
            with self.subTest(host=host, port=port), self.assertRaises(HTTPError) as error:
                self.post("/api/subscriber/test", {"host": host, "port": port})
            self.assertEqual(error.exception.code, 400)

    def test_meta_and_security(self):
        status, ctype, raw = self.get("/api/meta")
        self.assertEqual(status, 200)
        self.assertIn("application/json", ctype)
        meta = json.loads(raw)
        self.assertTrue(meta["data_dir"]["all_ready"])
        filenames = {f["filename"] for f in meta["data_dir"]["files"]}
        self.assertEqual(filenames, {"temperature.txt", "humidity.txt", "pressure.txt"})

        with self.assertRaises(HTTPError) as ctx:
            self.get("/assets/../web_server.py")
        self.assertIn(ctx.exception.code, (403, 404))

    def test_local_bus_replay_and_topic_switching(self):
        # 1. 连接订阅端（默认温度主题 iot/temperature）
        status, data = self.post("/api/subscriber/connect", {
            "host": "127.0.0.1",
            "port": 1883,
            "transport": "local",
            "sensor": "temperature",
        })
        self.assertEqual(status, 200)
        self.assertTrue(data["subscriber"]["connected"])
        self.assertEqual(data["subscriber"]["topic"], "iot/temperature")

        def replay_sample():
            st, res = self.post("/api/publisher/start", {
                "host": "127.0.0.1",
                "port": 1883,
                "interval": 0,
                "mode": "sample",
                "transport": "local",
            })
            self.assertEqual(st, 200)
            self.assertTrue(res["publisher"]["running"] or res["publisher"]["status"] == "completed")
            ok = wait_until(lambda: not json.loads(self.get("/api/state")[2])["publisher"]["running"])
            self.assertTrue(ok)
            return json.loads(self.get("/api/state")[2])

        # 2. 回放三条样例 -> 订阅端应仅收到 1 条温度 3.0 ℃
        state = replay_sample()
        self.assertEqual(state["publisher"]["sent"], 3)
        self.assertEqual(state["publisher"]["total"], 3)
        self.assertEqual(state["subscriber"]["count"], 1)
        self.assertEqual(state["subscriber"]["messages"][0]["topic"], "iot/temperature")
        self.assertEqual(state["subscriber"]["messages"][0]["value"], 3.0)
        self.assertEqual(state["subscriber"]["messages"][0]["unit"], "℃")

        # 3. 切换至湿度 -> 清空旧列表，轨迹显示退订温度并订阅湿度
        _, switched = self.post("/api/subscriber/switch", {"sensor": "humidity"})
        sub = switched["subscriber"]
        self.assertEqual(sub["topic"], "iot/humidity")
        self.assertEqual(sub["count"], 0)
        self.assertEqual(sub["messages"], [])
        self.assertIn("iot/temperature", sub["switch_trace"])
        self.assertIn("iot/humidity", sub["switch_trace"])

        # 4. 再次回放 -> 只收到 1 条湿度 93 %RH
        state = replay_sample()
        self.assertEqual(state["subscriber"]["count"], 1)
        self.assertEqual(state["subscriber"]["messages"][0]["topic"], "iot/humidity")
        self.assertEqual(state["subscriber"]["messages"][0]["value"], 93.0)
        self.assertEqual(state["subscriber"]["messages"][0]["unit"], "%RH")

        # 5. 切换至气压 -> 回放只收到 1 条气压 989 hPa
        self.post("/api/subscriber/switch", {"sensor": "pressure"})
        state = replay_sample()
        self.assertEqual(state["subscriber"]["count"], 1)
        self.assertEqual(state["subscriber"]["messages"][0]["topic"], "iot/pressure")
        self.assertEqual(state["subscriber"]["messages"][0]["value"], 989.0)
        self.assertEqual(state["subscriber"]["messages"][0]["unit"], "hPa")

        # 6. 断开订阅端
        _, disc = self.post("/api/subscriber/disconnect")
        self.assertFalse(disc["subscriber"]["connected"])

    def test_stop_full_replay_transitions_to_stopped(self):
        st, res = self.post("/api/publisher/start", {
            "host": "127.0.0.1",
            "port": 1883,
            "interval": 0.05,
            "mode": "all",
            "transport": "local",
        })
        self.assertEqual(st, 200)
        self.assertTrue(res["publisher"]["running"])
        started = wait_until(lambda: json.loads(self.get("/api/state")[2])["publisher"]["sent"] >= 1, timeout=5.0)
        self.assertTrue(started)

        st_stop, stop_res = self.post("/api/publisher/stop")
        self.assertEqual(st_stop, 200)
        self.assertFalse(stop_res["publisher"]["running"])
        self.assertEqual(stop_res["publisher"]["status"], "stopped")
        self.assertGreater(stop_res["publisher"]["rev"], res["publisher"]["rev"])


if __name__ == "__main__":
    unittest.main()
