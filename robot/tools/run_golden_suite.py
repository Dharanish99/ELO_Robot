#!/usr/bin/env python3
"""Run the deterministic ELO V2 offline golden suite; no hardware evidence is produced."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from elo_brain.golden import run_golden_suite


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="data/golden_results_latest.json")
    args = parser.parse_args()
    report = run_golden_suite()
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    summary = {
        "evidence": report["evidence"],
        "scenario_count": report["scenario_count"],
        "all_classified_simulated": all(item["classification"] == "SIMULATED PASS" for item in report["results"]),
        "result_file": str(output),
        "physical_authority": "disabled",
    }
    print(json.dumps(summary, indent=2))
    return 0 if summary["all_classified_simulated"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
