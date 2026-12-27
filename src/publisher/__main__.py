import argparse
import os
from pathlib import Path
import sys
from threading import Event

from src.publisher.replay import DATA_DIR, MODES, ReplaySettings, replay
from src.publisher.ui import open_window


def main():
    parser = argparse.ArgumentParser(description="回放温度、湿度和气压 MQTT 数据")
    parser.add_argument("--cli", action="store_true", help="在命令行运行")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="数据目录")
    parser.add_argument("--host", default="127.0.0.1", help="Broker 地址")
    parser.add_argument("--port", type=int, default=1883, help="Broker 端口")
    parser.add_argument("--interval", type=float, default=0.5, help="每条消息间隔秒数")
    parser.add_argument("--mode", choices=MODES.values(), default="sample", help="回放方式")
    args = parser.parse_args()
    if not args.cli:
        open_window(args)
        return 0

    settings = ReplaySettings(args.data_dir, args.host, args.port, args.interval, args.mode,
                              os.getenv("MQTT_USERNAME", ""), os.getenv("MQTT_PASSWORD", ""))
    try:
        replay(settings.with_local_account(), Event(), lambda _kind, text: print(text, flush=True))
    except KeyboardInterrupt:
        print("已停止，连接已断开。")
        return 130
    except (ValueError, RuntimeError, OSError) as error:
        print(f"回放失败：{error}", file=sys.stderr)
        return 1
    print("回放完成，连接已断开。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
