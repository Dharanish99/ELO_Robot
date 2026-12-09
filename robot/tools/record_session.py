#!/usr/bin/env python3
"""Record bounded, privacy-conscious V2 state snapshots from the local Pi API."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time
from urllib.request import Request, urlopen
import json

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_brain.replay import BoundedSessionRecorder


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8090/v2/state")
    parser.add_argument("--duration", type=float, default=60.0)
    parser.add_argument("--interval", type=float, default=0.1)
    parser.add_argument("--max-events", type=int, default=10000)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.duration <= 0 or args.interval <= 0:
        parser.error("duration and interval must be positive")

    recorder = BoundedSessionRecorder(max_events=args.max_events)
    deadline = time.monotonic() + args.duration
    while time.monotonic() < deadline:
        started = time.monotonic()
        try:
            request = Request(args.url, headers={"Accept": "application/json"})
            with urlopen(request, timeout=2.0) as response:
                payload = json.loads(response.read().decode("utf-8"))
            stamp=payload['timestamp']
            replay_payload={'targets':[{'metric_state':t} for t in payload['targets']],
                'selected_id':payload['selection']['target_id'],
                'follow':payload['robot']['capabilities']['person_follow'],
                'conversation':payload['robot']['capabilities']['conversation'],
                'sensors':{name:{'distance_m':r['distance_m'],'valid':r['valid'],
                    'timestamp':None if r['age_ms'] is None else stamp-r['age_ms']/1000}
                    for name,r in payload['obstacles'].items()}}
            recorder.record('brain_input',replay_payload,timestamp=stamp)
        except Exception as exc:
            recorder.record("capture_error", {"error": str(exc)[:300]})
        time.sleep(max(0.0, args.interval - (time.monotonic() - started)))
    recorder.write_jsonl(args.output)
    print(f"recorded={len(recorder.snapshot())} dropped={recorder.dropped_events} output={args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
