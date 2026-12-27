"""MQTT 訊息解析、接收器生命週期與錯誤路徑測試。"""

from pathlib import Path
import unittest
from types import SimpleNamespace

from tests.helpers import temporary_directory
from src.processor.processing.receiver import (
    DEFAULT_TOPICS,
    MQTTReceiver,
    MessageError,
    ReceiverError,
    STATE_CONNECTED,
    STATE_CONNECTING,
    STATE_DISCONNECTED,
    STATE_ERROR,
    STATE_RECONNECTING,
    parse_message,
)
from src.processor.processing.storage import ReadingStore


class FakeReason:
    def __init__(self, failure=False, text="Success"):
        self.is_failure = failure
        self.text = text

    def __str__(self):
        return self.text


class FakeClient:
    """只實作 MQTTReceiver 使用的 paho 介面。"""

    def __init__(self, client_id):
        self.client_id = client_id
        self.connected = False
        self.looping = False
        self.credentials = None
        self.connect_args = None
        self.subscriptions = None
        self.disconnect_calls = 0
        self.loop_stop_calls = 0
        self.subscribe_result = (0, 1)
        self.fail_subscribe = None
        self.on_connect = None
        self.on_connect_fail = None
        self.on_subscribe = None
        self.on_message = None
        self.on_disconnect = None

    def username_pw_set(self, username, password):
        self.credentials = (username, password)

    def connect_async(self, host, port, keepalive):
        self.connect_args = (host, port, keepalive)
        self.connected = True

    def loop_start(self):
        self.looping = True

    def loop_stop(self):
        self.looping = False
        self.loop_stop_calls += 1

    def disconnect(self):
        self.disconnect_calls += 1
        self.connected = False

    def subscribe(self, subscriptions):
        self.subscriptions = subscriptions
        if self.fail_subscribe:
            raise self.fail_subscribe
        return self.subscribe_result

    def connect(self):
        self.on_connect(self, None, None, FakeReason(), None)

    def fail_connect(self):
        self.on_connect_fail(self, None)

    def acknowledge_subscribe(self, codes=None):
        if codes is None:
            codes = [FakeReason() for _ in range(len(DEFAULT_TOPICS))]
        self.on_subscribe(self, None, 1, codes, None)

    def deliver(self, topic, payload):
        self.on_message(self, None, SimpleNamespace(topic=topic, payload=payload))

    def drop(self, reason=None):
        self.on_disconnect(self, None, None, reason or FakeReason(), None)


