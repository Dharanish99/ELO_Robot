from __future__ import annotations
import signal
import time
import argparse
from .core import ELOCore


def main():
    parser = argparse.ArgumentParser(description='ELO V2 brain, with managed vision and voice workers')
    parser.add_argument('--replay', action='store_true', help='use explicit fake hardware; physical output stays disabled')
    parser.add_argument('--demo-uncalibrated', action='store_true',
                        help='explicitly run the bounded direct-Pi recording demo; normal calibration gate remains unchanged')
    args = parser.parse_args()
    if args.replay and args.demo_uncalibrated:
        parser.error('--replay and --demo-uncalibrated cannot be used together')
    if args.demo_uncalibrated:
        print('! UNCALIBRATED DEMO MODE: 25% cap, gradual ramp, fresh target/sensors, 60 s drive limit !')
    app = ELOCore(replay_mode=args.replay, demo_uncalibrated=args.demo_uncalibrated)
    def stop(*_):
        app.stop()
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        app.start()
        while not app.stop_evt.is_set():
            time.sleep(1)
    finally:
        app.stop()


if __name__ == "__main__":
    main()
