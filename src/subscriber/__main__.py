import sys
import tkinter as tk

from src.shared.protocol import TYPE_TO_TOPIC
from src.subscriber.client import Subscriber
from src.subscriber.ui import SubscriberWindow


def check_local_subscription():
    """Exit successfully only after the packaged client receives a SUBACK."""
    from threading import Event
    from src.shared.mqtt_auth import local_account

    done = Event()
    accepted = False

    def status(state, detail):
        nonlocal accepted
        if state in ("connected", "error"):
            accepted = state == "connected"
            done.set()

    user, password = local_account("127.0.0.1", 1883, "", "", "reader")
    client = Subscriber(TYPE_TO_TOPIC["temperature"], "127.0.0.1", 1883, user, password,
                        status, lambda _: None, lambda _: None)
    client.start()
    try:
        return 0 if done.wait(6) and accepted else 1
    finally:
        client.stop()


if __name__ == "__main__":
    if "--check-mqtt" in sys.argv:
        sys.exit(check_local_subscription())
    root = tk.Tk()
    window = SubscriberWindow(root)
    if '--smoke-test' in sys.argv:
        root.withdraw()
        root.after_idle(window.close)
    root.mainloop()