class ParseMessageTests(unittest.TestCase):
    def test_parses_each_of_three_topics(self):
        cases = [
            ("iot/temperature", b'{"2014-02-13T06:20:00":"3.0"}', "temperature", 3.0),
            ("iot/humidity", b'{"2014-02-13T06:20:00":"93"}', "humidity", 93.0),
            ("iot/pressure", b'{"2014-02-13T06:20:00":"989"}', "pressure", 989.0),
        ]
        for topic, payload, sensor_type, value in cases:
            with self.subTest(topic=topic):
                reading = parse_message(topic, payload)
                self.assertEqual(reading.type, sensor_type)
                self.assertEqual(reading.value, value)
                self.assertEqual(reading.timestamp, "2014-02-13T06:20:00")

    def test_accepts_json_number_and_text_payload(self):
        reading = parse_message("iot/pressure", '{"2014-02-13T06:20:00":989}')
        self.assertEqual(reading.value, 989.0)

    def test_rejects_unknown_topic_bad_json_and_bad_utf8(self):
        for topic, payload in [
            ("iot/unknown", b'{"2014-02-13T06:20:00":"3.0"}'),
            ("iot/temperature", b"not json"),
            ("iot/temperature", b"\xff\xfe"),
        ]:
            with self.subTest(payload=payload), self.assertRaises(MessageError):
                parse_message(topic, payload)

    def test_rejects_wrong_json_shape_and_multiple_readings(self):
        for payload in [b"[]", b"null", b'{"2014-02-13T06:20:00":"3.0","2014-02-13T06:30:00":"4.0"}', b"{}"]:
            with self.subTest(payload=payload), self.assertRaises(MessageError):
                parse_message("iot/temperature", payload)

    def test_rejects_blank_or_non_numeric_reading(self):
        for payload in [
            b'{"2014-02-13T06:20:00":""}',
            b'{"2014-02-13T06:20:00":"abc"}',
            b'{"2014-02-13T06:20:00":null}',
            b'{"2014-02-13T06:20:00":[3]}',
            b'{"2014-02-13T06:20:00":true}',
        ]:
            with self.subTest(payload=payload), self.assertRaises(MessageError):
                parse_message("iot/temperature", payload)

    def test_rejects_invalid_timestamp(self):
        with self.assertRaises(MessageError):
            parse_message("iot/temperature", b'{"not a date":"3.0"}')
        with self.assertRaises(MessageError):
            parse_message("iot/temperature", b'{"2014-02-13T06:20:00+08:00":"3.0"}')


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.addCleanup(self.temporary.cleanup)
        self.store = ReadingStore(Path(self.temporary.name) / "readings.db")
        self.clients = []
        self.statuses = []
        self.errors = []
        self.received = []

    def make_receiver(self, **overrides):
        def factory(client_id):
            client = FakeClient(client_id)
            self.clients.append(client)
            return client

        arguments = {
            "store": self.store,
            "client_id": "iot-test-client",
            "on_status": lambda state, detail: self.statuses.append((state, detail)),
            "on_error": self.errors.append,
            "on_reading": self.received.append,
            "client_factory": factory,
        }
        arguments.update(overrides)
        return MQTTReceiver(**arguments)

    def connect(self, receiver):
        self.assertTrue(receiver.start())
        client = self.clients[-1]
        client.connect()
        client.acknowledge_subscribe()
        return client

    def test_start_subscribes_three_topics_with_qos_one(self):
        receiver = self.make_receiver()

        client = self.connect(receiver)

        self.assertEqual(client.client_id, "iot-test-client")
        self.assertEqual(client.connect_args, ("127.0.0.1", 1883, 60))
        self.assertEqual(client.subscriptions, [(topic, 1) for topic in DEFAULT_TOPICS])
        self.assertTrue(client.looping)
        self.assertTrue(receiver.is_running)
        self.assertEqual(receiver.state, STATE_CONNECTED)
        self.assertIn("3 個主題", receiver.state_detail)
        self.assertEqual([state for state, _ in self.statuses], [
            STATE_CONNECTING, STATE_CONNECTING, STATE_CONNECTED
        ])

    def test_start_only_once_and_stop_is_idempotent(self):
        receiver = self.make_receiver()
        client = self.connect(receiver)
        self.assertFalse(receiver.start())
        self.assertEqual(len(self.clients), 1)
        self.assertTrue(receiver.stop())
        self.assertFalse(receiver.stop())
        self.assertEqual(client.disconnect_calls, 1)
        self.assertEqual(client.loop_stop_calls, 1)
        self.assertFalse(receiver.is_running)
        self.assertEqual(receiver.state, STATE_DISCONNECTED)

    def test_stop_clears_running_state_even_if_disconnect_raises(self):
        receiver = self.make_receiver()
        client = self.connect(receiver)

        def fail_disconnect():
            raise OSError("socket closed")

        client.disconnect = fail_disconnect
        self.assertTrue(receiver.stop())
        self.assertFalse(receiver.is_running)
        self.assertEqual(client.loop_stop_calls, 1)
        self.assertTrue(self.errors)

    def test_messages_are_saved_and_callback_receives_interface_fields(self):
        receiver = self.make_receiver()
        client = self.connect(receiver)
        payload = b'{"2014-02-13T06:20:00":"3.0"}'

        client.deliver("iot/temperature", payload)
        client.deliver("iot/temperature", payload)

        self.assertEqual(self.store.count("temperature"), 1)
        self.assertEqual(self.received, [
            {"timestamp": "2014-02-13T06:20:00", "type": "temperature", "value": 3.0},
            {"timestamp": "2014-02-13T06:20:00", "type": "temperature", "value": 3.0}
        ])
        self.assertEqual(self.errors, [])

    def test_invalid_message_is_reported_without_stopping_receiver(self):
        receiver = self.make_receiver()
        client = self.connect(receiver)

        client.deliver("iot/temperature", b"{broken")
        client.deliver("iot/humidity", b'{"2014-02-13T06:20:00":"93"}')

        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.count("humidity"), 1)
        self.assertTrue(any("無效訊息" in error for error in self.errors))
        self.assertTrue(receiver.is_running)

    def test_callback_failure_does_not_prevent_following_message(self):
        def broken_callback(reading):
            raise RuntimeError("window closed")

        receiver = self.make_receiver(on_reading=broken_callback)
        client = self.connect(receiver)
        with self.assertLogs("src.processor.processing.receiver", level="ERROR"):
            client.deliver("iot/pressure", b'{"2014-02-13T06:20:00":"989"}')
        client.deliver("iot/pressure", b'{"2014-02-13T06:30:00":"990"}')

        self.assertEqual(self.store.count("pressure"), 2)

    def test_storage_failure_is_reported(self):
        def fail_save(reading):
            from src.processor.processing.storage import StorageError
            raise StorageError("disk full")

        self.store.save_reading = fail_save
        receiver = self.make_receiver()
        client = self.connect(receiver)
        client.deliver("iot/temperature", b'{"2014-02-13T06:20:00":"3.0"}')

        self.assertTrue(any("disk full" in error for error in self.errors))
        self.assertEqual(self.received, [])

    def test_broker_rejection_is_reported_as_error(self):
        receiver = self.make_receiver()
        receiver.start()
        client = self.clients[-1]

        client.on_connect(client, None, None, FakeReason(True, "Not authorized"), None)

        self.assertEqual(receiver.state, STATE_ERROR)
        self.assertIn("Not authorized", receiver.last_error)
        self.assertIsNone(client.subscriptions)

    def test_connect_failure_reports_error_and_keeps_retrying(self):
        receiver = self.make_receiver()
        client = self.connect(receiver)

        client.fail_connect()

        self.assertEqual(receiver.state, STATE_RECONNECTING)
        self.assertIn("無法連線", receiver.last_error)
        self.assertTrue(receiver.is_running)

    def test_subscribe_failure_is_reported(self):
        receiver = self.make_receiver()
        receiver.start()
        client = self.clients[-1]
        client.subscribe_result = (4, None)
        client.connect()

        self.assertEqual(receiver.state, STATE_ERROR)
        self.assertIn("訂閱", receiver.state_detail)
        self.assertTrue(self.errors)

    def test_suback_rejection_is_reported(self):
        receiver = self.make_receiver()
        receiver.start()
        client = self.clients[-1]
        client.connect()
        codes = [FakeReason(), FakeReason(True, "Not authorized"), FakeReason()]
        client.acknowledge_subscribe(codes)

        self.assertEqual(receiver.state, STATE_ERROR)
        self.assertIn("Not authorized", receiver.last_error)

    def test_unexpected_disconnect_sets_reconnecting_then_connect_recovers(self):
        receiver = self.make_receiver()
        client = self.connect(receiver)

        client.drop(FakeReason(True, "Connection lost"))

        self.assertEqual(receiver.state, STATE_RECONNECTING)
        self.assertIn("Connection lost", receiver.last_error)
        self.assertTrue(receiver.is_running)
        client.connect()
        self.assertEqual(receiver.state, STATE_CONNECTING)
        client.acknowledge_subscribe()
        self.assertEqual(receiver.state, STATE_CONNECTED)

    def test_connect_timeout_or_socket_error_is_raised(self):
        def factory(client_id):
            raise OSError("network unreachable")

        receiver = self.make_receiver(client_factory=factory)

        with self.assertRaises(ReceiverError):
            receiver.start()
        self.assertEqual(receiver.state, STATE_ERROR)
        self.assertFalse(receiver.is_running)
        self.assertTrue(self.errors)

    def test_loop_start_failure_rolls_back_running_state(self):
        def factory(client_id):
            client = FakeClient(client_id)
            self.clients.append(client)

            def fail_loop():
                raise RuntimeError("thread could not start")

            client.loop_start = fail_loop
            return client

        receiver = self.make_receiver(client_factory=factory)

        with self.assertRaises(ReceiverError):
            receiver.start()
        self.assertFalse(receiver.is_running)
        self.assertEqual(receiver.state, STATE_ERROR)

    def test_validation_and_credentials(self):
        for overrides in [
            {"host": "  "},
            {"port": 0},
            {"port": True},
            {"password": "secret", "username": ""},
        ]:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.make_receiver(**overrides)
        receiver = self.make_receiver(username="demo", password="secret", port=1884)
        self.connect(receiver)
        self.assertEqual(self.clients[-1].credentials, ("demo", "secret"))
        self.assertEqual(self.clients[-1].connect_args[1], 1884)

    def test_default_client_id_is_unique_and_prefixed(self):
        first = self.make_receiver(client_id=None)
        second = self.make_receiver(client_id=None)
        self.assertTrue(first.client_id.startswith("iot-processor-"))
        self.assertNotEqual(first.client_id, second.client_id)


if __name__ == "__main__":
    unittest.main()
